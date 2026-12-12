-- Schema. Store only facts (what a person enters, what a site shows); everything that can be
-- calculated (balances, profit, IRR, accrued mortgage interest, net worth) is calculated on read.
-- Sign convention (system-wide, wallet perspective): money leaving you is negative, money coming to you is positive.

-- Investment accounts. Closed accounts are kept forever: they still count in the all-time IRR.
CREATE TABLE accounts (
    id                INTEGER PRIMARY KEY,
    name              TEXT NOT NULL UNIQUE,
    institution       TEXT,                              -- groups accounts by login for the weekly run
    tax_treatment     TEXT NOT NULL CHECK (tax_treatment IN ('pre', 'post')),
    account_type      TEXT NOT NULL CHECK (account_type IN (
                          'brokerage', 'retirement', 'hsa', 'savings', 'crypto', 'real estate', 'other')),
    status            TEXT NOT NULL CHECK (status IN ('active', 'closed')),
    holdings_complete INTEGER NOT NULL DEFAULT 0,        -- 1: its holdings must add up to its value
    opened_on         TEXT,
    closed_on         TEXT,
    display_order     INTEGER NOT NULL
);

-- Long-term liabilities only. Kept separate from accounts: returns are unlevered.
CREATE TABLE liabilities (
    id              INTEGER PRIMARY KEY,
    name            TEXT NOT NULL UNIQUE,
    lender          TEXT,
    liability_type  TEXT NOT NULL CHECK (liability_type IN ('mortgage', 'auto loan', 'student loan')),
    status          TEXT NOT NULL CHECK (status IN ('active', 'paid off')),
    display_order   INTEGER NOT NULL
);

-- Weekly runs. A run's as-of date is a Sunday; the finances date is the latest complete run.
CREATE TABLE runs (
    as_of           TEXT PRIMARY KEY,
    status          TEXT NOT NULL CHECK (status IN ('in progress', 'complete')),
    started_at      TEXT NOT NULL,
    completed_at    TEXT,
    CHECK (strftime('%w', as_of) = '0')
);

-- Investment cash flows, always entered by a person (never scraped: a misread transfer would corrupt the IRR).
CREATE TABLE cash_flows (
    id              INTEGER PRIMARY KEY,
    account_id      INTEGER NOT NULL REFERENCES accounts(id),
    date            TEXT NOT NULL,                     -- the day it happened (information only)
    week            TEXT NOT NULL REFERENCES runs(as_of),  -- the run it first counts in
    irr_month       TEXT NOT NULL CHECK (irr_month GLOB '[0-9][0-9][0-9][0-9]-[0-1][0-9]'),
    amount          REAL NOT NULL CHECK (amount <> 0),
    flow_type       TEXT NOT NULL CHECK (flow_type IN (
                        'contribution', 'withdrawal', 'dividend paid out', 'fee', 'adjustment', 'history import')),
    note            TEXT,
    recorded_at     TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S', 'now', 'localtime')),
    CHECK (flow_type <> 'adjustment' OR (note IS NOT NULL AND trim(note) <> ''))
);
CREATE INDEX cash_flows_account_month ON cash_flows(account_id, irr_month);

-- Weekly account values (nominal; the pre-tax adjustment is calculated).
CREATE TABLE account_snapshots (
    account_id      INTEGER NOT NULL REFERENCES accounts(id),
    as_of           TEXT NOT NULL REFERENCES runs(as_of),
    value           REAL NOT NULL,
    source          TEXT NOT NULL CHECK (source IN ('browser', 'manual', 'history import')),
    note            TEXT,
    recorded_at     TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S', 'now', 'localtime')),
    PRIMARY KEY (account_id, as_of)
);

-- What an account holds that week (detail only: no cash flows, no IRR).
CREATE TABLE security_holdings (
    account_id      INTEGER NOT NULL REFERENCES accounts(id),
    as_of           TEXT NOT NULL REFERENCES runs(as_of),
    ticker          TEXT NOT NULL,
    shares          REAL,
    amount          REAL NOT NULL,
    PRIMARY KEY (account_id, as_of, ticker)
);

-- Weekly liability readings. A mortgage's accrued interest is calculated from the date its interest runs
-- from (stored in interest_from); a loan whose site shows accrued interest has it read.
CREATE TABLE liability_snapshots (
    liability_id      INTEGER NOT NULL REFERENCES liabilities(id),
    as_of             TEXT NOT NULL REFERENCES runs(as_of),
    principal         REAL NOT NULL CHECK (principal >= 0),
    accrued_interest  REAL,                            -- NULL: calculated (mortgage)
    interest_from     TEXT,                            -- mortgage: next due date - 1 month
    source            TEXT NOT NULL CHECK (source IN ('browser', 'manual', 'history import')),
    note              TEXT,
    recorded_at       TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S', 'now', 'localtime')),
    PRIMARY KEY (liability_id, as_of)
);

-- Assumptions register: every assumption is effective-dated and never overwritten, so any past week
-- recalculates exactly as it was.
CREATE TABLE assumptions (
    id              INTEGER PRIMARY KEY,
    key             TEXT NOT NULL,                     -- e.g. 'fed_tax_rate', 'liability_rate'
    liability_id    INTEGER REFERENCES liabilities(id),
    subject         TEXT,                              -- e.g. 'savings' / 'market' for the unexplained-change thresholds
    value_num       REAL,
    value_text      TEXT,
    effective_from  TEXT NOT NULL,
    reason          TEXT,
    recorded_at     TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%S', 'now', 'localtime')),
    CHECK ((value_num IS NULL) <> (value_text IS NULL)),
    UNIQUE (key, liability_id, subject, effective_from)
);
