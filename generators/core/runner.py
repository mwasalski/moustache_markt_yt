"""Shared day loop: generate a day's files, write them, count rows/files/bytes, report progress."""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Iterable
from datetime import date
from pathlib import Path

from .writers import OutputFile, write_file


def run_days(
    days: Iterable[date],
    generate_day: Callable[[date], list[OutputFile]],
    output_root: Path,
    write: Callable[[OutputFile, Path], int] = write_file,
    log: Callable[[str], None] | None = print,
) -> Counter:
    days = list(days)
    stats: Counter = Counter()
    for position, day in enumerate(days, start=1):
        # All files of a day are generated before the first one is written: a crash while generating
        # leaves no half-delivered day behind.
        for file in generate_day(day):
            stats["bytes"] += write(file, output_root)
            stats["files"] += 1
            stats[f"rows {file.system}.{file.table}"] += len(file.rows)
        if log and (position % 30 == 0 or position == len(days)):
            log(
                f"{day}  {position}/{len(days)} days  {stats['files']} files  {stats['bytes'] / 1e6:,.0f} MB"
            )
    return stats
