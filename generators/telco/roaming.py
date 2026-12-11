"""Roaming records from foreign partners, TAP-style, as converted by a European data clearing house.

Our subscribers' usage abroad, one file per partner per event day, delivered 1-5 days late.
While a subscriber is abroad they produce no domestic CDRs - the usage shows up only here.
v1: semicolon-delimited CSV with a DECIMAL COMMA ('0,4512'), local time of the visited network as
    'DD.MM.YYYY HH:MM:SS' plus a separate UTC offset column, charges in SDR (Special Drawing Rights).
v2 (clearing house upgrade): comma-delimited, decimal point, ISO-8601 local time with offset.
"""

from __future__ import annotations

import math
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from ..core.rng import make_rng, poisson
from ..core.writers import CsvFormat, OutputFile
from .world import OWN_TADIG, Line, Partner, World

COLUMNS = (
    "file_sequence",
    "sender_tadig",
    "recipient_tadig",
    "imsi",
    "msisdn",
    "event_type",
    "local_start",
    "utc_offset",
    "duration_sec",
    "volume_kb",
    "called_number",
    "charge_sdr",
    "sdr_usd_rate",
)
MAX_DELAY_DAYS = 5


def travellers(world: World, day: date) -> list[tuple[Line, Partner]]:
    def build() -> list[tuple[Line, Partner]]:
        return [
            (line, partner)
            for line in world.lines
            if line.active_on(day)
            for partner in [line.abroad_on(day)]
            if partner
        ]

    return world.cached(("travellers", day), build, size=MAX_DELAY_DAYS + 3)


def delivery_day(world: World, partner: Partner, day: date) -> date:
    return day + timedelta(
        days=1
        + make_rng(world.config.seed, "tap-delay", partner.tadig, day).randrange(
            MAX_DELAY_DAYS
        )
    )


def sdr_usd(world: World, day: date) -> float:
    return round(
        1.33
        + 0.02 * math.sin(day.toordinal() / 30)
        + make_rng(world.config.seed, "sdr", day).uniform(-0.005, 0.005),
        4,
    )


def roaming_events(
    world: World, line: Line, partner: Partner, day: date
) -> list[tuple]:
    """(event_type, local start, duration s, volume kB, called number, charge SDR) for one traveller-day."""
    rng = make_rng(world.config.seed, "roam", line.index, day)
    zone = ZoneInfo(partner.timezone)
    events = []
    plan = [
        ("MOC", poisson(rng, 1.2)),
        ("MTC", poisson(rng, 0.8)),
        ("SMS", poisson(rng, 2.0)),
        ("GPRS", max(1, poisson(rng, 4.0))),
    ]
    for kind, count in plan:
        for _ in range(count):
            local = datetime.combine(
                day,
                time(rng.randrange(8, 23), rng.randrange(60), rng.randrange(60)),
                tzinfo=zone,
            )
            if kind in ("MOC", "MTC"):
                seconds = max(1, int(rng.lognormvariate(math.log(120), 0.9)))
                events.append(
                    (
                        kind,
                        local,
                        seconds,
                        0,
                        f"{partner.dial}{rng.randrange(10**8, 10**9)}"
                        if kind == "MOC"
                        else "",
                        partner.voice_sdr * math.ceil(seconds / 60),
                    )
                )
            elif kind == "SMS":
                events.append((kind, local, 0, 0, f"1{line.msisdn}", partner.sms_sdr))
            else:
                kb = int(rng.lognormvariate(math.log(15_000), 1.0))
                events.append(
                    (
                        kind,
                        local,
                        int(rng.uniform(60, 3600)),
                        kb,
                        "",
                        partner.data_sdr * kb / 1024,
                    )
                )
    return sorted(events, key=lambda e: e[1])


def roaming_files(world: World, day: date, version: str) -> list[OutputFile]:
    config = world.config
    files = []
    v1 = version == "v1"
    for back in range(MAX_DELAY_DAYS, 0, -1):
        event_day = day - timedelta(days=back)
        if event_day < config.history_start:
            continue
        by_partner: dict[str, list[tuple[Line, Partner]]] = {}
        for line, partner in travellers(world, event_day):
            by_partner.setdefault(partner.tadig, []).append((line, partner))
        rate = sdr_usd(world, event_day)
        for tadig, group in sorted(by_partner.items()):
            partner = group[0][1]
            if delivery_day(world, partner, event_day) != day:
                continue
            sequence = (event_day - config.history_start).days + 1
            rows = []
            for line, _ in group:
                for kind, local, seconds, kb, called, charge in roaming_events(
                    world, line, partner, event_day
                ):
                    offset = local.strftime("%z")
                    if v1:
                        rows.append(
                            [
                                f"{sequence:05d}",
                                tadig,
                                OWN_TADIG,
                                line.imsi,
                                f"1{line.msisdn}",
                                kind,
                                local.strftime("%d.%m.%Y %H:%M:%S"),
                                offset,
                                seconds,
                                kb,
                                called,
                                f"{charge:.4f}".replace(".", ","),
                                f"{rate:.4f}".replace(".", ","),
                            ]
                        )
                    else:
                        rows.append(
                            [
                                f"{sequence:05d}",
                                tadig,
                                OWN_TADIG,
                                line.imsi,
                                f"+1{line.msisdn}",
                                kind,
                                local.isoformat(timespec="seconds"),
                                offset,
                                seconds,
                                kb,
                                called,
                                f"{charge:.4f}",
                                f"{rate:.4f}",
                            ]
                        )
            files.append(
                OutputFile(
                    "roaming",
                    "tap_record",
                    day,
                    f"TAP_{tadig}_{OWN_TADIG}_{event_day:%Y%m%d}.csv",
                    "csv",
                    rows,
                    csv_format=CsvFormat(columns=COLUMNS, delimiter=";" if v1 else ","),
                )
            )
    return files
