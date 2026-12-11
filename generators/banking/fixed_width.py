"""Mainframe fixed-width records: layouts, zoned decimals with overpunch signs, CYYDDD dates, copybooks.

Every layout is defined once here; the same definition renders the data records and the COBOL copybook
(generators/banking/copybooks/*.cpy) that a real core banking team would hand over with the files.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

# Overpunch: the sign of a zoned decimal is hidden in its LAST character.
# +0..+9 -> { A B C D E F G H I      -0..-9 -> } J K L M N O P Q R
_POSITIVE = "{ABCDEFGHI"
_NEGATIVE = "}JKLMNOPQR"


@dataclass(frozen=True)
class Field:
    name: str  # COBOL name, e.g. ACCT-NO
    pic: str  # COBOL picture, e.g. X(12), 9(8), S9(11)V99
    width: int
    kind: str = "text"  # text | number | signed | date8 | cyyddd
    scale: int = 0  # implied decimal places (the V in the picture)


def zoned(
    value: Decimal | int | None, width: int, scale: int = 0, signed: bool = False
) -> str:
    """Decimal('-12.34'), width 13, scale 2 -> '000000000123M' (signed) or '0000000001234' (unsigned)."""
    if value is None:
        return "0" * width
    units = int((abs(Decimal(value)) * (10**scale)).to_integral_value())
    digits = f"{units:0{width}d}"[-width:]
    if not signed:
        return digits
    table = _NEGATIVE if Decimal(value) < 0 else _POSITIVE
    return digits[:-1] + table[int(digits[-1])]


def cyyddd(day: date | None) -> str:
    """2025-02-01 -> '1025032': century flag (0 = 19xx, 1 = 20xx), year in century, day of year."""
    if day is None:
        return "0000000"
    return (
        f"{(day.year - 1900) // 100}{day.year % 100:02d}{day.timetuple().tm_yday:03d}"
    )


def render(layout: tuple[Field, ...], record: dict) -> str:
    parts = []
    for field in layout:
        value = record.get(field.name)
        if field.kind == "text":
            parts.append(
                f"{'' if value is None else value:<{field.width}}"[: field.width]
            )
        elif field.kind == "number":
            parts.append(
                value
                if isinstance(value, str)
                else zoned(value, field.width, field.scale)
            )
        elif field.kind == "signed":
            parts.append(
                value
                if isinstance(value, str)
                else zoned(value, field.width, field.scale, signed=True)
            )
        elif field.kind == "date8":
            parts.append("00000000" if value is None else f"{value:%Y%m%d}")
        elif field.kind == "cyyddd":
            parts.append(cyyddd(value))
        else:
            raise ValueError(field.kind)
    return "".join(parts)


def record_length(layout: tuple[Field, ...]) -> int:
    return sum(field.width for field in layout)


def copybook(record_name: str, layout: tuple[Field, ...], comment: str) -> str:
    lines = [f"      * {line}" for line in comment.splitlines()]
    lines.append(f"       01  {record_name}.")
    position = 1
    for field in layout:
        lines.append(
            f"           05  {field.name:<22} PIC {field.pic + '.':<15} *> pos {position}-{position + field.width - 1}"
        )
        position += field.width
    return "\n".join(lines) + "\n"


def _f(name: str, pic: str, kind: str = "text") -> Field:
    """Width and scale are read from the picture, so a layout cannot disagree with its copybook."""
    body = pic.lstrip("S")
    integer, _, decimals = body.partition("V")

    def count(part: str) -> int:
        if not part:
            return 0
        if "(" in part:
            return int(part[part.index("(") + 1 : part.index(")")]) + len(
                part[part.index(")") + 1 :]
            )
        return len(part)

    return Field(name, pic, count(integer) + count(decimals), kind, count(decimals))


CUSTOMER = (
    _f("REC-TYPE", "X(1)"),
    _f("ACTION-CODE", "X(1)"),
    _f("CUST-ID", "X(10)"),
    _f("CUST-TYPE", "X(1)"),
    _f("LAST-NAME", "X(30)"),
    _f("FIRST-NAME", "X(20)"),
    _f("COMPANY-NAME", "X(40)"),
    _f("BIRTH-DATE", "9(8)", "date8"),
    _f("TAX-ID-MASKED", "X(11)"),
    _f("CITY", "X(25)"),
    _f("STATE", "X(2)"),
    _f("ZIP", "X(5)"),
    _f("PHONE", "X(10)"),
    _f("EMAIL", "X(50)"),
    _f("CUSTOMER-SINCE", "9(8)", "date8"),
    _f("BRANCH", "X(4)"),
    _f("STATUS", "X(1)"),
)
ACCOUNT = (
    _f("REC-TYPE", "X(1)"),
    _f("ACTION-CODE", "X(1)"),
    _f("ACCT-NO", "X(12)"),
    _f("CUST-ID", "X(10)"),
    _f("PRODUCT", "X(3)"),
    _f("OPEN-DATE", "9(7)", "cyyddd"),
    _f("CLOSE-DATE", "9(7)", "cyyddd"),
    _f("STATUS", "X(1)"),
    _f("INT-RATE", "9V9(4)", "number"),
    _f("OD-LIMIT", "9(7)V99", "number"),
    _f("OPEN-BAL", "S9(11)V99", "signed"),
    _f("CURRENCY", "X(3)"),
    _f("BRANCH", "X(4)"),
)
_POSTING_HEAD = (
    _f("REC-TYPE", "X(1)"),
    _f("ACCT-NO", "X(12)"),
    _f("POST-DATE", "9(8)", "date8"),
    _f("VALUE-DATE", "9(8)", "date8"),
    _f("TXN-CODE", "X(4)"),
)
_POSTING_TAIL = (
    _f("DESCRIPTION", "X(30)"),
    _f("REFERENCE", "X(36)"),
    _f("CHANNEL", "X(3)"),
    _f("SEQ-NO", "9(9)", "number"),
)
POSTING = {
    # v1: unsigned amount + D/C indicator
    "v1": _POSTING_HEAD
    + (_f("DR-CR", "X(1)"), _f("AMOUNT", "9(11)V99", "number"))
    + _POSTING_TAIL,
    # v2: the indicator is gone, the sign moves into the amount (overpunch, negative = debit)
    "v2": _POSTING_HEAD + (_f("AMOUNT", "S9(11)V99", "signed"),) + _POSTING_TAIL,
}
HEADER = (
    _f("REC-TYPE", "X(1)"),
    _f("FILE-ID", "X(8)"),
    _f("BUSINESS-DATE", "9(8)", "date8"),
    _f("EXTRACT-TYPE", "X(1)"),
    _f("CREATED-TS", "9(14)", "number"),
)
TRAILER = (_f("REC-TYPE", "X(1)"), _f("RECORD-COUNT", "9(9)", "number"))
POSTING_TRAILER = TRAILER + (
    _f("TOTAL-DEBITS", "9(13)V99", "number"),
    _f("TOTAL-CREDITS", "9(13)V99", "number"),
)


def pad(line: str, length: int) -> str:
    """Header and trailer records are padded to the data record length: every line has the same width."""
    return f"{line:<{length}}"
