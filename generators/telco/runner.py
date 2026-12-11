"""Orchestration: one World, one pass over the requested days."""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable
from datetime import date
from pathlib import Path

from ..core.runner import run_days
from ..core.writers import OutputFile
from .billing import billing_files
from .config import SYSTEMS, SimulationConfig
from .mediation import mediation_files
from .network import network_files
from .roaming import roaming_files
from .world import World

GENERATORS = {
    "mediation": mediation_files,
    "billing": billing_files,
    "network": network_files,
    "roaming": roaming_files,
}


def run(
    config: SimulationConfig,
    days: Iterable[date],
    output_root: Path,
    version: str = "v1",
    systems: Iterable[str] = SYSTEMS,
) -> Counter:
    world = World(config)
    selected = [name for name in SYSTEMS if name in set(systems)]

    def generate_day(day: date) -> list[OutputFile]:
        return [
            file for name in selected for file in GENERATORS[name](world, day, version)
        ]

    return run_days(days, generate_day, output_root)
