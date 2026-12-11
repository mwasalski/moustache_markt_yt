"""Network usage of one UTC day: calls, SMS and data sessions. Every downstream file is a view of these events.

Data sessions are cut into partial records at every full UTC hour (partial 1, 2, ... - the last one closes the
session), exactly what a mediation system does with long sessions. Calls are recorded when they END, so a call
that starts before midnight lands in the next day's files.
"""

from __future__ import annotations

import math
import random
from itertools import count
from datetime import date, datetime, timedelta
from typing import NamedTuple

from ..core.rng import Weighted, make_rng, poisson
from .world import Line, World, at

# Local (New York) activity by hour, shifted to UTC (+5h; close enough across DST for a load shape).
_LOCAL = (
    0.15,
    0.08,
    0.05,
    0.04,
    0.05,
    0.12,
    0.35,
    0.7,
    0.9,
    1.0,
    1.0,
    1.05,
    1.1,
    1.0,
    1.0,
    1.05,
    1.1,
    1.2,
    1.25,
    1.2,
    1.1,
    0.9,
    0.6,
    0.3,
)
UTC_HOURS = Weighted([((hour + 5) % 24, weight) for hour, weight in enumerate(_LOCAL)])
HOUR = timedelta(hours=1)


class Record(NamedTuple):
    record_id: str
    kind: str  # MOC (outgoing call), MTC (incoming call), SMS_MO, SMS_MT, GPRS (data)
    line: int
    other: str  # the other party as the switch saw it
    start: datetime  # UTC
    end: datetime
    duration: int  # seconds
    up: int  # bytes
    down: int
    cell: int
    partial: int  # data: 1, 2, ...; 0 for calls and SMS
    last: bool
    cause: str  # NORMAL | ABNORMAL (dropped call) | PARTIAL


AREAS = ("617", "508", "781", "212", "415", "305", "773")
COUNTRIES = ("44", "33", "52", "49")


def other_party(rng: random.Random, dirty_rate: float) -> str:
    """The same kind of number, formatted the way different switches and peers send it."""
    roll = rng.random()
    if roll < 0.05:
        return f"011{COUNTRIES[int(roll * 80)]}{rng.randrange(10**8, 10**9)}"
    number = f"{AREAS[int(roll * 1000) % 7]}{rng.randrange(2_000_000, 10_000_000)}"
    if roll < 0.05 + dirty_rate:
        return (
            f"({number[:3]}) {number[3:6]}-{number[6:]}",
            f"{number[:3]}-{number[3:6]}-{number[6:]}",
            "",
        )[int(roll * 997) % 3]
    return (number, f"1{number}", f"+1{number}")[int(roll * 991) % 3]


def _cell(
    rng: random.Random, line: Line, down: dict[int, tuple[int, int]], hour: int
) -> int:
    home, second = line.cells
    cell = home if rng.random() < 0.75 else second
    outage = down.get(cell)
    if outage and outage[0] <= hour <= outage[1]:
        cell = second if cell == home else home  # the phone camps on the neighbour cell
    return cell


