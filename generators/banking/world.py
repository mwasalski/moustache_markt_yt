"""Moustache Bank's world: customers, accounts, debit cards and their recurring money flows.

The world is a pure function of the config, and every daily file is a projection of it.
That is why any single day can be regenerated without generating the days before it.
"""

from __future__ import annotations

import math
import random
import unicodedata
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal

from ..core.calendar import is_business_day, next_business_day, previous_business_day
from ..core.reference import (
    AREA_CODES,
    CITIES,
    EMAIL_DOMAINS,
    FEMALE_FIRST_NAMES,
    MALE_FIRST_NAMES,
    SURNAMES,
    City,
)
from ..core.cache import KeyedCache
from ..core.rng import Weighted, make_rng, poisson
from .config import SimulationConfig

CENT = Decimal("0.01")
ZERO = Decimal("0.00")
BANK_FOUNDED = date(2008, 1, 1)
CITY_PICKER = Weighted([(city, city.weight) for city in CITIES])
BRANCH_BY_CITY = {
    city.name: f"{position + 1:04d}" for position, city in enumerate(CITIES)
}
COMPANY_WORDS = (
    "Harbor",
    "Granite",
    "Maple",
    "Bay State",
    "Liberty",
    "Summit",
    "Pioneer",
    "Atlantic",
    "Charter",
    "Elm",
)
COMPANY_TRADES = (
    "Plumbing",
    "Bakery",
    "Dental",
    "Landscaping",
    "Consulting",
    "Auto Repair",
    "Realty",
    "Catering",
    "Construction",
    "Fitness",
)
COMPANY_FORMS = ("LLC", "Inc.", "Corp.", "Co.", "LLP")
PAY_SCHEDULES = Weighted(
    [("BW0", 0.27), ("BW1", 0.27), ("SM", 0.21), (None, 0.25)]
)  # BW = biweekly Fridays
PAYDAY_ANCHOR = date(
    2025, 1, 3
)  # a Friday: BW0 is paid on even weeks from here, BW1 on odd ones
EMAIL_DOMAINS_PICKER = Weighted(EMAIL_DOMAINS)
CHANGE_KINDS = Weighted(
    [("ADDRESS", 0.35), ("PHONE", 0.25), ("EMAIL", 0.3), ("NAME", 0.1)]
)

# Bank-wide savings rate decisions (after Fed meetings): every savings account changes on the same day,
# so that day's account delta file is suddenly as big as a full snapshot.
SAVINGS_RATES = (
    (date(2008, 1, 1), Decimal("0.0350")),
    (date(2025, 9, 18), Decimal("0.0325")),
    (date(2025, 12, 11), Decimal("0.0300")),
    (date(2026, 6, 18), Decimal("0.0275")),
    (date(2027, 3, 18), Decimal("0.0250")),
)


def savings_rate_on(day: date) -> Decimal:
    return [rate for since, rate in SAVINGS_RATES if since <= day][-1]


def money(value: float) -> Decimal:
    return Decimal(str(value)).quantize(CENT, rounding=ROUND_HALF_UP)


def lognormal_money(rng: random.Random, median: float, sigma: float) -> Decimal:
    return money(median * math.exp(rng.gauss(0, sigma)))


def luhn_digit(digits: str) -> str:
    total = 0
    for position, char in enumerate(reversed(digits)):
        value = int(char) * (2 if position % 2 == 0 else 1)
        total += value - 9 if value > 9 else value
    return str((10 - total % 10) % 10)


def ascii_only(text: str) -> str:
    """What the mainframe export does to José and Zoë: Jose and Zoe."""
    return unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")


@dataclass(frozen=True, slots=True)
class Bill:
    day_of_month: int
    payee: str
    amount: Decimal
    variable: bool  # utilities: a different amount every month


