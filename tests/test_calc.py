from datetime import date

import pytest

from finance import calc


def test_brentq_finds_root():
    assert calc.brentq(lambda x: x * x - 2, 0, 2) == pytest.approx(2 ** 0.5, abs=1e-12)


def test_irr_simple_monthly():
    # Put in 100, get back 101 one month later: 1% a month.
    r = calc.irr([-100, 101])
    assert r.monthly == pytest.approx(0.01, abs=1e-12)
    assert r.annual == pytest.approx(1.01 ** 12 - 1, abs=1e-12)
    assert r.flagged is None


def test_irr_long_sparse_series_needs_no_guess():
    # Small irregular deposits over ten years, then one value: the kind of series where Newton's method
    # can wander off without a good starting guess. The bracketing solver just finds the root.
    flows = {3: -150.0, 14: -90.0, 15: -60.0, 30: -25.0, 47: -80.0, 70: -40.0, 101: -95.0, 119: 1250.0}
    series = [flows.get(i, 0.0) for i in range(120)]
    r = calc.irr(series)
    npv = sum(x / (1 + r.monthly) ** i for i, x in enumerate(series))
    assert npv == pytest.approx(0, abs=1e-6)
    assert 0.1 < r.annual < 0.3


def test_leading_and_trailing_zeros_do_not_change_irr():
    base = calc.irr([-100, 0, 110]).annual
    assert calc.irr([0, 0, -100, 0, 110]).annual == pytest.approx(base, abs=1e-12)


@pytest.mark.parametrize("series", [[], [0, 0], [-100, -50, 0], [50, 20]])
def test_irr_is_na_when_nothing_to_solve(series):
    # No cash flows, total loss (only money in, value 0), or only money out.
    r = calc.irr(series)
    assert r.annual is None and r.flagged is None


def test_multiple_irrs_are_flagged_not_silent():
    # -100, +230, -132 has two IRRs (10% and 20% per period).
    r = calc.irr([-100, 230, -132])
    assert r.flagged and "2 valid IRRs" in r.flagged
    assert r.monthly == pytest.approx(0.10, abs=1e-9)


def test_monthly_series_groups_by_month_and_adds_value_last():
    s = calc.monthly_series([("2026-01", -100), ("2026-01", -50), ("2026-03", 20)], "2026-03", 200)
    assert s == [-150, 0, 220]


def test_contribution_does_not_change_profit():
    before = calc.profit(1000, [-800])
    after = calc.profit(3000, [-800, -2000])   # invest 2,000 more: value up 2,000, cash flow -2,000
    assert after == before


def test_pretax_factor():
    assert calc.after_tax_factor("pre", 0.27) == pytest.approx(0.73)
    assert calc.after_tax_factor("post", 0.27) == 1.0


def test_pretax_adjustment_does_not_change_own_irr():
    series = [-100, -50, 0, 190]
    assert calc.irr([x * 0.73 for x in series]).annual == pytest.approx(calc.irr(series).annual, abs=1e-12)


def test_mortgage_monthly_interest():
    assert calc.mortgage_monthly_interest(240000, 0.06) == pytest.approx(1200)


def test_mortgage_accrued_spreads_month_evenly():
    full = calc.mortgage_monthly_interest(200000, 0.06)
    assert calc.mortgage_accrued(200000, 0.06, date(2025, 3, 1), date(2025, 3, 1)) == 0
    assert calc.mortgage_accrued(200000, 0.06, date(2025, 3, 1), date(2025, 3, 16)) == pytest.approx(full * 15 / 31)


def test_mortgage_accrued_runs_past_a_month_until_the_payment_posts():
    # Interest from March 1; on April 8 the April payment hasn't posted: all of March plus 7 of April's 30 days.
    full = calc.mortgage_monthly_interest(200000, 0.06)
    assert calc.mortgage_accrued(200000, 0.06, date(2025, 3, 1), date(2025, 4, 8)) == pytest.approx(full * (1 + 7 / 30))
    assert calc.mortgage_accrued(200000, 0.06, date(2025, 3, 1), date(2025, 4, 1)) == pytest.approx(full)


def test_add_months_is_edate():
    assert calc.add_months(date(2025, 11, 1), -1) == date(2025, 10, 1)
    assert calc.add_months(date(2025, 1, 31), 1) == date(2025, 2, 28)
    assert calc.add_months(date(2025, 12, 1), 1) == date(2026, 1, 1)


def test_weekly_interest_is_a_true_week():
    # 52 weeks + 1 day of weekly interest equals one year's simple interest.
    assert calc.weekly_interest(1000, 0.05) * 365 / 7 == pytest.approx(50)


def test_payment_factor_is_an_annuity_at_the_effective_monthly_rate():
    k = calc.payment_factor(0.06, date(2025, 1, 5), date(1990, 1, 5), 90)
    n = 55 * 12
    r = 1.06 ** (1 / 12) - 1
    assert k == pytest.approx(r / (1 - (1 + r) ** -n), rel=1e-12)
    assert calc.payment_factor(0.0, date(2025, 1, 5), date(1990, 1, 5), 90) == pytest.approx(1 / n)


def test_effective_rate_is_true_compounded_rate_weighted_by_balance():
    assert round(calc.effective_annual_rate(0.06), 4) == 0.0617
    assert calc.effective_rate([(100, 0.06), (100, 0.0)]) == pytest.approx(calc.effective_annual_rate(0.06) / 2)


def test_attribution_adds_up():
    prev = {"assets": 1000, "profit": 200, "lt_liabilities": 500, "weekly_interest": 5}
    cur = {"assets": 1150, "profit": 250, "lt_liabilities": 480, "weekly_interest": 5}
    parts, residual = calc.nw_attribution(prev, cur, investment=100)
    assert parts["asset_gains"] == 50 and parts["debt_paydown"] == 25
    assert residual == pytest.approx(0)
