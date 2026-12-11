"""Shared command line for domain generators - the contract described in generators/__init__.py.

A domain only supplies its config class, systems, daily chaos and a run function:

    def main(argv=None) -> int:
        return run_cli(argv, prog="generators.banking", description="...", config_cls=SimulationConfig,
                       systems=SYSTEMS, daily_chaos=DAILY_CHAOS_OVERRIDES, run=run)
"""

from __future__ import annotations

import argparse
from collections import Counter
from collections.abc import Callable, Iterable, Mapping
from datetime import date, timedelta
from pathlib import Path

SCHEMA_VERSIONS: tuple[str, ...] = ("v1", "v2")


def _parser(
    prog: str, description: str, systems: Iterable[str]
) -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog=prog, description=description)
    modes = parser.add_subparsers(dest="mode", required=True)
    backfill = modes.add_parser(
        "backfill", help="history for a date range (no type corruption by default)"
    )
    backfill.add_argument(
        "--start", type=date.fromisoformat, help="default: config.history_start"
    )
    backfill.add_argument("--end", type=date.fromisoformat, required=True)
    daily = modes.add_parser(
        "daily", help="one day, as the source systems would deliver it"
    )
    daily.add_argument("--date", type=date.fromisoformat, required=True)
    for mode in (backfill, daily):
        mode.add_argument(
            "--output",
            type=Path,
            required=True,
            help="local folder or /Volumes/<catalog>/<schema>",
        )
        mode.add_argument("--schema-version", choices=SCHEMA_VERSIONS, default="v1")
        mode.add_argument(
            "--systems", default=",".join(systems), help="comma separated subset"
        )
        mode.add_argument("--scale", type=float, default=1.0)
        mode.add_argument("--seed", type=int, default=42)
        mode.add_argument(
            "--type-corruption-rate",
            type=float,
            help='share of numbers sent as text, e.g. "$ 123"',
        )
    return parser


def run_cli(
    argv: list[str] | None,
    *,
    prog: str,
    description: str,
    config_cls: type,
    systems: tuple[str, ...],
    daily_chaos: Mapping[str, float],
    run: Callable[[object, list[date], Path, str, tuple[str, ...]], Counter],
) -> int:
    parser = _parser(prog, description, systems)
    args = parser.parse_args(argv)
    # Type corruption is OFF for the backfill on purpose: if the history contained "$ 123",
    # schema inference on the history would silently widen those columns to STRING.
    chaos = dict(daily_chaos) if args.mode == "daily" else {}
    if args.type_corruption_rate is not None:
        chaos["type_corruption_rate"] = args.type_corruption_rate
    config = config_cls(seed=args.seed, scale=args.scale).with_chaos(**chaos)

    if args.mode == "backfill":
        start = args.start or config.history_start
        days = [
            start + timedelta(days=offset)
            for offset in range((args.end - start).days + 1)
        ]
    else:
        days = [args.date]
    if not days:
        parser.error("empty date range")
    if days[0] < config.history_start or days[-1] > config.world_end:
        parser.error(
            f"dates must be within {config.history_start} .. {config.world_end}"
        )
    selected = tuple(name.strip() for name in args.systems.split(",") if name.strip())
    unknown = sorted(set(selected) - set(systems))
    if unknown:
        parser.error(f"unknown systems: {unknown}")

    stats = run(config, days, args.output, args.schema_version, selected)
    for key in sorted(k for k in stats if k.startswith("rows ")):
        print(f"{key[5:]:<26} {stats[key]:>12,}")
    print(
        f"{'files':<26} {stats['files']:>12,}\n{'MB':<26} {stats['bytes'] / 1e6:>12,.1f}"
    )
    return 0
