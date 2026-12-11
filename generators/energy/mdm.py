"""Meter data management export: 15-minute interval reads, one file per calendar day with YESTERDAY's reads.

v1 (legacy MDM): CSV, WIDE format - one row per meter, channel and LOCAL day, columns int_001..int_100.
    A normal day has 96 intervals, the spring-forward Sunday 92, the fall-back Sunday 100 (01:00-02:00 twice).
    Solar sites have two rows: DEL (delivered to the customer) and REC (received from the customer).
    Meters that miss their nightly call-in are ESTIMATED (quality E, version 1) from the same weekday a week
    earlier; the actual reads arrive 1-3 days later as version 2 of the same meter-day.
    quality: one character per interval - A actual, E estimated, O power outage.
v2 (new AMI head-end): gzipped JSON Lines, LONG format - one record per interval, UTC start/end, Wh as integers.
"""

from __future__ import annotations

from datetime import date, timedelta

from ..core.formats import iso_utc
from ..core.rng import make_rng
from ..core.writers import CsvFormat, OutputFile
from .world import INTERVAL, MeterDay, ServicePoint, World, day_intervals

MAX_INTERVALS = 100
COLUMNS = (
    "meter_id",
    "service_point_id",
    "read_date",
    "channel",
    "uom",
    "interval_minutes",
    "interval_count",
    "version",
    "quality",
) + tuple(f"int_{n:03d}" for n in range(1, MAX_INTERVALS + 1))


def missed_call_in(world: World, sp: ServicePoint, day: date) -> int:
    """0 = reads delivered on time; 1-3 = estimated first, actuals that many days later."""
    rng = make_rng(world.config.seed, "call-in", sp.index, day)
    if rng.random() >= world.config.chaos.dirty_value_rate * 0.7:
        return 0
    return rng.choice((1, 1, 2, 3))


def _estimate(world: World, sp: ServicePoint, day: date) -> MeterDay:
    """Same weekday a week earlier, stretched to today's number of intervals (DST days differ)."""
    past = world.meter_day(sp, day - timedelta(days=7))
    count = len(day_intervals(day))

    def fit(values: list[float] | None) -> list[float] | None:
        if values is None:
            return None
        return [
            values[min(len(values) - 1, k * len(values) // count)] for k in range(count)
        ]

    return MeterDay(fit(past.delivered), fit(past.received), [False] * count)


def _channels(sp: ServicePoint, reads: MeterDay) -> list[tuple[str, list[float]]]:
    channels = [("DEL", reads.delivered)]
    if reads.received is not None:
        channels.append(("REC", reads.received))
    return channels


def _wide_rows(
    world: World,
    sp: ServicePoint,
    day: date,
    reads: MeterDay,
    version: int,
    estimated: bool,
    rng,
) -> list[list]:
    rows = []
    count = len(reads.delivered)
    quality = "".join(
        "O" if dark else ("E" if estimated else "A") for dark in reads.outage
    )
    for channel, values in _channels(sp, reads):
        cells = [f"{v:.3f}" for v in values] + [""] * (MAX_INTERVALS - count)
        if rng.random() < world.config.chaos.type_corruption_rate:
            cells[rng.randrange(count)] = "#VALUE!"
        rows.append(
            [
                sp.meter_on(day),
                sp.sp_id,
                f"{day:%m/%d/%Y}",
                channel,
                "KWH",
                15,
                count,
                version,
                quality,
                *cells,
            ]
        )
    return rows


def _long_records(
    sp: ServicePoint, day: date, reads: MeterDay, version: int, estimated: bool
) -> list[dict]:
    records = []
    intervals = day_intervals(day)
    for channel, values in _channels(sp, reads):
        for (start, _), value, dark in zip(intervals, values, reads.outage):
            records.append(
                {
                    "meterId": sp.meter_on(day),
                    "servicePointId": sp.sp_id,
                    "channel": channel,
                    "intervalStart": iso_utc(start),
                    "intervalEnd": iso_utc(start + INTERVAL),
                    "valueWh": round(value * 1000),
                    "quality": "OUTAGE"
                    if dark
                    else ("ESTIMATED" if estimated else "ACTUAL"),
                    "version": version,
                }
            )
    return records


def mdm_files(world: World, day: date, version: str) -> list[OutputFile]:
    read_day = day - timedelta(days=1)
    if read_day < world.config.history_start:
        return []
    rng = make_rng(world.config.seed, "chaos-corrupt", "mdm", day)
    out: list = []

    def emit(
        sp: ServicePoint, data_day: date, reads: MeterDay, number: int, estimated: bool
    ) -> None:
        if version == "v1":
            out.extend(_wide_rows(world, sp, data_day, reads, number, estimated, rng))
        else:
            out.extend(_long_records(sp, data_day, reads, number, estimated))

    actual = world.all_meters_day(read_day)
    for sp, reads in zip(world.service_points, actual):
        if missed_call_in(world, sp, read_day):
            emit(sp, read_day, _estimate(world, sp, read_day), 1, True)
        else:
            emit(sp, read_day, reads, 1, False)
    # Actual reads for meters that missed their call-in 1-3 days ago: version 2 replaces the estimate.
    for back in (2, 3, 4):
        data_day = day - timedelta(days=back)
        if data_day < world.config.history_start:
            continue
        for sp in world.service_points:
            if missed_call_in(world, sp, data_day) == back - 1:
                emit(sp, data_day, world.meter_day(sp, data_day), 2, False)

    if version == "v1":
        return [
            OutputFile(
                "mdm",
                "interval_read",
                day,
                f"MDM_INTERVAL_{read_day:%Y%m%d}.csv",
                "csv",
                out,
                csv_format=CsvFormat(columns=COLUMNS),
            )
        ]
    return [
        OutputFile(
            "mdm",
            "interval_read",
            day,
            f"reads_{read_day:%Y%m%d}.jsonl.gz",
            "jsonl",
            out,
            gzip=True,
        )
    ]