def day_events(world: World, day: date) -> list[Record]:
    """Every call, SMS and data session STARTING on this UTC day (data sessions already split into partials)."""

    def build() -> list[Record]:
        config = world.config
        if day < config.history_start:
            return []
        rng = make_rng(config.seed, "events", day)
        records: list[Record] = []
        prefix = f"{day:%Y%m%d}"
        ids = (f"{prefix}{n:09d}" for n in count(1))
        midnight = at(day, 0)
        cells_down = world.cells_down(day)

        dirty = config.chaos.dirty_value_rate
        for line in world.lines:
            if not line.active_on(day) or line.abroad_on(day):
                continue
            for _ in range(poisson(rng, config.calls_per_day * line.heaviness)):
                hour = UTC_HOURS(rng)
                start = midnight + timedelta(seconds=hour * 3600 + rng.random() * 3600)
                duration = max(1, int(rng.lognormvariate(math.log(75), 1.0)))
                dropped = rng.random() < 0.015
                records.append(
                    Record(
                        next(ids),
                        "MOC" if rng.random() < 0.55 else "MTC",
                        line.index,
                        other_party(rng, dirty),
                        start,
                        start + timedelta(seconds=duration),
                        duration,
                        0,
                        0,
                        _cell(rng, line, cells_down, hour),
                        0,
                        True,
                        "ABNORMAL" if dropped else "NORMAL",
                    )
                )
            for _ in range(poisson(rng, config.sms_per_day * line.heaviness)):
                hour = UTC_HOURS(rng)
                start = midnight + timedelta(seconds=hour * 3600 + rng.random() * 3600)
                records.append(
                    Record(
                        next(ids),
                        "SMS_MO" if rng.random() < 0.5 else "SMS_MT",
                        line.index,
                        other_party(rng, dirty),
                        start,
                        start,
                        0,
                        0,
                        0,
                        _cell(rng, line, cells_down, hour),
                        0,
                        True,
                        "NORMAL",
                    )
                )
            for _ in range(poisson(rng, config.data_sessions_per_day)):
                hour = UTC_HOURS(rng)
                start = midnight + timedelta(seconds=hour * 3600 + rng.random() * 3600)
                seconds = min(6 * 3600, max(5, rng.lognormvariate(math.log(900), 1.1)))
                end = start + timedelta(seconds=seconds)
                down_total = rng.lognormvariate(
                    math.log(25e6 * line.plan.usage * line.heaviness), 1.0
                )
                cell = _cell(rng, line, cells_down, hour)
                slice_start, partial = start, 1
                while slice_start < end:
                    boundary = (
                        slice_start.replace(minute=0, second=0, microsecond=0) + HOUR
                    )
                    slice_end = min(end, boundary)
                    share = (slice_end - slice_start).total_seconds() / seconds
                    last = slice_end == end
                    down = int(down_total * share)
                    records.append(
                        Record(
                            next(ids),
                            "GPRS",
                            line.index,
                            "",
                            slice_start,
                            slice_end,
                            int((slice_end - slice_start).total_seconds()),
                            int(down * 0.08),
                            down,
                            cell,
                            partial,
                            last,
                            "NORMAL" if last else "PARTIAL",
                        )
                    )
                    slice_start, partial = slice_end, partial + 1
        # Billing rates whole cycles (up to 31 days back): keep the small per-line totals much longer
        # than the events themselves, so a backfill never has to regenerate an old day.
        world.cached(("totals", day), lambda: _totals(records), size=40)
        return records

    # 5 days: a mediation file two days late needs the events of three days back.
    return world.cached(("events", day), build, size=5)


def records_ending_on(world: World, day: date) -> list[Record]:
    """What mediation emits for a UTC day: records are written when the call or the partial session ENDS."""
    found = [
        r for r in day_events(world, day - timedelta(days=1)) if r.end.date() == day
    ]
    return found + [r for r in day_events(world, day) if r.end.date() == day]


def records_starting_on(world: World, day: date) -> list[Record]:
    """What the cells saw during a UTC day (partials of sessions that began the evening before included)."""
    found = [
        r for r in day_events(world, day - timedelta(days=1)) if r.start.date() == day
    ]
    # ...and without the partials of today's late sessions that already run past midnight.
    return found + [r for r in day_events(world, day) if r.start.date() == day]


def _totals(records: list[Record]) -> dict[int, tuple[int, int, int]]:
    totals: dict[int, list[int]] = {}
    for record in records:
        entry = totals.setdefault(record.line, [0, 0, 0])
        if record.kind in ("MOC", "MTC"):
            entry[0] += record.duration
        elif record.kind == "SMS_MO":
            entry[1] += 1
        elif record.kind == "GPRS":
            entry[2] += record.up + record.down
    return {line: tuple(values) for line, values in totals.items()}


def usage_totals(world: World, day: date) -> dict[int, tuple[int, int, int]]:
    """line -> (call seconds, SMS sent, data bytes) for sessions starting on this day - what billing rates."""
    return world.cached(
        ("totals", day), lambda: _totals(day_events(world, day)), size=40
    )
