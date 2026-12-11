"""Card processor feeds for Moustache Bank's debit cards.

authorization (JSON Lines, one file per UTC day): every authorization request and reversal, as streamed.
    v1: amounts in minor units (cents, integers), message types AUTH / REVERSAL / REFUND, ISO-8601 UTC.
    v2: ISO 8583 message type indicators (0100 / 0400), amounts as {"value": "12.34", "currency": "USD"},
        timestamps in epoch millis.
clearing (CSV, one file per BUSINESS day): what actually settled since the previous file.
    The settled amount is often not the authorized one: restaurant tips, fuel pre-authorizations, hotels.
    Weekend and holiday activity settles on the next business day. Force posts have no authorization at all.
"""

from __future__ import annotations

import random
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from decimal import Decimal

from ..core.calendar import local_to_utc, next_business_day
from ..core.chaos import corrupt_amount, lateness, with_duplicates
from ..core.formats import epoch_millis, iso_utc, us_amount
from ..core.rng import Weighted, make_rng, poisson, uuid_from
from ..core.writers import CsvFormat, OutputFile
from .world import Customer, World, lognormal_money, money


@dataclass(frozen=True)
class Merchant:
    name: str
    mcc: str
    city: str
    state: str
    country: str
    currency: str
    median: float
    sigma: float
    kind: str = "NORMAL"  # NORMAL | TIP | FUEL | HOTEL
    online: bool = False
    chain: bool = False  # descriptor gets a store number: "GREENLEAF GROCERS #0412"


