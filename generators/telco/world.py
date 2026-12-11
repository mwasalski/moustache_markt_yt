"""Moustache Mobile's world: subscriptions (lines), phone numbers, cells, trips abroad and network events.

Pure function of the config: any day can be regenerated on its own. CDRs (mediation), cell counters
(network), invoices (billing) and roaming records all come from the same events, so they reconcile.
Phone numbers are recycled: 90 days after a line is cancelled its MSISDN can go to a new customer.
"""

from __future__ import annotations

import heapq
import math
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta

from ..core.calendar import UTC
from ..core.reference import (
    AREA_CODES,
    CITIES,
    FEMALE_FIRST_NAMES,
    MALE_FIRST_NAMES,
    SURNAMES,
    City,
)
from ..core.cache import KeyedCache
from ..core.rng import Weighted, make_rng, poisson
from .config import SimulationConfig

CITY_PICKER = Weighted([(city, city.weight) for city in CITIES])
NUMBER_QUARANTINE = timedelta(days=90)
OPERATOR_SINCE = date(2012, 1, 1)


@dataclass(frozen=True)
class Plan:
    code: str
    name: str
    fee: str
    data_gb: int | None  # None = unlimited
    usage: float  # how heavily its users use data


PLANS = Weighted(
    [
        (Plan("BASIC-5", "Basic 5 GB", "35.00", 5, 0.5), 0.25),
        (Plan("UNL", "Unlimited", "65.00", None, 1.0), 0.4),
        (Plan("UNL-5G", "Unlimited 5G Plus", "80.00", None, 1.6), 0.2),
        (Plan("PRE-15", "Prepaid 15", "15.00", 2, 0.3), 0.15),
    ]
)
DEVICES = Weighted(
    [
        ("NIMBUS X2", 0.3),
        ("NIMBUS X3 5G", 0.25),
        ("ORCHARD 14", 0.2),
        ("ORCHARD 15 PRO", 0.15),
        ("KESTREL A5", 0.1),
    ]
)
TRIPS_PER_YEAR = 1.2


@dataclass(frozen=True)
class Partner:
    tadig: str
    name: str
    country: str
    timezone: str
    dial: str
    voice_sdr: float  # per minute
    data_sdr: float  # per MB
    sms_sdr: float


PARTNERS = (
    Partner(
        "FRAMB", "Mobilite Bleue", "FR", "Europe/Paris", "33", 0.045, 0.0045, 0.012
    ),
    Partner("GBRMX", "Maxtel UK", "GB", "Europe/London", "44", 0.04, 0.004, 0.011),
    Partner(
        "DEUTC", "Teleconnect DE", "DE", "Europe/Berlin", "49", 0.045, 0.0042, 0.012
    ),
    Partner("ITAVR", "Verdi Mobile", "IT", "Europe/Rome", "39", 0.05, 0.005, 0.013),
    Partner("ESPSL", "Sol Movil", "ES", "Europe/Madrid", "34", 0.045, 0.0046, 0.012),
    Partner("MEXRD", "RedMex", "MX", "America/Mexico_City", "52", 0.06, 0.006, 0.015),
    Partner("CANNW", "Northwave", "CA", "America/Toronto", "1", 0.03, 0.003, 0.008),
    Partner("JPNKZ", "Kaze Mobile", "JP", "Asia/Tokyo", "81", 0.07, 0.007, 0.018),
)
PARTNER_PICKER = Weighted(
    [(p, w) for p, w in zip(PARTNERS, (0.14, 0.12, 0.08, 0.1, 0.08, 0.2, 0.22, 0.06))]
)
OWN_TADIG = "USAMM"


@dataclass(slots=True)
class Line:
    index: int
    subscriber_id: str
    account_id: str
    customer_name: str
    city: City
    msisdn: str  # national format, 10 digits
    imsi: str
    iccid: str
    plan: Plan
    device: str
    activated: date
    deactivated: date | None
    bill_cycle_day: int
    cells: tuple[int, int]  # home cell, second most used cell
    heaviness: float
    trips: tuple[tuple[date, date, Partner], ...]

    def active_on(self, day: date) -> bool:
        return self.activated <= day and (
            self.deactivated is None or day < self.deactivated
        )

    def abroad_on(self, day: date) -> Partner | None:
        for start, end, partner in self.trips:
            if start <= day <= end:
                return partner
        return None


@dataclass(frozen=True, slots=True)
class Cell:
    index: int
    cell_id: str
    city: City
    rat: str  # LTE | NR


