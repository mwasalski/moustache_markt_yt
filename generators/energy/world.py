"""Moustache Power's world: service points, meters, weather, the load model and outages.

Everything is a pure function of the config and the day, so any single day can be regenerated on its own.
Meter readings, feeder load (SCADA), bills (CIS) and outages (OMS) all come from the same model,
so they reconcile: an outage zeroes the meters on its feeder AND the feeder's load.
"""

from __future__ import annotations

import math
import random
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from functools import lru_cache

from ..core.calendar import EASTERN, local_day_length, local_midnight_utc, local_to_utc
from ..core.reference import (
    CITIES,
    FEMALE_FIRST_NAMES,
    MALE_FIRST_NAMES,
    SURNAMES,
    City,
)
from ..core.cache import KeyedCache
from ..core.rng import Weighted, make_rng, poisson
from .config import SimulationConfig

INTERVAL = timedelta(minutes=15)
CITY_PICKER = Weighted([(city, city.weight) for city in CITIES])
RATE_CLASSES = Weighted(
    [("RES", 0.72), ("RES-TOU", 0.14), ("SMB", 0.12), ("C&I", 0.02)]
)
BASE_KW = {"RES": 0.85, "RES-TOU": 0.85, "SMB": 6.0, "C&I": 55.0}
STREETS = (
    "MAIN ST",
    "ELM ST",
    "MAPLE AVE",
    "OAK ST",
    "PARK AVE",
    "WASHINGTON ST",
    "HIGHLAND AVE",
    "SCHOOL ST",
    "CHURCH ST",
    "PLEASANT ST",
    "CENTER ST",
    "WATER ST",
    "UNION ST",
    "SUMMER ST",
    "WINTER ST",
)
CAUSES = Weighted(
    [
        ("TREE", 0.32),
        ("EQUIPMENT", 0.25),
        ("WEATHER", 0.18),
        ("ANIMAL", 0.12),
        ("VEHICLE", 0.08),
        ("UNKNOWN", 0.05),
    ]
)
# Hourly load shapes (local time), relative to the base kW.
_RES = (
    0.55,
    0.5,
    0.48,
    0.47,
    0.5,
    0.65,
    1.0,
    1.3,
    1.15,
    0.9,
    0.8,
    0.8,
    0.8,
    0.8,
    0.85,
    0.95,
    1.15,
    1.5,
    1.7,
    1.65,
    1.5,
    1.25,
    0.95,
    0.7,
)
_SMB_WEEKDAY = (
    0.35,
    0.33,
    0.33,
    0.33,
    0.35,
    0.45,
    0.8,
    1.3,
    1.6,
    1.7,
    1.7,
    1.75,
    1.7,
    1.7,
    1.7,
    1.65,
    1.5,
    1.2,
    0.8,
    0.55,
    0.45,
    0.4,
    0.38,
    0.36,
)
_CI_WEEKDAY = (
    0.6,
    0.58,
    0.58,
    0.58,
    0.6,
    0.75,
    1.1,
    1.35,
    1.45,
    1.5,
    1.5,
    1.5,
    1.45,
    1.5,
    1.5,
    1.45,
    1.35,
    1.15,
    0.9,
    0.75,
    0.7,
    0.65,
    0.62,
    0.6,
)
SHAPES = {
    "RES": (_RES, _RES),
    "RES-TOU": (_RES, _RES),
    "SMB": (_SMB_WEEKDAY, tuple(x * 0.45 + 0.15 for x in _SMB_WEEKDAY)),
    "C&I": (_CI_WEEKDAY, tuple(x * 0.6 + 0.2 for x in _CI_WEEKDAY)),
}


@dataclass(slots=True)
class ServicePoint:
    index: int
    sp_id: str
    premise_id: str
    street: str
    city: City
    zip_code: str
    feeder: int
    rate_class: str
    base_kw: float
    electric_heat: bool
    air_conditioning: bool
    solar_kw: float  # 0 = no solar
    bill_cycle: int  # 1..20: billed on the n-th business day of the month
    meters: tuple[
        tuple[date, str], ...
    ]  # (installed on, meter id) - a meter swap adds an entry
    occupants: tuple[
        tuple[date, str, str], ...
    ]  # (moved in, account id, customer name)

    def meter_on(self, day: date) -> str:
        return [meter for since, meter in self.meters if since <= day][-1]

    def occupant_on(self, day: date) -> tuple[str, str]:
        _, account, name = [o for o in self.occupants if o[0] <= day][-1]
        return account, name

    def affected_by(self, share: float) -> bool:
        """Is this service point behind the part of the feeder an outage cut off? (stable per service point)"""
        return (self.index * 2_654_435_761 % 1_000) / 1_000 < share