DOMESTIC = Weighted(
    [
        (
            Merchant(
                "GREENLEAF GROCERS", "5411", "", "", "US", "USD", 62, 0.6, chain=True
            ),
            18,
        ),
        (
            Merchant(
                "BEANTOWN COFFEE", "5814", "", "", "US", "USD", 7.5, 0.35, chain=True
            ),
            10,
        ),
        (
            Merchant(
                "SHOPNEST*MKTPLACE",
                "5999",
                "SEATTLE",
                "WA",
                "US",
                "USD",
                45,
                0.8,
                online=True,
            ),
            9,
        ),
        (
            Merchant(
                "PATRIOT FUEL", "5542", "", "", "US", "USD", 48, 0.3, "FUEL", chain=True
            ),
            8,
        ),
        (Merchant("HARBOR DINER", "5812", "", "", "US", "USD", 38, 0.5, "TIP"), 7),
        (Merchant("RIVERSIDE PIZZA", "5814", "", "", "US", "USD", 22, 0.4), 6),
        (
            Merchant(
                "COMMONS PHARMACY", "5912", "", "", "US", "USD", 24, 0.7, chain=True
            ),
            6,
        ),
        (
            Merchant(
                "QUICKRIDE*TRIP",
                "4121",
                "SAN FRANCISCO",
                "CA",
                "US",
                "USD",
                21,
                0.5,
                online=True,
            ),
            4,
        ),
        (
            Merchant(
                "NORTHEAST HARDWARE", "5251", "", "", "US", "USD", 55, 0.8, chain=True
            ),
            4,
        ),
        (
            Merchant(
                "MOUSTACHE MARKT", "5732", "", "", "US", "USD", 140, 0.9, chain=True
            ),
            3,
        ),  # the retail domain
        (
            Merchant(
                "STREAMFLIX.COM",
                "4899",
                "LOS GATOS",
                "CA",
                "US",
                "USD",
                15.99,
                0.0,
                online=True,
            ),
            2,
        ),
        (
            Merchant(
                "CAPE COD SEAFOOD", "5812", "HYANNIS", "MA", "US", "USD", 75, 0.5, "TIP"
            ),
            2,
        ),
        (
            Merchant(
                "MAPLE INN", "7011", "BURLINGTON", "VT", "US", "USD", 210, 0.4, "HOTEL"
            ),
            1,
        ),
    ]
)
FOREIGN = Weighted(
    [
        (
            Merchant(
                "CAFE DU PORT", "5812", "MARSEILLE", "", "FR", "EUR", 34, 0.4, "TIP"
            ),
            3,
        ),
        (Merchant("LONDON BOOKS LTD", "5942", "LONDON", "", "GB", "GBP", 18, 0.5), 2),
        (Merchant("MONTREAL BAGEL", "5814", "MONTREAL", "QC", "CA", "CAD", 14, 0.4), 4),
        (
            Merchant(
                "RIVIERA CANCUN RESORT",
                "7011",
                "CANCUN",
                "",
                "MX",
                "MXN",
                4200,
                0.4,
                "HOTEL",
            ),
            1,
        ),
    ]
)
FX_USD = {"USD": 1.0, "EUR": 1.08, "GBP": 1.27, "CAD": 0.73, "MXN": 0.055}
ENTRY_MODES = Weighted(
    [("CHIP", 0.45), ("CONTACTLESS", 0.42), ("SWIPE", 0.05), ("MANUAL", 0.01)]
)
RESPONSES = Weighted([("00", 0.955), ("05", 0.02), ("51", 0.02), ("14", 0.005)])
SETTLEMENT_DELAY = Weighted([(1, 0.7), (2, 0.25), (3, 0.05)])
HOURS = Weighted(
    list(
        enumerate(
            (
                0.1,
                0.05,
                0.03,
                0.02,
                0.02,
                0.05,
                0.2,
                0.6,
                0.9,
                0.9,
                1.0,
                1.1,
                1.4,
                1.2,
                1.0,
                1.0,
                1.1,
                1.3,
                1.4,
                1.2,
                0.9,
                0.6,
                0.35,
                0.2,
            )
        )
    )
)
WEEKDAY_FACTOR = (0.9, 0.95, 0.95, 1.0, 1.2, 1.25, 0.8)
MONTH_FACTOR = (0.85, 0.9, 0.97, 1.0, 1.02, 1.05, 1.05, 1.05, 1.0, 1.0, 1.1, 1.3)
CLEARING_LOOKBACK_DAYS = (
    10  # longest settlement delay (3 days) plus a long weekend with a holiday
)
CLEARING_COLUMNS = (
    "clearing_id",
    "auth_id",
    "card_token",
    "pan_last4",
    "txn_date",
    "settlement_date",
    "record_type",
    "amount",
    "original_amount",
    "original_currency",
    "mcc",
    "merchant_name",
    "merchant_city",
    "merchant_state",
    "merchant_country",
    "interchange_fee",
)


@dataclass(slots=True)
class CardTxn:
    auth_id: str
    customer: Customer
    local_day: date
    ts: datetime  # UTC
    merchant: Merchant
    descriptor: str
    city: str
    state: str
    amount: Decimal  # authorized, transaction currency
    billing: Decimal  # authorized, USD
    entry_mode: str
    response: str
    refund: bool
    reversal_ts: datetime | None
    settle_day: date | None  # None: declined or reversed, never clears
    cleared: Decimal  # settled amount in USD
    fx: float  # USD per unit of the transaction currency
    force_post: bool  # cleared without any authorization
    clearing_id: str


