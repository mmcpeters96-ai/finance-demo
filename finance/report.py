"""The net worth report: the latest complete run's accounts, liabilities and IRRs, plus the weekly tracker,
which splits every week's net worth change into market gains, new money, interest and debt paydown."""
from . import calc, engine


def _pct(x):
    return "NA" if x is None else f"{x:.2%}"


def tracker(conn):
    """One row per complete run, with the change from the week before split into its parts."""
    rows, prev = [], None
    for (as_of,) in conn.execute("SELECT as_of FROM runs WHERE status = 'complete' ORDER BY as_of").fetchall():
        r = engine.results(conn, as_of)
        cur = {"assets": r.total_after_tax_value, "profit": r.total_profit, "lt_liabilities": r.lt_liabilities,
               "weekly_interest": r.weekly_interest}
        parts = residual = None
        if prev is not None:
            parts, residual = calc.nw_attribution(prev, cur, engine.week_investment(conn, as_of, r.tax_rate))
        rows.append((as_of, r, parts, residual))
        prev = cur
    return rows


def build(conn, as_of=None):
    as_of = as_of or conn.execute("SELECT MAX(as_of) FROM runs WHERE status = 'complete'").fetchone()[0]
    r = engine.results(conn, as_of)
    lines = [
        f"# Net worth report, {as_of}", "",
        f"- **Net worth: {r.net_worth:,.2f}** (after-tax assets {r.total_after_tax_value:,.2f} "
        f"- long-term liabilities {r.lt_liabilities:,.2f})",
        f"- **Portfolio IRR (all-time, annualized): {_pct(r.total_irr.annual)}**; total profit {r.total_profit:,.2f}",
        f"- Debt/equity {r.debt_to_equity:.3f}; effective rate on debt {_pct(r.effective_rate)}; "
        f"weekly interest {r.weekly_interest:,.2f}",
        f"- Combined tax rate for pre-tax accounts: {r.tax_rate:.0%}",
    ]
    if r.irr_cf is not None:
        lines.append(f"- Monthly draw the portfolio could fund to the terminal age: {r.irr_cf:,.2f} at its own IRR, "
                     f"{r.retirement_cf:,.2f} at the planning rate")
    lines += ["", "## Accounts", "",
              "| Account | Type | Tax | Value | After-tax value | Net cash flow | Profit | IRR |",
              "|---|---|---|---:|---:|---:|---:|---:|"]
    for a in r.accounts:
        name = a.name + (" (closed)" if a.status == "closed" else "")
        lines.append(f"| {name} | {a.account_type} | {a.tax_treatment} | {a.nominal_value:,.2f} | {a.after_tax_value:,.2f} "
                     f"| {a.nominal_net_cf:,.2f} | {a.profit:,.2f} | {_pct(a.irr.annual)} |")
    lines.append(f"| **Total** | | | | **{r.total_after_tax_value:,.2f}** | | **{r.total_profit:,.2f}** "
                 f"| **{_pct(r.total_irr.annual)}** |")
    lines += ["", "## Long-term liabilities", "",
              "| Liability | Principal | Accrued interest | Value | Stated rate | Effective rate | Weekly interest |",
              "|---|---:|---:|---:|---:|---:|---:|"]
    for l in r.liabilities:
        lines.append(f"| {l.name} | {l.principal:,.2f} | {l.accrued_interest:,.2f} | {l.value:,.2f} | {l.rate:.3%} "
                     f"| {l.effective_rate:.3%} | {l.weekly_interest:,.2f} |")
    if r.flags:
        lines += ["", "## Flags for review", ""] + [f"- {f}" for f in r.flags]
    lines += ["", "## Weekly tracker", "",
              "Each week's net worth change, split into its parts. The residual is zero when every dollar is explained.", "",
              "| Week | Net worth | Change | Market gains | New money | Interest | Debt paydown | Residual | IRR |",
              "|---|---:|---:|---:|---:|---:|---:|---:|---:|"]
    for d, res, parts, residual in tracker(conn):
        if parts is None:
            lines.append(f"| {d} | {res.net_worth:,.2f} | | | | | | | {_pct(res.total_irr.annual)} |")
            continue
        lines.append(f"| {d} | {res.net_worth:,.2f} | {parts['nw_change']:+,.2f} | {parts['asset_gains']:+,.2f} "
                     f"| {parts['investment']:+,.2f} | {parts['weekly_interest']:+,.2f} | {parts['debt_paydown']:+,.2f} "
                     f"| {round(residual, 2) + 0.0:+,.2f} | {_pct(res.total_irr.annual)} |")
    return "\n".join(lines) + "\n"


def write(conn, path, as_of=None):
    path.parent.mkdir(parents=True, exist_ok=True)
    text = build(conn, as_of)
    path.write_text(text, encoding="utf-8")
    return text
