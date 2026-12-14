"""Nightly source-system export: generates yesterday's files into landing, like real upstream systems would.

Usage:
    python jobs/daily_sources.py --repo <repo root> --run-date 2026-12-11                    # retail, load_date=2026-12-10
    python jobs/daily_sources.py --repo <repo root> --run-date 2026-12-11 --domains retail,banking
    python jobs/daily_sources.py --repo <repo root> --run-date 2026-12-11 --dry-run

Every domain is handled on its own: its own landing (<project>_sources.landing), its own generator.
Catch-up: if the job did not run for a few days, the missing days are generated too (up to --max-catchup-days).
Yesterday is always regenerated, so a retry after a failure simply rewrites the same files:
the generators are deterministic, the same day in daily mode always produces identical bytes.
"""

from __future__ import annotations

import argparse
import logging
import os
import sys
from datetime import date, timedelta

# Same pattern as uc_bootstrap.py: the module logger prints nothing until main() calls basicConfig().
logger = logging.getLogger(__name__)


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Generate yesterday's source files into landing"
    )
    # The bundle passes ${workspace.file_path}: on serverless a Python task cannot rely on __file__.
    parser.add_argument(
        "--repo", required=True, help="repo root (folder with uc_bootstrap.py)"
    )
    # Comma-separated names of files in config/domains/, e.g. "retail,banking".
    parser.add_argument("--domains", default="retail")
    # The job passes {{job.trigger.time.iso_date}}: a repair run of an old run keeps its original date,
    # unlike date.today(), which would silently generate a different day.
    parser.add_argument("--run-date", type=date.fromisoformat, default=date.today())
    # Must match SCALE from the backfill in 00_kickoff, otherwise the volumes jump overnight.
    parser.add_argument("--scale", type=float, default=1.0)
    parser.add_argument("--schema-version", choices=("v1", "v2"), default="v1")
    # A safety net: a gap of months means landing was reset or the backfill is too short -
    # that is a job for the backfill in 00_kickoff, not for hundreds of "daily" days with type corruption.
    parser.add_argument("--max-catchup-days", type=int, default=7)
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="only print which days would be generated",
    )
    return parser.parse_args(argv)


def days_to_generate(
    existing: list[date], yesterday: date, max_catchup_days: int
) -> list[date]:
    """Pure function: days missing after the last delivered one, plus yesterday (always rewritten)."""
    if not existing:
        raise RuntimeError("Landing is empty - run the backfill in 00_kickoff first.")
    last = max(existing)
    if last > yesterday:
        # The backfill already went past yesterday: nothing a nightly export would deliver.
        return []
    start = min(last + timedelta(days=1), yesterday)
    days = [
        start + timedelta(days=offset) for offset in range((yesterday - start).days + 1)
    ]
    if len(days) > max_catchup_days:
        raise RuntimeError(
            f"{len(days)} days missing ({start} .. {yesterday}), limit is {max_catchup_days}. "
            "Extend the backfill in 00_kickoff or raise --max-catchup-days."
        )
    return days


def delivered_days(landing: str) -> list[date]:
    """Every load_date=... folder in landing, across all systems and tables.

    The latest one is the last delivered day. Some systems skip days (retail POS on store closures),
    so no single table can be trusted on its own - the maximum over all of them can.
    """
    days = set()
    for system in os.listdir(landing):
        for table in os.listdir(os.path.join(landing, system)):
            table_dir = os.path.join(landing, system, table)
            if os.path.isdir(table_dir):
                days.update(
                    date.fromisoformat(name.removeprefix("load_date="))
                    for name in os.listdir(table_dir)
                    if name.startswith("load_date=")
                )
    return sorted(days)


def main(argv: list[str] | None = None) -> None:
    args = parse_args(argv)
    # force=True: Databricks often attaches its own handlers first, and basicConfig would be silently ignored.
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", force=True
    )
    # The repo root is enough: uc_bootstrap.py and the generators/ package both live there.
    if args.repo not in sys.path:
        sys.path.insert(0, args.repo)

    # Imported after sys.path is set - both live in the repo, not in an installed package.
    from generators import check_domain, generator_cli
    from uc_bootstrap import domain_config_path, load_config

    yesterday = args.run_date - timedelta(days=1)
    domains = [name.strip() for name in args.domains.split(",") if name.strip()]
    # Validate every domain before generating anything: a typo in the last one should not
    # leave the first ones generated and the run marked as failed halfway through.
    configs = {domain: load_config(domain_config_path(domain)) for domain in domains}
    for config in configs.values():
        check_domain(config.generator, config.source_systems)

    for domain, config in configs.items():
        existing = delivered_days(config.landing_path)
        days = days_to_generate(existing, yesterday, args.max_catchup_days)
        logger.info(
            "[%s] run date %s, last delivered day %s, to generate: %s",
            domain,
            args.run_date,
            max(existing),
            [str(d) for d in days],
        )
        if args.dry_run:
            logger.info("[%s] dry run - nothing written", domain)
            continue
        generate = generator_cli(config.generator)
        # One call per day, exactly what the source systems would send that night.
        # `daily` mode switches on the daily chaos (numbers sent as text, type drift).
        for day in days:
            logger.info("[%s] generating load_date=%s", domain, day)
            generate(
                [
                    "daily",
                    "--date",
                    day.isoformat(),
                    "--output",
                    config.landing_path,
                    "--systems",
                    ",".join(config.source_systems),
                    "--scale",
                    str(args.scale),
                    "--schema-version",
                    args.schema_version,
                ]
            )
        logger.info(
            "[%s] done: %d day(s) written to %s", domain, len(days), config.landing_path
        )


if __name__ == "__main__":
    main()
