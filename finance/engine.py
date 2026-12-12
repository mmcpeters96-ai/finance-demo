"""Turns stored facts into results for one as-of Sunday. Everything is recalculated from full history
each time; nothing calculated is stored, so a fix to a rule or an assumption flows through every week."""
from dataclasses import dataclass, field
from datetime import date

from . import calc


def assumption(conn, key, as_of, liability_id=None, subject=None):
    """The value of an assumption in effect on `as_of` (the register is effective-dated, never overwritten)."""
    row = conn.execute(
        "SELECT value_num, value_text FROM assumptions WHERE key = ? AND liability_id IS ? AND subject IS ? "
        "AND effective_from <= ? ORDER BY effective_from DESC LIMIT 1", (key, liability_id, subject, as_of)).fetchone()
    if row is None:
        raise KeyError(f"no assumption '{key}'{f' for {subject}' if subject else ''} effective on {as_of}")
    return row[0] if row[0] is not None else row[1]


def account_value(conn, account, as_of):
    """Nominal value on a Sunday; a closed account counts as $0; None if not yet read."""
    snap = conn.execute("SELECT value FROM account_snapshots WHERE account_id = ? AND as_of = ?",
                        (account["id"], as_of)).fetchone()
    if snap:
        return snap[0]
    if account["status"] == "closed" and account["closed_on"] and account["closed_on"] <= as_of:
        return 0.0
    return None


@dataclass
class AccountResult:
    name: str
    account_type: str
    status: str
    tax_treatment: str
    nominal_value: float
    after_tax_value: float
    nominal_net_cf: float
    profit: float
    irr: calc.IrrResult


@dataclass
class LiabilityResult:
    name: str
    principal: float
    accrued_interest: float
    value: float
    rate: float              # stated (nominal), how the lender charges interest
    effective_rate: float    # true annual cost
    weekly_interest: float


@dataclass
class Results:
    as_of: str
    tax_rate: float
    accounts: list[AccountResult]
    liabilities: list[LiabilityResult]
    total_after_tax_value: float
    total_profit: float
    total_irr: calc.IrrResult
    lt_liabilities: float
    weekly_interest: float
    effective_rate: float | None
    net_worth: float
    debt_to_equity: float | None
    irr_cf: float | None
    retirement_cf: float | None
    flags: list[str] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)   # values not yet entered for this run

    @property
    def complete(self):
        return not self.missing


def week_investment(conn, as_of, tax_rate):
    """The week's recorded cash flows, after tax, with money put in counted as positive (for the attribution)."""
    total = 0.0
    for tax, amt in conn.execute("SELECT a.tax_treatment, c.amount FROM cash_flows c JOIN accounts a ON a.id = c.account_id "
                                 "WHERE c.week = ?", (as_of,)):
        total -= amt * calc.after_tax_factor(tax, tax_rate)
    return total


def results(conn, as_of):
    as_of_month = as_of[:7]
    tax_rate = assumption(conn, "fed_tax_rate", as_of) + assumption(conn, "state_tax_rate", as_of)
    first_month = conn.execute("SELECT MIN(irr_month) FROM cash_flows").fetchone()[0] or as_of_month

    accounts, all_flows, total_value, flags, missing = [], [], 0.0, [], []
    for a in conn.execute("SELECT * FROM accounts ORDER BY display_order").fetchall():
        f = calc.after_tax_factor(a["tax_treatment"], tax_rate)
        v = account_value(conn, a, as_of)
        if v is None and a["status"] == "active":
            missing.append(a["name"])
        nominal = v if v is not None else 0.0
        # A flow counts from the week it was entered in, grouped by its IRR month.
        flows = conn.execute("SELECT irr_month, amount FROM cash_flows WHERE account_id = ? AND irr_month <= ? "
                             "AND week <= ?", (a["id"], as_of_month, as_of)).fetchall()
        adj_flows = [(m, amt * f) for m, amt in flows]
        value = nominal * f
        r = calc.irr(calc.monthly_series(adj_flows, as_of_month, value, start_month=first_month))
        if r.flagged:
            flags.append(f"{a['name']}: {r.flagged}")
        accounts.append(AccountResult(a["name"], a["account_type"], a["status"], a["tax_treatment"], nominal, value,
                                      sum(amt for _, amt in flows), calc.profit(value, [amt for _, amt in adj_flows]), r))
        all_flows += adj_flows
        total_value += value

    # Portfolio IRR: every account's monthly flows summed, plus the total value.
    total_irr = calc.irr(calc.monthly_series(all_flows, as_of_month, total_value, start_month=first_month))
    if total_irr.flagged:
        flags.append(f"Total: {total_irr.flagged}")

    liabilities = []
    for l in conn.execute("SELECT * FROM liabilities WHERE status = 'active' ORDER BY display_order").fetchall():
        s = conn.execute("SELECT * FROM liability_snapshots WHERE liability_id = ? AND as_of = ?",
                         (l["id"], as_of)).fetchone()
        if s is None:
            missing.append(l["name"])
            continue
        rate = assumption(conn, "liability_rate", as_of, l["id"])
        accrued = s["accrued_interest"]
        if accrued is None:   # calculated: the mortgage's interest built up since its last payment's due date
            if not s["interest_from"]:
                missing.append(f"{l['name']} interest-from date")
                continue
            accrued = calc.mortgage_accrued(s["principal"], rate, date.fromisoformat(s["interest_from"]),
                                            date.fromisoformat(as_of))
        accrued = round(accrued, 2)   # whole cents, as lenders round them
        weekly = round(calc.weekly_interest(s["principal"], rate), 2)
        liabilities.append(LiabilityResult(l["name"], s["principal"], accrued, round(s["principal"] + accrued, 2), rate,
                                           calc.effective_annual_rate(rate), weekly))
    lt = sum(x.value for x in liabilities)
    nw = calc.net_worth(total_value, lt)

    bday = date.fromisoformat(assumption(conn, "birthday", as_of))
    age = int(assumption(conn, "terminal_age", as_of))
    d = date.fromisoformat(as_of)
    irr_factor = calc.payment_factor(total_irr.annual, d, bday, age)
    ret_factor = calc.payment_factor(assumption(conn, "retirement_rate", as_of), d, bday, age)

    return Results(
        as_of=as_of, tax_rate=tax_rate, accounts=accounts, liabilities=liabilities,
        total_after_tax_value=total_value, total_profit=sum(a.profit for a in accounts), total_irr=total_irr,
        lt_liabilities=lt, weekly_interest=sum(x.weekly_interest for x in liabilities),
        effective_rate=calc.effective_rate([(x.value, x.rate) for x in liabilities]),
        net_worth=nw, debt_to_equity=calc.debt_to_equity(lt, nw),
        irr_cf=nw * irr_factor if irr_factor else None,
        retirement_cf=nw * ret_factor if ret_factor else None, flags=flags, missing=missing)