class World:
    def __init__(self, config: SimulationConfig) -> None:
        self.config = config
        starts: list[date] = []
        rng = make_rng(config.seed, "initial-lines")
        span = (config.history_start - OPERATOR_SINCE).days
        starts += [
            OPERATOR_SINCE + timedelta(days=int(span * math.sqrt(rng.random())))
            for _ in range(round(config.initial_lines * config.scale))
        ]
        day = config.history_start
        while day <= config.world_end:
            starts += [day] * poisson(
                make_rng(config.seed, "new-lines", day),
                config.new_lines_per_day * config.scale,
            )
            day += timedelta(days=1)
        cell_count = max(8, len(starts) // config.lines_per_cell)
        cell_rng = make_rng(config.seed, "cells")
        self.cells = [
            Cell(
                i,
                f"CELL{i:05d}",
                CITY_PICKER(cell_rng),
                "NR" if cell_rng.random() < 0.35 else "LTE",
            )
            for i in range(cell_count)
        ]
        cells_by_city: dict[str, list[int]] = {}
        for cell in self.cells:
            cells_by_city.setdefault(cell.city.name, []).append(cell.index)
        self.lines = [
            self._line(index, since, cells_by_city)
            for index, since in enumerate(starts)
        ]
        self._assign_numbers()
        self._cache = KeyedCache()

    def _line(
        self, index: int, since: date, cells_by_city: dict[str, list[int]]
    ) -> Line:
        config = self.config
        rng = make_rng(config.seed, "line", index)
        city = CITY_PICKER(rng)
        local_cells = cells_by_city.get(city.name) or [rng.randrange(len(self.cells))]
        home, second = (
            rng.choice(local_cells),
            rng.choice(local_cells + [rng.randrange(len(self.cells))]),
        )
        deactivated = None
        years = (config.world_end - max(since, config.history_start)).days / 365.25
        if rng.random() < 1 - math.exp(-config.churn_per_year * years):
            start = max(since, config.history_start) + timedelta(days=30)
            if start < config.world_end:
                deactivated = start + timedelta(
                    days=rng.randrange(max(1, (config.world_end - start).days))
                )
        trips = []
        trip_day = max(since, config.history_start - timedelta(days=30))
        while True:
            trip_day += timedelta(
                days=int(rng.expovariate(TRIPS_PER_YEAR / 365.25)) + 1
            )
            if trip_day > config.world_end:
                break
            end = trip_day + timedelta(days=rng.randrange(2, 14))
            trips.append((trip_day, end, PARTNER_PICKER(rng)))
            trip_day = end
        first = rng.choice(FEMALE_FIRST_NAMES + MALE_FIRST_NAMES)
        return Line(
            index=index,
            subscriber_id=f"S{index + 1:09d}",
            account_id=f"A{(index * 37) % 10**8 + 10**8}",
            customer_name=f"{first} {rng.choice(SURNAMES)}",
            city=city,
            msisdn="",
            imsi=f"31026{rng.randrange(10**10):010d}",
            iccid=f"8901260{rng.randrange(10**12):012d}",
            plan=PLANS(rng),
            device=DEVICES(rng),
            activated=since,
            deactivated=deactivated,
            bill_cycle_day=rng.choice((1, 8, 15, 22)),
            cells=(home, second),
            heaviness=math.exp(rng.gauss(0, 0.6)),
            trips=tuple(trips),
        )

    def _assign_numbers(self) -> None:
        """Chronological pass: a new line gets a fresh number or, half of the time, a recycled one."""
        rng = make_rng(self.config.seed, "numbers")
        quarantine: list[tuple[date, str]] = []  # (free again on, msisdn) - a min-heap
        releases: list[tuple[date, int]] = []
        used: set[str] = set()
        for line in sorted(self.lines, key=lambda l: (l.activated, l.index)):
            while releases and releases[0][0] <= line.activated:
                released_on, index = heapq.heappop(releases)
                heapq.heappush(
                    quarantine,
                    (released_on + NUMBER_QUARANTINE, self.lines[index].msisdn),
                )
            if quarantine and quarantine[0][0] <= line.activated and rng.random() < 0.5:
                line.msisdn = heapq.heappop(quarantine)[1]
            else:
                while (
                    not line.msisdn or line.msisdn in used
                ):  # a fresh number is never one already handed out
                    line.msisdn = f"{rng.choice(AREA_CODES)}{rng.randrange(200, 999)}{rng.randrange(10_000):04d}"
                used.add(line.msisdn)
            if line.deactivated:
                heapq.heappush(releases, (line.deactivated, line.index))

    def cached(self, key: tuple, build: Callable[[], object], size: int = 8) -> object:
        """Per-kind LRU (see core/cache.py): key[0] names the kind, e.g. ("card-day", date)."""
        return self._cache.get(key, build, size)

    def cell_down(self, cell: int, day: date) -> tuple[int, int] | None:
        """(first, last) UTC hour a cell is down that day, if it is."""
        return self.cells_down(day).get(cell)

    def cells_down(self, day: date) -> dict[int, tuple[int, int]]:
        return self.cached(("cells-down", day), lambda: self._cells_down(day), size=8)

    def _cells_down(self, day: date) -> dict[int, tuple[int, int]]:
        rng = make_rng(self.config.seed, "cells-down", day)
        down = {}
        for cell in self.cells:
            if rng.random() < 0.004:
                start = rng.randrange(24)
                down[cell.index] = (start, min(23, start + rng.randrange(0, 4)))
        return down


def at(day: date, seconds: float) -> datetime:
    return datetime.combine(day, time(0), tzinfo=UTC) + timedelta(seconds=seconds)
