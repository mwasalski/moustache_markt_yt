"""Billing system: subscriber snapshot and invoices.

subscriber (Parquet, FULL snapshot every day): every active line. Watch the MSISDN: a recycled number belongs
    to a NEW subscriber_id - joining CDRs to customers by phone number alone mixes two people.
invoice (CSV, on bill cycle days 1, 8, 15 and 22): one row per invoice LINE, the invoice header repeated on
    every row (a flattened export). Usage is rated from the same events as the CDRs, roaming day passes
    from the days a subscriber spent abroad. Partial months are prorated.
v2: plan codes renamed (BASIC-5 -> PLAN_BASIC_5GB, ...).
"""

from __future__ import annotations

import math
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal

from ..core.writers import CsvFormat, OutputFile
from .events import usage_totals
from .world import Line, World

CENT = Decimal("0.01")
V2_PLAN_CODES = {
    "BASIC-5": "PLAN_BASIC_5GB",
    "UNL": "PLAN_UNLIMITED",
    "UNL-5G": "PLAN_UNLIMITED_PLUS",
    "PRE-15": "PLAN_PREPAID_15",
}
SALES_TAX = {
    "MA": Decimal("0.0625"),
    "CT": Decimal("0.0635"),
    "RI": Decimal("0.07"),
    "NH": Decimal("0"),
    "ME": Decimal("0.055"),
    "VT": Decimal("0.06"),
}
USF_RATE = Decimal("0.034")
E911_FEE = Decimal("1.00")
DAY_PASS = Decimal("12.00")
OVERAGE_PER_GB = Decimal("10.00")
SNAPSHOT_SCHEMA = (
    ("subscriber_id", "string"),
    ("account_id", "string"),
    ("msisdn", "string"),
    ("imsi", "string"),
    ("iccid", "string"),
    ("customer_name", "string"),
    ("plan_code", "string"),
    ("plan_name", "string"),
    ("monthly_fee", "decimal(7,2)"),
    ("device", "string"),
    ("city", "string"),
    ("state", "string"),
    ("activation_date", "date"),
    ("bill_cycle_day", "int8"),
    ("snapshot_date", "date"),
)
INVOICE_COLUMNS = (
    "invoice_no",
    "account_id",
    "subscriber_id",
    "msisdn",
    "period_start",
    "period_end",
    "invoice_date",
    "line_no",
    "charge_type",
    "description",
    "quantity",
    "unit",
    "amount",
    "invoice_total",
)


def _cents(value: Decimal) -> Decimal:
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


def _plan_code(line: Line, version: str) -> str:
    return line.plan.code if version == "v1" else V2_PLAN_CODES[line.plan.code]


def _snapshot(world: World, day: date, version: str) -> OutputFile:
    rows = [
        {
            "subscriber_id": l.subscriber_id,
            "account_id": l.account_id,
            "msisdn": l.msisdn,
            "imsi": l.imsi,
            "iccid": l.iccid,
            "customer_name": l.customer_name,
            "plan_code": _plan_code(l, version),
            "plan_name": l.plan.name,
            "monthly_fee": Decimal(l.plan.fee),
            "device": l.device,
            "city": l.city.name.upper(),
            "state": l.city.state,
            "activation_date": l.activated,
            "bill_cycle_day": l.bill_cycle_day,
            "snapshot_date": day,
        }
        for l in world.lines
        if l.active_on(day)
    ]
    return OutputFile(
        "billing",
        "subscriber",
        day,
        f"subscriber_{day:%Y%m%d}.parquet",
        "parquet",
        rows,
        schema=SNAPSHOT_SCHEMA,
    )


def _previous_cycle(day: date) -> date:
    first = day.replace(day=1) - timedelta(days=1)
    return first.replace(day=day.day)


def _invoice(
    world: World, line: Line, start: date, end: date, issued: date, version: str
) -> list[list]:
    active_days = sum(
        1
        for n in range((end - start).days + 1)
        if line.active_on(start + timedelta(days=n))
    )
    period_days = (end - start).days + 1
    seconds = sms = data = 0
    abroad = 0
    for n in range(period_days):
        day = start + timedelta(days=n)
        used = usage_totals(world, day).get(line.index)
        if used:
            seconds, sms, data = seconds + used[0], sms + used[1], data + used[2]
        abroad += line.active_on(day) and line.abroad_on(day) is not None
    fee = _cents(Decimal(line.plan.fee) * active_days / period_days)
    charges = [
        (
            "PLAN",
            f"{line.plan.name}" + (" (prorated)" if active_days < period_days else ""),
            Decimal(active_days),
            "DAY",
            fee,
        )
    ]
    gigabytes = Decimal(data) / Decimal(10**9)
    if line.plan.data_gb is not None and gigabytes > line.plan.data_gb:
        over = math.ceil(gigabytes - line.plan.data_gb)
        charges.append(
            (
                "DATA_OVERAGE",
                f"Data over {line.plan.data_gb} GB",
                Decimal(over),
                "GB",
                OVERAGE_PER_GB * over,
            )
        )
    if abroad:
        charges.append(
            (
                "ROAMING",
                "International Day Pass",
                Decimal(abroad),
                "DAY",
                DAY_PASS * abroad,
            )
        )
    charges.append(
        (
            "USAGE_INFO",
            f"Calls {seconds // 60} min, SMS {sms}, data {gigabytes:.3f} GB",
            Decimal(0),
            "",
            Decimal(0),
        )
    )
    taxable = sum(c[4] for c in charges)
    charges.append(
        (
            "FEDERAL_USF",
            "Federal Universal Service Fund",
            Decimal(1),
            "",
            _cents(taxable * USF_RATE),
        )
    )
    charges.append(("E911", "State 911 fee", Decimal(1), "", E911_FEE))
    charges.append(
        (
            "SALES_TAX",
            f"{line.city.state} sales tax",
            Decimal(1),
            "",
            _cents(taxable * SALES_TAX[line.city.state]),
        )
    )
    total = sum(c[4] for c in charges)
    invoice_no = f"INV{issued:%y%m%d}{line.index:08d}"
    return [
        [
            invoice_no,
            line.account_id,
            line.subscriber_id,
            line.msisdn,
            start.isoformat(),
            end.isoformat(),
            issued.isoformat(),
            number,
            code,
            text,
            f"{quantity}",
            unit,
            f"{amount:.2f}",
            f"{total:.2f}",
        ]
        for number, (code, text, quantity, unit, amount) in enumerate(charges, start=1)
    ]


def billing_files(world: World, day: date, version: str) -> list[OutputFile]:
    if day < world.config.history_start:
        return []
    files = [_snapshot(world, day, version)]
    if day.day in (1, 8, 15, 22):
        start, end = _previous_cycle(day), day - timedelta(days=1)
        rows = []
        for line in world.lines:
            if (
                line.bill_cycle_day == day.day
                and line.activated <= end
                and (line.deactivated is None or line.deactivated > start)
            ):
                rows += _invoice(world, line, start, end, day, version)
        files.append(
            OutputFile(
                "billing",
                "invoice",
                day,
                f"invoices_{day:%Y%m%d}.csv",
                "csv",
                rows,
                csv_format=CsvFormat(columns=INVOICE_COLUMNS),
            )
        )
    return files
