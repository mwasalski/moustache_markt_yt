"""Simulation settings for Moustache Power. Anything that changes the generated data lives here."""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import date

SYSTEMS: tuple[str, ...] = ("mdm", "cis", "scada", "oms")


@dataclass(frozen=True)
class ChaosConfig:
    duplicate_rate: float = 0.002  # historian re-sends, OMS API pages overlapping
    late_arrival_rate: float = 0.01  # outage updates delivered a day late
    dirty_value_rate: float = (
        0.03  # meters that miss their daily call-in (estimated reads), stuck sensors
    )
    type_corruption_rate: float = (
        0.0  # "N/A" / "#VALUE!" in numeric columns - daily runs only
    )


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
    service_points: int = (
        8_000  # one smart meter each (solar sites report two channels)
    )
    meters_per_feeder: int = 130
    outages_per_day: float = 0.8  # outside storms
    chaos: ChaosConfig = field(default_factory=ChaosConfig)

    def with_chaos(self, **changes: float) -> SimulationConfig:
        return replace(self, chaos=replace(self.chaos, **changes))
