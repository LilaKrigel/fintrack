-- FinTrack Local - initial schema (migration 001)
--
-- Conventions, which the whole project depends on:
--
--   * Every money column is INTEGER agorot. There is no REAL anywhere in this
--     file, on purpose. See docs/DESIGN.md section 3.
--   * Every date is TEXT in ISO-8601 'YYYY-MM-DD', enforced by a GLOB check so
--     a wrongly-parsed date fails loudly instead of sorting strangely later.
--   * Amounts are signed: negative means money left the account. There are no
--     separate debit and credit columns past the ingest layer.
--   * The ledger table is called `txn`, not `transaction`, because the latter
--     is a reserved word in SQL and would need quoting in every statement
--     forever.

-- ---------------------------------------------------------------------------
-- People and accounts
-- ---------------------------------------------------------------------------

CREATE TABLE profile (
    id            INTEGER PRIMARY KEY,
    name          TEXT    NOT NULL UNIQUE,
    color         TEXT,
    display_order INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE account (
    id              INTEGER PRIMARY KEY,
    profile_id      INTEGER REFERENCES profile(id) ON DELETE SET NULL,
    name            TEXT    NOT NULL,
    kind            TEXT    NOT NULL CHECK (kind IN (
                        'checking', 'savings', 'card', 'cash', 'loan',
                        'investment', 'pension', 'property', 'other')),
    institution     TEXT,
    currency        TEXT    NOT NULL DEFAULT 'ILS' CHECK (length(currency) = 3),
    opening_balance INTEGER NOT NULL DEFAULT 0,
    opening_date    TEXT    NOT NULL
                        CHECK (opening_date GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'),
    -- Day of month a card is debited; NULL for anything that is not a card.
    charge_day      INTEGER CHECK (charge_day IS NULL OR charge_day BETWEEN 1 AND 31),
    is_closed       INTEGER NOT NULL DEFAULT 0 CHECK (is_closed IN (0, 1)),
    display_order   INTEGER NOT NULL DEFAULT 0,
    UNIQUE (name, institution)
);

-- ---------------------------------------------------------------------------
-- Classification
-- ---------------------------------------------------------------------------

CREATE TABLE category (
    id            INTEGER PRIMARY KEY,
    parent_id     INTEGER REFERENCES category(id) ON DELETE RESTRICT,
    name          TEXT    NOT NULL,
    kind          TEXT    NOT NULL CHECK (kind IN ('expense', 'income', 'transfer')),
    icon          TEXT,
    color         TEXT,
    display_order INTEGER NOT NULL DEFAULT 0,
    UNIQUE (parent_id, name)
);

CREATE TABLE merchant (
    id                  INTEGER PRIMARY KEY,
    display_name        TEXT    NOT NULL,
    normalized_key      TEXT    NOT NULL UNIQUE,
    default_category_id INTEGER REFERENCES category(id) ON DELETE SET NULL
);

-- Every raw string ever seen for a merchant, so a correction teaches the
-- mapping instead of being re-learned on the next import.
CREATE TABLE merchant_alias (
    id          INTEGER PRIMARY KEY,
    merchant_id INTEGER NOT NULL REFERENCES merchant(id) ON DELETE CASCADE,
    raw_text    TEXT    NOT NULL UNIQUE
);

CREATE TABLE tag (
    id    INTEGER PRIMARY KEY,
    name  TEXT    NOT NULL UNIQUE,
    color TEXT
);

CREATE TABLE rule (
    id              INTEGER PRIMARY KEY,
    priority        INTEGER NOT NULL DEFAULT 0,
    field           TEXT    NOT NULL CHECK (field IN ('merchant', 'note', 'raw')),
    match_type      TEXT    NOT NULL CHECK (match_type IN ('contains', 'equals', 'regex')),
    pattern         TEXT    NOT NULL,
    amount_min      INTEGER,
    amount_max      INTEGER,
    account_id      INTEGER REFERENCES account(id) ON DELETE CASCADE,
    set_category_id INTEGER REFERENCES category(id) ON DELETE CASCADE,
    set_merchant_id INTEGER REFERENCES merchant(id) ON DELETE CASCADE,
    set_tag_id      INTEGER REFERENCES tag(id) ON DELETE CASCADE,
    enabled         INTEGER NOT NULL DEFAULT 1 CHECK (enabled IN (0, 1)),
    CHECK (amount_min IS NULL OR amount_max IS NULL OR amount_min <= amount_max)
);

-- ---------------------------------------------------------------------------
-- Imports
-- ---------------------------------------------------------------------------

-- One import of one file. This is the unit of undo: every transaction knows
-- which batch created it, so a whole import can be reversed cleanly.
CREATE TABLE import_batch (
    id          INTEGER PRIMARY KEY,
    file_name   TEXT    NOT NULL,
    file_hash   TEXT    NOT NULL,
    template_id TEXT,
    imported_at TEXT    NOT NULL,
    row_count   INTEGER NOT NULL DEFAULT 0,
    committed   INTEGER NOT NULL DEFAULT 0 CHECK (committed IN (0, 1))
);

-- ---------------------------------------------------------------------------
-- Credit cards and installments
-- ---------------------------------------------------------------------------

CREATE TABLE billing_cycle (
    id           INTEGER PRIMARY KEY,
    account_id   INTEGER NOT NULL REFERENCES account(id) ON DELETE CASCADE,
    cycle_start  TEXT    NOT NULL
                     CHECK (cycle_start GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'),
    cycle_end    TEXT    NOT NULL
                     CHECK (cycle_end GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'),
    charge_date  TEXT    NOT NULL
                     CHECK (charge_date GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'),
    total        INTEGER NOT NULL DEFAULT 0,
    -- The bank debit that paid this cycle. Set once matched, so the charges
    -- and the payment are never counted as spending twice.
    paid_by_txn_id INTEGER,
    UNIQUE (account_id, cycle_start, cycle_end),
    CHECK (cycle_start <= cycle_end)
);

CREATE TABLE installment_plan (
    id               INTEGER PRIMARY KEY,
    merchant_id      INTEGER REFERENCES merchant(id) ON DELETE SET NULL,
    account_id       INTEGER NOT NULL REFERENCES account(id) ON DELETE CASCADE,
    description      TEXT,
    original_amount  INTEGER NOT NULL,
    total_payments   INTEGER NOT NULL CHECK (total_payments > 0),
    first_charge_date TEXT   NOT NULL
                         CHECK (first_charge_date GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]')
);

-- ---------------------------------------------------------------------------
-- The ledger
-- ---------------------------------------------------------------------------

CREATE TABLE txn (
    id                INTEGER PRIMARY KEY,
    account_id        INTEGER NOT NULL REFERENCES account(id) ON DELETE CASCADE,

    -- Two dates, always. purchase_date answers "what did I spend in November";
    -- charge_date answers "will I be overdrawn on the 10th". Israeli cards
    -- make these routinely different. See docs/DESIGN.md section 4.
    purchase_date     TEXT    NOT NULL
                          CHECK (purchase_date GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'),
    charge_date       TEXT    NOT NULL
                          CHECK (charge_date GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'),
    -- 1 when the source gave only one date and both columns hold it, so
    -- reports can say so rather than implying a precision that is not there.
    dates_are_same_source INTEGER NOT NULL DEFAULT 0
                          CHECK (dates_are_same_source IN (0, 1)),

    amount            INTEGER NOT NULL,          -- agorot; negative = money out
    currency          TEXT    NOT NULL DEFAULT 'ILS' CHECK (length(currency) = 3),
    original_amount   INTEGER,                   -- foreign currency, if any
    original_currency TEXT    CHECK (original_currency IS NULL OR length(original_currency) = 3),

    merchant_raw      TEXT    NOT NULL,          -- exactly as the file had it
    merchant_id       INTEGER REFERENCES merchant(id) ON DELETE SET NULL,
    category_id       INTEGER REFERENCES category(id) ON DELETE SET NULL,
    note              TEXT,

    status            TEXT    NOT NULL DEFAULT 'confirmed'
                          CHECK (status IN ('confirmed', 'pending', 'scheduled')),

    transfer_id       INTEGER REFERENCES transfer(id) ON DELETE SET NULL,
    installment_id    INTEGER REFERENCES installment_plan(id) ON DELETE SET NULL,
    installment_number INTEGER CHECK (installment_number IS NULL OR installment_number > 0),
    billing_cycle_id  INTEGER REFERENCES billing_cycle(id) ON DELETE SET NULL,
    refund_of_txn_id  INTEGER REFERENCES txn(id) ON DELETE SET NULL,

    import_id         INTEGER REFERENCES import_batch(id) ON DELETE SET NULL,
    source_row        INTEGER,

    -- Deduplication. identity_hash covers date, amount, merchant and account;
    -- occurrence_index distinguishes the 1st, 2nd and 3rd genuinely identical
    -- charge on one day from a re-imported row. See docs/DESIGN.md section 3.
    identity_hash     TEXT    NOT NULL,
    occurrence_index  INTEGER NOT NULL DEFAULT 0,

    -- How the category was decided, so an automatic choice is always visible.
    category_source   TEXT    CHECK (category_source IS NULL
                                     OR category_source IN ('user', 'rule', 'merchant', 'learned')),
    confidence        INTEGER CHECK (confidence IS NULL OR confidence BETWEEN 0 AND 100),

    created_at        TEXT    NOT NULL,

    UNIQUE (account_id, identity_hash, occurrence_index)
);

CREATE TABLE split (
    id             INTEGER PRIMARY KEY,
    transaction_id INTEGER NOT NULL REFERENCES txn(id) ON DELETE CASCADE,
    category_id    INTEGER REFERENCES category(id) ON DELETE SET NULL,
    amount         INTEGER NOT NULL,
    note           TEXT
);

CREATE TABLE transaction_tag (
    transaction_id INTEGER NOT NULL REFERENCES txn(id) ON DELETE CASCADE,
    tag_id         INTEGER NOT NULL REFERENCES tag(id) ON DELETE CASCADE,
    PRIMARY KEY (transaction_id, tag_id)
);

-- Two legs of one movement between the user's own accounts. A confirmed
-- transfer is neither income nor expense anywhere in reporting.
CREATE TABLE transfer (
    id          INTEGER PRIMARY KEY,
    out_txn_id  INTEGER REFERENCES txn(id) ON DELETE CASCADE,
    in_txn_id   INTEGER REFERENCES txn(id) ON DELETE CASCADE,
    confidence  INTEGER NOT NULL DEFAULT 0 CHECK (confidence BETWEEN 0 AND 100),
    confirmed   INTEGER NOT NULL DEFAULT 0 CHECK (confirmed IN (0, 1)),
    CHECK (out_txn_id IS NOT in_txn_id)
);

CREATE TABLE attachment (
    id             INTEGER PRIMARY KEY,
    transaction_id INTEGER NOT NULL REFERENCES txn(id) ON DELETE CASCADE,
    filename       TEXT    NOT NULL,
    mime           TEXT    NOT NULL,
    added_at       TEXT    NOT NULL,
    blob           BLOB    NOT NULL
);

-- ---------------------------------------------------------------------------
-- Budgets and goals
-- ---------------------------------------------------------------------------

CREATE TABLE budget (
    id           INTEGER PRIMARY KEY,
    category_id  INTEGER NOT NULL REFERENCES category(id) ON DELETE CASCADE,
    period_type  TEXT    NOT NULL CHECK (period_type IN ('month', 'year')),
    period_start TEXT    NOT NULL
                     CHECK (period_start GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'),
    amount       INTEGER NOT NULL,
    rollover     INTEGER NOT NULL DEFAULT 0 CHECK (rollover IN (0, 1)),
    UNIQUE (category_id, period_type, period_start)
);

CREATE TABLE sinking_fund (
    id             INTEGER PRIMARY KEY,
    name           TEXT    NOT NULL UNIQUE,
    category_id    INTEGER REFERENCES category(id) ON DELETE SET NULL,
    target_amount  INTEGER NOT NULL,
    due_date       TEXT    NOT NULL
                       CHECK (due_date GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'),
    cadence_months INTEGER NOT NULL DEFAULT 12 CHECK (cadence_months > 0),
    saved_amount   INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE goal (
    id            INTEGER PRIMARY KEY,
    name          TEXT    NOT NULL UNIQUE,
    account_id    INTEGER REFERENCES account(id) ON DELETE SET NULL,
    target_amount INTEGER NOT NULL,
    target_date   TEXT    NOT NULL
                      CHECK (target_date GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]')
);

-- ---------------------------------------------------------------------------
-- Reconciliation, loans, investments
-- ---------------------------------------------------------------------------

-- "On this date the statement said the balance was X." Reconciliation compares
-- this against opening_balance + sum(txn.amount) and reports any gap.
CREATE TABLE balance_assertion (
    id         INTEGER PRIMARY KEY,
    account_id INTEGER NOT NULL REFERENCES account(id) ON DELETE CASCADE,
    as_of      TEXT    NOT NULL
                   CHECK (as_of GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'),
    balance    INTEGER NOT NULL,
    source     TEXT    NOT NULL CHECK (source IN ('statement', 'user')),
    UNIQUE (account_id, as_of, source)
);

CREATE TABLE loan (
    id         INTEGER PRIMARY KEY,
    account_id INTEGER REFERENCES account(id) ON DELETE SET NULL,
    name       TEXT    NOT NULL,
    lender     TEXT,
    start_date TEXT    NOT NULL
                   CHECK (start_date GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]')
);

-- An Israeli mortgage is several tracks with different rules, not one loan.
CREATE TABLE loan_track (
    id             INTEGER PRIMARY KEY,
    loan_id        INTEGER NOT NULL REFERENCES loan(id) ON DELETE CASCADE,
    name           TEXT    NOT NULL,
    rate_type      TEXT    NOT NULL CHECK (rate_type IN ('prime', 'fixed', 'variable')),
    annual_rate    INTEGER NOT NULL,          -- basis points, so no float
    term_months    INTEGER NOT NULL CHECK (term_months > 0),
    principal      INTEGER NOT NULL,
    linked_to_cpi  INTEGER NOT NULL DEFAULT 0 CHECK (linked_to_cpi IN (0, 1))
);

CREATE TABLE loan_payment (
    id        INTEGER PRIMARY KEY,
    track_id  INTEGER NOT NULL REFERENCES loan_track(id) ON DELETE CASCADE,
    paid_on   TEXT    NOT NULL
                  CHECK (paid_on GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'),
    principal INTEGER NOT NULL,
    interest  INTEGER NOT NULL,
    txn_id    INTEGER REFERENCES txn(id) ON DELETE SET NULL
);

-- The consumer price index, for CPI-linked mortgage tracks whose balance
-- grows with the index.
CREATE TABLE cpi_index (
    as_of TEXT    PRIMARY KEY
              CHECK (as_of GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'),
    value INTEGER NOT NULL          -- index x 1000, integer
);

CREATE TABLE holding (
    id          INTEGER PRIMARY KEY,
    account_id  INTEGER NOT NULL REFERENCES account(id) ON DELETE CASCADE,
    symbol      TEXT    NOT NULL,
    name        TEXT,
    units       INTEGER NOT NULL,          -- units x 10000, integer
    cost_basis  INTEGER NOT NULL,
    liquid_from TEXT CHECK (liquid_from IS NULL
                            OR liquid_from GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'),
    UNIQUE (account_id, symbol)
);

-- Prices are entered by hand or read from a statement. The app never fetches
-- them: that would mean touching the network.
CREATE TABLE price (
    id         INTEGER PRIMARY KEY,
    holding_id INTEGER NOT NULL REFERENCES holding(id) ON DELETE CASCADE,
    as_of      TEXT    NOT NULL
                   CHECK (as_of GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'),
    price      INTEGER NOT NULL,
    UNIQUE (holding_id, as_of)
);

-- ---------------------------------------------------------------------------
-- Bookkeeping
-- ---------------------------------------------------------------------------

-- Every change, by the user or by an automatic process, with enough detail to
-- undo it. Nothing in this application deletes silently.
CREATE TABLE audit_log (
    id          INTEGER PRIMARY KEY,
    at          TEXT    NOT NULL,
    action      TEXT    NOT NULL CHECK (action IN ('insert', 'update', 'delete')),
    entity      TEXT    NOT NULL,
    entity_id   INTEGER NOT NULL,
    before_json TEXT,
    after_json  TEXT,
    source      TEXT    NOT NULL CHECK (source IN ('user', 'auto')),
    batch_id    TEXT
);

CREATE TABLE setting (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

-- ---------------------------------------------------------------------------
-- Indexes
-- ---------------------------------------------------------------------------

CREATE INDEX idx_txn_account_charge   ON txn (account_id, charge_date);
CREATE INDEX idx_txn_purchase         ON txn (purchase_date);
CREATE INDEX idx_txn_merchant         ON txn (merchant_id);
CREATE INDEX idx_txn_category         ON txn (category_id);
CREATE INDEX idx_txn_import           ON txn (import_id);
CREATE INDEX idx_txn_transfer         ON txn (transfer_id);
CREATE INDEX idx_txn_billing_cycle    ON txn (billing_cycle_id);
CREATE INDEX idx_txn_installment      ON txn (installment_id);
CREATE INDEX idx_split_transaction    ON split (transaction_id);
CREATE INDEX idx_tag_link_tag         ON transaction_tag (tag_id);
CREATE INDEX idx_assertion_account    ON balance_assertion (account_id, as_of);
CREATE INDEX idx_audit_entity         ON audit_log (entity, entity_id);
CREATE INDEX idx_audit_batch          ON audit_log (batch_id);
CREATE INDEX idx_cycle_account_charge ON billing_cycle (account_id, charge_date);

-- ---------------------------------------------------------------------------
-- Full-text search over what a person would actually search for
-- ---------------------------------------------------------------------------

CREATE VIRTUAL TABLE txn_fts USING fts5 (
    merchant_raw,
    note,
    content = 'txn',
    content_rowid = 'id',
    tokenize = 'unicode61 remove_diacritics 2'
);

CREATE TRIGGER txn_fts_insert AFTER INSERT ON txn BEGIN
    INSERT INTO txn_fts (rowid, merchant_raw, note)
    VALUES (new.id, new.merchant_raw, new.note);
END;

CREATE TRIGGER txn_fts_delete AFTER DELETE ON txn BEGIN
    INSERT INTO txn_fts (txn_fts, rowid, merchant_raw, note)
    VALUES ('delete', old.id, old.merchant_raw, old.note);
END;

CREATE TRIGGER txn_fts_update AFTER UPDATE ON txn BEGIN
    INSERT INTO txn_fts (txn_fts, rowid, merchant_raw, note)
    VALUES ('delete', old.id, old.merchant_raw, old.note);
    INSERT INTO txn_fts (rowid, merchant_raw, note)
    VALUES (new.id, new.merchant_raw, new.note);
END;
