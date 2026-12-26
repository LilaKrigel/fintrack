"""Builds the statement fixtures beside this file.

    python tests/fixtures/statements/build_fixtures.py

The fixtures are committed, because the point of them is to be real bytes in
the real format - a `.xls` that is actually HTML, Hebrew in Windows-1255, a
byte-order mark where one issuer puts one. The builder is committed too, so
that a binary `.xlsx` in a repository is not something anyone has to take on
trust: everything in it is visible here.

**Nothing here is a real statement.** Every merchant is a well-known Israeli
chain, every amount is invented, every card number is 0000, and no file
carries an account number, an ID number or a name. That is the rule from
docs/CONTRIBUTING.md, and `test_bank_templates.py` checks it mechanically
rather than relying on this paragraph.

The column layouts are modelled on what these institutions export, from
public descriptions rather than from files in hand. They are a starting point
that real exports will correct, and each template says so in its notes. Two
exceptions: `cal_card_xlsx.xlsx` and `fibi_current.xls` have the shape of real
downloads, because those are the exports that corrected them. Their *data* is
invented like everything else here.
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

HERE = Path(__file__).parent

# One week of invented spending, shared by every fixture so that the eight
# golden expectations differ only in the shape of the file.
PURCHASES = (
    ("03/11/2026", "קפה לנדוור תל אביב", "14.00"),
    ("04/11/2026", "סופר פארם רחובות", "42.90"),
    ("05/11/2026", "רמי לוי שיווק השקמה", "212.40"),
    ("06/11/2026", "פז יעלים 442", "310.55"),
)

INCOME = ("08/11/2026", "משכורת", "12500.00")


def stacked(*lines: str) -> str:
    """A header cell written on two lines, which Cal's export does.

    Spelled as a join rather than as `"\n"` inside the Hebrew, because a
    string mixing an escape with Hebrew letters is what ruff's ambiguous-
    character check is for and silencing it five times would be worse than
    saying what the newline is doing.
    """
    return "\n".join(lines)


def write(name: str, text: str, encoding: str) -> Path:
    path = HERE / name
    path.write_bytes(text.encode(encoding))
    return path


# ---------------------------------------------------------------------------
# Bank accounts: a debit column and a credit column
# ---------------------------------------------------------------------------


def _bank_rows(*, value_date: bool, reference: bool) -> list[list[str]]:
    rows: list[list[str]] = []
    balance = 20000.0
    for day, merchant, amount in PURCHASES:
        balance -= float(amount)
        row = [day]
        if value_date:
            row.append(day)
        row.append(merchant)
        if reference:
            row.append("0000")
        row += [amount, "", f"{balance:.2f}"]
        rows.append(row)
    balance += float(INCOME[2])
    row = [INCOME[0]]
    if value_date:
        row.append(INCOME[0])
    row.append(INCOME[1])
    if reference:
        row.append("0000")
    row += ["", INCOME[2], f"{balance:.2f}"]
    rows.append(row)
    return rows


def build_leumi() -> Path:
    """HTML wearing an .xls name, which is what the bank actually sends."""
    header = ["תאריך", "תאריך ערך", "תיאור", "אסמכתא", "בחובה", "בזכות", 'היתרה בש"ח']
    rows = _bank_rows(value_date=True, reference=True)
    total = ['סה"כ', "", "", "", "579.85", "12500.00", ""]
    table = ["<tr>" + "".join(f"<th>{c}</th>" for c in header) + "</tr>"]
    table += ["<tr>" + "".join(f"<td>{c}</td>" for c in row) + "</tr>" for row in [*rows, total]]
    page = (
        "<html><head><meta http-equiv='Content-Type' content='text/html; charset=windows-1255'>"
        "</head><body>"
        "<table><tr><td>עובר ושב - תנועות בחשבון</td></tr>"
        "<tr><td>מתאריך 01/11/2026 עד תאריך 30/11/2026</td></tr>"
        "<tr><td><table>" + "".join(table) + "</table></td></tr></table>"
        "</body></html>"
    )
    return write("leumi_current.xls", page, "cp1255")


def build_hapoalim() -> Path:
    """An .xlsx with three rows of branch details above the header."""
    from openpyxl import Workbook

    book = Workbook()
    sheet = book.active
    sheet.title = "תנועות"
    sheet.append(["בנק הפועלים"])
    sheet.append(["עובר ושב"])
    sheet.append(["01/11/2026 - 30/11/2026"])
    sheet.append(["תאריך", "תאריך ערך", "תיאור פעולה", "אסמכתא", "חובה", "זכות", "יתרה"])
    for row in _bank_rows(value_date=True, reference=True):
        sheet.append(row)
    path = HERE / "hapoalim_current.xlsx"
    book.save(path)
    return path


def build_discount() -> Path:
    """A Windows-1255 CSV, no junk above the header."""
    header = ["תאריך", "תיאור", "אסמכתא", "חובה", "זכות", "יתרה"]
    rows = _bank_rows(value_date=False, reference=True)
    lines = [",".join(header)] + [",".join(row) for row in rows]
    return write("discount_current.csv", "\n".join(lines) + "\n", "cp1255")


def build_mizrahi() -> Path:
    """HTML named .xls again, with a blank separator row inside the table."""
    header = ["תאריך", "תאריך ערך", "תיאור הפעולה", "אסמכתא", "חובה", "זכות", "יתרה"]
    rows = _bank_rows(value_date=True, reference=True)
    body = ["<tr>" + "".join(f"<th>{c}</th>" for c in header) + "</tr>"]
    for index, row in enumerate(rows):
        if index == 2:
            body.append("<tr>" + "<td></td>" * len(header) + "</tr>")
        body.append("<tr>" + "".join(f"<td>{c}</td>" for c in row) + "</tr>")
    page = (
        "<html><head><meta charset='windows-1255'></head><body>"
        "<table><tr><td>מזרחי טפחות</td></tr><tr><td><table>"
        + "".join(body)
        + "</table></td></tr></table></body></html>"
    )
    return write("mizrahi_current.xls", page, "cp1255")


# ---------------------------------------------------------------------------
# Cards: one unsigned amount column, every row a charge
# ---------------------------------------------------------------------------


def build_isracard() -> Path:
    """An .xlsx whose rows carry only the purchase date. The charge date comes
    from the account's billing day, which is the case this project cares most
    about getting right."""
    from openpyxl import Workbook

    book = Workbook()
    sheet = book.active
    sheet.title = "פירוט עסקאות"
    sheet.append(["ישראכרט - פירוט חיובים"])
    sheet.append(["כרטיס המסתיים ב-0000"])
    sheet.append(["תאריך עסקה", "שם בית עסק", "סכום עסקה", "מטבע עסקה", "סכום חיוב", "פירוט נוסף"])
    for day, merchant, amount in PURCHASES:
        sheet.append([day, merchant, amount, "₪", amount, ""])
    sheet.append(["", 'סה"כ', "", "", "579.85", ""])
    path = HERE / "isracard_card.xlsx"
    book.save(path)
    return path


def build_cal() -> Path:
    """A UTF-8 CSV with a byte-order mark, which Excel puts there."""
    header = ["תאריך עסקה", "שם בית העסק", "סכום עסקה", "סכום חיוב", "סוג עסקה", "ענף"]
    lines = [",".join(header)]
    for day, merchant, amount in PURCHASES:
        lines.append(",".join([day, merchant, amount, amount, "רגילה", "כללי"]))
    return write("cal_card.csv", "\n".join(lines) + "\n", "utf-8-sig")


def build_cal_xlsx() -> Path:
    """Cal's Excel download, and the one fixture whose shape was measured.

    Three things in it are here because the real export has them and nothing
    else in this directory did. The dates are *typed* date cells rather than
    text, which is what a spreadsheet gives you when the column was formatted
    as a date - and the reason the pipeline has to read a workbook again once
    it knows which template it is reading. The header cells carry embedded
    newlines. And three rows sit above the header, the third of them stating
    the charge date as prose, which is the only place this file says it.

    The data is invented like every other fixture here; only the shape came
    from a real file.
    """
    from datetime import datetime

    from openpyxl import Workbook

    book = Workbook()
    sheet = book.active
    sheet.title = "פירוט עסקאות"
    sheet.append(["פירוט עסקאות לכרטיס ויזה המסתיים ב-0000"])
    sheet.append([])
    sheet.append(["עסקאות לחיוב ב-02/12/2026: 579.85 ₪"])
    sheet.append(
        [
            stacked("תאריך", "עסקה"),
            "שם בית עסק",
            stacked("סכום", "עסקה"),
            stacked("סכום", "חיוב"),
            stacked("סוג", "עסקה"),
            "ענף",
            "הערות",
        ]
    )
    for day, merchant, amount in PURCHASES:
        when = datetime.strptime(day, "%d/%m/%Y")
        sheet.append([when, merchant, float(amount), float(amount), "רגילה", "כללי", None])
    sheet.append([])
    sheet.append(["את המידע המלא על כל עסקה אפשר למצוא באתר ובאפליקציית כאל."])
    path = HERE / "cal_card_xlsx.xlsx"
    book.save(path)
    return path


def build_max() -> Path:
    """An .xlsx with the foreign-currency columns filled on one row."""
    from openpyxl import Workbook

    book = Workbook()
    sheet = book.active
    sheet.title = "עסקאות"
    sheet.append(
        [
            "תאריך עסקה",
            "שם בית העסק",
            "קטגוריה",
            "4 ספרות אחרונות",
            "סוג עסקה",
            "סכום חיוב",
            "סכום עסקה מקורי",
            "מטבע מקורי",
        ]
    )
    for day, merchant, amount in PURCHASES[:3]:
        sheet.append([day, merchant, "כללי", "0000", "רגילה", amount, amount, "₪"])
    # One foreign-currency purchase: 19.99 dollars charged as 72.30 shekels.
    sheet.append(["07/11/2026", "AMAZON", "קניות", "0000", "רגילה", "72.30", "19.99", "USD"])
    path = HERE / "max_card.xlsx"
    book.save(path)
    return path


def build_amex() -> Path:
    """A plain UTF-8 CSV."""
    header = ["תאריך עסקה", "שם בית עסק", "סכום עסקה", "סכום חיוב", "מטבע"]
    lines = [",".join(header)]
    for day, merchant, amount in PURCHASES:
        lines.append(",".join([day, merchant, amount, amount, "₪"]))
    return write("amex_card.csv", "\n".join(lines) + "\n", "utf-8")


# ---------------------------------------------------------------------------
# The conventions that differ between issuers
# ---------------------------------------------------------------------------
#
# The nine fixtures above all say the same thing in nine shapes. These three
# say it in the three ways issuers *disagree* about, which is where an
# importer actually breaks:
#
#   * which sign a purchase carries,
#   * whether direction is a sign at all or a word in another column,
#   * and what a row that is not a plain purchase looks like.
#
# None of them is a new institution so much as a new convention that needed
# somewhere to live. See `fintrack/ingest/banks/__init__.py` for the table.

REFUND = ("07/11/2026", "זיכוי - רמי לוי שיווק השקמה", "38.60")
"""A return. Money going the other way, which on a card statement is the
one row whose sign is not the file's usual sign - so it is the row that
tells you whether an importer read the convention or guessed it."""

INSTALMENT_NOTE = "תשלום 2 מתוך 12"
"""What an issuer writes beside a row paid over months. The amount beside
it is that month's share, not the whole purchase - Isracard's own help
says so - which is why it belongs in the note and not in the arithmetic."""


def build_fibi() -> Path:
    """A current account, in the shape the real export actually has.

    **This fixture was invented twice, and the first one was wrong in
    every detail that matters.** It was a CSV with six columns, a header
    on the first line and one unsigned amount beside a column saying
    חובה or זכות. The real export is a genuine BIFF `.xls` with nine
    columns, a header on row 5 under four lines of account detail, a
    blank first column, two amount columns rather than a word, and a
    single space - not an empty cell - on whichever side of a row is
    unused. No template matched it and the user was asked to map eight
    columns by hand.

    So the shape here is taken from a file in hand: the sheet name, the
    preamble, the blank column, the header wording, the typed date
    cells, the numeric operation code and the space in the unused
    amount column. **The content is invented.** Nothing in this file is
    anybody's transaction, and that division - real shape, invented
    content - is the only way a fixture can be both honest about the
    format and safe to commit.

    Dates are written as typed date cells rather than text because that
    is what the real file holds, and it is the branch of `read_xls`
    that renders a cell through the template's own date format. A
    fixture using text dates would leave that branch untested by any
    file.
    """
    import xlwt

    book = xlwt.Workbook(encoding="utf-8")
    sheet = book.add_sheet("Activities")
    dates = xlwt.easyxf(num_format_str="DD/MM/YYYY")

    for index, line in enumerate(
        (
            "",
            "תנועות בחשבון",
            "חשבון: 000-00000   תאריך: 30/11/2026",
            'סוג חשבון: עו"ש',
            "תנועות אחרונות",
        )
    ):
        if line:
            sheet.write(index, 0, line)

    header = [
        "",
        "תאריך",
        "סוג פעולה",
        "תיאור",
        "אסמכתא",
        "זכות",
        "חובה",
        "תאריך ערך",
        "יתרה",
    ]
    for column, cell in enumerate(header):
        sheet.write(5, column, cell)

    def entry(row: int, when: str, merchant: str, amount: str, *, credit: bool, balance: float):
        moment = datetime.strptime(when, "%d/%m/%Y")
        sheet.write(row, 1, moment, dates)
        sheet.write(row, 2, 162.0)
        sheet.write(row, 3, merchant)
        sheet.write(row, 4, 99400.0)
        # A single space on the unused side, which is what the real file
        # holds and is not the same thing as an empty cell.
        sheet.write(row, 5, float(amount) if credit else " ")
        sheet.write(row, 6, " " if credit else float(amount))
        sheet.write(row, 7, moment, dates)
        sheet.write(row, 8, round(balance, 2))

    row = 6
    balance = 20000.0
    for day, merchant, amount in PURCHASES:
        balance -= float(amount)
        entry(row, day, merchant, amount, credit=False, balance=balance)
        row += 1
    balance += float(REFUND[2])
    entry(row, REFUND[0], REFUND[1], REFUND[2], credit=True, balance=balance)
    row += 1
    balance += float(INCOME[2])
    entry(row, INCOME[0], INCOME[1], INCOME[2], credit=True, balance=balance)

    path = HERE / "fibi_current.xls"
    book.save(str(path))
    return path


def build_onezero() -> Path:
    """English headers, ISO dates, and a purchase written negative.

    The opposite convention to every card file here. A digital bank
    exports what its ledger holds rather than what a billing statement
    prints, so money out is already negative and no sign needs flipping -
    `expense_is_negative` is true, and it is true nowhere else in this
    directory. A template that assumed the card convention would import
    this file with every amount upside down, and every figure in the
    application would still add up. That is the failure this fixture is
    here to make loud.
    """
    header = ["Date", "Description", "Amount", "Currency", "Balance"]
    lines = [",".join(header)]
    balance = 20000.0
    for day, merchant, amount in PURCHASES:
        iso = "-".join(reversed(day.split("/")))
        balance -= float(amount)
        lines.append(",".join([iso, merchant, f"-{amount}", "ILS", f"{balance:.2f}"]))
    iso = "-".join(reversed(REFUND[0].split("/")))
    balance += float(REFUND[2])
    lines.append(",".join([iso, REFUND[1], REFUND[2], "ILS", f"{balance:.2f}"]))
    iso = "-".join(reversed(INCOME[0].split("/")))
    balance += float(INCOME[2])
    lines.append(",".join([iso, INCOME[1], INCOME[2], "ILS", f"{balance:.2f}"]))
    return write("onezero_current.csv", "\n".join(lines) + "\n", "utf-8-sig")


def short_year(day: str) -> str:
    """03/11/2026 -> 03/11/26. Some exports print the century, some do not."""
    return day[:6] + day[-2:]


def build_diners() -> Path:
    """A card file with a two-digit year, an instalment and a refund.

    Cal issues Diners in Israel, so the layout is Cal's. What it adds is
    the two rows a card statement has that a tidy fixture never does: a
    purchase being paid over twelve months, where the amount shown is one
    month's share, and a return, where the sign is the other way round
    from every other row in the file.
    """
    from openpyxl import Workbook

    book = Workbook()
    sheet = book.active
    sheet.title = "פירוט עסקאות"
    sheet.append(["דיינרס קלאב - פירוט חיובים"])
    sheet.append(["כרטיס המסתיים ב-0000"])
    # Deliberately not Cal's wording, cell for cell. The two layouts are
    # near-identical in the wild, and a signature that is a subset of
    # another template's makes both score 1.0 on the same file: the margin
    # rule then refuses to choose and the import fails with "no template
    # clearly fits". That is what happened to the one measured file in
    # this project when this template was first written. Two cells of
    # difference is what keeps them apart.
    sheet.append(["תאריך רכישה", "שם בית העסק", "סכום עסקה", "סכום חיוב", "סוג עסקה", "הערות"])
    for index, (day, merchant, amount) in enumerate(PURCHASES):
        instalment = index == 2
        sheet.append(
            [
                short_year(day),
                merchant,
                amount,
                amount,
                "תשלומים" if instalment else "רגילה",
                INSTALMENT_NOTE if instalment else "",
            ]
        )
    sheet.append([short_year(REFUND[0]), REFUND[1], f"-{REFUND[2]}", f"-{REFUND[2]}", "זיכוי", ""])
    sheet.append(["", "סך חיוב", "", "541.25", "", ""])
    path = HERE / "diners_card.xlsx"
    book.save(path)
    return path


BUILDERS = (
    build_leumi,
    build_hapoalim,
    build_discount,
    build_mizrahi,
    build_isracard,
    build_cal,
    build_cal_xlsx,
    build_max,
    build_amex,
    build_fibi,
    build_onezero,
    build_diners,
)


def main() -> None:
    for builder in BUILDERS:
        path = builder()
        print(f"{path.name:28} {path.stat().st_size:>7} bytes")


if __name__ == "__main__":
    main()
