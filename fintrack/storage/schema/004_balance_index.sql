-- A covering index for account balances (migration 004)
--
-- `AccountRepository.balance` is one SUM over an account's rows, with an
-- optional `charge_date <= ?` bound for reconciliation. 001 indexed
-- (account_id, charge_date), which finds the rows - but `amount` is not in
-- that index, so SQLite still had to read 100,000 table rows to add them
-- up. S56 measured it at 62 ms, and the accounts screen asks for it once
-- per card: 105 ms to draw a screen against a 100 ms target, and growing
-- with the ledger rather than with the number of accounts.
--
-- Adding `amount` to the index makes the sum an index-only scan. The index
-- is larger, which is the trade: a few bytes per row against a screen that
-- stops getting slower every month the household uses the application.
--
-- The column order matters. (account_id, charge_date, amount) serves the
-- bounded case as a range scan and the unbounded case as a prefix scan;
-- (account_id, amount) would serve only the second.

CREATE INDEX idx_txn_account_charge_amount ON txn (account_id, charge_date, amount);
