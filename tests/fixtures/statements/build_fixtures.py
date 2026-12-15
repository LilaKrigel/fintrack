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
that real exports will correct, and each template says so in its notes.
"""

from __future__ import annotations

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


BUILDERS = (
    build_leumi,
    build_hapoalim,
    build_discount,
    build_mizrahi,
    build_isracard,
    build_cal,
    build_max,
    build_amex,
)


def main() -> None:
    for builder in BUILDERS:
        path = builder()
        print(f"{path.name:28} {path.stat().st_size:>7} bytes")


if __name__ == "__main__":
    main()
