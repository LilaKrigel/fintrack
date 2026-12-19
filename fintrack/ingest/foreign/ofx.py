"""OFX, which banks download and which is nearly but not quite XML.

OFX 1.x is SGML: tags are often left unclosed, so `<NAME>Shop` ends at
the next tag rather than at a `</NAME>`. OFX 2.x is real XML. A reader
that used an XML parser would fail on most of what banks actually hand
out, and one that used a regular expression on 2.x would work by
accident. This reads the tag stream itself, which handles both and is
about forty lines.

**The header is skipped, not parsed.** An OFX 1.x file opens with
colon-separated headers (`OFXHEADER:100`) and a blank line before the
body. Nothing in them matters to a transaction, and the ones that
might - the encoding - lie often enough that detecting it from the
bytes is better.

**Amounts keep the file's sign.** OFX writes a debit as negative,
which is this application's convention too, so nothing is flipped. A
file that wrote debits positive would import every expense as income,
and the only honest defence is the review screen - which is why the
import pipeline has one.

**OFX has no categories.** Not "none in this file": the format has no
field for one. So every row comes back uncategorised and the
categoriser does its work afterwards, which is the right outcome and
worth saying out loud because the plan asks for a format without them.
"""

from __future__ import annotations

import re
from datetime import date, datetime
from pathlib import Path
from typing import Final

from fintrack.core.money import Money, MoneyError
from fintrack.ingest.foreign.base import ForeignError, ForeignRow, Reading, Source

TAG: Final = re.compile(r"<(/?)([A-Za-z0-9._]+)>([^<]*)", re.DOTALL)
"""A tag, whether or not it is closed, and whatever text followed it."""

TRANSACTION_TAG: Final = "STMTTRN"
HEADER_END: Final = "<OFX"

FIELDS: Final = {
    "DTPOSTED": "posted",
    "DTUSER": "user_date",
    "TRNAMT": "amount",
    "NAME": "payee",
    "MEMO": "memo",
    "FITID": "reference",
    "CHECKNUM": "cheque",
    "TRNTYPE": "kind",
}
"""The tags worth reading. Everything else in a `STMTTRN` is either
derivable or a bank's own extension."""

MIN_DATE_DIGITS: Final = 8
"""`YYYYMMDD`. Anything shorter is not a date; anything longer carries
a time and a timezone this reader does not need."""


def read_ofx(path: Path | str) -> Reading:
    """Read an OFX file, detecting its encoding from the bytes."""
    return read_ofx_bytes(Path(path).read_bytes())


def read_ofx_bytes(payload: bytes) -> Reading:
    """Decode and read.

    UTF-8 first and Windows-1252 as the fallback, because an OFX
    header's stated encoding is wrong often enough to be useless and
    those two cover every file anybody has brought.
    """
    try:
        text = payload.decode("utf-8")
    except UnicodeDecodeError:
        text = payload.decode("cp1252", errors="replace")
    return read_ofx_text(text)


def read_ofx_text(text: str) -> Reading:
    """Every `STMTTRN` in the document, in the order the file wrote them."""
    body = _body(text)
    rows: list[ForeignRow] = []
    problems: list[str] = []
    current: dict[str, str] | None = None
    line = 1

    for match in TAG.finditer(body):
        closing, name, value = match.group(1), match.group(2).upper(), match.group(3)
        line = body.count("\n", 0, match.start()) + 1

        if name == TRANSACTION_TAG:
            if closing:
                found = _row(current, line, problems)
                if found is not None:
                    rows.append(found)
                current = None
            else:
                current = {}
            continue

        if current is not None and not closing and name in FIELDS:
            current[FIELDS[name]] = value.strip()

    if current is not None:
        # A file that ended mid-transaction. Reported rather than
        # guessed at: the last row of a truncated download is exactly
        # the one most likely to be half-written.
        problems.append(f"line {line}: the file ends inside a transaction")
    return Reading(Source.OFX, tuple(rows), tuple(problems))


def _body(text: str) -> str:
    """Everything from `<OFX` on.

    The headers above it are colon-separated and hold nothing a
    transaction needs; skipping them is simpler than parsing two
    header formats to throw both away.
    """
    at = text.find(HEADER_END)
    if at < 0:
        raise ForeignError("this is not an OFX file: there is no <OFX> element")
    return text[at:]


def _row(fields: dict[str, str] | None, line: int, problems: list[str]) -> ForeignRow | None:
    if fields is None:
        problems.append(f"line {line}: a closing </STMTTRN> with nothing open")
        return None

    when = _date(fields.get("posted") or fields.get("user_date", ""))
    if when is None:
        problems.append(f"line {line}: no usable date")
        return None
    try:
        amount = Money.parse(fields.get("amount", ""))
    except MoneyError:
        problems.append(f"line {line}: {fields.get('amount', '')!r} is not an amount")
        return None

    payee = fields.get("payee", "")
    memo = fields.get("memo", "")
    if not payee.strip() and not memo.strip():
        problems.append(f"line {line}: no payee and no memo")
        return None

    return ForeignRow(
        source=Source.OFX,
        line=line,
        when=when,
        amount=amount,
        payee=payee,
        memo=memo,
        category=None,  # OFX has no field for one. See the module docstring.
        reference=fields.get("reference", "") or fields.get("cheque", ""),
    )


def _date(text: str) -> date | None:
    """`YYYYMMDD`, ignoring any time and timezone after it.

    A time is irrelevant to a ledger kept in days, and the timezone
    in an OFX date is the bank's rather than the account holder's -
    reading it would move some transactions a day for no gain.
    """
    # No length check: `strptime` refuses anything that is not
    # eight digits anyway, so the check was indistinguishable from no
    # check.
    digits = "".join(char for char in text if char.isdigit())
    try:
        return datetime.strptime(digits[:MIN_DATE_DIGITS], "%Y%m%d").date()
    except ValueError:
        return None


__all__ = [
    "FIELDS",
    "HEADER_END",
    "MIN_DATE_DIGITS",
    "TRANSACTION_TAG",
    "read_ofx",
    "read_ofx_bytes",
    "read_ofx_text",
]
