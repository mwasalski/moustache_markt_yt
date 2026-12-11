"""Wire transfers as ISO 20022 XML (Fedwire-style), one document per business day.

credit_transfer (pacs.008): every wire the bank sent or received that day. There is no "direction" column:
    whether money left or arrived follows from which agent (routing number) is Moustache Bank.
    The settlement date and the message id live only in the group header, not in the transaction rows.
payment_return (pacs.004): outgoing wires sent back by the beneficiary's bank 1-3 business days later.

v1: pacs.008.001.08 / pacs.004.001.09. v2: pacs.008.001.10 / pacs.004.001.11 - new namespaces, and the
    postal address becomes structured (street name and building number instead of a single address line).
"""

from __future__ import annotations

import random
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from xml.sax.saxutils import escape

from ..core.calendar import (
    is_business_day,
    local_to_utc,
    next_business_day,
    previous_business_day,
)
from ..core.formats import iso_utc
from ..core.rng import Weighted, make_rng, poisson, uuid_from
from ..core.writers import LinesFormat, OutputFile
from .world import Customer, World, lognormal_money


def aba_routing(first8: str) -> str:
    """A routing number with a valid ABA checksum: 3*(d1+d4+d7) + 7*(d2+d5+d8) + (d3+d6+d9) = 0 mod 10."""
    d = [int(c) for c in first8]
    total = 3 * (d[0] + d[3] + d[6]) + 7 * (d[1] + d[4] + d[7]) + (d[2] + d[5])
    return first8 + str((10 - total % 10) % 10)


OWN_ROUTING = aba_routing("21137054")
OWN_NAME = "MOUSTACHE BANK AND TRUST"
_BANK_NAMES = (
    "FIRST GRANITE BANK",
    "COMMONWEALTH SAVINGS",
    "PILGRIM NATIONAL BANK",
    "ATLANTIC TRUST CO",
    "MERIDIAN FEDERAL",
    "LIBERTY MUTUAL SAVINGS",
    "HUDSON VALLEY BANK",
    "LAKESHORE NATIONAL",
    "PACIFIC CREST BANK",
    "LONE STAR COMMERCE BANK",
    "MIDWEST AGRICULTURAL BANK",
    "GOLDEN STATE TRUST",
)
OTHER_BANKS = tuple(
    (name, aba_routing(f"{(i * 7919 + 1234567) % 89_999_999 + 10_000_000:08d}"))
    for i, name in enumerate(_BANK_NAMES)
)
COUNTERPARTIES = (
    "NORTHWIND SUPPLY CO",
    "BLUE HERON LOGISTICS",
    "CASCADE MEDICAL SUPPLY",
    "IRONWORKS MACHINERY",
    "SUNRISE FOODS DIST",
    "CORNERSTONE TITLE & ESCROW",
    "KEYSTONE EQUIPMENT LEASING",
    "MERIDIAN INSURANCE GROUP",
    "SILVERLINE SOFTWARE",
    "COASTAL PAPER GOODS",
)
PURPOSES = (
    "INVOICE {n}",
    "PO {n} PAYMENT",
    "RENT {m}",
    "LOAN REPAYMENT {n}",
    "DEPOSIT REF {n}",
)
RETURN_REASONS = Weighted(
    [("AC01", 0.45), ("AC04", 0.3), ("BE04", 0.15), ("AM05", 0.1)]
)
NAMESPACES = {
    "v1": (
        "urn:iso:std:iso:20022:tech:xsd:pacs.008.001.08",
        "urn:iso:std:iso:20022:tech:xsd:pacs.004.001.09",
    ),
    "v2": (
        "urn:iso:std:iso:20022:tech:xsd:pacs.008.001.10",
        "urn:iso:std:iso:20022:tech:xsd:pacs.004.001.11",
    ),
}


@dataclass(slots=True)
class Wire:
    e2e_id: str
    uetr: str
    outgoing: bool
    customer: Customer
    amount: Decimal
    sent_at: datetime  # UTC
    business_day: date
    counterparty: str
    counterparty_account: str
    counterparty_bank: tuple[str, str]  # name, routing
    remittance: str
    return_day: date | None
    return_reason: str