@dataclass(frozen=True, slots=True)
class Outage:
    outage_id: str
    feeder: int
    start: datetime  # UTC
    end: datetime  # UTC
    cause: str
    share: float  # part of the feeder's customers affected
    storm: bool


@dataclass(slots=True)
class MeterDay:
    delivered: list[float]  # kWh per interval
    received: list[float] | None  # solar export, kWh per interval
    outage: list[bool]


@lru_cache(maxsize=64)
def day_intervals(day: date) -> tuple[tuple[datetime, int], ...]:
    """(UTC start, local hour) of every 15-minute interval of a local day: 92, 96 or 100 of them."""
    start = local_midnight_utc(day)
    count = local_day_length(day) // INTERVAL
    return tuple(
        (start + k * INTERVAL, (start + k * INTERVAL).astimezone(EASTERN).hour)
        for k in range(count)
    )


def _make_service_point(
    config: SimulationConfig, index: int, feeders: int
) -> ServicePoint:
    rng = make_rng(config.seed, "service-point", index)
    city = CITY_PICKER(rng)
    rate_class = RATE_CLASSES(rng)
    residential = rate_class.startswith("RES")
    meters = [(date(2015, 1, 1), f"M{rng.randrange(10**8, 10**9)}")]
    if (
        rng.random() < 0.06
    ):  # AMI upgrade or failed meter replaced during the simulated years
        meters.append(
            (
                config.history_start
                + timedelta(
                    days=rng.randrange((config.world_end - config.history_start).days)
                ),
                f"N{rng.randrange(10**8, 10**9)}",
            )
        )
    occupants, moved_in = [], date(2010, 1, 1) + timedelta(days=rng.randrange(5_000))
    account = 0
    while moved_in <= config.world_end:
        name = (
            f"{rng.choice(FEMALE_FIRST_NAMES + MALE_FIRST_NAMES)} {rng.choice(SURNAMES)}"
            if residential
            else f"{rng.choice(SURNAMES)} {rng.choice(('HOLDINGS', 'ENTERPRISES', 'PROPERTIES', 'GROUP'))} LLC"
        )
        occupants.append(
            (
                moved_in if occupants else date(2010, 1, 1),
                f"{index:06d}{account:02d}{rng.randrange(10)}",
                name,
            )
        )
        account += 1
        moved_in += timedelta(days=int(rng.expovariate(1 / (8 * 365))) + 30)
    return ServicePoint(
        index=index,
        sp_id=f"SP{index + 1:07d}",
        premise_id=f"PR{(index * 7_919) % 10**7:07d}",
        street=f"{rng.randrange(1, 400)} {rng.choice(STREETS)}",
        city=city,
        zip_code=f"{city.zip_prefix}{rng.randrange(100):02d}",
        feeder=rng.randrange(feeders),
        rate_class=rate_class,
        base_kw=BASE_KW[rate_class] * math.exp(rng.gauss(0, 0.35)),
        electric_heat=residential and rng.random() < 0.2,
        air_conditioning=rng.random() < 0.65,
        solar_kw=round(rng.uniform(4, 11), 1)
        if residential and rng.random() < 0.07
        else 0.0,
        bill_cycle=rng.randrange(1, 21),
        meters=tuple(meters),
        occupants=tuple(occupants),
    )


