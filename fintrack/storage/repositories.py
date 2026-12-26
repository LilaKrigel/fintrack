"""Repositories: the only place that speaks SQL.

Each repository stores and fetches one kind of thing, and every method takes
and returns domain models from `fintrack.core.models` - never a database row.
That boundary is what lets the UI and the service layer be written without any
knowledge of the schema, and what lets the schema change without touching them.

Repositories store and fetch. They hold no business rules: deciding *what* to
save is the caller's job, and the models refuse to be built wrong in the first
place.

Two things here exist for performance, and both matter at 100,000 rows:

* `page()` does not load splits or tags. Loading them per row would be a query
  per transaction, and the table scrolls at sixty frames a second only because
  it does not do that. `get()` loads everything for the one row on screen.
* Filtering and sorting happen in SQL against indexed columns, never in Python
  over a fetched list.

All SQL is parameterised. The only values ever interpolated into a statement
are column names chosen from a fixed allow-list in this module.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime
from enum import StrEnum
from typing import Any, Final, Literal

from fintrack.core.dates import Period, from_iso, to_iso
from fintrack.core.models import (
    Account,
    AccountKind,
    BalanceAssertion,
    BalanceSource,
    Budget,
    BudgetPeriod,
    Category,
    CategoryKind,
    CategorySource,
    ImportBatch,
    Merchant,
    Profile,
    Rule,
    RuleField,
    RuleMatch,
    Split,
    Tag,
    Transaction,
    TransactionStatus,
    Transfer,
)
from fintrack.core.money import Money
from fintrack.storage.audit import AuditLog

DateBasis = Literal["charge", "purchase"]

NOTHING: Final = "0 = 1"
"""A WHERE clause that matches no row.