def _wire(
    rng: random.Random, customer: Customer, day: date, outgoing: bool, amount: Decimal
) -> Wire:
    returned = outgoing and rng.random() < 0.015
    return_day = day
    for _ in range(rng.choice((1, 1, 2, 3))):
        return_day = next_business_day(return_day + timedelta(days=1))
    template = rng.choice(PURPOSES)
    local = datetime.combine(
        day, time(rng.randrange(8, 18), rng.randrange(60), rng.randrange(60))
    )
    return Wire(
        e2e_id=f"MB{day:%y%m%d}{rng.randrange(16**10):010X}",
        uetr=uuid_from(rng),
        outgoing=outgoing,
        customer=customer,
        amount=amount,
        sent_at=local_to_utc(local),
        business_day=day,
        counterparty=rng.choice(COUNTERPARTIES),
        counterparty_account=f"{rng.randrange(10**11, 10**12)}",
        counterparty_bank=rng.choice(OTHER_BANKS),
        remittance=template.format(
            n=rng.randrange(10_000, 99_999), m=f"{day:%b %Y}".upper()
        ),
        return_day=return_day if returned else None,
        return_reason=RETURN_REASONS(rng) if returned else "",
    )


def wires_on(world: World, day: date) -> list[Wire]:
    """Wires executed on a business day (Fedwire does not operate on weekends and holidays)."""

    def build() -> list[Wire]:
        config = world.config
        if not is_business_day(day) or day < config.history_start:
            return []
        rng = make_rng(config.seed, "wires", day)
        wires = []
        for customer in world.customers:
            if not customer.active_on(day):
                continue
            if customer.kind == "B":
                for outgoing, rate in ((True, 1.0), (False, 0.8)):
                    for _ in range(
                        poisson(rng, config.wires_per_business_per_day * rate)
                    ):
                        wires.append(
                            _wire(
                                rng,
                                customer,
                                day,
                                outgoing,
                                lognormal_money(rng, 8_000, 1.1),
                            )
                        )
            elif (
                rng.random() < 0.0004
            ):  # a person wiring a down payment to an escrow agent
                wires.append(
                    _wire(rng, customer, day, True, lognormal_money(rng, 60_000, 0.5))
                )
        wires.sort(key=lambda w: w.sent_at)
        return wires

    return world.cached(("wires", day), build, size=8)


def returns_on(world: World, day: date) -> list[Wire]:
    found, back = [], day
    for _ in range(4):
        back = previous_business_day(back)
        found += [w for w in wires_on(world, back) if w.return_day == day]
    return found


def _party(name: str, city: str, state: str, version: str, indent: str) -> list[str]:
    address = (
        [
            f"{indent}  <PstlAdr><Ctry>US</Ctry><AdrLine>{escape(city)} {state}</AdrLine></PstlAdr>"
        ]
        if version == "v1"
        else [
            f"{indent}  <PstlAdr><StrtNm>MAIN ST</StrtNm><BldgNb>1</BldgNb><TwnNm>{escape(city)}</TwnNm>"
            f"<CtrySubDvsn>{state}</CtrySubDvsn><Ctry>US</Ctry></PstlAdr>"
        ]
    )
    return [f"{indent}<Nm>{escape(name)}</Nm>", *address]


def _agent(tag: str, routing: str, name: str) -> str:
    return (
        f"      <{tag}><FinInstnId><ClrSysMmbId><ClrSysId><Cd>USABA</Cd></ClrSysId><MmbId>{routing}</MmbId>"
        f"</ClrSysMmbId><Nm>{escape(name)}</Nm></FinInstnId></{tag}>"
    )


