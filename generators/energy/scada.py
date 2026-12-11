"""SCADA historian export: feeder telemetry every 5 minutes, one CSV per UTC day, LONG (tag / value) format.

Timestamps are UTC WITHOUT a zone marker ('2026-03-08 06:05:00') - unlike the meter data, which is local.
quality is an OPC code: 192 good, 0 bad (communication lost, value meaningless).
Not every problem is flagged: a stuck sensor keeps repeating its last value with quality 192.
Feeder load is the sum of its meters' net load (plus losses), so it drops to zero during an outage.
v1 tags: FDR012.MW / FDR012.MVAR / FDR012.KV.   v2 (historian upgrade): SUB01/FDR012/P_MW ..., ISO timestamps with Z.
"""

from __future__ import annotations

from datetime import date, timedelta

from ..core.chaos import with_duplicates
from ..core.formats import iso_utc
from ..core.rng import make_rng
from ..core.writers import CsvFormat, OutputFile
from .world import World, day_intervals

STEP = timedelta(minutes=5)
COLUMNS = ("tag", "timestamp", "value", "quality")


def _feeder_series(world: World, day: date) -> dict[int, list[tuple]]:
    """feeder -> [(UTC start of a 15-minute interval, net kW)] for one local day."""
    series: dict[int, list[tuple]] = {}
    intervals = day_intervals(day)
    meters = world.all_meters_day(day)
    for feeder, points in world.by_feeder.items():
        totals = [0.0] * len(intervals)
        for sp in points:
            reads = meters[sp.index]
            for k, value in enumerate(reads.delivered):
                totals[k] += value * 4
            if reads.received is not None:
                for k, value in enumerate(reads.received):
                    totals[k] -= value * 4
        series[feeder] = [
            (start, total) for (start, _), total in zip(intervals, totals)
        ]
    return series


def _tags(feeder: int, version: str) -> tuple[str, str, str]:
    if version == "v1":
        return f"FDR{feeder:03d}.MW", f"FDR{feeder:03d}.MVAR", f"FDR{feeder:03d}.KV"
    prefix = f"SUB{feeder // 8 + 1:02d}/FDR{feeder:03d}"
    return f"{prefix}/P_MW", f"{prefix}/Q_MVAR", f"{prefix}/V_KV"


def scada_files(world: World, day: date, version: str) -> list[OutputFile]:
    config = world.config
    if day < config.history_start:
        return []
    by_feeder: dict[int, list[tuple]] = {}
    # A UTC day spans the evening of the previous local day and most of this one.
    for local_day in (day - timedelta(days=1), day):
        if local_day < config.history_start:
            continue
        for feeder, points in _feeder_series(world, local_day).items():
            by_feeder.setdefault(feeder, []).extend(
                p for p in points if p[0].date() == day
            )
    rows = []
    rng = make_rng(config.seed, "scada", day)
    for feeder in sorted(by_feeder):
        mw_tag, mvar_tag, kv_tag = _tags(feeder, version)
        stuck_from = (
            rng.randrange(288) if rng.random() < config.chaos.dirty_value_rate else None
        )
        lost_from = (
            rng.randrange(288)
            if rng.random() < config.chaos.dirty_value_rate / 2
            else None
        )
        last = None
        step = 0
        for start, kw in sorted(by_feeder[feeder]):
            for third in range(3):
                ts = start + third * STEP
                stamp = f"{ts:%Y-%m-%d %H:%M:%S}" if version == "v1" else iso_utc(ts)
                mw = max(0.0, kw * 1.04 / 1000 * (1 + rng.uniform(-0.02, 0.02)))
                kv = 0.0 if mw == 0 else 13.2 + rng.uniform(-0.15, 0.15)
                values = (
                    round(mw, 3),
                    round(mw * 0.33 * (1 + rng.uniform(-0.05, 0.05)), 3),
                    round(kv, 2),
                )
                quality = 192
                if stuck_from is not None and stuck_from <= step < stuck_from + 24:
                    values = (
                        last or values
                    )  # flatline: two hours of the same values, still "good"
                elif lost_from is not None and lost_from <= step < lost_from + 12:
                    values, quality = (0.0, 0.0, 0.0), 0
                last = values
                value_cells = [f"{v}" for v in values]
                if rng.random() < config.chaos.type_corruption_rate:
                    value_cells[0] = "N/A"
                for tag, value in zip((mw_tag, mvar_tag, kv_tag), value_cells):
                    rows.append([tag, stamp, value, quality])
                step += 1
    rows = with_duplicates(
        rows,
        config.chaos.duplicate_rate,
        make_rng(config.seed, "chaos-dup", "scada", day),
    )
    return [
        OutputFile(
            "scada",
            "feeder_telemetry",
            day,
            f"historian_{day:%Y%m%d}.csv",
            "csv",
            rows,
            csv_format=CsvFormat(columns=COLUMNS),
        )
    ]
