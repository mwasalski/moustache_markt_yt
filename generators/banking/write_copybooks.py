"""Writes the COBOL copybooks (generators/banking/copybooks/*.cpy) from the layouts in fixed_width.py.

python -m generators.banking.write_copybooks      # from the repo root, after changing a layout
"""

from __future__ import annotations

from pathlib import Path

from . import fixed_width as fw

COMMON = (
    "Moustache Bank core banking extract - generated from generators/banking/fixed_width.py.\n"
    "ASCII, one record per line, every line {n} characters. Record types: H header, D data, T trailer."
)
TXN_CODES = (
    "TXN-CODE: 1001 payroll credit, 1002 deposit, 1003 transfer in, 1004 interest, 1005 wire in,\n"
    "1006 wire return, 1007 card refund, 1008 card settlement deposit, 2001 card purchase, 2002 ATM,\n"
    "2003 ACH debit, 2004 transfer out, 2005 fee, 2006 wire out, 2007 payroll debit."
)
HEADER_NOTE = "Header record (padded to the data record length). EXTRACT-TYPE: F full snapshot, D delta."

BOOKS = {
    "CUSTMAST.cpy": [
        ("CUSTMAST-HEADER", fw.HEADER, HEADER_NOTE),
        (
            "CUSTMAST-DATA",
            fw.CUSTOMER,
            COMMON.format(n=fw.record_length(fw.CUSTOMER))
            + "\nACTION-CODE: A added, C changed, D closed (full snapshots contain only A)."
            + "\nBIRTH-DATE YYYYMMDD, 00000000 = unknown (businesses).",
        ),
        ("CUSTMAST-TRAILER", fw.TRAILER, "Trailer record: number of D records."),
    ],
    "ACCTMAST.cpy": [
        ("ACCTMAST-HEADER", fw.HEADER, HEADER_NOTE),
        (
            "ACCTMAST-DATA",
            fw.ACCOUNT,
            COMMON.format(n=fw.record_length(fw.ACCOUNT))
            + "\nOPEN-DATE / CLOSE-DATE: CYYDDD (C 0 = 19xx, 1 = 20xx; DDD = day of year), 0000000 = none."
            + "\nOPEN-BAL: balance at go-live 2025-01-01, zoned decimal, sign overpunched in the last byte"
            + "\n({=+0 A=+1 .. I=+9, }=-0 J=-1 .. R=-9).",
        ),
        ("ACCTMAST-TRAILER", fw.TRAILER, "Trailer record: number of D records."),
    ],
    "POSTTRAN.cpy": [
        ("POSTTRAN-HEADER", fw.HEADER, HEADER_NOTE),
        (
            "POSTTRAN-DATA-V1",
            fw.POSTING["v1"],
            COMMON.format(n=fw.record_length(fw.POSTING["v1"]))
            + "\nSchema v1: unsigned AMOUNT, DR-CR = D debit / C credit.\n"
            + TXN_CODES,
        ),
        (
            "POSTTRAN-DATA-V2",
            fw.POSTING["v2"],
            "Schema v2: DR-CR removed, AMOUNT signed (overpunch), negative = debit.",
        ),
        (
            "POSTTRAN-TRAILER",
            fw.POSTING_TRAILER,
            "Trailer record: number of D records, control totals of debits and credits.",
        ),
    ],
}


def main() -> None:
    folder = Path(__file__).resolve().parent / "copybooks"
    folder.mkdir(exist_ok=True)
    for name, records in BOOKS.items():
        (folder / name).write_text(
            "\n".join(
                fw.copybook(record, layout, note) for record, layout, note in records
            )
        )
        print(folder / name)


if __name__ == "__main__":
    main()