def _txn(
    world: World, rng: random.Random, customer: Customer, day: date, sequence: int
) -> CardTxn:
    foreign = rng.random() < 0.015
    merchant = (FOREIGN if foreign else DOMESTIC)(rng)
    city, state = merchant.city, merchant.state
    if not city:  # local merchant: the customer's own town
        city, state = customer.city.name.upper(), customer.city.state
    descriptor = (
        f"{merchant.name} #{rng.randrange(1, 900):04d}"
        if merchant.chain
        else merchant.name
    )
    amount = (
        money(merchant.median)
        if merchant.sigma == 0
        else lognormal_money(rng, merchant.median, merchant.sigma)
    )
    fx = FX_USD[merchant.currency] * (1 + rng.uniform(-0.01, 0.01) if foreign else 1)
    final = money(float(amount) * fx)
    authorized = amount
    if merchant.kind == "TIP":
        final = money(
            float(final) * rng.uniform(1.15, 1.25)
        )  # authorized before the tip is added
    elif merchant.kind == "FUEL":
        authorized = Decimal(
            "175.00"
        )  # pump pre-authorization; the real amount comes with clearing
    elif merchant.kind == "HOTEL":
        final = money(float(final) * rng.uniform(0.85, 1.3))
    local = datetime.combine(
        day,
        time(
            HOURS(rng), rng.randrange(60), rng.randrange(60), rng.randrange(1000) * 1000
        ),
    )
    ts = local_to_utc(local)
    response = RESPONSES(rng)
    refund = response == "00" and rng.random() < 0.01
    reversal_ts = (
        ts + timedelta(minutes=rng.uniform(1, 1200))
        if response == "00" and rng.random() < 0.02
        else None
    )
    settles = response == "00" and reversal_ts is None
    return CardTxn(
        auth_id=uuid_from(rng),
        customer=customer,
        local_day=day,
        ts=ts,
        merchant=merchant,
        descriptor=descriptor,
        city=city,
        state=state,
        amount=authorized,
        billing=money(float(authorized) * fx),
        entry_mode="ECOM" if merchant.online else ENTRY_MODES(rng),
        response=response,
        refund=refund,
        reversal_ts=reversal_ts,
        settle_day=next_business_day(day + timedelta(days=SETTLEMENT_DELAY(rng)))
        if settles
        else None,
        cleared=final,
        fx=fx,
        force_post=settles and rng.random() < 0.003,
        clearing_id=f"CLR{day:%y%m%d}{sequence:08d}",
    )


def card_day(world: World, day: date) -> list[CardTxn]:
    """All debit card transactions of one local (New York) day. Cached: auth, clearing and core all need it."""

    def build() -> list[CardTxn]:
        config = world.config
        if day < config.history_start:
            return []
        rng = make_rng(config.seed, "cards", day)
        factor = (
            config.card_txns_per_day
            * WEEKDAY_FACTOR[day.weekday()]
            * MONTH_FACTOR[day.month - 1]
        )
        txns: list[CardTxn] = []
        for customer in world.customers:
            if (
                customer.card_from is None
                or customer.card_from > day
                or not customer.active_on(day)
            ):
                continue
            for _ in range(poisson(rng, factor * customer.spend)):
                txns.append(_txn(world, rng, customer, day, len(txns)))
        return txns

    return world.cached(("card-day", day), build, size=24)


def clearings_on(world: World, business_day: date) -> list[CardTxn]:
    """Transactions settling on this business day, oldest first."""

    def build() -> list[CardTxn]:
        found = []
        for back in range(CLEARING_LOOKBACK_DAYS, 0, -1):
            found += [
                t
                for t in card_day(world, business_day - timedelta(days=back))
                if t.settle_day == business_day
            ]
        return found

    return world.cached(("clearing", business_day), build, size=8)


