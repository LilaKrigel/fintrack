-- Indexes for sorting the transactions table (migration 002)
--
-- 001 indexed (account_id, charge_date), which serves "this account, this
-- month" but not the default view, which is every account sorted by date. With
-- no index on charge_date alone, SQLite had to scan and sort all 100,000 rows
-- to return the first 100: measured at 92 ms against a 50 ms budget.
--
-- These cover the two sorts that are not already indexed. Sorting by merchant
-- or category goes through a join and is rare enough not to warrant its own.

CREATE INDEX idx_txn_charge_date ON txn (charge_date);
CREATE INDEX idx_txn_amount ON txn (amount);