def _transaction(wire: Wire, version: str) -> list[str]:
    ours = [
        *_party(
            wire.customer.display_name,
            wire.customer.city.name,
            wire.customer.city.state,
            version,
            "        ",
        )
    ]
    theirs = [f"        <Nm>{escape(wire.counterparty)}</Nm>"]
    debtor, creditor = (ours, theirs) if wire.outgoing else (theirs, ours)
    debtor_account = (
        wire.customer.chk_no if wire.outgoing else wire.counterparty_account
    )
    creditor_account = (
        wire.counterparty_account if wire.outgoing else wire.customer.chk_no
    )
    own, other = (
        (OWN_ROUTING, OWN_NAME),
        (wire.counterparty_bank[1], wire.counterparty_bank[0]),
    )
    debtor_agent, creditor_agent = (own, other) if wire.outgoing else (other, own)
    return [
        "    <CdtTrfTxInf>",
        f"      <PmtId><InstrId>{wire.e2e_id}</InstrId><EndToEndId>{wire.e2e_id}</EndToEndId><UETR>{wire.uetr}</UETR></PmtId>",
        f'      <IntrBkSttlmAmt Ccy="USD">{wire.amount:.2f}</IntrBkSttlmAmt>',
        "      <ChrgBr>SLEV</ChrgBr>",
        "      <Dbtr>",
        *debtor,
        "      </Dbtr>",
        f"      <DbtrAcct><Id><Othr><Id>{debtor_account}</Id></Othr></Id></DbtrAcct>",
        _agent("DbtrAgt", *debtor_agent),
        _agent("CdtrAgt", *creditor_agent),
        "      <Cdtr>",
        *creditor,
        "      </Cdtr>",
        f"      <CdtrAcct><Id><Othr><Id>{creditor_account}</Id></Othr></Id></CdtrAcct>",
        f"      <RmtInf><Ustrd>{escape(wire.remittance)}</Ustrd></RmtInf>",
        "    </CdtTrfTxInf>",
    ]


def _document(
    namespace: str, root: str, header: list[str], body: list[str]
) -> list[str]:
    return [
        '<?xml version="1.0" encoding="UTF-8"?>',
        f'<Document xmlns="{namespace}">',
        f"  <{root}>",
        "    <GrpHdr>",
        *header,
        "    </GrpHdr>",
        *body,
        f"  </{root}>",
        "</Document>",
    ]


def payments_files(world: World, day: date, version: str) -> list[OutputFile]:
    files = []
    pacs008, pacs004 = NAMESPACES[version]
    created = iso_utc(local_to_utc(datetime.combine(day, time(21, 30))))
    wires = wires_on(world, day)
    if wires:
        total = sum(w.amount for w in wires)
        header = [
            f"      <MsgId>MB{day:%Y%m%d}PACS008</MsgId>",
            f"      <CreDtTm>{created}</CreDtTm>",
            f"      <NbOfTxs>{len(wires)}</NbOfTxs>",
            f'      <TtlIntrBkSttlmAmt Ccy="USD">{total:.2f}</TtlIntrBkSttlmAmt>',
            f"      <IntrBkSttlmDt>{day.isoformat()}</IntrBkSttlmDt>",
            "      <SttlmInf><SttlmMtd>CLRG</SttlmMtd><ClrSys><Cd>FDW</Cd></ClrSys></SttlmInf>",
        ]
        body = [line for wire in wires for line in _transaction(wire, version)]
        lines = _document(pacs008, "FIToFICstmrCdtTrf", header, body)
        files.append(
            OutputFile(
                "payments",
                "credit_transfer",
                day,
                f"pacs008_{day:%Y%m%d}.xml",
                "lines",
                lines,
                lines_format=LinesFormat(),
            )
        )
    returns = returns_on(world, day)
    if returns:
        header = [
            f"      <MsgId>MB{day:%Y%m%d}PACS004</MsgId>",
            f"      <CreDtTm>{created}</CreDtTm>",
            f"      <NbOfTxs>{len(returns)}</NbOfTxs>",
            f"      <IntrBkSttlmDt>{day.isoformat()}</IntrBkSttlmDt>",
            "      <SttlmInf><SttlmMtd>CLRG</SttlmMtd></SttlmInf>",
        ]
        body = []
        for wire in returns:
            body += [
                "    <TxInf>",
                f"      <RtrId>RT{wire.e2e_id[2:]}</RtrId>",
                f"      <OrgnlEndToEndId>{wire.e2e_id}</OrgnlEndToEndId>",
                f"      <OrgnlUETR>{wire.uetr}</OrgnlUETR>",
                f'      <RtrdIntrBkSttlmAmt Ccy="USD">{wire.amount:.2f}</RtrdIntrBkSttlmAmt>',
                f"      <RtrRsnInf><Rsn><Cd>{wire.return_reason}</Cd></Rsn></RtrRsnInf>",
                "    </TxInf>",
            ]
        lines = _document(pacs004, "PmtRtr", header, body)
        files.append(
            OutputFile(
                "payments",
                "payment_return",
                day,
                f"pacs004_{day:%Y%m%d}.xml",
                "lines",
                lines,
                lines_format=LinesFormat(),
            )
        )
    return files
