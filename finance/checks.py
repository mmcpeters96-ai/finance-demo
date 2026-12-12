"""Validation checks run on every save. Each returns a list of problems; any problem rolls the save back.

"Incomplete" is not a failure: an in-progress run may be missing values. A complete run may not.
"""

REQUIRED_ASSUMPTIONS = ("fed_tax_rate", "state_tax_rate", "terminal_age", "retirement_rate", "birthday")


def complete_runs_have_every_value(conn):
    from .engine import account_value
    problems = []
    for (as_of,) in conn.execute("SELECT as_of FROM runs WHERE status = 'complete'").fetchall():
        for a in conn.execute("SELECT * FROM accounts WHERE status = 'active'").fetchall():
            if account_value(conn, a, as_of) is None:
                problems.append(f"run {as_of} is complete but has no value for active account '{a['name']}'")
        for (name,) in conn.execute(
                "SELECT name FROM liabilities l WHERE status = 'active' AND NOT EXISTS "
                "(SELECT 1 FROM liability_snapshots s WHERE s.liability_id = l.id AND s.as_of = ?)", (as_of,)):
            problems.append(f"run {as_of} is complete but has no value for liability '{name}'")
    return problems


def closed_accounts_have_no_values(conn):
    return [f"closed account '{n}' has a value on {d}" for n, d in conn.execute(
        "SELECT a.name, s.as_of FROM account_snapshots s JOIN accounts a ON a.id = s.account_id "
        "WHERE a.status = 'closed' AND s.value <> 0")]


def complete_holdings_add_up(conn):
    """Accounts whose holdings are a complete breakdown must add up to the account's value, to the cent."""
    from .engine import account_value
    problems = []
    for a in conn.execute("SELECT * FROM accounts WHERE holdings_complete = 1").fetchall():
        for d, total in conn.execute("SELECT as_of, SUM(amount) FROM security_holdings WHERE account_id = ? "
                                     "GROUP BY as_of", (a["id"],)).fetchall():
            v = account_value(conn, a, d)
            if v is not None and abs(v - total) > 0.005:
                problems.append(f"'{a['name']}' on {d}: holdings sum to {total:,.2f} but the account value is {v:,.2f}")
    return problems


def cash_flows_not_after_latest_run_month(conn):
    latest = conn.execute("SELECT MAX(as_of) FROM runs").fetchone()[0]
    if not latest:
        return []
    return [f"cash flow {i} for '{n}' is in {m}, after the latest run month {latest[:7]}" for i, n, m in conn.execute(
        "SELECT c.id, a.name, c.irr_month FROM cash_flows c JOIN accounts a ON a.id = c.account_id "
        "WHERE c.irr_month > ?", (latest[:7],))]


def cash_flows_fit_their_week(conn):
    """A flow's IRR month can't be after its week's month (it would count before it happened)."""
    return [f"cash flow {i} for '{n}': IRR month {m} is after its week {w}" for i, n, m, w in conn.execute(
        "SELECT c.id, a.name, c.irr_month, c.week FROM cash_flows c JOIN accounts a ON a.id = c.account_id "
        "WHERE c.irr_month > substr(c.week, 1, 7)")]


def cash_flow_signs_match_their_type(conn):
    """Wallet sign: contributions and fees are money put in (negative); withdrawals and payouts are money out."""
    return [f"cash flow {i} for '{n}': a {t} of {amt:+,.2f} has the wrong sign" for i, n, t, amt in conn.execute(
        "SELECT c.id, a.name, c.flow_type, c.amount FROM cash_flows c JOIN accounts a ON a.id = c.account_id "
        "WHERE (c.flow_type IN ('contribution', 'fee') AND c.amount > 0) "
        "OR (c.flow_type IN ('withdrawal', 'dividend paid out') AND c.amount < 0)")]


def assumptions_present(conn):
    if not conn.execute("SELECT 1 FROM runs LIMIT 1").fetchone():
        return []
    have = {k for (k,) in conn.execute("SELECT DISTINCT key FROM assumptions")}
    missing = [k for k in REQUIRED_ASSUMPTIONS if k not in have]
    missing += [f"liability_rate for '{n}'" for (n,) in conn.execute(
        "SELECT name FROM liabilities l WHERE status = 'active' AND NOT EXISTS "
        "(SELECT 1 FROM assumptions x WHERE x.key = 'liability_rate' AND x.liability_id = l.id)")]
    return [f"missing assumption: {m}" for m in missing]


def mortgage_accrual_is_calculated(conn):
    """A mortgage's accrued interest is calculated, never stored, and its reading needs the date interest runs from."""
    return [f"mortgage reading on {d} " + ("stores accrued interest; it's calculated" if acc is not None
                                           else "has no interest-from date") for d, acc in conn.execute(
        "SELECT s.as_of, s.accrued_interest FROM liability_snapshots s JOIN liabilities l ON l.id = s.liability_id "
        "WHERE l.liability_type = 'mortgage' AND (s.accrued_interest IS NOT NULL OR s.interest_from IS NULL)")]


ALL = (complete_runs_have_every_value, closed_accounts_have_no_values, complete_holdings_add_up,
       cash_flows_not_after_latest_run_month, cash_flows_fit_their_week, cash_flow_signs_match_their_type,
       assumptions_present, mortgage_accrual_is_calculated)