What "I want rows from these accounts, and the list of accounts is empty"
has to compile to. SQLite has no `IN ()`, and leaving the clause out
altogether is how an empty selection came to mean every row in the
database - see `TransactionFilter`.
"""


class SortBy(StrEnum):
    DATE = "date"
    AMOUNT = "amount"
    MERCHANT = "merchant"
    CATEGORY = "category"


_SORT_COLUMNS: Final[dict[tuple[SortBy, DateBasis], str]] = {
    (SortBy.DATE, "charge"): "t.charge_date",
    (SortBy.DATE, "purchase"): "t.purchase_date",
    (SortBy.AMOUNT, "charge"): "t.amount",
    (SortBy.AMOUNT, "purchase"): "t.amount",
    (SortBy.MERCHANT, "charge"): "COALESCE(m.display_name, t.merchant_raw)",
    (SortBy.MERCHANT, "purchase"): "COALESCE(m.display_name, t.merchant_raw)",
    (SortBy.CATEGORY, "charge"): "c.name",
    (SortBy.CATEGORY, "purchase"): "c.name",
}
"""The allow-list. Nothing else can ever reach an ORDER BY clause."""


def _joins_for(sort_by: SortBy) -> str:
    """Join merchant and category only when the sort needs their names.

    An unnecessary join stops SQLite satisfying ORDER BY from the charge_date
    index, turning a hundred-row page into a full scan and sort of the table.
    """
    if sort_by is SortBy.MERCHANT:
        return "LEFT JOIN merchant m ON m.id = t.merchant_id"
    if sort_by is SortBy.CATEGORY:
        return "LEFT JOIN category c ON c.id = t.category_id"
    return ""


class RepositoryError(Exception):
    """A stored row could not be turned into a domain model, or vice versa."""


# ---------------------------------------------------------------------------
# Filters
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class TransactionFilter:
    """What the transactions screen is currently showing.

    `date_basis` is the setting Israeli users need constantly: "what did I
    spend in November" is answered by purchase date, "what leaves my account in
    November" by charge date, and they are different questions.

    **`None` and `()` are different answers.** On each of the four id
    fields, `None` means "do not restrict by this" and an empty tuple means
    "restrict to nothing". They used to be the same thing, because
    `if self.account_ids:` is false for both - so a caller that worked out
    *which* accounts it wanted, and found none, was handed every row in the
    database. `figures.cash_account_ids` used to return an empty tuple
    for a person whose only account is a credit card, and the calendar, the
    end-of-month projection and the Overview's "coming up" list all passed
    it straight in: every card purchase was drawn as cash leaving a current
    account the person does not have. That function no longer produces an
    empty tuple for them - but the distinction drawn here is what made it
    safe to change, and it holds for every other caller that works out a
    set of ids and finds none.

    The direction of the mistake is what makes it worth this paragraph. An
    empty selection falling back to "everything" is a filter that shows
    more than it was asked for, and nothing on screen says so.
    """

    account_ids: tuple[int, ...] | None = None
    category_ids: tuple[int, ...] | None = None
    merchant_ids: tuple[int, ...] | None = None
    tag_ids: tuple[int, ...] | None = None
    period: Period | None = None
    date_basis: DateBasis = "charge"
    amount_min: Money | None = None
    amount_max: Money | None = None
    search: str | None = None
    status: TransactionStatus | None = None
    include_transfers: bool = True
    only_uncategorised: bool = False
    import_id: int | None = None

    def where(self) -> tuple[str, list[Any]]:
        """The WHERE clause and its parameters. Everything is a placeholder."""
        clauses: list[str] = []
        params: list[Any] = []

        def in_clause(column: str, values: tuple[int, ...]) -> None:
            if not values:
                # `IN ()` is not valid SQL, so an empty selection is said
                # outright. Returning no clause at all is what used to
                # happen, and that is the one answer it must not be.
                clauses.append(NOTHING)
                return
            clauses.append(f"{column} IN ({','.join('?' * len(values))})")
            params.extend(values)

        if self.account_ids is not None:
            in_clause("t.account_id", self.account_ids)
        if self.category_ids is not None:
            in_clause("t.category_id", self.category_ids)
        if self.merchant_ids is not None:
            in_clause("t.merchant_id", self.merchant_ids)
        if self.tag_ids is not None:
            if not self.tag_ids:
                # Kept although a mutation cannot tell it from the
                # `else` below. SQLite permits an empty `IN ()` - most
                # engines do not - so the subquery would also find
                # nothing and the answer would come out the same by
                # accident of one dialect's tolerance. Deleting this
                # would leave the rule "an empty selection selects
                # nothing" resting on that tolerance, and would send a
                # pointless subquery for a result already known.
                clauses.append(NOTHING)
            else:
                placeholders = ",".join("?" * len(self.tag_ids))
                clauses.append(
                    "t.id IN (SELECT transaction_id FROM transaction_tag "
                    f"WHERE tag_id IN ({placeholders}))"
                )
                params.extend(self.tag_ids)

        if self.period is not None:
            column = "t.charge_date" if self.date_basis == "charge" else "t.purchase_date"
            clauses.append(f"{column} BETWEEN ? AND ?")
            params.extend([to_iso(self.period.start), to_iso(self.period.end)])

        if self.amount_min is not None:
            clauses.append("t.amount >= ?")
            params.append(self.amount_min.agorot)
        if self.amount_max is not None:
            clauses.append("t.amount <= ?")
            params.append(self.amount_max.agorot)

        if self.status is not None:
            clauses.append("t.status = ?")
            params.append(str(self.status))
        if not self.include_transfers:
            # Two ways a row can be a transfer, and for a long time only
            # one of them was asked about.
            #
            # `transfer_id` is the strong one: two rows the matcher has
            # paired, money seen leaving one account and arriving in
            # another. That pairing needs both sides, and a household
            # that imports a bank statement and a card statement has
            # only one side of the biggest transfer it makes - the
            # monthly card debit. The bank writes something like
            # `1234 - כרטיסי אשראי` and takes the month in one go; the
            # card file holds the individual purchases that
            # debit paid for. Nothing pairs them, so `transfer_id` is
            # null on both.
            #
            # The category is the other way, and it is the one a person
            # can actually set. A row filed under a category of kind
            # `transfer` has been declared not-spending, whether by a
            # starter rule or by hand. Until this clause existed that
            # declaration changed nothing: the Overview, the Budget and
            # every report still added the card debit to November's
            # spending and then added the same month's purchases on top,
            # so a ledger holding both files counted its card twice and
            # read about twice as expensive as the household was.
            #
            # A subquery rather than a join because `where()` is spliced
            # into half a dozen statements - `page`, `count`, `total`,
            # `totals_by_category` - and only some of them join anything.
            # `category` is tiny and the planner runs this once.
            clauses.append("t.transfer_id IS NULL")
            clauses.append(
                "(t.category_id IS NULL OR t.category_id NOT IN "
                "(SELECT id FROM category WHERE kind = ?))"
            )
            params.append(str(CategoryKind.TRANSFER))
        if self.only_uncategorised:
            clauses.append("t.category_id IS NULL")
        if self.import_id is not None:
            clauses.append("t.import_id = ?")
            params.append(self.import_id)

        if self.search:
            clauses.append("t.id IN (SELECT rowid FROM txn_fts WHERE txn_fts MATCH ?)")
            params.append(_fts_query(self.search))

        return (" AND ".join(clauses) if clauses else "1=1"), params


def _fts_query(text: str) -> str:
    """Turn what a person typed into an FTS5 query they meant.

    Each word becomes a prefix match, and everything is quoted, so punctuation
    in a merchant name cannot be read as FTS syntax and blow up the search.
    """
    words = [w for w in text.replace('"', " ").split() if w]
    if not words:
        return '""'
    return " ".join(f'"{word}"*' for word in words)


# ---------------------------------------------------------------------------
# Row <-> model mapping
# ---------------------------------------------------------------------------


def _money(value: Any) -> Money:
    return Money.from_agorot(int(value))


def _optional_money(value: Any) -> Money | None:
    return None if value is None else Money.from_agorot(int(value))


def _to_account(row: Any) -> Account:
    return Account(
        id=row["id"],
        profile_id=row["profile_id"],
        name=row["name"],
        kind=AccountKind(row["kind"]),
        institution=row["institution"],
        currency=row["currency"],
        opening_balance=_money(row["opening_balance"]),
        opening_date=from_iso(row["opening_date"]),
        charge_day=row["charge_day"],
        is_closed=bool(row["is_closed"]),
        display_order=row["display_order"],
    )


def _to_category(row: Any) -> Category:
    return Category(
        id=row["id"],
        parent_id=row["parent_id"],
        name=row["name"],
        kind=CategoryKind(row["kind"]),
        icon=row["icon"],
        color=row["color"],
        display_order=row["display_order"],
    )


def _to_merchant(row: Any) -> Merchant:
    return Merchant(
        id=row["id"],
        display_name=row["display_name"],
        normalized_key=row["normalized_key"],
        default_category_id=row["default_category_id"],
    )


def _to_transaction(
    row: Any, *, splits: tuple[Split, ...] = (), tags: frozenset[str] = frozenset()
) -> Transaction:
    return Transaction(
        id=row["id"],
        account_id=row["account_id"],
        purchase_date=from_iso(row["purchase_date"]),
        charge_date=from_iso(row["charge_date"]),
        dates_are_same_source=bool(row["dates_are_same_source"]),
        amount=_money(row["amount"]),
        currency=row["currency"],
        original_amount=_optional_money(row["original_amount"]),
        original_currency=row["original_currency"],
        merchant_raw=row["merchant_raw"],
        merchant_id=row["merchant_id"],
        category_id=row["category_id"],
        note=row["note"],
        status=TransactionStatus(row["status"]),
        transfer_id=row["transfer_id"],
        installment_id=row["installment_id"],
        installment_number=row["installment_number"],
        billing_cycle_id=row["billing_cycle_id"],
        refund_of_txn_id=row["refund_of_txn_id"],
        import_id=row["import_id"],
        source_row=row["source_row"],
        identity_hash=row["identity_hash"],
        occurrence_index=row["occurrence_index"],
        category_source=(
            CategorySource(row["category_source"]) if row["category_source"] else None
        ),
        confidence=row["confidence"],
        splits=splits,
        tags=tags,
        created_at=datetime.fromisoformat(row["created_at"]) if row["created_at"] else None,
    )


# ---------------------------------------------------------------------------
# Repositories
# ---------------------------------------------------------------------------


class _Repository:
    """Shared plumbing. Each subclass owns one table."""

    def __init__(self, connect: Any) -> None:
        self._connect = connect

    @property
    def _db(self) -> Any:
        return self._connect()


class ProfileRepository(_Repository):
    def add(self, profile: Profile) -> Profile:
        cursor = self._db.execute(
            "INSERT INTO profile (name, color, display_order) VALUES (?, ?, ?)",
            (profile.name, profile.color, profile.display_order),
        )
        return replace(profile, id=int(cursor.lastrowid))

    def list_all(self) -> list[Profile]:
        return [
            Profile(id=r["id"], name=r["name"], color=r["color"], display_order=r["display_order"])
            for r in self._db.execute("SELECT * FROM profile ORDER BY display_order, name")
        ]


class AccountRepository(_Repository):
    def add(self, account: Account) -> Account:
        cursor = self._db.execute(
            """INSERT INTO account (profile_id, name, kind, institution, currency,
                                    opening_balance, opening_date, charge_day,
                                    is_closed, display_order)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                account.profile_id,
                account.name,
                str(account.kind),
                account.institution,
                account.currency,
                account.opening_balance.agorot,
                to_iso(account.opening_date),
                account.charge_day,
                int(account.is_closed),
                account.display_order,
            ),
        )
        return self.get(int(cursor.lastrowid))

    def get(self, account_id: int) -> Account:
        row = self._db.execute("SELECT * FROM account WHERE id = ?", (account_id,)).fetchone()
        if row is None:
            raise RepositoryError(f"no account with id {account_id}")
        return _to_account(row)

    def find(self, account_id: int) -> Account | None:
        row = self._db.execute("SELECT * FROM account WHERE id = ?", (account_id,)).fetchone()
        return None if row is None else _to_account(row)

    def list_all(self, *, include_closed: bool = False) -> list[Account]:
        sql = "SELECT * FROM account"
        if not include_closed:
            sql += " WHERE is_closed = 0"
        sql += " ORDER BY display_order, name"
        return [_to_account(r) for r in self._db.execute(sql)]

    def update(self, account: Account) -> None:
        if account.id is None:
            raise RepositoryError("cannot update an account that has no id")
        self._db.execute(
            """UPDATE account SET profile_id = ?, name = ?, kind = ?, institution = ?,
                                  currency = ?, opening_balance = ?, opening_date = ?,
                                  charge_day = ?, is_closed = ?, display_order = ?
               WHERE id = ?""",
            (
                account.profile_id,
                account.name,
                str(account.kind),
                account.institution,
                account.currency,
                account.opening_balance.agorot,
                to_iso(account.opening_date),
                account.charge_day,
                int(account.is_closed),
                account.display_order,
                account.id,
            ),
        )

    def delete(self, account_id: int) -> None:
        self._db.execute("DELETE FROM account WHERE id = ?", (account_id,))

    def balance(self, account_id: int, *, as_of: Any = None) -> Money:
        """Opening balance plus everything since - the figure reconciliation
        compares against the statement."""
        account = self.get(account_id)
        sql = "SELECT COALESCE(SUM(amount), 0) FROM txn WHERE account_id = ?"
        params: list[Any] = [account_id]
        if as_of is not None:
            sql += " AND charge_date <= ?"
            params.append(to_iso(as_of))
        total = self._db.execute(sql, params).fetchone()[0]
        return account.opening_balance + Money.from_agorot(int(total))

    # -- balance assertions, for reconciliation ----------------------------

    def add_assertion(self, assertion: BalanceAssertion) -> None:
        self._db.execute(
            """INSERT OR REPLACE INTO balance_assertion (account_id, as_of, balance, source)
               VALUES (?, ?, ?, ?)""",
            (
                assertion.account_id,
                to_iso(assertion.as_of),
                assertion.balance.agorot,
                str(assertion.source),
            ),
        )

    def assertions(self, account_id: int) -> list[BalanceAssertion]:
        return [
            BalanceAssertion(
                id=r["id"],
                account_id=r["account_id"],
                as_of=from_iso(r["as_of"]),
                balance=_money(r["balance"]),
                source=BalanceSource(r["source"]),
            )
            for r in self._db.execute(
                "SELECT * FROM balance_assertion WHERE account_id = ? ORDER BY as_of",
                (account_id,),
            )
        ]


