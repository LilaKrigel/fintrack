"""The categories a ledger starts with, and the rules that fill them.

**Why this exists at all.** S20 built a rules engine and S21 built a
categoriser over it, and the build plan recorded an open gap under both:
"nothing calls this yet". Nothing did. Neither was a category ever
created - a new database starts with none, and no screen can make one -
so the category picker opened on an empty list, the Budget screen had
nothing to group by, and every imported row read "Uncategorised"
forever. Three finished pieces and no first link in the chain.

This module is the first link: the names, and the merchant strings that
land a row on one. It is data rather than behaviour, and it is in `core`
because it is a fact about Israeli spending rather than a fact about
storage or screens.

**The names are Hebrew because the statements are.** An Israeli card
export says `שופרסל רחובות`, not `Shufersal`, and a starter set written
in English would be a set of English labels over Hebrew rows - two
vocabularies for one ledger. The interface's own chrome is translated
through `locale/he.ts`; these are not chrome. A category is the user's
own data from the moment it exists, and they rename it if they like.

**Only national chains appear here.** A starter rule has to be about a
merchant that any Israeli ledger might contain - a supermarket chain, a
fuel company, a mobile operator. Mining a particular person's statement
for the shops they happen to use would make the defaults a copy of one
household's habits, and would put their business in the source tree.

**Patterns are generous and ordered, and the order is the risky part.**
Matching is `contains`, case-folded, first match wins. `סופר פארם` is a
pharmacy and `סופרמרקט` is a supermarket, and a careless `סופר` would
take both; short patterns collide in ways that are invisible until a
year of someone's spending is in the wrong column. So the rules are
declared most-specific-first, `PRIORITY_STEP` keeps that order after
they reach the database, and a test asserts that no pattern here is a
substring of a later one.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final

from fintrack.core.models import Category, CategoryKind, Rule, RuleField, RuleMatch

# ---------------------------------------------------------------------------
# The categories
# ---------------------------------------------------------------------------

GROCERIES: Final = "מזון וסופרמרקט"
EATING_OUT: Final = "מסעדות ובתי קפה"
TRANSPORT: Final = "תחבורה"
FUEL: Final = "דלק"
CAR: Final = "רכב וחניה"
HOUSING: Final = "דיור"
UTILITIES: Final = "חשבונות הבית"
TELECOM: Final = "תקשורת"
HEALTH: Final = "בריאות ותרופות"
SHOPPING: Final = "קניות"
LEISURE: Final = "פנאי ובידור"
EDUCATION: Final = "חינוך"
INSURANCE: Final = "ביטוח"
TAXES: Final = "מסים ואגרות"
GIFTS: Final = "מתנות ותרומות"
OTHER: Final = "אחר"

SALARY: Final = "משכורת"
OTHER_INCOME: Final = "הכנסה אחרת"

TRANSFER: Final = "העברה בין חשבונות"
SAVINGS: Final = "חיסכון והשקעות"
"""Money the household still has, in a place that is not the current
account: a securities purchase, a deposit, a provident or study fund.

A kind of its own rather than an expense, and the distinction is not
cosmetic. A bank statement writes a securities purchase exactly like a
payment - `513932 נע-קניה`, minus three and a half thousand shekels -
and a ledger that reads the minus sign and files it under spending
reports a household that saves hard as a household that spends hard.
The money has not gone anywhere; it has changed shape. So this is a
`TRANSFER` category, which is what keeps it out of every spending
figure, and it is separate from `TRANSFER` itself so that "what did I
put aside this year" stays a question the ledger can answer."""

EXPENSE_NAMES: Final = (
    GROCERIES,
    EATING_OUT,
    TRANSPORT,
    FUEL,
    CAR,
    HOUSING,
    UTILITIES,
    TELECOM,
    HEALTH,
    SHOPPING,
    LEISURE,
    EDUCATION,
    INSURANCE,
    TAXES,
    GIFTS,
    OTHER,
)

INCOME_NAMES: Final = (SALARY, OTHER_INCOME)

TRANSFER_NAMES: Final = (TRANSFER, SAVINGS)


