"""Simulation settings for Moustache Mobile. Anything that changes the generated data lives here."""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import date

SYSTEMS: tuple[str, ...] = ("mediation", "billing", "network", "roaming")


@dataclass(frozen=True)
class ChaosConfig:
    duplicate_rate: float = (
        0.002  # mediation re-delivers whole hourly files under a new sequence number
    )
    late_arrival_rate: float = 0.01  # hourly CDR files that arrive a day or two late
    dirty_value_rate: float = (
        0.03  # other-party numbers in every possible format, missing PM files
    )
    type_corruption_rate: float = 0.0  # "N/A" in numeric fields - daily runs only


# Off for the backfill on purpose: schema inference on the history must not be widened to STRING.
DAILY_CHAOS_OVERRIDES = {"type_corruption_rate": 0.003}


@dataclass(frozen=True)
class SimulationConfig:
    seed: int = 42
    scale: float = 1.0
    history_start: date = date(2025, 1, 1)
    world_end: date = date(
        2027, 12, 31
    )  # fixed horizon, so data never depends on the requested --end
    initial_lines: int = 12_000
    new_lines_per_day: float = 7.0
    churn_per_year: float = 0.12
    calls_per_day: float = 2.5
    sms_per_day: float = 4.0
    data_sessions_per_day: float = 5.0
    lines_per_cell: int = 80
    chaos: ChaosConfig = field(default_factory=ChaosConfig)

    def with_chaos(self, **changes: float) -> SimulationConfig:
        return replace(self, chaos=replace(self.chaos, **changes))