class CategoryRepository(_Repository):
    def add(self, category: Category) -> Category:
        cursor = self._db.execute(
            """INSERT INTO category (parent_id, name, kind, icon, color, display_order)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (
                category.parent_id,
                category.name,
                str(category.kind),
                category.icon,
                category.color,
                category.display_order,
            ),
        )
        return self.get(int(cursor.lastrowid))

    def get(self, category_id: int) -> Category:
        row = self._db.execute("SELECT * FROM category WHERE id = ?", (category_id,)).fetchone()
        if row is None:
            raise RepositoryError(f"no category with id {category_id}")
        return _to_category(row)

    def list_all(self) -> list[Category]:
        return [
            _to_category(r)
            for r in self._db.execute("SELECT * FROM category ORDER BY display_order, name")
        ]

    def children_of(self, parent_id: int | None) -> list[Category]:
        if parent_id is None:
            rows = self._db.execute("SELECT * FROM category WHERE parent_id IS NULL ORDER BY name")
        else:
            rows = self._db.execute(
                "SELECT * FROM category WHERE parent_id = ? ORDER BY name", (parent_id,)
            )
        return [_to_category(r) for r in rows]

    def delete(self, category_id: int) -> None:
        self._db.execute("DELETE FROM category WHERE id = ?", (category_id,))


class MerchantRepository(_Repository):
    def add(self, merchant: Merchant) -> Merchant:
        cursor = self._db.execute(
            """INSERT INTO merchant (display_name, normalized_key, default_category_id)
               VALUES (?, ?, ?)""",
            (merchant.display_name, merchant.normalized_key, merchant.default_category_id),
        )
        return self.get(int(cursor.lastrowid))

    def get(self, merchant_id: int) -> Merchant:
        row = self._db.execute("SELECT * FROM merchant WHERE id = ?", (merchant_id,)).fetchone()
        if row is None:
            raise RepositoryError(f"no merchant with id {merchant_id}")
        return _to_merchant(row)

    def find_by_key(self, normalized_key: str) -> Merchant | None:
        row = self._db.execute(
            "SELECT * FROM merchant WHERE normalized_key = ?", (normalized_key,)
        ).fetchone()
        return None if row is None else _to_merchant(row)

    def list_all(self) -> list[Merchant]:
        return [
            _to_merchant(r)
            for r in self._db.execute("SELECT * FROM merchant ORDER BY display_name")
        ]

    def add_alias(self, merchant_id: int, raw_text: str) -> None:
        self._db.execute(
            "INSERT OR IGNORE INTO merchant_alias (merchant_id, raw_text) VALUES (?, ?)",
            (merchant_id, raw_text),
        )

    def find_by_alias(self, raw_text: str) -> Merchant | None:
        row = self._db.execute(
            """SELECT m.* FROM merchant m
               JOIN merchant_alias a ON a.merchant_id = m.id
               WHERE a.raw_text = ?""",
            (raw_text,),
        ).fetchone()
        return None if row is None else _to_merchant(row)


class TagRepository(_Repository):
    def add(self, tag: Tag) -> Tag:
        cursor = self._db.execute(
            "INSERT INTO tag (name, color) VALUES (?, ?)", (tag.name, tag.color)
        )
        return Tag(id=int(cursor.lastrowid), name=tag.name, color=tag.color)

    def list_all(self) -> list[Tag]:
        return [
            Tag(id=r["id"], name=r["name"], color=r["color"])
            for r in self._db.execute("SELECT * FROM tag ORDER BY name")
        ]

    def find_by_name(self, name: str) -> Tag | None:
        row = self._db.execute("SELECT * FROM tag WHERE name = ?", (name,)).fetchone()
        return None if row is None else Tag(id=row["id"], name=row["name"], color=row["color"])

    def attach(self, transaction_id: int, tag_id: int) -> None:
        self._db.execute(
            "INSERT OR IGNORE INTO transaction_tag (transaction_id, tag_id) VALUES (?, ?)",
            (transaction_id, tag_id),
        )

    def detach(self, transaction_id: int, tag_id: int) -> None:
        self._db.execute(
            "DELETE FROM transaction_tag WHERE transaction_id = ? AND tag_id = ?",
            (transaction_id, tag_id),
        )

    def names_for(self, transaction_id: int) -> frozenset[str]:
        return frozenset(
            r["name"]
            for r in self._db.execute(
                """SELECT g.name FROM tag g
                   JOIN transaction_tag tt ON tt.tag_id = g.id
                   WHERE tt.transaction_id = ?""",
                (transaction_id,),
            )
        )


class RuleRepository(_Repository):
    def add(self, rule: Rule) -> Rule:
        cursor = self._db.execute(
            """INSERT INTO rule (priority, field, match_type, pattern, amount_min, amount_max,
                                 account_id, set_category_id, set_merchant_id, set_tag_id, enabled)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                rule.priority,
                str(rule.field),
                str(rule.match),
                rule.pattern,
                rule.amount_min.agorot if rule.amount_min else None,
                rule.amount_max.agorot if rule.amount_max else None,
                rule.account_id,
                rule.set_category_id,
                rule.set_merchant_id,
                rule.set_tag_id,
                int(rule.enabled),
            ),
        )
        return self.get(int(cursor.lastrowid))

    def get(self, rule_id: int) -> Rule:
        row = self._db.execute("SELECT * FROM rule WHERE id = ?", (rule_id,)).fetchone()
        if row is None:
            raise RepositoryError(f"no rule with id {rule_id}")
        return self._to_rule(row)

    def list_all(self, *, enabled_only: bool = False) -> list[Rule]:
        sql = "SELECT * FROM rule"
        if enabled_only:
            sql += " WHERE enabled = 1"
        sql += " ORDER BY priority DESC, id"
        return [self._to_rule(r) for r in self._db.execute(sql)]

    def set_priority(self, rule_id: int, priority: int) -> None:
        """Move one rule up or down the order.

        Written for the starter set's top-up. Priority is position, and
        position decides which of two matching rules wins; when the
        shipped list grows, a rule that has been in the database since
        an earlier version is numbered against the old list's length
        and the ones added now against the new one, which puts almost
        every new rule above almost every old one regardless of where
        the list actually declares them. Re-stamping the whole shipped
        set is the only way the declared order survives an upgrade.
        """
        self._db.execute("UPDATE rule SET priority = ? WHERE id = ?", (priority, rule_id))

    def delete(self, rule_id: int) -> None:
        self._db.execute("DELETE FROM rule WHERE id = ?", (rule_id,))

    @staticmethod
    def _to_rule(row: Any) -> Rule:
        return Rule(
            id=row["id"],
            priority=row["priority"],
            field=RuleField(row["field"]),
            match=RuleMatch(row["match_type"]),
            pattern=row["pattern"],
            amount_min=_optional_money(row["amount_min"]),
            amount_max=_optional_money(row["amount_max"]),
            account_id=row["account_id"],
            set_category_id=row["set_category_id"],
            set_merchant_id=row["set_merchant_id"],
            set_tag_id=row["set_tag_id"],
            enabled=bool(row["enabled"]),
        )