def _auth_message(txn: CardTxn, reversal: bool, version: str) -> dict:
    ts = txn.reversal_ts if reversal else txn.ts
    kind = "REVERSAL" if reversal else ("REFUND" if txn.refund else "AUTH")
    merchant = {
        "name": txn.descriptor,
        "mcc": txn.merchant.mcc,
        "city": txn.city,
        "state": txn.state,
        "country": txn.merchant.country,
    }
    if version == "v1":
        return {
            "message_id": f"{txn.auth_id}-{'R' if reversal else 'A'}",
            "message_type": kind,
            "auth_id": txn.auth_id,
            "card_token": txn.customer.card_token,
            "pan_last4": txn.customer.pan_last4,
            "txn_ts": iso_utc(ts),
            "amount_minor": int(txn.amount * 100),
            "currency": txn.merchant.currency,
            "billing_amount_minor": int(txn.billing * 100),
            "billing_currency": "USD",
            "merchant": merchant,
            "entry_mode": txn.entry_mode,
            "response_code": txn.response,
            "approved": txn.response == "00",
        }
    return {
        "message_id": f"{txn.auth_id}-{'R' if reversal else 'A'}",
        "mti": "0400" if reversal else "0100",
        "processing_code": "200000" if txn.refund else "000000",
        "auth_id": txn.auth_id,
        "card_token": txn.customer.card_token,
        "pan_last4": txn.customer.pan_last4,
        "txn_ts_ms": epoch_millis(ts),
        "amount": {"value": f"{txn.amount:.2f}", "currency": txn.merchant.currency},
        "billing_amount": {"value": f"{txn.billing:.2f}", "currency": "USD"},
        "merchant": merchant,
        "pos_entry_mode": txn.entry_mode,
        "response_code": txn.response,
    }


def cards_files(world: World, day: date, version: str) -> list[OutputFile]:
    config = world.config
    files = []
    # Authorizations: a UTC day contains evening transactions of the previous local day and late replays.
    messages = []
    for back in range(4, -1, -1):
        for txn in card_day(world, day - timedelta(days=back)):
            events = [] if txn.force_post else [(txn.ts, False)]
            if txn.reversal_ts:
                events.append((txn.reversal_ts, True))
            for ts, reversal in events:
                delay = lateness(config, "cards-auth", f"{txn.auth_id}{reversal}")
                if ts.date() + timedelta(days=delay) == day:
                    messages.append(
                        (delay > 0, ts, _auth_message(txn, reversal, version))
                    )
    messages.sort(key=lambda item: item[:2])
    records = [message for *_, message in messages]
    corrupt = make_rng(config.seed, "chaos-corrupt", "cards", day)
    if version == "v1" and config.chaos.type_corruption_rate > 0:
        for record in records:
            if corrupt.random() < config.chaos.type_corruption_rate:
                record["billing_amount_minor"] = corrupt_amount(
                    Decimal(record["billing_amount_minor"]) / 100, corrupt
                )
    records = with_duplicates(
        records,
        config.chaos.duplicate_rate,
        make_rng(config.seed, "chaos-dup", "cards", day),
    )
    files.append(
        OutputFile(
            "cards", "authorization", day, f"auth_{day:%Y%m%d}.jsonl", "jsonl", records
        )
    )

    clearings = clearings_on(world, day) if day == next_business_day(day) else []
    if clearings:
        rows = []
        for txn in clearings:
            amount = f"{txn.cleared:.2f}"
            if corrupt.random() < config.chaos.type_corruption_rate:
                amount = us_amount(
                    txn.cleared
                )  # "1,234.56" - and yes, the CSV writer quotes it
            rows.append(
                [
                    txn.clearing_id,
                    "" if txn.force_post else txn.auth_id,
                    txn.customer.card_token,
                    txn.customer.pan_last4,
                    f"{txn.local_day:%m/%d/%Y}",
                    day.isoformat(),
                    "REFUND" if txn.refund else "PURCHASE",
                    amount,
                    f"{money(float(txn.cleared) / txn.fx):.2f}",
                    txn.merchant.currency,
                    txn.merchant.mcc,
                    txn.descriptor,
                    txn.city,
                    txn.state,
                    txn.merchant.country,
                    f"{txn.cleared * Decimal('0.0005') + Decimal('0.21'):.4f}",
                ]
            )
        rows = with_duplicates(
            rows,
            config.chaos.duplicate_rate / 2,
            make_rng(config.seed, "chaos-dup", "clearing", day),
        )
        files.append(
            OutputFile(
                "cards",
                "clearing",
                day,
                f"clearing_{day:%Y%m%d}.csv",
                "csv",
                rows,
                csv_format=CsvFormat(columns=CLEARING_COLUMNS),
            )
        )
    return files
