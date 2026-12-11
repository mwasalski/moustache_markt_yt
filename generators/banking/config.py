"""Simulation settings for Moustache Bank. Anything that changes the generated data lives here."""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import date

SYSTEMS: tuple[str, ...] = ("core", "cards", "payments", "kyc")


@dataclass(frozen=True)
class ChaosConfig:
    duplicate_rate: float = (
        0.002  # card auth stream and KYC vendor deliver at-least-once
    )
    late_arrival_rate: float = (
        0.01  # auth replays after a stream outage, KYC records 1-2 days late
    )
    dirty_value_rate: float = (
        0.03  # KYC subject references in other formats, messy e-mails
    )
    type_corruption_rate: float = (
        0.0  # spaces in numeric fields, "$12.34" in JSON - daily runs only
    )


# Off for the backfill on purpose: schema inference on the history must not be widened to STRING.
DAILY_CHAOS_OVERRIDES = {"type_corruption_rate": 0.003}


@dataclass(frozen=True)
class SimulationConfig:
    seed: int = 42
    scale: float = 1.0
    history_start: date = date(
        2025, 1, 1
    )  # exports go live (a holiday - the first core file comes on Jan 2)
    world_end: date = date(
        2027, 12, 31
    )  # fixed horizon, so data never depends on the requested --end
    initial_customers: int = 15_000
    new_customers_per_day: float = 6.0
    business_share: float = (
        0.08  # small businesses: card acquiring deposits, payroll, wires
    )
    card_txns_per_day: float = (
        1.3  # per active debit card, before weekday/season factors
    )
    wires_per_business_per_day: float = 0.3  # outgoing; incoming are a bit rarer
    chaos: ChaosConfig = field(default_factory=ChaosConfig)

    def with_chaos(self, **changes: float) -> SimulationConfig:
        return replace(self, chaos=replace(self.chaos, **changes))