class SettingRepository(_Repository):
    """The `setting` table: strings the program keeps about this ledger.

    Created in migration 001 and, until now, never read or written by
    anything - one of the tables the schema laid down ahead of its
    users. Its first user is the starter set's top-up, which has to
    tell two situations apart that look identical in the rule table: a
    pattern that is absent because this version of the program has
    never offered it, and a pattern that is absent because the user
    threw it away. Nothing in the rules themselves records the
    difference, so a note of what has been offered is kept here.

    Deliberately strings and not JSON. A settings table that holds
    structured documents becomes a second schema with no migrations.
    """

    def get(self, key: str, default: str = "") -> str:
        row = self._db.execute("SELECT value FROM setting WHERE key = ?", (key,)).fetchone()
        return default if row is None else str(row["value"])

    def set(self, key: str, value: str) -> None:
        self._db.execute(
            "INSERT INTO setting (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, value),
        )

    def delete(self, key: str) -> None:
        self._db.execute("DELETE FROM setting WHERE key = ?", (key,))


class TransferRepository(_Repository):
    """The `transfer` table: two ledger rows that are one movement.

    Laid down in migration 001 and, like `setting`, never written by
    anything until now. `core/transfers.py` has been able to find the
    pairs since S29 and there was nowhere to put the answer, so the one
    number a household most wants right - what they actually spent -
    counted every move between their own accounts as spending on one
    side and income on the other.

    **Linking is two writes, and both of them matter.** The row here
    records the pair and how sure the matcher was; `txn.transfer_id` on
    each leg is what every query reads, because a filter that had to
    join this table to decide whether a row was spending would be a
    join on the hottest path in the program.
    """

    def add(self, transfer: Transfer) -> Transfer:
        cursor = self._db.execute(
            "INSERT INTO transfer (out_txn_id, in_txn_id, confidence, confirmed) "
            "VALUES (?, ?, ?, ?)",
            (
                transfer.out_txn_id,
                transfer.in_txn_id,
                transfer.confidence,
                int(transfer.confirmed),
            ),
        )
        transfer_id = int(cursor.lastrowid)
        self._db.execute(
            "UPDATE txn SET transfer_id = ? WHERE id IN (?, ?)",
            (transfer_id, transfer.out_txn_id, transfer.in_txn_id),
        )
        return replace(transfer, id=transfer_id)

    def get(self, transfer_id: int) -> Transfer:
        row = self._db.execute("SELECT * FROM transfer WHERE id = ?", (transfer_id,)).fetchone()
        if row is None:
            raise RepositoryError(f"no transfer with id {transfer_id}")
        return _to_transfer(row)

    def list_all(self) -> list[Transfer]:
        return [_to_transfer(r) for r in self._db.execute("SELECT * FROM transfer ORDER BY id")]

    def unlink(self, transfer_id: int) -> None:
        """Undo one pairing, leaving both rows in the ledger.

        A wrong match is the expensive mistake `core/transfers.py` is built
        to avoid, so being able to take one apart is not optional: without
        this, a mistaken link would quietly remove a real expense from every
        report with nothing a person could do about it.
        """
        self._db.execute("UPDATE txn SET transfer_id = NULL WHERE transfer_id = ?", (transfer_id,))
        self._db.execute("DELETE FROM transfer WHERE id = ?", (transfer_id,))