def default_categories() -> tuple[Category, ...]:
    """The starter set, in the order a list of them should be shown.

    Built fresh on each call rather than held as a module constant.
    `Category` is frozen, so sharing one would be safe - but these are
    about to be given database ids, and a caller that kept the returned
    objects would be holding things that look like rows and are not.
    """
    ordered: list[Category] = []
    for names, kind in (
        (EXPENSE_NAMES, CategoryKind.EXPENSE),
        (INCOME_NAMES, CategoryKind.INCOME),
        (TRANSFER_NAMES, CategoryKind.TRANSFER),
    ):
        for name in names:
            ordered.append(Category(name=name, kind=kind, display_order=len(ordered)))
    return tuple(ordered)


# ---------------------------------------------------------------------------
# The rules
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class StarterRule:
    """One merchant string and the category it means.

    Named by category rather than carrying an id, because the id does
    not exist until the categories have been written. `build_rules`
    joins the two once the ids are known.
    """

    pattern: str
    category: str


PRIORITY_STEP: Final = 10
"""The gap left between one starter rule's priority and the next.

Priorities descend in steps rather than one at a time so that a user can
put a rule of their own between two of these without renumbering
everything below it. Ten is enough room for a handful and small enough
that the whole set stays well inside a signed integer.
"""

STARTER_RULES: Final = (
    # Health. The pharmacies lead the whole list: `סופר פארם` is the
    # largest pharmacy chain in the country and the first word of its
    # name is also the first word of half the supermarkets.
    StarterRule("סופר פארם", HEALTH),
    StarterRule("ניו פארם", HEALTH),
    StarterRule("בי פארם", HEALTH),
    StarterRule("בית מרקחת", HEALTH),
    StarterRule("קופת חולים", HEALTH),
    StarterRule("בית חולים", HEALTH),
    StarterRule("מרפאת שיניים", HEALTH),
    StarterRule("רופא שיניים", HEALTH),
    StarterRule("פיזיותרפיה", HEALTH),
    StarterRule("מכבי", HEALTH),
    StarterRule("כללית", HEALTH),
    StarterRule("מאוחדת", HEALTH),
    StarterRule("לאומית שירותי", HEALTH),
    # Supermarkets. `רמי לוי תקשורת` is a mobile operator and `רמי לוי`
    # is a supermarket, and the one that is a prefix of the other has
    # to be asked first or the phone bill lands in the food column.
    StarterRule("רמי לוי תקשורת", TELECOM),
    StarterRule("רמי לוי", GROCERIES),
    StarterRule("שופרסל", GROCERIES),
    StarterRule("חצי חינם", GROCERIES),
    StarterRule("יינות ביתן", GROCERIES),
    StarterRule("ויקטורי", GROCERIES),
    StarterRule("אושר עד", GROCERIES),
    StarterRule("טיב טעם", GROCERIES),
    StarterRule("יוחננוף", GROCERIES),
    StarterRule("מחסני השוק", GROCERIES),
    StarterRule("שוק העיר", GROCERIES),
    StarterRule("זול ובגדול", GROCERIES),
    StarterRule("יש בשכונה", GROCERIES),
    StarterRule("יש חסד", GROCERIES),
    StarterRule("קואופ", GROCERIES),
    StarterRule("קרפור", GROCERIES),
    StarterRule("ברכל", GROCERIES),
    StarterRule("אלונית", GROCERIES),
    StarterRule("am:pm", GROCERIES),
    StarterRule("אמ פמ", GROCERIES),
    # Eating out.
    StarterRule("ארומה", EATING_OUT),
    StarterRule("לנדוור", EATING_OUT),
    StarterRule("קופיקס", EATING_OUT),
    StarterRule("רולדין", EATING_OUT),
    StarterRule("ביגה", EATING_OUT),
    StarterRule("מקדונלד", EATING_OUT),
    StarterRule("בורגר קינג", EATING_OUT),
    StarterRule("מקסיקנה", EATING_OUT),
    StarterRule("ג'פניקה", EATING_OUT),
    StarterRule("מוזס", EATING_OUT),
    StarterRule("דומינוס", EATING_OUT),
    StarterRule("פיצה האט", EATING_OUT),
    StarterRule("פיצריה", EATING_OUT),
    StarterRule("וולט", EATING_OUT),
    StarterRule("תן ביס", EATING_OUT),
    StarterRule("10bis", EATING_OUT),
    # Telecom.
    StarterRule("גולן טלקום", TELECOM),
    StarterRule("סלקום", TELECOM),
    StarterRule("פרטנר", TELECOM),
    StarterRule("פלאפון", TELECOM),
    StarterRule("הוט מובייל", TELECOM),
    StarterRule("בזק", TELECOM),
    StarterRule("הוט", TELECOM),
    StarterRule("טלזר", TELECOM),
    StarterRule("סמייל", TELECOM),
    # Utilities.
    StarterRule("חברת החשמל", UTILITIES),
    StarterRule("מקורות", UTILITIES),
    StarterRule("תאגיד המים", UTILITIES),
    StarterRule("מי אביבים", UTILITIES),
    StarterRule("אמישראגז", UTILITIES),
    StarterRule("סופרגז", UTILITIES),
    StarterRule("פזגז", UTILITIES),
    StarterRule("דורגז", UTILITIES),
    # Fuel. `דלק` is the name of a chain and also the word for fuel, so
    # it sits below the chains it would otherwise swallow.
    StarterRule("דור אלון", FUEL),
    StarterRule("סונול", FUEL),
    StarterRule("תחנת דלק", FUEL),
    StarterRule("פז יעלים", FUEL),
    # Car and parking.
    StarterRule("פנגו", CAR),
    StarterRule("סלופארק", CAR),
    StarterRule("משרד הרישוי", CAR),
    StarterRule("מכון רישוי", CAR),
    StarterRule("שטיפת רכב", CAR),
    StarterRule("אוויס", CAR),
    StarterRule("סיקסט", CAR),
    # Transport.
    StarterRule("רב קו", TRANSPORT),
    StarterRule("רב-קו", TRANSPORT),
    StarterRule("רכבת ישראל", TRANSPORT),
    StarterRule("מטרופולין", TRANSPORT),
    StarterRule("נתיב אקספרס", TRANSPORT),
    StarterRule("סופרבוס", TRANSPORT),
    StarterRule("אפיקים", TRANSPORT),
    StarterRule("קווים", TRANSPORT),
    StarterRule("אגד", TRANSPORT),
    StarterRule("gett", TRANSPORT),
    StarterRule("יאנגו", TRANSPORT),
    StarterRule("yango", TRANSPORT),
    StarterRule("אובר", TRANSPORT),
    # Insurance. `ביטוח לאומי` is a tax and `ביטוח ישיר` is an insurer,
    # and the bare word at the bottom of the list must not reach either.
    StarterRule("ביטוח לאומי", TAXES),
    StarterRule("ביטוח ישיר", INSURANCE),
    StarterRule("מגדל חברה לביטוח", INSURANCE),
    StarterRule("כלל ביטוח", INSURANCE),
    StarterRule("מנורה מבטחים", INSURANCE),
    StarterRule("הכשרה חברה", INSURANCE),
    StarterRule("שלמה חברה", INSURANCE),
    StarterRule("הראל", INSURANCE),
    StarterRule("הפניקס", INSURANCE),
    StarterRule("איילון", INSURANCE),
    # `יילו` is a fuel chain and it has to sit here, below an
    # insurer, rather than up with the other pumps: four letters of
    # it are inside `איילון`, and in the order the groups are
    # written the insurance rule could then never fire.
    StarterRule("יילו", FUEL),
    # Taxes and municipal charges.
    StarterRule("ארנונה", TAXES),
    StarterRule("עיריית", TAXES),
    StarterRule("מועצה מקומית", TAXES),
    StarterRule("מס הכנסה", TAXES),
    StarterRule("רשות המסים", TAXES),
    StarterRule("משרד הפנים", TAXES),
    # Housing.
    StarterRule("שכר דירה", HOUSING),
    StarterRule("משכנתא", HOUSING),
    StarterRule("ועד בית", HOUSING),
    # Shopping.
    StarterRule("איקאה", SHOPPING),
    StarterRule("ikea", SHOPPING),
    StarterRule("הום סנטר", SHOPPING),
    StarterRule("מחסני חשמל", SHOPPING),
    StarterRule("שקם אלקטריק", SHOPPING),
    StarterRule("ksp", SHOPPING),
    StarterRule("באג מחשבים", SHOPPING),
    StarterRule("קסטרו", SHOPPING),
    StarterRule("פוקס", SHOPPING),
    StarterRule("רנואר", SHOPPING),
    StarterRule("גולף", SHOPPING),
    StarterRule("טרמינל איקס", SHOPPING),
    StarterRule("זארה", SHOPPING),
    StarterRule("zara", SHOPPING),
    StarterRule("h&m", SHOPPING),
    StarterRule("אמריקן איגל", SHOPPING),
    StarterRule("ורדינון", SHOPPING),
    StarterRule("שילב", SHOPPING),
    StarterRule("עלי אקספרס", SHOPPING),
    StarterRule("aliexpress", SHOPPING),
    StarterRule("אמזון", SHOPPING),
    StarterRule("amazon", SHOPPING),
    # Leisure. The two cinema chains carry a `noqa` because every
    # letter in them is one ruff treats as confusable with a Latin
    # one, so the string has no unambiguous Hebrew letter left to
    # prove which script it is. They are Hebrew.
    StarterRule("סינמה סיטי", LEISURE),  # noqa: RUF001
    StarterRule("יס פלאנט", LEISURE),  # noqa: RUF001
    StarterRule("גלובוס מקס", LEISURE),
    StarterRule("רב חן", LEISURE),
    StarterRule("לב סינמה", LEISURE),
    StarterRule("נטפליקס", LEISURE),
    StarterRule("netflix", LEISURE),
    StarterRule("ספוטיפיי", LEISURE),
    StarterRule("spotify", LEISURE),
    StarterRule("דיסני", LEISURE),
    StarterRule("disney", LEISURE),
    StarterRule("סטימצקי", LEISURE),
    StarterRule("צומת ספרים", LEISURE),
    StarterRule("הולמס פלייס", LEISURE),
    StarterRule("גו אקטיב", LEISURE),
    StarterRule("איקס פיט", LEISURE),
    StarterRule("קאנטרי קלאב", LEISURE),
    StarterRule("הבימה", LEISURE),
    # Education.
    StarterRule("משרד החינוך", EDUCATION),
    StarterRule("גן ילדים", EDUCATION),
    StarterRule("בית ספר", EDUCATION),
    StarterRule("אוניברסיט", EDUCATION),
    StarterRule("מכללה", EDUCATION),
    StarterRule("ועד הורים", EDUCATION),
    StarterRule("צהרון", EDUCATION),
    StarterRule("מעון", EDUCATION),
    # Giving.
    StarterRule("עמותת", GIFTS),
    StarterRule("תרומה", GIFTS),
    StarterRule("ויצו", GIFTS),
    StarterRule("יד שרה", GIFTS),
    # What a current account says, as opposed to a card.
    #
    # These came from a real bank export and none of them is a
    # merchant: they are the vocabulary the bank itself writes. The
    # card-issuer names matter most of the group. A row on the bank
    # statement reading `ישראכרט` is the monthly card debit - the
    # money moving from the account to the card, both of which the
    # same person owns - and filing it as spending would count the
    # month twice, once here and once as the purchases it paid for.
    StarterRule("כרטיסי אשראי", TRANSFER),
    StarterRule("ישראכרט", TRANSFER),
    StarterRule("לאומי קארד", TRANSFER),
    StarterRule("אמריקן אקספרס", TRANSFER),
    StarterRule("דיינרס", TRANSFER),
    # `כאל` is an issuer and it is also three letters inside
    # `מיכאל`, so it is only ever asked for as part of the phrase a
    # bank actually prints around it.
    StarterRule("הרשאה כאל", TRANSFER),
    StarterRule("העברה מהחשבון", TRANSFER),
    StarterRule("זיכוי מביט", TRANSFER),
    # Securities, deposits and the long-term funds.
    #
    # `נע` is how a bank abbreviates `ניירות ערך` - securities - and
    # `נע-קניה` is a purchase of them. These were filed as plain
    # transfers at first, which kept them out of the spending figures
    # and was half right; they are savings, and a year of them is the
    # answer to a question worth asking, so they have a category.
    #
    # Both directions are here. A sale is not income - it is the same
    # money changing shape the other way - and filing it as income
    # would make a household that rebalanced its portfolio look like
    # one that had a very good month.
    StarterRule("ניירות ערך", SAVINGS),
    StarterRule("נע-קניה", SAVINGS),
    StarterRule("נע-מכירה", SAVINGS),
    StarterRule("קרן השתלמות", SAVINGS),
    StarterRule("קופת גמל", SAVINGS),
    StarterRule("קרן פנסיה", SAVINGS),
    StarterRule("פיקדון", SAVINGS),
    StarterRule("פקדון", SAVINGS),
    StarterRule("תוכנית חיסכון", SAVINGS),
    StarterRule("חסכון", SAVINGS),
    StarterRule("כספומט", OTHER),
    StarterRule("משיכת מזומן", OTHER),
    StarterRule("רכישת מטח", OTHER),
    StarterRule("המרת מטח", OTHER),
    # A tax refund is money coming back, not a tax being paid, so the
    # longer phrase has to be asked before the shorter one it contains.
    StarterRule("מס-הכנסה החזרים", OTHER_INCOME),
    StarterRule("החזרי מס", OTHER_INCOME),
    StarterRule("מס-הכנסה", TAXES),
    # Money moving between places the same person owns.
    StarterRule("פייבוקס", TRANSFER),
    StarterRule("paybox", TRANSFER),
    StarterRule("העברה בנקאית", TRANSFER),
    StarterRule("העברה לחשבון", TRANSFER),
    StarterRule("הפקדה", TRANSFER),
    # Income.
    StarterRule("משכורת", SALARY),
    StarterRule("קצבת", OTHER_INCOME),
    StarterRule("מלגה", OTHER_INCOME),
    StarterRule("דיבידנד", OTHER_INCOME),
    # The bank's own charges.
    StarterRule("דמי כרטיס", OTHER),
    StarterRule("דמי ניהול", OTHER),
    StarterRule("עמלת", OTHER),
    StarterRule("דואר ישראל", OTHER),
    # ---------------------------------------------------------------
    # Generic words, last on purpose.
    #
    # Everything above names a particular business. These name a kind
    # of business, and they are the layer that catches the local shop
    # no shipped list can know: a cafe in Rehovot is not in any chain
    # list, but its name very often contains `קפה`. They sit at the
    # bottom because every one of them is a substring waiting to
    # happen - `מרקט` is inside `סופרמרקט`, `קפה` is inside half the
    # chain names above - and the first match wins.
    # ---------------------------------------------------------------
    StarterRule("סופרמרקט", GROCERIES),
    StarterRule("מרקט", GROCERIES),
    StarterRule("מכולת", GROCERIES),
    StarterRule("חינם", GROCERIES),
    StarterRule("מאפיי", GROCERIES),
    StarterRule("קונדיטוריה", GROCERIES),
    StarterRule("ירקות", GROCERIES),
    StarterRule("בשר", GROCERIES),
    StarterRule("מסעד", EATING_OUT),
    StarterRule("שווארמה", EATING_OUT),
    StarterRule("פלאפל", EATING_OUT),
    StarterRule("חומוס", EATING_OUT),
    StarterRule("סושי", EATING_OUT),
    StarterRule("גלידה", EATING_OUT),
    StarterRule("בורגר", EATING_OUT),
    StarterRule("פיצה", EATING_OUT),
    StarterRule("קפה", EATING_OUT),
    StarterRule("חניון", CAR),
    StarterRule("חניה", CAR),
    StarterRule("מוסך", CAR),
    StarterRule("צמיג", CAR),
    StarterRule("מוניות", TRANSPORT),
    StarterRule("מונית", TRANSPORT),
    StarterRule("אופטיק", HEALTH),
    StarterRule("ביטוח", INSURANCE),
    StarterRule("פרחים", GIFTS),
    StarterRule("מוזיאון", LEISURE),
    StarterRule("תיאטרון", LEISURE),
    StarterRule("חדר כושר", LEISURE),
)


def build_rules(category_ids: dict[str, int]) -> tuple[Rule, ...]:
    """The starter rules, bound to the categories that now exist.

    A pattern whose category is missing from `category_ids` is skipped
    rather than raising. The caller may be seeding into a database where
    somebody has already deleted a category they did not want, and
    refusing to write any rules because one target is gone would be a
    worse answer than writing the rest.
    """
    top = len(STARTER_RULES) * PRIORITY_STEP
    rules: list[Rule] = []
    for index, starter in enumerate(STARTER_RULES):
        category_id = category_ids.get(starter.category)
        if category_id is None:
            continue
        rules.append(
            Rule(
                field=RuleField.MERCHANT,
                match=RuleMatch.CONTAINS,
                pattern=starter.pattern,
                priority=top - index * PRIORITY_STEP,
                set_category_id=category_id,
            )
        )
    return tuple(rules)


__all__ = [
    "EXPENSE_NAMES",
    "INCOME_NAMES",
    "PRIORITY_STEP",
    "SAVINGS",
    "STARTER_RULES",
    "TRANSFER_NAMES",
    "StarterRule",
    "build_rules",
    "default_categories",
]