class World:
    def __init__(self, config: SimulationConfig) -> None:
        self.config = config
        count = max(1, round(config.service_points * config.scale))
        self.feeders = max(1, count // config.meters_per_feeder)
        self.service_points = [
            _make_service_point(config, index, self.feeders) for index in range(count)
        ]
        self.by_feeder: dict[int, list[ServicePoint]] = {}
        for sp in self.service_points:
            self.by_feeder.setdefault(sp.feeder, []).append(sp)
        self._cache = KeyedCache()

    def cached(self, key: tuple, build: Callable[[], object], size: int = 8) -> object:
        """Per-kind LRU (see core/cache.py): key[0] names the kind, e.g. ("card-day", date)."""
        return self._cache.get(key, build, size)

    # ------------------------------------------------------------------ weather
    def temperature(self, day: date) -> list[float]:
        """Hourly temperature in F for a local day: New England seasons plus weather noise."""
        rng = make_rng(self.config.seed, "weather", day)
        doy = day.timetuple().tm_yday
        mean = 49 - 23 * math.cos(2 * math.pi * (doy - 20) / 365.25) + rng.gauss(0, 6)
        return [
            mean + 9 * math.sin(2 * math.pi * (hour - 9) / 24) for hour in range(24)
        ]

    def sunshine(self, day: date) -> list[float]:
        """Solar output per kW installed, by local hour (0..1)."""
        rng = make_rng(self.config.seed, "clouds", day)
        summer = math.cos(
            2 * math.pi * (day.timetuple().tm_yday - 172) / 365.25
        )  # +1 in June, -1 in December
        rise, set_ = 6.5 - 1.5 * summer, 17.5 + 2.5 * summer
        clouds = rng.uniform(0.25, 1.0)
        peak = 0.55 + 0.25 * summer
        return [
            max(0.0, math.sin(math.pi * (hour + 0.5 - rise) / (set_ - rise)))
            * peak
            * clouds
            if rise <= hour + 0.5 <= set_
            else 0.0
            for hour in range(24)
        ]

    # ------------------------------------------------------------------ outages
    def outages_started(self, day: date) -> list[Outage]:
        def build() -> list[Outage]:
            rng = make_rng(self.config.seed, "outages", day)
            winter_or_summer = day.month in (1, 2, 7, 8, 12)
            storm = rng.random() < (0.05 if winter_or_summer else 0.02)
            outages = []
            for number in range(
                poisson(
                    rng,
                    self.config.outages_per_day
                    * self.config.scale**0.5
                    * (12 if storm else 1),
                )
            ):
                local = datetime.combine(
                    day, time(rng.randrange(24), rng.randrange(60))
                )
                start = local_to_utc(local)
                minutes = rng.lognormvariate(math.log(360 if storm else 90), 0.8)
                outages.append(
                    Outage(
                        outage_id=f"OUT{day:%y%m%d}{number:03d}",
                        feeder=rng.randrange(self.feeders),
                        start=start,
                        end=start + timedelta(minutes=max(5, minutes)),
                        cause="WEATHER"
                        if storm and rng.random() < 0.6
                        else CAUSES(rng),
                        share=rng.choice((1.0, 0.5, 0.25, 0.1)),
                        storm=storm,
                    )
                )
            return outages

        return self.cached(("outages", day), build, size=40)

    def outages_touching(self, day: date) -> list[Outage]:
        """Outages that started on this local day or up to two days before and may still be going on."""
        start, end = (
            local_midnight_utc(day),
            local_midnight_utc(day + timedelta(days=1)),
        )
        return [
            o
            for back in range(2, -1, -1)
            for o in self.outages_started(day - timedelta(days=back))
            if o.start < end and o.end > start
        ]

    # ------------------------------------------------------------------ the load model
    def meter_day(
        self,
        sp: ServicePoint,
        day: date,
        temperature: list[float] | None = None,
        sunshine: list[float] | None = None,
        outages: list[Outage] | None = None,
    ) -> MeterDay:
        """Actual 15-minute energy of one service point on one local day."""
        temperature = temperature if temperature is not None else self.temperature(day)
        sunshine = sunshine if sunshine is not None else self.sunshine(day)
        outages = outages if outages is not None else self.outages_touching(day)
        mine = [o for o in outages if o.feeder == sp.feeder and sp.affected_by(o.share)]
        rng = random.Random(f"{self.config.seed}|load|{sp.index}|{day.toordinal()}")
        weekday_shape, weekend_shape = SHAPES[sp.rate_class]
        shape = weekday_shape if day.weekday() < 5 else weekend_shape
        delivered, received, dark = [], [] if sp.solar_kw else None, []
        for start, hour in day_intervals(day):
            temp = temperature[hour]
            kw = sp.base_kw * shape[hour] * (0.85 + 0.3 * rng.random())
            if sp.electric_heat and temp < 60:
                kw += 0.09 * (60 - temp)
            if sp.air_conditioning and temp > 72:
                kw += 0.07 * (temp - 72) * (sp.base_kw if sp.base_kw > 2 else 1.5)
            off = any(o.start <= start < o.end for o in mine)
            dark.append(off)
            if off:
                delivered.append(0.0)
                if received is not None:
                    received.append(0.0)
                continue
            if received is not None:
                solar = sp.solar_kw * sunshine[hour] * (0.9 + 0.2 * rng.random())
                delivered.append(max(0.0, kw - solar) / 4)
                received.append(max(0.0, solar - kw) / 4)
            else:
                delivered.append(kw / 4)
        return MeterDay(delivered, received, dark)

    def all_meters_day(self, day: date) -> list[MeterDay]:
        """Every service point on one day (index-aligned with service_points). Cached: MDM, SCADA and CIS share it."""

        def build() -> list[MeterDay]:
            temperature, sunshine, outages = (
                self.temperature(day),
                self.sunshine(day),
                self.outages_touching(day),
            )
            return [
                self.meter_day(sp, day, temperature, sunshine, outages)
                for sp in self.service_points
            ]

        return self.cached(("meters", day), build, size=6)