@dataclass(slots=True)
class Customer:
    index: int
    cust_id: str
    kind: str  # P = person, B = business
    first_name: str
    last_name: str
    company: str
    dob: date | None
    tax_id: str  # SSN (persons, only the last 4 digits leave the bank) or EIN
    city: City
    zip_code: str
    phone: str
    email: str
    since: date
    closed: date | None
    branch: str
    chk_no: str
    sav_no: str | None
    sav_opened: date | None
    opening_chk: Decimal  # balance at go-live; accounts opened later start at 0 and get a deposit
    opening_sav: Decimal
    overdraft_limit: Decimal
    card_token: str | None
    pan_last4: str
    card_from: date | None
    spend: float  # card activity multiplier
    pay_schedule: str | None
    net_pay: Decimal  # persons: salary credit per pay day; businesses: payroll debit
    revenue: Decimal  # businesses: average daily card-acquiring deposit
    bills: tuple[Bill, ...]
    changes: tuple[date, ...]  # customer master changes (address, phone, e-mail, name)

    def active_on(self, day: date) -> bool:
        return self.since <= day and (self.closed is None or day < self.closed)

    @property
    def display_name(self) -> str:
        return (
            self.company if self.kind == "B" else f"{self.first_name} {self.last_name}"
        )


def _scheduled_pay_day(schedule: str | None, day: date) -> bool:
    if schedule in ("BW0", "BW1"):
        days = (day - PAYDAY_ANCHOR).days
        return days % 7 == 0 and (days // 7) % 2 == (0 if schedule == "BW0" else 1)
    if schedule == "SM":
        last = (day.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(
            days=1
        )
        return day.day == 15 or day == last
    return False


def scheduled_days_paid_on(business_day: date) -> list[date]:
    """Calendar days whose payments are moved BACK to this business day (payroll is never late)."""
    days, day = [business_day], business_day + timedelta(days=1)
    while not is_business_day(day):
        days.append(day)
        day += timedelta(days=1)
    return days


def scheduled_days_collected_on(business_day: date) -> list[date]:
    """Calendar days whose payments are moved FORWARD to this business day (bills, ATM, weekend activity)."""
    start = previous_business_day(business_day) + timedelta(days=1)
    return [
        start + timedelta(days=offset)
        for offset in range((business_day - start).days + 1)
    ]


def is_pay_day(customer: Customer, business_day: date) -> bool:
    return any(
        _scheduled_pay_day(customer.pay_schedule, day)
        for day in scheduled_days_paid_on(business_day)
    )


def bills_due(customer: Customer, business_day: date) -> list[tuple[Bill, date]]:
    due = []
    for day in scheduled_days_collected_on(business_day):
        for bill in customer.bills:
            if bill.day_of_month == day.day:
                due.append((bill, day))
    return due


def bill_amount(
    config: SimulationConfig, customer: Customer, bill: Bill, due: date
) -> Decimal:
    if not bill.variable:
        return bill.amount
    rng = make_rng(config.seed, "bill", customer.index, bill.payee, due.year, due.month)
    winter = 1.35 if due.month in (12, 1, 2) else (1.15 if due.month in (7, 8) else 1.0)
    return money(float(bill.amount) * winter * rng.uniform(0.8, 1.25))


def _account_number(prefix: str, index: int) -> str:
    base = f"{prefix}{index:09d}"
    return base + luhn_digit(base)


def _make_customer(config: SimulationConfig, index: int, since: date) -> Customer:
    rng = make_rng(config.seed, "customer", index)
    kind = "B" if rng.random() < config.business_share else "P"
    female = rng.random() < 0.5
    first = rng.choice(FEMALE_FIRST_NAMES if female else MALE_FIRST_NAMES)
    last = rng.choice(SURNAMES)
    company = ""
    if kind == "B":
        company = f"{rng.choice(COMPANY_WORDS)} {rng.choice(COMPANY_TRADES)} {rng.choice(COMPANY_FORMS)}"
    city = CITY_PICKER(rng)
    dob = (
        None
        if kind == "B"
        else date(1940, 1, 1) + timedelta(days=rng.randrange(365 * 63))
    )
    tax_id = (
        f"{rng.randrange(10, 99)}-{rng.randrange(1_000_000, 9_999_999)}"
        if kind == "B"
        else f"{rng.randrange(100, 899):03d}{rng.randrange(1, 99):02d}{rng.randrange(1, 9999):04d}"
    )
    phone = (
        rng.choice(AREA_CODES) + f"{rng.randrange(200, 999)}{rng.randrange(10_000):04d}"
    )
    local = (
        (company.split()[0] if kind == "B" else f"{first}.{last}")
        .lower()
        .replace(" ", "")
    )
    email = f"{ascii_only(local)}{rng.randrange(100) if rng.random() < 0.4 else ''}@{EMAIL_DOMAINS_PICKER(rng)}"
    if rng.random() < config.chaos.dirty_value_rate:
        email = rng.choice(
            (email.upper(), f" {email}", email.replace("@", " @"), email + ".")
        )

    years_open = (config.world_end - since).days / 365.25
    closed = None
    if rng.random() < min(0.6, 0.025 * years_open):
        start = max(since, config.history_start) + timedelta(days=30)
        if start < config.world_end:
            closed = start + timedelta(
                days=rng.randrange(max(1, (config.world_end - start).days))
            )
    has_savings = rng.random() < (0.45 if kind == "P" else 0.3)
    sav_opened = since + timedelta(days=rng.randrange(0, 400)) if has_savings else None
    before_go_live = since < config.history_start
    opening_chk = (
        lognormal_money(rng, 3_500 if kind == "P" else 40_000, 0.9)
        if before_go_live
        else ZERO
    )
    opening_sav = (
        lognormal_money(rng, 12_000 if kind == "P" else 60_000, 1.0)
        if has_savings and sav_opened < config.history_start
        else ZERO
    )
    has_card = rng.random() < (0.88 if kind == "P" else 0.7)
    bills = []
    if kind == "P":
        if rng.random() < 0.7:
            bills.append(
                Bill(
                    1,
                    rng.choice(("PATRIOT MORTGAGE", "BAYSIDE PROPERTY MGMT")),
                    lognormal_money(rng, 1900, 0.35),
                    False,
                )
            )
        bills.append(
            Bill(
                rng.randrange(5, 26),
                "MOUSTACHE POWER",
                lognormal_money(rng, 140, 0.4),
                True,
            )
        )
        if rng.random() < 0.8:
            bills.append(
                Bill(
                    rng.randrange(1, 29),
                    "MOUSTACHE MOBILE",
                    lognormal_money(rng, 85, 0.35),
                    False,
                )
            )
        if rng.random() < 0.5:
            bills.append(
                Bill(
                    rng.randrange(1, 29),
                    "COMMONWEALTH AUTO INS",
                    lognormal_money(rng, 160, 0.3),
                    False,
                )
            )
    else:
        bills.append(
            Bill(1, "BAYSIDE PROPERTY MGMT", lognormal_money(rng, 4_500, 0.5), False)
        )
        bills.append(
            Bill(
                rng.randrange(5, 26),
                "MOUSTACHE POWER",
                lognormal_money(rng, 900, 0.6),
                True,
            )
        )

    horizon_start = max(since, config.history_start)
    horizon_days = (config.world_end - horizon_start).days
    changes = tuple(
        sorted(
            horizon_start + timedelta(days=rng.randrange(1, max(2, horizon_days)))
            for _ in range(poisson(rng, 0.35 * max(0, horizon_days) / 365.25))
        )
    )
    return Customer(
        index=index,
        cust_id=f"C{index + 100_000:09d}",
        kind=kind,
        first_name=first,
        last_name=last,
        company=company,
        dob=dob,
        tax_id=tax_id,
        city=city,
        zip_code=f"{city.zip_prefix}{rng.randrange(100):02d}",
        phone=phone,
        email=email,
        since=since,
        closed=closed,
        branch=BRANCH_BY_CITY[city.name],
        chk_no=_account_number("20", index),
        sav_no=_account_number("30", index) if has_savings else None,
        sav_opened=sav_opened,
        opening_chk=opening_chk,
        opening_sav=opening_sav,
        overdraft_limit=Decimal(rng.choice((0, 0, 0, 500, 1000)))
        if kind == "P"
        else Decimal(10_000),
        card_token=f"tok_{rng.getrandbits(64):016x}" if has_card else None,
        pan_last4=f"{rng.randrange(10_000):04d}",
        card_from=since + timedelta(days=rng.randrange(3, 11)) if has_card else None,
        spend=math.exp(rng.gauss(0, 0.5)) * (2.5 if kind == "B" else 1.0),
        pay_schedule=PAY_SCHEDULES(rng) if kind == "P" else rng.choice(("BW0", "BW1")),
        net_pay=lognormal_money(rng, 2_200, 0.45)
        if kind == "P"
        else lognormal_money(rng, 18_000, 0.7),
        revenue=lognormal_money(rng, 2_500, 0.8) if kind == "B" else ZERO,
        bills=tuple(bills),
        changes=changes,
    )


def customer_state(config: SimulationConfig, customer: Customer, day: date) -> dict:
    """Master data as of the end of `day`: the initial values with every change up to that day applied."""
    state = {
        "last_name": customer.last_name,
        "city": customer.city,
        "zip_code": customer.zip_code,
        "phone": customer.phone,
        "email": customer.email,
    }
    for position, changed_on in enumerate(customer.changes):
        if changed_on > day:
            break
        rng = make_rng(config.seed, "customer-change", customer.index, position)
        kind = CHANGE_KINDS(rng)
        if kind == "ADDRESS":
            state["city"] = CITY_PICKER(rng)
            state["zip_code"] = f"{state['city'].zip_prefix}{rng.randrange(100):02d}"
        elif kind == "PHONE":
            state["phone"] = (
                rng.choice(AREA_CODES)
                + f"{rng.randrange(200, 999)}{rng.randrange(10_000):04d}"
            )
        elif kind == "EMAIL":
            state["email"] = (
                f"{ascii_only(customer.first_name).lower()}{rng.randrange(1000)}@{EMAIL_DOMAINS_PICKER(rng)}"
            )
        elif kind == "NAME" and customer.kind == "P":
            state["last_name"] = rng.choice(SURNAMES)
    return state


class World:
    def __init__(self, config: SimulationConfig) -> None:
        self.config = config
        self.customers: list[Customer] = []
        rng = make_rng(config.seed, "initial-customers")
        span = (config.history_start - BANK_FOUNDED).days
        for _ in range(round(config.initial_customers * config.scale)):
            # More recent customers are more likely: the bank has been growing.
            since = BANK_FOUNDED + timedelta(days=int(span * math.sqrt(rng.random())))
            self.customers.append(_make_customer(config, len(self.customers), since))
        day = config.history_start
        while day <= config.world_end:
            for _ in range(
                poisson(
                    make_rng(config.seed, "new-customers", day),
                    config.new_customers_per_day * config.scale,
                )
            ):
                self.customers.append(_make_customer(config, len(self.customers), day))
            day += timedelta(days=1)
        self.businesses = [c for c in self.customers if c.kind == "B"]
        self.by_token = {c.card_token: c for c in self.customers if c.card_token}
        self.changes_by_day: dict[date, list[Customer]] = defaultdict(list)
        for customer in self.customers:
            for changed_on in customer.changes:
                self.changes_by_day[changed_on].append(customer)
        self._cache = KeyedCache()

    def cached(self, key: tuple, build: Callable[[], object], size: int = 8) -> object:
        """Per-kind LRU (see core/cache.py): key[0] names the kind, e.g. ("card-day", date)."""
        return self._cache.get(key, build, size)

    def first_core_day(self) -> date:
        return next_business_day(self.config.history_start)
