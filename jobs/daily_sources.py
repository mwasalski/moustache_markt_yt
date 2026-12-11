"""Nightly source-system export: generates yesterday's files into landing, like real upstream systems would.

Usage:
    python jobs/daily_sources.py --repo <repo root> --run-date 2026-12-11      # writes load_date=2026-12-10
    python jobs/daily_sources.py --repo <repo root> --run-date 2026-12-11 --dry-run

Catch-up: if the job did not run for a few days, the missing days are generated too (up to --max-catchup-days).
Yesterday is always regenerated, so a retry after a failure halfway through a day simply rewrites the same files:
the simulator is deterministic, the same day in daily mode always produces identical bytes.
"""

from __future__ import annotations

import argparse
import os
import sys
from datetime import date, timedelta


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Generate yesterday's source files into landing")
    # The bundle passes ${workspace.file_path}: on serverless a Python task cannot rely on __file__.
    parser.add_argument("--repo", required=True, help="repo root (folder with uc_bootstrap.py)")
    # The job passes {{job.trigger.time.iso_date}}: a repair run of an old run keeps its original date,
    # unlike date.today(), which would silently generate a different day.
    parser.add_argument("--run-date", type=date.fromisoformat, default=date.today())
    # Must match SCALE from the backfill in 00_kickoff, otherwise the volumes jump overnight.
    parser.add_argument("--scale", type=float, default=1.0)
    parser.add_argument("--schema-version", choices=("v1", "v2"), default="v1")
    # A safety net: a gap of months means landing was reset or the backfill is too short -
    # that is a job for the backfill in 00_kickoff, not for hundreds of "daily" days with type corruption.
    parser.add_argument("--max-catchup-days", type=int, default=7)
    parser.add_argument("--dry-run", action="store_true", help="only print which days would be generated")
    return parser.parse_args(argv)


def days_to_generate(existing: list[date], yesterday: date, max_catchup_days: int) -> list[date]:
    """Pure function: days missing after the last delivered one, plus yesterday (always rewritten)."""
    if not existing:
        raise RuntimeError("Landing is empty - run the backfill in 00_kickoff first.")
    last = max(existing)
    if last > yesterday:
        # The backfill already went past yesterday: nothing a nightly export would deliver.
        return []
    start = min(last + timedelta(days=1), yesterday)
    days = [start + timedelta(days=offset) for offset in range((yesterday - start).days + 1)]
    if len(days) > max_catchup_days:
        raise RuntimeError(
            f"{len(days)} days missing ({start} .. {yesterday}), limit is {max_catchup_days}. "
            "Extend the backfill in 00_kickoff or raise --max-catchup-days."
        )
    return days


def main(argv: list[str] | None = None) -> None:
    args = parse_args(argv)
    for path in (args.repo, os.path.join(args.repo, "retail-simulator")):
        if path not in sys.path:
            sys.path.insert(0, path)

    # Imported after sys.path is set - both live in the repo, not in an installed package.
    from uc_bootstrap import load_config
    from simulator.config import DAILY_CHAOS_OVERRIDES, SimulationConfig
    from simulator.runner import run

    landing = load_config(os.path.join(args.repo, "config", "platform.yml")).landing_path
    # ERP delivers a full snapshot every single day (POS skips store closure days),
    # so its folders tell reliably which days have already been delivered.
    erp_dir = os.path.join(landing, "erp", "category")
    existing = [date.fromisoformat(name.removeprefix("load_date="))
                for name in (os.listdir(erp_dir) if os.path.isdir(erp_dir) else [])
                if name.startswith("load_date=")]

    yesterday = args.run_date - timedelta(days=1)
    days = days_to_generate(existing, yesterday, args.max_catchup_days)
    print(f"Run date {args.run_date}, last delivered day {max(existing)}, to generate: {[str(d) for d in days]}")
    if not days or args.dry_run:
        return

    # The same config the simulator CLI builds for `daily`: type corruption and Parquet type drift ON.
    config = SimulationConfig(scale=args.scale).with_chaos(**DAILY_CHAOS_OVERRIDES)
    stats = run(config, days, landing, args.schema_version)
    print(f"Done: {stats['files']} files, {stats['bytes'] / 1e6:,.1f} MB")


if __name__ == "__main__":
    main()
