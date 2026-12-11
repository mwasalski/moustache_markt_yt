"""KYC / AML screening results from an external vendor (JSON Lines, one file per calendar day).

Every customer is screened at onboarding and once a year after that. Potential matches against sanctions,
PEP and adverse-media lists wait for an analyst: the same screening_id comes back 1-5 days later with the
decision, as a full new version of the record (deduplicate by screening_id, keep the latest).

The vendor does not use the bank's formats: names keep their accents (the core system strips them),
screened_at carries the local UTC offset, and subject_ref is sometimes typed by hand ('c000100123', ' C000100123').
v2 (vendor API v2): camelCase keys and screenedAt in epoch millis.
"""

from __future__ import annotations

import random
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta

from ..core.calendar import EASTERN, local_to_utc
from ..core.chaos import lateness, with_duplicates
from ..core.formats import epoch_millis
from ..core.rng import Weighted, make_rng, uuid_from
from ..core.writers import OutputFile
from .world import Customer, World

LISTS = Weighted([("SANCTIONS", 0.25), ("PEP", 0.35), ("ADVERSE_MEDIA", 0.4)])
RISK = Weighted([("LOW", 0.82), ("MEDIUM", 0.15), ("HIGH", 0.03)])
MAX_REVIEW_DAYS = 5


@dataclass(slots=True)
class Screening:
    screening_id: str
    customer: Customer
    trigger: str
    screened_at: datetime  # UTC
    potential: bool
    score: float
    hits: list[dict]
    risk: str
    review_day: date | None
    escalated: bool


def _name_variant(rng: random.Random, name: str) -> str:
    variants = (
        name.upper(),
        name.replace("é", "e").replace("á", "a"),
        " ".join(reversed(name.split())),
        name + " JR",
    )
    return rng.choice(variants)


def screenings_on(world: World, day: date) -> list[Screening]:
    def build() -> list[Screening]:
        config = world.config
        if day < config.history_start:
            return []
        rng = make_rng(config.seed, "kyc", day)
        result = []
        day_of_year = day.timetuple().tm_yday
        for customer in world.customers:
            if customer.since == day:
                trigger = "ONBOARDING"
            elif (
                customer.active_on(day)
                and (customer.index * 7 % 365) + 1 == day_of_year
            ):
                trigger = "PERIODIC"
            else:
                continue
            potential = rng.random() < 0.02
            hits = (
                [
                    {
                        "list": LISTS(rng),
                        "matched_name": _name_variant(rng, customer.display_name),
                        "score": round(rng.uniform(0.72, 0.97), 3),
                    }
                    for _ in range(rng.choice((1, 1, 2)))
                ]
                if potential
                else []
            )
            local = datetime.combine(
                day, time(rng.randrange(1, 6), rng.randrange(60), rng.randrange(60))
            )
            result.append(
                Screening(
                    screening_id=uuid_from(rng),
                    customer=customer,
                    trigger=trigger,
                    screened_at=local_to_utc(local),
                    potential=potential,
                    score=max(
                        (h["score"] for h in hits),
                        default=round(rng.uniform(0, 0.4), 3),
                    ),
                    hits=hits,
                    risk=RISK(rng),
                    review_day=day
                    + timedelta(days=rng.randrange(1, MAX_REVIEW_DAYS + 1))
                    if potential
                    else None,
                    escalated=potential and rng.random() < 0.05,
                )
            )
        return result

    return world.cached(("kyc", day), build, size=MAX_REVIEW_DAYS + 4)


def _record(
    world: World, screening: Screening, reviewed: bool, version: str, rng: random.Random
) -> dict:
    customer = screening.customer
    subject_ref = customer.cust_id
    if rng.random() < world.config.chaos.dirty_value_rate:
        subject_ref = rng.choice(
            (subject_ref.lower(), f" {subject_ref}", subject_ref[1:], f"{subject_ref} ")
        )
    if not screening.potential:
        status = "AUTO_CLEARED"
    elif not reviewed:
        status = "PENDING_REVIEW"
    else:
        status = "ESCALATED" if screening.escalated else "CLEARED"
    reviewed_at = None
    if reviewed:
        reviewed_at = datetime.combine(
            screening.review_day, time(14, 0), tzinfo=EASTERN
        ).isoformat(timespec="seconds")
    record = {
        "screening_id": screening.screening_id,
        "subject_ref": subject_ref,
        "subject_type": "ENTITY" if customer.kind == "B" else "INDIVIDUAL",
        "subject_name": customer.display_name,
        "date_of_birth": customer.dob.isoformat() if customer.dob else None,
        "country": "US",
        "screened_at": screening.screened_at.astimezone(EASTERN).isoformat(
            timespec="seconds"
        ),
        "list_version": f"LISTS-{screening.screened_at:%Y-%m-%d}",
        "trigger": screening.trigger,
        "result": "POTENTIAL_MATCH" if screening.potential else "CLEAR",
        "match_score": screening.score,
        "hits": screening.hits,
        "risk_rating": "HIGH" if screening.escalated and reviewed else screening.risk,
        "review_status": status,
        "reviewed_at": reviewed_at,
    }
    if version == "v2":
        record = {
            "screeningId": record["screening_id"],
            "customerReference": subject_ref,
            "subjectType": record["subject_type"],
            "subjectName": record["subject_name"],
            "dateOfBirth": record["date_of_birth"],
            "country": "US",
            "screenedAt": epoch_millis(screening.screened_at),
            "listVersion": record["list_version"],
            "trigger": record["trigger"],
            "result": record["result"],
            "matchScore": record["match_score"],
            "hits": [
                {
                    "list": h["list"],
                    "matchedName": h["matched_name"],
                    "score": h["score"],
                }
                for h in screening.hits
            ],
            "riskRating": record["risk_rating"],
            "reviewStatus": status,
            "reviewedAt": reviewed_at,
        }
    return record


def kyc_files(world: World, day: date, version: str) -> list[OutputFile]:
    config = world.config
    rng = make_rng(config.seed, "kyc-out", day)
    picked = []
    for back in range(MAX_REVIEW_DAYS + 2, -1, -1):
        for screening in screenings_on(world, day - timedelta(days=back)):
            events = [(screening.screened_at.date(), False)]
            if screening.review_day:
                events.append((screening.review_day, True))
            for event_day, reviewed in events:
                delay = lateness(config, "kyc", f"{screening.screening_id}{reviewed}")
                if event_day + timedelta(days=delay) == day:
                    picked.append(
                        (delay > 0, screening.screened_at, reviewed, screening)
                    )
    picked.sort(key=lambda item: item[:3])
    records = [
        _record(world, s, reviewed, version, rng) for _, _, reviewed, s in picked
    ]
    if config.chaos.type_corruption_rate > 0:
        score_key = "match_score" if version == "v1" else "matchScore"
        for record in records:
            if rng.random() < config.chaos.type_corruption_rate:
                record[score_key] = "N/A"
    records = with_duplicates(
        records,
        config.chaos.duplicate_rate,
        make_rng(config.seed, "chaos-dup", "kyc", day),
    )
    return [
        OutputFile(
            "kyc", "screening", day, f"screening_{day:%Y%m%d}.jsonl", "jsonl", records
        )
    ]
