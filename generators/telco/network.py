"""Network performance counters (PM) per cell, in the 3GPP TS 32.435 XML layout (measCollecFile).

One file per measurement period: hourly in v1, every 15 minutes in v2 (96 small files a day).
The values in <r p="n"> refer to the counter declared in <measType p="n"> - by POSITION, not by name.
Counters are computed from the same events as the CDRs, so traffic per cell reconciles with mediation.
Sometimes the OSS fails to produce a period's file at all (a gap); a cell that was down reports low
availability and <suspect>true</suspect>.
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta

from ..core.calendar import UTC
from ..core.formats import iso_utc
from ..core.rng import make_rng
from ..core.writers import LinesFormat, OutputFile
from .events import records_starting_on
from .world import World

COUNTERS = (
    "DL.Volume.MB",
    "UL.Volume.MB",
    "Voice.Erlang",
    "Voice.Attempts",
    "Voice.Drops",
    "SMS.Count",
    "Cell.Availability.Pct",
)
NAMESPACE = "http://www.3gpp.org/ftp/specs/archive/32_series/32.435#measCollec"


def network_files(world: World, day: date, version: str) -> list[OutputFile]:
    config = world.config
    if day < config.history_start:
        return []
    minutes = 60 if version == "v1" else 15
    periods = 24 * 60 // minutes
    counters: dict[tuple[int, int], list[float]] = {}
    for r in records_starting_on(world, day):
        period = (r.start.hour * 60 + r.start.minute) // minutes
        values = counters.setdefault((r.cell, period), [0.0] * 6)
        if r.kind == "GPRS":
            values[0] += r.down / 1e6
            values[1] += r.up / 1e6
        elif r.kind in ("MOC", "MTC"):
            values[2] += r.duration / 3600 * (60 / minutes)
            values[3] += 1
            values[4] += r.cause == "ABNORMAL"
        else:
            values[5] += 1
    rng = make_rng(config.seed, "oss", day)
    files = []
    for period in range(periods):
        if rng.random() < config.chaos.dirty_value_rate / 3:
            continue  # the OSS did not produce this period's file
        begin = datetime.combine(day, time(0), tzinfo=UTC) + timedelta(
            minutes=period * minutes
        )
        end = begin + timedelta(minutes=minutes)
        lines = [
            '<?xml version="1.0" encoding="UTF-8"?>',
            f'<measCollecFile xmlns="{NAMESPACE}">',
            '  <fileHeader fileFormatVersion="32.435 V10.0" vendorName="Moustache Networks" dnPrefix="DC=moustache-mobile.example">',
            '    <fileSender elementType="OSS"/>',
            f'    <measCollec beginTime="{iso_utc(begin)}"/>',
            "  </fileHeader>",
            "  <measData>",
            '    <managedElement localDn="RAN-NEW-ENGLAND"/>',
            '    <measInfo measInfoId="CellPerformance">',
            f'      <granPeriod duration="PT{minutes * 60}S" endTime="{iso_utc(end)}"/>',
            f'      <repPeriod duration="PT{minutes * 60}S"/>',
        ]
        lines += [
            f'      <measType p="{n}">{name}</measType>'
            for n, name in enumerate(COUNTERS, start=1)
        ]
        for cell in world.cells:
            values = counters.get((cell.index, period), [0.0] * 6)
            down = world.cell_down(cell.index, day)
            available = 0.0 if down and down[0] <= begin.hour <= down[1] else 100.0
            row = [
                f"{values[0]:.3f}",
                f"{values[1]:.3f}",
                f"{values[2]:.3f}",
                f"{int(values[3])}",
                f"{int(values[4])}",
                f"{int(values[5])}",
                f"{available:.1f}",
            ]
            lines.append(f'      <measValue measObjLdn="{cell.cell_id}">')
            lines += [
                f'        <r p="{n}">{value}</r>'
                for n, value in enumerate(row, start=1)
            ]
            lines += [
                f"        <suspect>{'true' if available < 100 else 'false'}</suspect>",
                "      </measValue>",
            ]
        lines += [
            "    </measInfo>",
            "  </measData>",
            f'  <fileFooter><measCollec endTime="{iso_utc(end)}"/></fileFooter>',
            "</measCollecFile>",
        ]
        name = f"A{begin:%Y%m%d.%H%M}+0000-{end:%H%M}+0000_RAN-NEW-ENGLAND.xml"
        files.append(
            OutputFile(
                "network",
                "cell_pm",
                day,
                name,
                "lines",
                lines,
                lines_format=LinesFormat(),
            )
        )
    return files
