"""Outage management system export (JSON array - an API dump, needs multiLine), one file per local day.

An outage appears on the day it starts (ACTIVE, or RESTORED if it ended the same day) and again on the day it
is restored - deduplicate by outage_id and keep the latest status. Restoration updates are sometimes a day late.
v1: local wall-clock timestamps WITHOUT an offset ('11/02/2025 01:30:00') - ambiguous on the fall-back night.
v2: ISO-8601 UTC timestamps and numeric cause codes.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta

from ..core.calendar import EASTERN
from ..core.chaos import lateness, with_duplicates
from ..core.formats import iso_utc
from ..core.rng import make_rng
from ..core.writers import OutputFile
from .world import Outage, World

CAUSE_CODES = {
    "TREE": 11,
    "EQUIPMENT": 21,
    "WEATHER": 31,
    "ANIMAL": 41,
    "VEHICLE": 51,
    "UNKNOWN": 99,
}


def _local(ts: datetime | None, version: str) -> str | None:
    if ts is None:
        return None
    return (
        f"{ts.astimezone(EASTERN):%m/%d/%Y %H:%M:%S}"
        if version == "v1"
        else iso_utc(ts)
    )


def _record(world: World, outage: Outage, restored: bool, version: str) -> dict:
    rng = make_rng(world.config.seed, "crew", outage.outage_id)
    customers = sum(
        1
        for sp in world.by_feeder.get(outage.feeder, ())
        if sp.affected_by(outage.share)
    )
    dispatched = outage.start + timedelta(minutes=rng.uniform(5, 40))
    arrived = min(outage.end, dispatched + timedelta(minutes=rng.uniform(20, 120)))
    return {
        "outage_id": outage.outage_id,
        "feeder_id": f"FDR{outage.feeder:03d}",
        "cause": outage.cause if version == "v1" else CAUSE_CODES[outage.cause],
        "status": "RESTORED" if restored else "ACTIVE",
        "storm_event": outage.storm,
        "start_time": _local(outage.start, version),
        "restore_time": _local(outage.end if restored else None, version),
        "customers_affected": customers,
        "crews": [
            {
                "crew_id": f"CREW{rng.randrange(1, 60):02d}",
                "dispatched_at": _local(dispatched, version),
                "arrived_at": _local(arrived, version)
                if restored or arrived < outage.end
                else None,
            }
        ],
    }


def oms_files(world: World, day: date, version: str) -> list[OutputFile]:
    config = world.config
    if day < config.history_start:
        return []
    picked = []
    for back in range(4, -1, -1):
        started = day - timedelta(days=back)
        for outage in world.outages_started(started):
            restored_on = outage.end.astimezone(EASTERN).date()
            events = [(started, restored_on == started)]
            if restored_on != started:
                events.append((restored_on, True))
            for event_day, restored in events:
                delay = (
                    lateness(config, "oms", f"{outage.outage_id}{restored}")
                    if restored
                    else 0
                )
                if event_day + timedelta(days=delay) == day:
                    picked.append((delay > 0, outage.start, restored, outage))
    picked.sort(key=lambda item: item[:3])
    records = [
        _record(world, outage, restored, version) for _, _, restored, outage in picked
    ]
    records = with_duplicates(
        records,
        config.chaos.duplicate_rate * 5,
        make_rng(config.seed, "chaos-dup", "oms", day),
    )
    return [
        OutputFile(
            "oms",
            "outage_event",
            day,
            f"outages_{day:%Y%m%d}.json",
            "json_array",
            records,
        )
    ]
