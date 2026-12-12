"""The weekly run on a tiny made-up portfolio: checks, all-or-nothing saves, reconciliation and results."""
import pytest

from finance import db, engine, report, run, seed

SEED = {
    "assumptions": [
        {"key": "fed_tax_rate", "value": 0.20, "effective_from": "2020-01-01"},
        {"key": "state_tax_rate", "value": 0.05, "effective_from": "2020-01-01"},
        {"key": "retirement_rate", "value": 0.04, "effective_from": "2020-01-01"},
        {"key": "terminal_age", "value": 90, "effective_from": "2020-01-01"},
        {"key": "birthday", "value": "1985-03-01", "effective_from": "2020-01-01"},
        {"key": "unexplained_dollars", "subject": "savings", "value": 50, "effective_from": "2020-01-01"},
        {"key": "unexplained_pct", "subject": "savings", "value": 0.005, "effective_from": "2020-01-01"},
        {"key": "unexplained_dollars", "subject": "market", "value": 1000, "effective_from": "2020-01-01"},
        {"key": "unexplained_pct", "subject": "market", "value": 0.05, "effective_from": "2020-01-01"},
    ],
    "accounts": [
        {"name": "Test Brokerage", "institution": "Test Securities", "tax_treatment": "post", "account_type": "brokerage",
         "status": "active", "holdings_complete": True},
        {"name": "Test 401k", "institution": "Test Retirement", "tax_treatment": "pre", "account_type": "retirement",
         "status": "active"},
        {"name": "Test Savings", "institution": "Test Bank", "tax_treatment": "post", "account_type": "savings",
         "status": "active"},
    ],
    "liabilities": [{"name": "Test Mortgage", "lender": "Test Lender", "liability_type": "mortgage", "rate": 0.06,
                     "rate_from": "2020-01-01"}],
    "history": [
        {"account": "Test Brokerage", "date": "2024-01-31", "irr_month": "2024-01", "amount": -10000},
        {"account": "Test 401k", "date": "2024-01-31", "irr_month": "2024-01", "amount": -20000},
        {"account": "Test Savings", "date": "2024-01-31", "irr_month": "2024-01", "amount": -5000},
    ],
    "opening": {"as_of": "2025-01-05",
                "accounts": {"Test Brokerage": 11000, "Test 401k": 22000, "Test Savings": 5200},
                "holdings": {"Test Brokerage": {"FUND": 10000, "CASH": 1000}},
                "liabilities": {"Test Mortgage": {"principal": 150000, "next_due": "2025-02-01"}}},
}

WEEK = {"as_of": "2025-01-12",
        "accounts": {"Test Brokerage": 11200, "Test 401k": 22100, "Test Savings": 5203.85},
        "holdings": {"Test Brokerage": {"FUND": 10200, "CASH": 1000}},
        "liabilities": {"Test Mortgage": {"principal": 150000, "next_due": "2025-02-01"}}}


@pytest.fixture
def conn(tmp_path):
    c = db.migrate(db.connect(tmp_path / "t.db"))
    seed.load(c, SEED)
    return c


def test_opening_run_loads_and_is_complete(conn):
    assert run.next_sunday(conn) == "2025-01-12"
    r = engine.results(conn, "2025-01-05")
    assert r.complete
    # 401k is pre-tax: 22,000 x (1 - 25%) = 16,500 after tax.
    assert r.total_after_tax_value == pytest.approx(11000 + 16500 + 5200)


def test_a_failed_check_rolls_back_the_whole_save(conn):
    run.start(conn)
    bad = dict(WEEK, holdings={"Test Brokerage": {"FUND": 10000, "CASH": 1000}})   # no longer adds up to 11,200
    with pytest.raises(db.CheckFailed, match="holdings sum to 11,000.00"):
        run.save(conn, bad)
    assert conn.execute("SELECT COUNT(*) FROM account_snapshots WHERE as_of = '2025-01-12'").fetchone()[0] == 0


def test_run_cannot_complete_until_everything_is_in(conn):
    run.start(conn)
    run.save(conn, {"as_of": "2025-01-12", "accounts": {"Test Brokerage": 11000}})
    with pytest.raises(ValueError, match="still needs: Test 401k, Test Savings, Test Mortgage"):
        run.complete(conn)


def test_unexplained_change_flags_a_missing_cash_flow_and_clears_when_it_is_added(conn):
    run.start(conn)
    run.save(conn, dict(WEEK, accounts=dict(WEEK["accounts"], **{"Test Savings": 5703.85})))
    savings = conn.execute("SELECT * FROM accounts WHERE name = 'Test Savings'").fetchone()
    *_, u, flag = run.unexplained(conn, savings, "2025-01-12")
    assert u == pytest.approx(503.85) and "missing cash flow" in flag
    run.save(conn, {"as_of": "2025-01-12", "flows": [{"account": "Test Savings", "type": "contribution", "amount": 500,
                                                       "date": "2025-01-10"}]})
    *_, u, flag = run.unexplained(conn, savings, "2025-01-12")
    assert u == pytest.approx(3.85) and flag is None


def test_market_moves_flag_only_when_big_in_dollars_and_percent(conn):
    run.start(conn)
    run.save(conn, dict(WEEK, accounts=dict(WEEK["accounts"], **{"Test 401k": 23000})))   # +1,000: not over $1,000
    a = conn.execute("SELECT * FROM accounts WHERE name = 'Test 401k'").fetchone()
    assert run.unexplained(conn, a, "2025-01-12")[-1] is None


def test_complete_run_results_and_report(conn):
    run.start(conn)
    run.save(conn, WEEK)
    run.complete(conn)
    r = engine.results(conn, "2025-01-12")
    # Mortgage interest runs from Jan 1 (next due Feb 1 minus a month): 11 of January's 31 days.
    assert r.liabilities[0].accrued_interest == pytest.approx(round(150000 * 0.06 / 12 * 11 / 31, 2))
    assert r.net_worth == pytest.approx(11200 + 22100 * 0.75 + 5203.85 - r.lt_liabilities)
    assert r.total_irr.annual is not None
    text = report.build(conn)
    assert "| 2025-01-12 |" in text and "+0.00 |" in text   # tracker residual is zero


def test_flow_signs_follow_their_type(conn):
    run.start(conn)
    run.save(conn, {"as_of": "2025-01-12", "flows": [
        {"account": "Test Brokerage", "type": "contribution", "amount": 300, "date": "2025-01-08"},
        {"account": "Test Brokerage", "type": "withdrawal", "amount": 100, "date": "2025-01-09"}]})
    amounts = [r[0] for r in conn.execute("SELECT amount FROM cash_flows WHERE week = '2025-01-12' ORDER BY id")]
    assert amounts == [-300, 100]