def _to_transfer(row: Any) -> Transfer:
    return Transfer(
        id=row["id"],
        out_txn_id=row["out_txn_id"],
        in_txn_id=row["in_txn_id"],
        confidence=row["confidence"],
        confirmed=bool(row["confirmed"]),
    )


class BudgetRepository(_Repository):
    def add(self, budget: Budget) -> Budget:
        cursor = self._db.execute(
            """INSERT OR REPLACE INTO budget (category_id, period_type, period_start,
                                              amount, rollover)
               VALUES (?, ?, ?, ?, ?)""",
            (
                budget.category_id,
                str(budget.period),
                to_iso(budget.period_start),
                budget.amount.agorot,
                int(budget.rollover),
            ),
        )
        return replace(budget, id=int(cursor.lastrowid))

    def for_period(self, period: BudgetPeriod, period_start: Any) -> list[Budget]:
        return [
            Budget(
                id=r["id"],
                category_id=r["category_id"],
                period=BudgetPeriod(r["period_type"]),
                period_start=from_iso(r["period_start"]),
                amount=_money(r["amount"]),
                rollover=bool(r["rollover"]),
            )
            for r in self._db.execute(
                "SELECT * FROM budget WHERE period_type = ? AND period_start = ?",
                (str(period), to_iso(period_start)),
            )
        ]


