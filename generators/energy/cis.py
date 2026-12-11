"""Customer information & billing system (CIS).

service_point (Parquet, FULL snapshot every calendar day): who lives where, which meter is installed, which
    rate. Move-ins change the account, meter swaps change the meter id - history (SCD2) has to be rebuilt by
    comparing consecutive snapshots.
bill (JSON Lines, business days): bill cycle n is billed on the n-th business day of the month, for the
    usage since the previous cycle date. Amounts come from the same interval reads as MDM, so they reconcile.
    Tiered residential energy price, time-of-use peak/off-peak, demand charges (max 15-minute kW) for
    businesses, solar export credits. Prices change every January 1st (rate case).
v2: rate classes get tariff codes (RES -> R1, RES-TOU -> R2, SMB -> G1, C&I -> G3), new column net_metering.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal

from ..core.calendar import is_business_day
from ..core.writers import OutputFile
from .world import ServicePoint, World, day_intervals

CENT = Decimal("0.01")
RATE = Decimal("0.0001")
TARIFF_CODES = {"RES": "R1", "RES-TOU": "R2", "SMB": "G1", "C&I": "G3"}
ENERGY_RATE = {
    2024: Decimal("0.2510"),
    2025: Decimal("0.2650"),
    2026: Decimal("0.2810"),
    2027: Decimal("0.2920"),
}
BUSINESS_ENERGY_RATE = {
    2024: Decimal("0.1950"),
    2025: Decimal("0.2050"),
    2026: Decimal("0.2170"),
    2027: Decimal("0.2240"),
}
DELIVERY_RATE = Decimal("0.0850")
CUSTOMER_CHARGE = {
    "RES": Decimal("9.50"),
    "RES-TOU": Decimal("9.50"),
    "SMB": Decimal("24.00"),
    "C&I": Decimal("180.00"),
}
DEMAND_RATE = {"SMB": Decimal("11.50"), "C&I": Decimal("14.00")}
TIER_LIMIT_KWH = Decimal(600)
SCHEMA = {
    "v1": (
        ("service_point_id", "string"),
        ("premise_id", "string"),
        ("meter_id", "string"),
        ("account_id", "string"),
        ("customer_name", "string"),
        ("rate_class", "string"),
        ("street", "string"),
        ("city", "string"),
        ("state", "string"),
        ("zip", "string"),
        ("feeder_id", "string"),
        ("solar_kw", "decimal(5,1)"),
        ("bill_cycle", "int8"),
        ("snapshot_date", "date"),
    ),
}
SCHEMA["v2"] = SCHEMA["v1"][:-1] + (("net_metering", "bool"), ("snapshot_date", "date"))


def _cents(value: Decimal) -> Decimal:
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


def business_days_of_month(day: date) -> list[date]:
    first = day.replace(day=1)
    days = [
        first + timedelta(days=n)
        for n in range(31)
        if (first + timedelta(days=n)).month == first.month
    ]
    return [d for d in days if is_business_day(d)]


def cycle_date(year: int, month: int, cycle: int) -> date:
    days = business_days_of_month(date(year, month, 1))
    return days[min(cycle, len(days)) - 1]


def _snapshot(world: World, day: date, version: str) -> OutputFile:
    rows = []
    for sp in world.service_points:
        account, name = sp.occupant_on(day)
        row = {
            "service_point_id": sp.sp_id,
            "premise_id": sp.premise_id,
            "meter_id": sp.meter_on(day),
            "account_id": account,
            "customer_name": name,
            "rate_class": sp.rate_class
            if version == "v1"
            else TARIFF_CODES[sp.rate_class],
            "street": sp.street,
            "city": sp.city.name.upper(),
            "state": sp.city.state,
            "zip": sp.zip_code,
            "feeder_id": f"FDR{sp.feeder:03d}",
            "solar_kw": Decimal(str(sp.solar_kw)),
            "bill_cycle": sp.bill_cycle,
            "snapshot_date": day,
        }
        if version == "v2":
            row["net_metering"] = sp.solar_kw > 0
        rows.append(row)
    return OutputFile(
        "cis",
        "service_point",
        day,
        f"service_point_{day:%Y%m%d}.parquet",
        "parquet",
        rows,
        schema=SCHEMA[version],
    )


def _bill(world: World, sp: ServicePoint, start: date, end: date, issued: date) -> dict:
    delivered = received = peak = Decimal(0)
    max_kw = 0.0
    meters = []
    day = start
    while day <= end:
        reads = world.meter_day(sp, day)
        meter = sp.meter_on(day)
        if meter not in meters:
            meters.append(meter)
        weekday = day.weekday() < 5
        for (_, hour), value in zip(day_intervals(day), reads.delivered):
            delivered += Decimal(f"{value:.3f}")
            if weekday and 12 <= hour < 20:
                peak += Decimal(f"{value:.3f}")
            max_kw = max(max_kw, value * 4)
        if reads.received is not None:
            received += sum(Decimal(f"{v:.3f}") for v in reads.received)
        day += timedelta(days=1)
    year = end.year
    lines = [
        (
            "CUSTOMER",
            "Customer charge",
            Decimal(1),
            "MONTH",
            CUSTOMER_CHARGE[sp.rate_class],
        )
    ]
    if sp.rate_class == "RES":
        rate = ENERGY_RATE[year]
        first = min(delivered, TIER_LIMIT_KWH)
        lines.append(("ENERGY_T1", "Energy, first 600 kWh", first, "KWH", rate))
        if delivered > TIER_LIMIT_KWH:
            lines.append(
                (
                    "ENERGY_T2",
                    "Energy, above 600 kWh",
                    delivered - TIER_LIMIT_KWH,
                    "KWH",
                    (rate * Decimal("1.08")).quantize(RATE),
                )
            )
    elif sp.rate_class == "RES-TOU":
        rate = ENERGY_RATE[year]
        lines.append(
            (
                "ENERGY_PEAK",
                "Energy, peak (weekdays 12-20)",
                peak,
                "KWH",
                (rate * Decimal("1.6")).quantize(RATE),
            )
        )
        lines.append(
            (
                "ENERGY_OFFPEAK",
                "Energy, off-peak",
                delivered - peak,
                "KWH",
                (rate * Decimal("0.75")).quantize(RATE),
            )
        )
    else:
        rate = BUSINESS_ENERGY_RATE[year]
        lines.append(("ENERGY", "Energy", delivered, "KWH", rate))
        lines.append(
            (
                "DEMAND",
                "Demand, maximum 15-minute kW",
                Decimal(f"{max_kw:.2f}"),
                "KW",
                DEMAND_RATE[sp.rate_class],
            )
        )
    lines.append(("DELIVERY", "Distribution", delivered, "KWH", DELIVERY_RATE))
    if received:
        lines.append(
            ("SOLAR_CREDIT", "Net metering credit", received, "KWH", -ENERGY_RATE[year])
        )
    bill_lines = [
        {
            "code": code,
            "description": text,
            "quantity": quantity,
            "unit": unit,
            "rate": rate,
            "amount": _cents(quantity * rate),
        }
        for code, text, quantity, unit, rate in lines
    ]
    account, name = sp.occupant_on(end)
    return {
        "bill_id": f"B{issued:%y%m%d}{sp.index:07d}",
        "account_id": account,
        "customer_name": name,
        "service_point_id": sp.sp_id,
        "meter_ids": meters,
        "rate_class": sp.rate_class,
        "bill_cycle": sp.bill_cycle,
        "period_start": start.isoformat(),
        "period_end": end.isoformat(),
        "issue_date": issued.isoformat(),
        "due_date": (issued + timedelta(days=21)).isoformat(),
        "usage": {
            "kwh_delivered": delivered,
            "kwh_received": received,
            "peak_kwh": peak,
            "max_demand_kw": Decimal(f"{max_kw:.2f}"),
            "days": (end - start).days + 1,
        },
        "lines": bill_lines,
        "total_amount": sum((line["amount"] for line in bill_lines), Decimal(0)),
        "currency": "USD",
    }


def cis_files(world: World, day: date, version: str) -> list[OutputFile]:
    if day < world.config.history_start:
        return []
    files = [_snapshot(world, day, version)]
    if is_business_day(day):
        cycles = [n for n in range(1, 21) if cycle_date(day.year, day.month, n) == day]
        if cycles:
            previous_month = day.replace(day=1) - timedelta(days=1)
            bills = []
            for sp in world.service_points:
                if sp.bill_cycle in cycles:
                    start = cycle_date(
                        previous_month.year, previous_month.month, sp.bill_cycle
                    )
                    bills.append(_bill(world, sp, start, day - timedelta(days=1), day))
            files.append(
                OutputFile(
                    "cis", "bill", day, f"bills_{day:%Y%m%d}.jsonl", "jsonl", bills
                )
            )
    return files
