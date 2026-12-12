"""Pure calculations: IRR, profit, the pre-tax adjustment, liability interest, net worth.

Nothing here touches the database, so every rule can be tested on its own (tests/test_calc.py).
"""
import calendar
import math
from dataclasses import dataclass
from datetime import date


# ---------------------------------------------------------------- months

def month_key(d):
    """date or 'YYYY-MM-DD' -> 'YYYY-MM'."""
    return d[:7] if isinstance(d, str) else f"{d.year:04d}-{d.month:02d}"


def month_index(key):
    y, m = map(int, key.split("-"))
    return y * 12 + (m - 1)


# ---------------------------------------------------------------- IRR

def brentq(f, a, b, xtol=1e-14, maxiter=200):
    """Brent's method: root of f in [a, b], where f(a) and f(b) have opposite signs."""
    fa, fb = f(a), f(b)
    if fa == 0:
        return a
    if fb == 0:
        return b
    if (fa > 0) == (fb > 0):
        raise ValueError("root not bracketed")
    c, fc = a, fa
    d = e = b - a
    for _ in range(maxiter):
        if (fb > 0) == (fc > 0):
            c, fc = a, fa
            d = e = b - a
        if abs(fc) < abs(fb):
            a, b, c = b, c, b
            fa, fb, fc = fb, fc, fb
        tol = 2 * 2.2e-16 * abs(b) + 0.5 * xtol
        m = 0.5 * (c - b)
        if abs(m) <= tol or fb == 0:
            return b
        if abs(e) >= tol and abs(fa) > abs(fb):
            s = fb / fa
            if a == c:
                p, q = 2 * m * s, 1 - s
            else:
                q, r = fa / fc, fb / fc
                p = s * (2 * m * q * (q - r) - (b - a) * (r - 1))
                q = (q - 1) * (r - 1) * (s - 1)
            if p > 0:
                q = -q
            p = abs(p)
            if 2 * p < min(3 * m * q - abs(tol * q), abs(e * q)):
                e, d = d, p / q
            else:
                d = e = m
        else:
            d = e = m
        a, fa = b, fb
        b += d if abs(d) > tol else math.copysign(tol, m)
        fb = f(b)
    return b


@dataclass
class IrrResult:
    annual: float | None      # None means "NA"
    monthly: float | None
    flagged: str | None = None  # set when a person should review it (e.g. more than one valid IRR)


# Monthly rates scanned for sign changes: -99% to +1000% per month, dense near zero.
_GRID = sorted({-0.99, -0.95, -0.9, -0.8, -0.7, -0.6, -0.5, -0.4, -0.3, 1.0, 2.0, 5.0, 10.0}
               | {round(x / 2000, 6) for x in range(-500, 1001)})  # -25% .. +50% in 0.05% steps


def irr(series):
    """IRR of an evenly spaced monthly series (index 0 = first month).

    Returns NA when there is nothing to solve: no money out and back (no cash flows yet, or a total
    loss with nothing ever taken out). A spreadsheet's IRR uses Newton's method, which needs a guess
    and can fail to converge; here the grid finds every sign change of the NPV and Brent's method
    solves each bracket, so a root is never missed. If more than one valid IRR exists, the one
    closest to 0% is picked and flagged, never chosen silently.
    """
    # Leading zeros don't change the IRR; trim them to keep the numbers small.
    start = next((i for i, x in enumerate(series) if x), None)
    if start is None:
        return IrrResult(None, None)
    flows = series[start:]
    if not any(x > 0 for x in flows) or not any(x < 0 for x in flows):
        return IrrResult(None, None)

    def npv(r):
        v = 1.0 + r
        return sum(x / v ** i for i, x in enumerate(flows))

    roots, prev_r, prev_v = [], None, None
    for r in _GRID:
        try:
            val = npv(r)
        except OverflowError:
            continue
        if prev_v is not None and (val == 0 or (prev_v > 0) != (val > 0)):
            roots.append(brentq(npv, prev_r, r))
        prev_r, prev_v = r, val
    roots = sorted({round(x, 12) for x in roots})
    if not roots:
        return IrrResult(None, None, flagged="no IRR found in -99%..+1000% per month")
    monthly = min(roots, key=abs)
    flagged = f"{len(roots)} valid IRRs ({', '.join(f'{(1 + x) ** 12 - 1:.2%}' for x in roots)}); chose closest to 0" \
        if len(roots) > 1 else None
    return IrrResult((1 + monthly) ** 12 - 1, monthly, flagged)


def monthly_series(flows, as_of_month, value, start_month=None):
    """Build the IRR series: flows grouped by IRR month, the current value added in the as-of month.

    flows: iterable of (irr_month 'YYYY-MM', amount), wallet sign (money put in is negative).
    """
    flows = list(flows)
    months = [month_index(m) for m, _ in flows] + [month_index(as_of_month)]
    first = month_index(start_month) if start_month else min(months)
    last = month_index(as_of_month)
    series = [0.0] * (last - first + 1)
    for m, amt in flows:
        i = month_index(m) - first
        if i < 0 or i >= len(series):
            raise ValueError(f"cash flow month {m} outside {start_month or 'first'}..{as_of_month}")
        series[i] += amt
    series[-1] += value
    return series


