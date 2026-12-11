"""Command line - the same contract as every generator (see generators/__init__.py).

sim_main(["backfill", "--start", "2025-01-01", "--end", "2025-01-31", "--output", "/Volumes/moustache_mobile_sources/landing"])
sim_main(["daily", "--date", "2026-10-01", "--output", "/Volumes/moustache_mobile_sources/landing", "--schema-version", "v2"])
"""

from __future__ import annotations

from ..core.cli import run_cli
from .config import DAILY_CHAOS_OVERRIDES, SYSTEMS, SimulationConfig
from .runner import run


def main(argv: list[str] | None = None) -> int:
    return run_cli(
        argv,
        prog="generators.telco",
        description="Moustache Mobile source-system simulator",
        config_cls=SimulationConfig,
        systems=SYSTEMS,
        daily_chaos=DAILY_CHAOS_OVERRIDES,
        run=run,
    )
