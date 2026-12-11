"""Core banking mainframe extracts: fixed-width text, one file per table per BUSINESS day.

customer / account: a FULL snapshot on the first business day of the month, a DELTA (action code
    A = added, C = changed, D = closed) on the other business days. The header says which one it is.
posting: every ledger entry posted that business day. Weekend card activity, ATM withdrawals and bills
    are posted on the next business day (value date != posting date). Payroll is moved BEFORE a holiday.
    Balances are not exported: balance = OPEN-BAL (as of go-live) + all postings since.

Every file: an H(eader) record, D(ata) records, a T(railer) record with the record count
(postings: also debit and credit control totals). Names are ASCII only - the mainframe strips accents.
v2: the D/C indicator disappears and the posting amount becomes signed (overpunch, negative = debit).
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

from ..core.calendar import is_business_day, previous_business_day
from ..core.rng import make_rng
from ..core.writers import LinesFormat, OutputFile
from . import fixed_width as fw
from .cards import clearings_on
from .payments import returns_on, wires_on
from .world import (
    ZERO,
    Customer,
    World,
    ascii_only,
    bill_amount,
    bills_due,
    customer_state,
    is_pay_day,
    lognormal_money,
    money,
    savings_rate_on,
    scheduled_days_collected_on,
)

MONTHLY_FEE = {"P": Decimal("12.00"), "B": Decimal("25.00")}
BATCH_TIMES = {"customer": "011500", "account": "012500", "posting": "020500"}


def _is_full_day(world: World, day: date) -> bool:
    return (
        day == world.first_core_day() or previous_business_day(day).month != day.month
    )


def _file(
    world: World,
    table: str,
    day: date,
    file_id: str,
    extract: str,
    layout: tuple,
    rows: list[str],
    trailer: str,
) -> OutputFile:
    length = fw.record_length(layout)
    # The nightly batch writes the extracts in the small hours of the next calendar day.
    created = int(f"{day + timedelta(days=1):%Y%m%d}" + BATCH_TIMES[table])
    header = fw.pad(
        fw.render(
            fw.HEADER,
            {
                "REC-TYPE": "H",
                "FILE-ID": file_id,
                "BUSINESS-DATE": day,
                "EXTRACT-TYPE": extract,
                "CREATED-TS": created,
            },
        ),
        length,
    )
    lines = [header, *rows, fw.pad(trailer, length)]
    return OutputFile(
        "core",
        table,
        day,
        f"{file_id}.D{day:%y%m%d}.dat",
        "lines",
        lines,
        lines_format=LinesFormat(encoding="ascii"),
    )


def _corrupt(world: World, line: str, layout: tuple, field_name: str, rng) -> str:
    """Daily runs only: a numeric field arrives as spaces (an uninitialised COBOL field)."""
    if rng.random() >= world.config.chaos.type_corruption_rate:
        return line
    start = 0
    for field in layout:
        if field.name == field_name:
            return line[:start] + " " * field.width + line[start + field.width :]
        start += field.width
    return line


def _customer_row(world: World, customer: Customer, day: date, action: str) -> str:
    state = customer_state(world.config, customer, day)
    return fw.render(
        fw.CUSTOMER,
        {
            "REC-TYPE": "D",
            "ACTION-CODE": action,
            "CUST-ID": customer.cust_id,
            "CUST-TYPE": customer.kind,
            "LAST-NAME": ""
            if customer.kind == "B"
            else ascii_only(state["last_name"]).upper(),
            "FIRST-NAME": ""
            if customer.kind == "B"
            else ascii_only(customer.first_name).upper(),
            "COMPANY-NAME": customer.company.upper(),
            "BIRTH-DATE": customer.dob,
            "TAX-ID-MASKED": customer.tax_id
            if customer.kind == "B"
            else f"XXX-XX-{customer.tax_id[-4:]}",
            "CITY": state["city"].name.upper(),
            "STATE": state["city"].state,
            "ZIP": state["zip_code"],
            "PHONE": state["phone"],
            "EMAIL": state["email"],
            "CUSTOMER-SINCE": customer.since,
            "BRANCH": customer.branch,
            "STATUS": "C" if action == "D" else "A",
        },
    )


def customer_file(world: World, day: date) -> OutputFile:
    full = _is_full_day(world, day)
    window = set(scheduled_days_collected_on(day))
    rows = []
    if full:
        rows = [
            _customer_row(world, c, day, "A")
            for c in world.customers
            if c.active_on(day)
        ]
    else:
        changed = {c.index for d in window for c in world.changes_by_day.get(d, ())}
        for customer in world.customers:
            if customer.since in window:
                rows.append(_customer_row(world, customer, day, "A"))
            elif customer.closed in window:
                rows.append(_customer_row(world, customer, day, "D"))
            elif customer.index in changed and customer.active_on(day):
                rows.append(_customer_row(world, customer, day, "C"))
    trailer = fw.render(fw.TRAILER, {"REC-TYPE": "T", "RECORD-COUNT": len(rows)})
    return _file(
        world,
        "customer",
        day,
        "CUSTMAST",
        "F" if full else "D",
        fw.CUSTOMER,
        rows,
        trailer,
    )


def _accounts(customer: Customer) -> list[tuple[str, str, date, Decimal]]:
    accounts = [
        (
            customer.chk_no,
            "DDA" if customer.kind == "P" else "BUS",
            customer.since,
            customer.opening_chk,
        )
    ]
    if customer.sav_no:
        accounts.append(
            (customer.sav_no, "SAV", customer.sav_opened, customer.opening_sav)
        )
    return accounts


def account_file(world: World, day: date, rng) -> OutputFile:
    full = _is_full_day(world, day)
    window = set(scheduled_days_collected_on(day))
    rate_changed = savings_rate_on(day) != savings_rate_on(
        min(window) - timedelta(days=1)
    )
    rows = []
    for customer in world.customers:
        for number, product, opened, opening in _accounts(customer):
            closed_by_now = customer.closed is not None and customer.closed <= day
            if opened > day or (
                closed_by_now and (full or customer.closed not in window)
            ):
                continue
            if full:
                action = "A"
            elif opened in window:
                action = "A"
            elif customer.closed in window:
                action = "D"
            elif product == "SAV" and rate_changed:
                action = "C"
            else:
                continue
            line = fw.render(
                fw.ACCOUNT,
                {
                    "REC-TYPE": "D",
                    "ACTION-CODE": action,
                    "ACCT-NO": number,
                    "CUST-ID": customer.cust_id,
                    "PRODUCT": product,
                    "OPEN-DATE": opened,
                    "CLOSE-DATE": customer.closed if action == "D" else None,
                    "STATUS": "C" if action == "D" else "O",
                    "INT-RATE": savings_rate_on(day) if product == "SAV" else ZERO,
                    "OD-LIMIT": customer.overdraft_limit if product != "SAV" else ZERO,
                    "OPEN-BAL": opening,
                    "CURRENCY": "USD",
                    "BRANCH": customer.branch,
                },
            )
            rows.append(_corrupt(world, line, fw.ACCOUNT, "OD-LIMIT", rng))
    trailer = fw.render(fw.TRAILER, {"REC-TYPE": "T", "RECORD-COUNT": len(rows)})
    return _file(
        world,
        "account",
        day,
        "ACCTMAST",
        "F" if full else "D",
        fw.ACCOUNT,
        rows,
        trailer,
    )


def _postings_for(
    world: World,
    customer: Customer,
    day: date,
    window: list[date],
    cards: dict,
    wires: dict,
    returns: dict,
) -> list[tuple]:
    """(account, value_date, txn_code, debit?, amount, description, reference, channel) for one customer."""
    config = world.config
    out = []
    chk, sav = customer.chk_no, customer.sav_no
    sav_active = sav and customer.sav_opened <= day
    rng = make_rng(config.seed, "postings", customer.index, day)
    if customer.since in window:
        out.append(
            (
                chk,
                customer.since,
                "1002",
                False,
                lognormal_money(rng, 800 if customer.kind == "P" else 15_000, 0.8),
                "OPENING DEPOSIT",
                f"BRN{customer.since:%y%m%d}{customer.index:07d}",
                "BRN",
            )
        )
    if (
        sav_active
        and customer.sav_opened in window
        and customer.sav_opened > config.history_start
    ):
        out.append(
            (
                sav,
                customer.sav_opened,
                "1002",
                False,
                lognormal_money(rng, 2_500, 0.9),
                "OPENING DEPOSIT",
                f"BRN{customer.sav_opened:%y%m%d}{customer.index:07d}S",
                "BRN",
            )
        )
    if is_pay_day(customer, day):
        pay = (
            customer.net_pay
            if customer.kind == "B"
            else money(float(customer.net_pay) * rng.uniform(0.97, 1.03))
        )
        reference = f"ACH{day:%y%m%d}{customer.index:07d}P"
        if customer.kind == "P":
            out.append(
                (chk, day, "1001", False, pay, "PAYROLL DIRECT DEP", reference, "ACH")
            )
            if sav_active and customer.index % 3 == 0:
                transfer = money(float(pay) * 0.1)
                out.append(
                    (
                        chk,
                        day,
                        "2004",
                        True,
                        transfer,
                        "TRANSFER TO SAVINGS",
                        reference + "T",
                        "INT",
                    )
                )
                out.append(
                    (
                        sav,
                        day,
                        "1003",
                        False,
                        transfer,
                        "TRANSFER FROM CHECKING",
                        reference + "T",
                        "INT",
                    )
                )
        else:
            out.append(
                (chk, day, "2007", True, pay, "PAYROLL SVC BATCH", reference, "ACH")
            )
    for bill, due in bills_due(customer, day):
        out.append(
            (
                chk,
                due,
                "2003",
                True,
                bill_amount(config, customer, bill, due),
                f"ACH DEBIT {bill.payee}",
                f"ACH{due:%y%m%d}{customer.index:07d}{bill.day_of_month:02d}",
                "ACH",
            )
        )
    for calendar_day in window:
        if calendar_day < customer.since:
            continue
        day_rng = make_rng(config.seed, "branch-activity", customer.index, calendar_day)
        if customer.kind == "P" and day_rng.random() < 0.07:
            out.append(
                (
                    chk,
                    calendar_day,
                    "2002",
                    True,
                    Decimal(20 * day_rng.randrange(1, 16)),
                    "ATM WITHDRAWAL",
                    f"ATM{calendar_day:%y%m%d}{customer.index:07d}",
                    "ATM",
                )
            )
        if customer.kind == "B":
            out.append(
                (
                    chk,
                    calendar_day,
                    "1008",
                    False,
                    lognormal_money(day_rng, float(customer.revenue), 0.5),
                    "CARD SETTLEMENT DEPOSIT",
                    f"MRC{calendar_day:%y%m%d}{customer.index:07d}",
                    "ACH",
                )
            )
    for txn in cards.get(customer.card_token, ()):
        out.append(
            (
                chk,
                txn.local_day,
                "1007" if txn.refund else "2001",
                not txn.refund,
                txn.cleared,
                txn.descriptor,
                txn.clearing_id,
                "CRD",
            )
        )
    for wire in wires.get(customer.index, ()):
        out.append(
            (
                chk,
                day,
                "2006" if wire.outgoing else "1005",
                wire.outgoing,
                wire.amount,
                f"WIRE {'TO' if wire.outgoing else 'FROM'} {wire.counterparty}",
                wire.e2e_id,
                "WIR",
            )
        )
    for wire in returns.get(customer.index, ()):
        out.append(
            (
                chk,
                day,
                "1006",
                False,
                wire.amount,
                f"WIRE RETURN {wire.return_reason}",
                wire.e2e_id,
                "WIR",
            )
        )
    if previous_business_day(day).month != day.month and customer.index % 10 < 3:
        out.append(
            (
                chk,
                day,
                "2005",
                True,
                MONTHLY_FEE[customer.kind],
                "MONTHLY MAINTENANCE FEE",
                f"FEE{day:%y%m}{customer.index:07d}",
                "FEE",
            )
        )
    next_day = day + timedelta(days=1)
    while not is_business_day(next_day):
        next_day += timedelta(days=1)
    if sav_active and next_day.month != day.month:
        base = customer.opening_sav if customer.opening_sav > 0 else Decimal(2_500)
        out.append(
            (
                sav,
                day,
                "1004",
                False,
                money(float(base * savings_rate_on(day)) / 12),
                "INTEREST CREDIT",
                f"INT{day:%y%m}{customer.index:07d}",
                "INT",
            )
        )
    return out


def posting_file(world: World, day: date, version: str, rng) -> OutputFile:
    window = scheduled_days_collected_on(day)
    cards: dict[str, list] = {}
    for txn in clearings_on(world, day):
        cards.setdefault(txn.customer.card_token, []).append(txn)
    wires: dict[int, list] = {}
    for wire in wires_on(world, day):
        wires.setdefault(wire.customer.index, []).append(wire)
    returns: dict[int, list] = {}
    for wire in returns_on(world, day):
        returns.setdefault(wire.customer.index, []).append(wire)
    layout = fw.POSTING[version]
    rows, debits, credits = [], ZERO, ZERO
    for customer in world.customers:
        if customer.since > day or (customer.closed and customer.closed < min(window)):
            continue
        postings = _postings_for(world, customer, day, window, cards, wires, returns)
        for (
            account,
            value_date,
            code,
            debit,
            amount,
            description,
            reference,
            channel,
        ) in sorted(postings, key=lambda p: p[0]):
            if debit:
                debits += amount
            else:
                credits += amount
            record = {
                "REC-TYPE": "D",
                "ACCT-NO": account,
                "POST-DATE": day,
                "VALUE-DATE": value_date,
                "TXN-CODE": code,
                "DESCRIPTION": ascii_only(description).upper(),
                "REFERENCE": reference,
                "CHANNEL": channel,
                "SEQ-NO": len(rows) + 1,
            }
            if version == "v1":
                record.update({"DR-CR": "D" if debit else "C", "AMOUNT": amount})
            else:
                record["AMOUNT"] = -amount if debit else amount
            rows.append(
                _corrupt(world, fw.render(layout, record), layout, "AMOUNT", rng)
            )
    trailer = fw.render(
        fw.POSTING_TRAILER,
        {
            "REC-TYPE": "T",
            "RECORD-COUNT": len(rows),
            "TOTAL-DEBITS": debits,
            "TOTAL-CREDITS": credits,
        },
    )
    return _file(world, "posting", day, "POSTTRAN", "D", layout, rows, trailer)


def core_files(world: World, day: date, version: str) -> list[OutputFile]:
    """Nothing on weekends and Federal Reserve holidays - the batch does not run."""
    if not is_business_day(day) or day < world.first_core_day():
        return []
    rng = make_rng(world.config.seed, "chaos-corrupt", "core", day)
    return [
        customer_file(world, day),
        account_file(world, day, rng),
        posting_file(world, day, version, rng),
    ]