# ---------------------------------------------------------------- pre-tax adjustment

def after_tax_factor(tax_treatment, combined_rate):
    """Value and cash flows of pre-tax accounts (traditional 401(k), HSA) are multiplied by
    (1 - federal - state rate), so a pre-tax dollar and a Roth dollar are compared fairly."""
    return 1 - combined_rate if tax_treatment == "pre" else 1.0


# ---------------------------------------------------------------- profit

def profit(after_tax_value, after_tax_flows):
    """Current value plus every cash flow (money put in is negative), so contributions never count as gains."""
    return after_tax_value + sum(after_tax_flows)


# ---------------------------------------------------------------- liabilities

def weekly_interest(principal, annual_rate):
    """One true week of interest, independent of the day the site is checked."""
    return principal * annual_rate * 7 / 365


def mortgage_monthly_interest(principal, annual_rate):
    """Interest a standard fixed-rate mortgage charges for a month: principal x rate / 12."""
    return principal * annual_rate / 12


def add_months(d, n):
    """A spreadsheet's EDATE: the same day n months later, clamped to the month's last day."""
    y, m = divmod(d.month - 1 + n, 12)
    y, m = d.year + y, m + 1
    return date(y, m, min(d.day, calendar.monthrange(y, m)[1]))


def months_elapsed(start, end):
    """(whole months, days into the part month, days in that part month) from start to end."""
    months = (end.year - start.year) * 12 + end.month - start.month
    if add_months(start, months) > end:
        months -= 1
    part = add_months(start, months)
    return months, (end - part).days, (add_months(start, months + 1) - part).days


def mortgage_accrued(principal, annual_rate, interest_from, as_of):
    """Interest built up since `interest_from`, the due date of the last payment applied (the lender's next
    due date minus one month, not the day the payment posted). Whole months count in full; the part month
    is spread evenly over its days: P x r/12 x (months + days / days in that month)."""
    if as_of <= interest_from:
        return 0.0
    months, days, month_days = months_elapsed(interest_from, as_of)
    return mortgage_monthly_interest(principal, annual_rate) * (months + days / month_days)


def effective_annual_rate(nominal_rate, periods_per_year=12):
    """True annual cost of a loan quoted at a nominal rate: lenders charge nominal / periods each
    period; compounding that over a year gives the effective rate."""
    return (1 + nominal_rate / periods_per_year) ** periods_per_year - 1


def effective_rate(balances_and_rates, periods_per_year=12):
    """Balance-weighted average of each liability's effective (true, compounded) rate.
    balances_and_rates: (balance, nominal rate) pairs."""
    total = sum(b for b, _ in balances_and_rates)
    return sum(b * effective_annual_rate(r, periods_per_year) for b, r in balances_and_rates) / total if total else None


# ---------------------------------------------------------------- net worth

def net_worth(after_tax_assets, lt_liabilities):
    """Net worth = after-tax assets - long-term liabilities (pay-in-full credit cards are spending, not debt)."""
    return after_tax_assets - lt_liabilities


def debt_to_equity(lt_liabilities, nw):
    return lt_liabilities / nw if nw else None


def add_years(d, years):
    try:
        return d.replace(year=d.year + years)
    except ValueError:  # 29 Feb
        return d.replace(year=d.year + years, day=28)


def payment_factor(annual_rate, as_of, birthday, terminal_age):
    """Monthly withdrawal per $1 of net worth until the terminal birthday (a spreadsheet's -PMT(...)),
    at a true effective annual rate converted to its monthly equivalent."""
    if annual_rate is None:
        return None
    end = add_years(birthday, terminal_age)
    n = round((end - as_of).days / 365.25 * 12)
    if n <= 0:
        return None
    r = (1 + annual_rate) ** (1 / 12) - 1
    return 1 / n if r == 0 else r / (1 - (1 + r) ** -n)


def nw_attribution(prev, cur, investment):
    """Split the week's net worth change into market gains, new money, interest and debt paydown.

    prev/cur: dicts with assets (after-tax), profit, lt_liabilities, weekly_interest.
    investment: the week's recorded cash flows, after tax, with money put in counted as positive.
    Returns the parts and the residual (zero when everything adds up).
    """
    nw_change = (cur["assets"] - cur["lt_liabilities"]) - (prev["assets"] - prev["lt_liabilities"])
    asset_gains = cur["profit"] - prev["profit"]
    interest = -cur["weekly_interest"]
    debt_paydown = prev["lt_liabilities"] - cur["lt_liabilities"] - interest
    parts = {"nw_change": nw_change, "asset_gains": asset_gains, "investment": investment,
             "weekly_interest": interest, "debt_paydown": debt_paydown}
    residual = nw_change - (asset_gains + investment + interest + debt_paydown)
    return parts, residual
