"""Mediation output: call detail records (CDRs), one gzipped file per UTC hour - 24 small files a day.

A record is written when the call or the data slice ENDS, into the file of that hour.
Late files: an hourly file sometimes arrives a day or two later (it lands in a later load_date folder).
Re-deliveries: mediation occasionally sends the same hourly file again under the next sequence number
(CDR_20250309_14_02.csv.gz next to ..._01) - deduplicate by record_id, not by file.
v1: pipe-delimited CSV, MSISDN with country code but no '+', start_time as YYYYMMDDHHMMSS (UTC).
v2 (new mediation platform): gzipped JSON Lines, E.164 numbers with '+', ISO-8601 timestamps.
"""

from __future__ import annotations

from datetime import date, timedelta

from ..core.chaos import lateness
from ..core.formats import iso_utc
from ..core.rng import make_rng
from ..core.writers import CsvFormat, OutputFile
from .events import Record, records_ending_on
from .world import World

COLUMNS = (
    "record_id",
    "record_type",
    "served_msisdn",
    "served_imsi",
    "other_party",
    "start_time",
    "duration_sec",
    "bytes_up",
    "bytes_down",
    "cell_id",
    "rat",
    "partial_seq",
    "partial_type",
    "termination_cause",
)
V1 = CsvFormat(columns=COLUMNS, delimiter="|", encoding="ascii")


def _v1(world: World, r: Record, rng) -> list:
    line, cell = world.lines[r.line], world.cells[r.cell]
    down = r.down if rng.random() >= world.config.chaos.type_corruption_rate else "N/A"
    return [
        r.record_id,
        r.kind,
        f"1{line.msisdn}",
        line.imsi,
        r.other,
        f"{r.start:%Y%m%d%H%M%S}",
        r.duration,
        r.up,
        down,
        cell.cell_id,
        cell.rat,
        r.partial or "",
        ("F" if r.last else "P") if r.partial else "",
        r.cause,
    ]


def _v2(world: World, r: Record) -> dict:
    line, cell = world.lines[r.line], world.cells[r.cell]
    return {
        "recordId": r.record_id,
        "recordType": r.kind,
        "msisdn": f"+1{line.msisdn}",
        "imsi": line.imsi,
        "otherParty": r.other,
        "startTime": iso_utc(r.start),
        "durationSec": r.duration,
        "bytesUp": r.up,
        "bytesDown": r.down,
        "cellId": cell.cell_id,
        "rat": cell.rat,
        "partialSeq": r.partial or None,
        "lastPartial": r.last if r.partial else None,
        "terminationCause": r.cause,
    }


def mediation_files(world: World, day: date, version: str) -> list[OutputFile]:
    config = world.config
    files = []
    rng = make_rng(config.seed, "chaos-corrupt", "mediation", day)
    for back in (2, 1, 0):
        data_day = day - timedelta(days=back)
        if data_day < config.history_start:
            continue
        hours: dict[int, list[Record]] | None = None
        for hour in range(24):
            if (
                data_day
                + timedelta(days=lateness(config, "mediation", f"{data_day}{hour}"))
                != day
            ):
                continue
            if hours is None:
                hours = {}
                for record in records_ending_on(world, data_day):
                    hours.setdefault(record.end.hour, []).append(record)
            records = sorted(hours.get(hour, ()), key=lambda r: (r.end, r.record_id))
            copies = (
                2
                if make_rng(config.seed, "redelivery", data_day, hour).random()
                < config.chaos.duplicate_rate * 20
                else 1
            )
            for copy in range(1, copies + 1):
                stem = f"CDR_{data_day:%Y%m%d}_{hour:02d}_{copy:02d}"
                if version == "v1":
                    files.append(
                        OutputFile(
                            "mediation",
                            "cdr",
                            day,
                            f"{stem}.csv.gz",
                            "csv",
                            [_v1(world, r, rng) for r in records],
                            csv_format=V1,
                            gzip=True,
                        )
                    )
                else:
                    files.append(
                        OutputFile(
                            "mediation",
                            "cdr",
                            day,
                            f"{stem}.jsonl.gz",
                            "jsonl",
                            [_v2(world, r) for r in records],
                            gzip=True,
                        )
                    )
    return files