class ImportRepository(_Repository):
    def add(self, batch: ImportBatch) -> ImportBatch:
        cursor = self._db.execute(
            """INSERT INTO import_batch (file_name, file_hash, template_id, imported_at,
                                         row_count, committed)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (
                batch.file_name,
                batch.file_hash,
                batch.template_id,
                batch.imported_at.isoformat(),
                batch.row_count,
                int(batch.committed),
            ),
        )
        return replace(batch, id=int(cursor.lastrowid))

    def get(self, batch_id: int) -> ImportBatch:
        row = self._db.execute("SELECT * FROM import_batch WHERE id = ?", (batch_id,)).fetchone()
        if row is None:
            raise RepositoryError(f"no import batch with id {batch_id}")
        return ImportBatch(
            id=row["id"],
            file_name=row["file_name"],
            file_hash=row["file_hash"],
            template_id=row["template_id"],
            imported_at=datetime.fromisoformat(row["imported_at"]),
            row_count=row["row_count"],
            committed=bool(row["committed"]),
        )

    def list_all(self) -> list[ImportBatch]:
        """Every import, most recent first.

        Ties break on id, because two imports a moment apart can share a
        timestamp: Windows resolved the clock to about 15.6 ms until Python
        3.13. Without the tie-break the history list would shuffle its own
        rows between calls (work package S15).
        """
        return [
            self.get(r["id"])
            for r in self._db.execute(
                "SELECT id FROM import_batch ORDER BY imported_at DESC, id DESC"
            )
        ]

    def mark_committed(self, batch_id: int, row_count: int) -> None:
        self._db.execute(
            "UPDATE import_batch SET committed = 1, row_count = ? WHERE id = ?",
            (row_count, batch_id),
        )

    def has_file_hash(self, file_hash: str) -> bool:
        row = self._db.execute(
            "SELECT 1 FROM import_batch WHERE file_hash = ? AND committed = 1", (file_hash,)
        ).fetchone()
        return row is not None


# ---------------------------------------------------------------------------
# Transactions - the one with the performance requirement
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class CategoryTotal:
    category_id: int | None
    category_name: str | None
    total: Money
    count: int


class TransactionRepository(_Repository):
    _COLUMNS: Final = (
        "account_id, purchase_date, charge_date, dates_are_same_source, amount, currency, "
        "original_amount, original_currency, merchant_raw, merchant_id, category_id, note, "
        "status, transfer_id, installment_id, installment_number, billing_cycle_id, "
        "refund_of_txn_id, import_id, source_row, identity_hash, occurrence_index, "
        "category_source, confidence, created_at"
    )

    @staticmethod
    def _values(t: Transaction) -> tuple[Any, ...]:
        return (
            t.account_id,
            to_iso(t.purchase_date),
            to_iso(t.charge_date),
            int(t.dates_are_same_source),
            t.amount.agorot,
            t.currency,
            t.original_amount.agorot if t.original_amount else None,
            t.original_currency,
            t.merchant_raw,
            t.merchant_id,
            t.category_id,
            t.note,
            str(t.status),
            t.transfer_id,
            t.installment_id,
            t.installment_number,
            t.billing_cycle_id,
            t.refund_of_txn_id,
            t.import_id,
            t.source_row,
            t.identity_hash,
            t.occurrence_index,
            str(t.category_source) if t.category_source else None,
            t.confidence,
            (t.created_at or datetime.now()).isoformat(),
        )

    # -- writing -----------------------------------------------------------

    def add(self, transaction: Transaction) -> Transaction:
        placeholders = ",".join("?" * len(self._values(transaction)))
        cursor = self._db.execute(
            f"INSERT INTO txn ({self._COLUMNS}) VALUES ({placeholders})",
            self._values(transaction),
        )
        new_id = int(cursor.lastrowid)
        for split in transaction.splits:
            self._add_split(new_id, split)
        return self.get(new_id)

    def add_many(self, transactions: Iterable[Transaction]) -> int:
        """Bulk insert. One statement for the whole file, not one per row."""
        rows = [self._values(t) for t in transactions]
        if not rows:
            return 0
        placeholders = ",".join("?" * len(rows[0]))
        self._db.executemany(f"INSERT INTO txn ({self._COLUMNS}) VALUES ({placeholders})", rows)
        return len(rows)

    def _add_split(self, transaction_id: int, split: Split) -> None:
        self._db.execute(
            "INSERT INTO split (transaction_id, category_id, amount, note) VALUES (?, ?, ?, ?)",
            (transaction_id, split.category_id, split.amount.agorot, split.note),
        )

    def set_splits(self, transaction_id: int, splits: Sequence[Split]) -> None:
        """Replace a transaction's splits. The models have already checked
        that they sum to the parent."""
        self._db.execute("DELETE FROM split WHERE transaction_id = ?", (transaction_id,))
        for split in splits:
            self._add_split(transaction_id, split)

    def update(self, transaction: Transaction) -> None:
        if transaction.id is None:
            raise RepositoryError("cannot update a transaction that has no id")
        assignments = ", ".join(f"{c.strip()} = ?" for c in self._COLUMNS.split(","))
        self._db.execute(
            f"UPDATE txn SET {assignments} WHERE id = ?",
            (*self._values(transaction), transaction.id),
        )

    def set_category(
        self,
        transaction_ids: Sequence[int],
        category_id: int | None,
        source: CategorySource,
        confidence: int | None = None,
    ) -> int:
        """Re-categorise many transactions at once, for the bulk edit path."""
        if not transaction_ids:
            return 0
        placeholders = ",".join("?" * len(transaction_ids))
        cursor = self._db.execute(
            f"""UPDATE txn SET category_id = ?, category_source = ?, confidence = ?
                WHERE id IN ({placeholders})""",
            (category_id, str(source), confidence, *transaction_ids),
        )
        return int(cursor.rowcount)

    def delete(self, transaction_id: int) -> None:
        self._db.execute("DELETE FROM txn WHERE id = ?", (transaction_id,))

    def delete_by_import(self, import_id: int) -> int:
        """Reverse a whole import. The unit of undo."""
        cursor = self._db.execute("DELETE FROM txn WHERE import_id = ?", (import_id,))
        return int(cursor.rowcount)

    def count_by_import(self, import_id: int) -> int:
        """How many rows one import put in the ledger.

        Asked before an undo, so that the result can say how many rows went
        rather than "done" (work package S15).
        """
        row = self._db.execute(
            "SELECT COUNT(*) FROM txn WHERE import_id = ?", (import_id,)
        ).fetchone()
        return int(row[0])

    # -- reading -----------------------------------------------------------

    def get(self, transaction_id: int) -> Transaction:
        """One transaction, with its splits and tags - for the detail pane."""
        row = self._db.execute("SELECT * FROM txn WHERE id = ?", (transaction_id,)).fetchone()
        if row is None:
            raise RepositoryError(f"no transaction with id {transaction_id}")
        splits = tuple(
            Split(
                id=s["id"],
                transaction_id=s["transaction_id"],
                category_id=s["category_id"],
                amount=_money(s["amount"]),
                note=s["note"],
            )
            for s in self._db.execute(
                "SELECT * FROM split WHERE transaction_id = ? ORDER BY id", (transaction_id,)
            )
        )
        tags = frozenset(
            r["name"]
            for r in self._db.execute(
                """SELECT g.name FROM tag g JOIN transaction_tag tt ON tt.tag_id = g.id
                   WHERE tt.transaction_id = ?""",
                (transaction_id,),
            )
        )
        return _to_transaction(row, splits=splits, tags=tags)

    def page(
        self,
        filters: TransactionFilter | None = None,
        *,
        sort_by: SortBy = SortBy.DATE,
        descending: bool = True,
        limit: int = 100,
        offset: int = 0,
    ) -> list[Transaction]:
        """One screenful.

        Deliberately does not load splits or tags: that would be a query per
        row, and the table has to stay smooth at a hundred thousand of them.
        The detail pane calls `get()` for the single selected row instead.
        """
        active = filters or TransactionFilter()
        where, params = active.where()
        column = _SORT_COLUMNS[(sort_by, active.date_basis)]
        direction = "DESC" if descending else "ASC"
        rows = self._db.execute(
            f"""SELECT t.* FROM txn t
                {_joins_for(sort_by)}
                WHERE {where}
                ORDER BY {column} {direction}, t.id {direction}
                LIMIT ? OFFSET ?""",
            (*params, limit, offset),
        ).fetchall()
        return [_to_transaction(r) for r in rows]

    def count(self, filters: TransactionFilter | None = None) -> int:
        where, params = (filters or TransactionFilter()).where()
        return int(
            self._db.execute(f"SELECT COUNT(*) FROM txn t WHERE {where}", params).fetchone()[0]
        )

    def total(self, filters: TransactionFilter | None = None) -> Money:
        where, params = (filters or TransactionFilter()).where()
        value = self._db.execute(
            f"SELECT COALESCE(SUM(t.amount), 0) FROM txn t WHERE {where}", params
        ).fetchone()[0]
        return Money.from_agorot(int(value))

    def totals_by_category(self, filters: TransactionFilter | None = None) -> list[CategoryTotal]:
        """What the 'where did the money go' report is built from.

        Transfers are excluded by passing `include_transfers=False` in the
        filter; this method does not decide that for the caller.
        """
        where, params = (filters or TransactionFilter()).where()
        rows = self._db.execute(
            f"""SELECT t.category_id AS cid, c.name AS cname,
                       COALESCE(SUM(t.amount), 0) AS total, COUNT(*) AS n
                FROM txn t
                LEFT JOIN category c ON c.id = t.category_id
                WHERE {where}
                GROUP BY t.category_id
                ORDER BY total ASC""",
            params,
        ).fetchall()
        return [
            CategoryTotal(
                category_id=r["cid"],
                category_name=r["cname"],
                total=Money.from_agorot(int(r["total"])),
                count=int(r["n"]),
            )
            for r in rows
        ]

    def exists(self, account_id: int, identity_hash: str, occurrence_index: int) -> bool:
        """The deduplication question, answered against the unique index."""
        row = self._db.execute(
            """SELECT 1 FROM txn
               WHERE account_id = ? AND identity_hash = ? AND occurrence_index = ?""",
            (account_id, identity_hash, occurrence_index),
        ).fetchone()
        return row is not None

    def occurrence_count(self, account_id: int, identity_hash: str) -> int:
        """How many rows with this identity are stored.

        Deliberately not `max_occurrence_index() + 1`: deleting one of three
        identical charges leaves a gap, and deduplication needs the number of
        rows that are actually there (work package S14).
        """
        row = self._db.execute(
            "SELECT COUNT(*) FROM txn WHERE account_id = ? AND identity_hash = ?",
            (account_id, identity_hash),
        ).fetchone()
        return int(row[0])

    def max_occurrence_index(self, account_id: int, identity_hash: str) -> int | None:
        row = self._db.execute(
            "SELECT MAX(occurrence_index) FROM txn WHERE account_id = ? AND identity_hash = ?",
            (account_id, identity_hash),
        ).fetchone()
        return None if row[0] is None else int(row[0])


# ---------------------------------------------------------------------------
# The set of them
# ---------------------------------------------------------------------------


@dataclass
class Repositories:
    """Every repository, over one database.

    The service layer takes this and nothing else; it never sees a connection.
    """

    profiles: ProfileRepository = field(init=False)
    accounts: AccountRepository = field(init=False)
    categories: CategoryRepository = field(init=False)
    merchants: MerchantRepository = field(init=False)
    tags: TagRepository = field(init=False)
    rules: RuleRepository = field(init=False)
    settings: SettingRepository = field(init=False)
    transfers: TransferRepository = field(init=False)
    budgets: BudgetRepository = field(init=False)
    imports: ImportRepository = field(init=False)
    transactions: TransactionRepository = field(init=False)
    audit: AuditLog = field(init=False)
    """The journal (work package S08). It sits here rather than beside the
    repositories' callers so that a write and the record of it go through one
    object and therefore one transaction."""

    def __init__(self, database: Any) -> None:
        self._database = database
        connect = database.connection
        self.profiles = ProfileRepository(connect)
        self.accounts = AccountRepository(connect)
        self.categories = CategoryRepository(connect)
        self.merchants = MerchantRepository(connect)
        self.tags = TagRepository(connect)
        self.rules = RuleRepository(connect)
        self.settings = SettingRepository(connect)
        self.transfers = TransferRepository(connect)
        self.budgets = BudgetRepository(connect)
        self.imports = ImportRepository(connect)
        self.transactions = TransactionRepository(connect)
        self.audit = AuditLog(connect)

    @property
    def database(self) -> Any:
        """The database these repositories sit on.

        Exposed for the handful of callers that need the file rather
        than its rows - refreshing query-planner statistics after an
        import, which is S56's.
        """
        return self._database

    @property
    def connection(self) -> Any:
        return self._database.connection()

    def transaction(self) -> _Unit:
        """A unit of work: everything inside commits together or not at all."""
        return _Unit(self._database.connection())


class _Unit:
    """All-or-nothing. Used by import commit, which must never land half a file."""

    def __init__(self, connection: Any) -> None:
        self._connection = connection

    def __enter__(self) -> Any:
        self._connection.execute("BEGIN")
        return self._connection

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        if exc_type is None:
            self._connection.execute("COMMIT")
        else:
            self._connection.execute("ROLLBACK")
