"""Synthetic data for the demo: a made-up household with fictional accounts, loans and four years of history.

Writes sample/seed.json (accounts, liabilities, assumptions, cash-flow history, the opening run) and one readings
file per weekly run in sample/weeks/, in the same format the weekly run reads. Every name, amount and date is
generated here from a fixed random seed; none of it describes a real person or institution.

    python -m demo.generate [--seed N] [--weeks N] [--out DIR]
"""
import argparse
import json
import random
import shutil
from datetime import date, timedelta
from pathlib import Path

HISTORY_START = date(2021, 1, 3)   # a Sunday
GO_LIVE = date(2025, 1, 5)         # the opening run: the system takes over from the old spreadsheets here

# name, institution, tax treatment, type, opened, closed, weekly mean return, weekly volatility
ACCOUNTS = [
    ("Alder Brokerage", "Alder Securities", "post", "brokerage", date(2021, 2, 1), None, 0.0018, 0.022),
    ("Birch Roth IRA", "Birch Funds", "post", "retirement", date(2021, 1, 15), None, 0.0017, 0.020),
    ("Cobalt 401(k)", "Cobalt Retirement", "pre", "retirement", date(2021, 1, 8), None, 0.0016, 0.019),
    ("Dune HSA", "Dune Health Bank", "pre", "hsa", date(2022, 1, 10), None, 0.0015, 0.018),
    ("Ember Savings", "Ember Bank", "post", "savings", date(2021, 1, 4), None, 0.04 / 52, 0.0),
    ("Fjord Crypto", "Fjord Exchange", "post", "crypto", date(2021, 6, 1), None, 0.0035, 0.075),
    ("Granite Index Fund", "Granite Investments", "post", "brokerage", date(2021, 3, 1), date(2024, 3, 22), 0.0014, 0.02),
    ("Home", None, "post", "real estate", date(2022, 8, 12), None, 0.0008, 0.004),
]
HOLDINGS = {"Alder Brokerage": [("TOTALMKT", 0.62, 240.0), ("INTLIDX", 0.20, 64.0), ("BONDIDX", 0.12, 72.0)]}  # + CASH

# The week a transfer into savings is forgotten: the run flags it, and a second save adds the missing cash flow.
FORGOTTEN = (date(2025, 3, 16), "Ember Savings", 1250.00)


def sundays(start, end):
    d = start
    while d <= end:
        yield d
        d += timedelta(days=7)


def r2(x):
    return round(x + 0.0, 2)


OPENING_DEPOSITS = {"Alder Brokerage": 5000.0, "Ember Savings": 8000.0, "Fjord Crypto": 1000.0,
                    "Granite Index Fund": 3000.0, "Birch Roth IRA": 6000.0,
                    "Home": 335000.0}   # the whole price: returns are unlevered, the mortgage is a separate liability


def contributions(rng, name, opened, week_end, closed):
    """Cash flows dated in the week ending on `week_end` (wallet sign: money put in is negative)."""
    days = [week_end - timedelta(days=i) for i in range(6, -1, -1)]
    out = []
    for d in days:
        if d == opened and name in OPENING_DEPOSITS:
            out.append((d, "contribution", -OPENING_DEPOSITS[name]))
        elif name == "Alder Brokerage" and d.day == 3:
            out.append((d, "contribution", -float(rng.choice([400, 500, 600, 750]))))
        elif name == "Birch Roth IRA" and d.month == 1 and d.day == 20:
            out.append((d, "contribution", -6500.0 if d.year < 2023 else -7000.0))
        elif name == "Cobalt 401(k)" and d.weekday() == 4 and (d - date(2021, 1, 8)).days % 14 == 0:
            out.append((d, "contribution", -r2(rng.uniform(560, 640))))
        elif name == "Dune HSA" and d.day == 12:
            out.append((d, "contribution", -300.0))
        elif name == "Ember Savings" and d.day == 25 and rng.random() < 0.7:
            out.append((d, "contribution", -float(rng.choice([200, 300, 500]))))
        elif name == "Ember Savings" and d.day == 9 and rng.random() < 0.15:
            out.append((d, "withdrawal", float(rng.choice([800, 1500, 2400]))))
        elif name == "Fjord Crypto" and d.day == 7 and rng.random() < 0.5:
            out.append((d, "contribution", -float(rng.choice([100, 150, 250]))))
        elif name == "Granite Index Fund" and d.day == 15 and not closed:
            out.append((d, "contribution", -250.0))
    return out


class Mortgage:
    """Fixed-rate mortgage paid on the 1st; the principal only changes when a payment posts."""
    def __init__(self, principal, rate, first_due, years=30):
        self.p, self.rate, self.next_due = principal, rate, first_due
        r, n = rate / 12, years * 12
        self.payment = r2(principal * r / (1 - (1 + r) ** -n))

    def advance(self, rng, through):
        while self.next_due <= through:
            interest = r2(self.p * self.rate / 12)
            extra = 200.0 if rng.random() < 0.25 else 0.0
            self.p = r2(self.p - (self.payment - interest) - extra)
            m = self.next_due.month % 12 + 1
            self.next_due = date(self.next_due.year + (self.next_due.month == 12), m, 1)

    def reading(self):
        return {"principal": self.p, "next_due": self.next_due.isoformat()}


class AutoLoan:
    """Simple daily interest, paid on the 15th; the site shows principal and the interest accrued since the last payment."""
    def __init__(self, principal, rate, start, months=60):
        self.p, self.rate, self.last_paid = principal, rate, start
        r = rate / 12
        self.payment = r2(principal * r / (1 - (1 + r) ** -months))

    def advance(self, through):
        d = self.last_paid
        while True:
            m = d.month % 12 + 1
            d = date(d.year + (d.month == 12), m, 15)
            if d > through:
                break
            interest = r2(self.p * self.rate * (d - self.last_paid).days / 365)
            self.p, self.last_paid = r2(self.p - (self.payment - interest)), d

    def reading(self, as_of):
        return {"principal": self.p, "accrued": r2(self.p * self.rate * (as_of - self.last_paid).days / 365)}


def holdings(rng, name, value, prices):
    """Positions that add up to the account's value to the cent (CASH takes the remainder)."""
    out, left = {}, value
    for ticker, weight, _ in HOLDINGS[name]:
        amount = r2(value * weight * rng.uniform(0.97, 1.03))
        out[ticker] = {"shares": round(amount / prices[ticker], 4), "amount": amount}
        left -= amount
    out["CASH"] = r2(left)
    return out


def generate(seed=2025, weeks=26, out=Path("sample")):
    rng = random.Random(seed)
    end = GO_LIVE + timedelta(days=7 * weeks)
    values = {a[0]: 0.0 for a in ACCOUNTS}
    prices = {t: p for t, _, p in HOLDINGS["Alder Brokerage"]}
    mortgage, auto = None, None
    history, runs = [], {}

    for sunday in sundays(HISTORY_START, end):
        week = {"accounts": {}, "flows": [], "holdings": {}, "liabilities": {}}
        for name, inst, tax, kind, opened, closed, mu, sigma in ACCOUNTS:
            if sunday < opened:
                continue
            is_closed = closed is not None and closed <= sunday
            if is_closed and values[name] == 0:
                continue
            values[name] *= 1 + rng.gauss(mu, sigma) if sigma else 1 + mu
            values[name] = max(values[name], 0.0)
            for d, ftype, amt in contributions(rng, name, opened, sunday, closed is not None and d_closed(closed, sunday)):
                if ftype == "withdrawal" and values[name] < 2 * amt:
                    continue   # never take out more than half the balance
                values[name] -= amt   # money put in (negative) raises the value
                rec = {"account": name, "date": d.isoformat(), "amount": amt, "type": ftype}
                (history if sunday <= GO_LIVE else week["flows"]).append(rec)
            if closed and sunday >= closed and values[name] > 0:   # sold everything and closed it
                rec = {"account": name, "date": closed.isoformat(), "amount": r2(values[name]), "type": "withdrawal",
                       "note": "Account closed; balance moved out"}
                (history if sunday <= GO_LIVE else week["flows"]).append(rec)
                values[name] = 0.0
                continue
            if not is_closed:
                values[name] = r2(values[name])
                week["accounts"][name] = values[name]
        for t in prices:
            prices[t] *= 1 + rng.gauss(0.0015, 0.02)
        week["holdings"]["Alder Brokerage"] = holdings(rng, "Alder Brokerage", values["Alder Brokerage"], prices)

        if mortgage is None and sunday >= date(2022, 8, 14):
            mortgage = Mortgage(268_500.00, 0.06125, date(2022, 10, 1))
        if auto is None and sunday >= date(2023, 5, 14):
            auto = AutoLoan(23_400.00, 0.0425, date(2023, 5, 15))
        if mortgage:
            mortgage.advance(rng, sunday)
            week["liabilities"]["Home Loan"] = mortgage.reading()
        if auto:
            auto.advance(sunday)
            week["liabilities"]["Car Loan"] = auto.reading(sunday)

        if sunday == FORGOTTEN[0]:   # money arrives in savings, but nobody records the transfer
            values[FORGOTTEN[1]] = r2(values[FORGOTTEN[1]] + FORGOTTEN[2])
            week["accounts"][FORGOTTEN[1]] = values[FORGOTTEN[1]]
        if sunday >= GO_LIVE:
            runs[sunday] = week

    seed_doc = {
        "about": "Synthetic demo data from demo/generate.py. Every name, amount and date is made up.",
        "assumptions": [
            {"key": "fed_tax_rate", "value": 0.22, "effective_from": "2020-01-01", "reason": "Marginal federal bracket"},
            {"key": "state_tax_rate", "value": 0.05, "effective_from": "2020-01-01", "reason": "Flat state income tax"},
            {"key": "retirement_rate", "value": 0.04, "effective_from": "2020-01-01", "reason": "Planning return"},
            {"key": "terminal_age", "value": 95, "effective_from": "2020-01-01", "reason": "Planning horizon"},
            {"key": "birthday", "value": "1990-06-15", "effective_from": "2020-01-01", "reason": "Fictional owner"},
            {"key": "unexplained_dollars", "subject": "savings", "value": 50, "effective_from": "2020-01-01"},
            {"key": "unexplained_pct", "subject": "savings", "value": 0.005, "effective_from": "2020-01-01"},
            {"key": "unexplained_dollars", "subject": "market", "value": 1000, "effective_from": "2020-01-01"},
            {"key": "unexplained_pct", "subject": "market", "value": 0.05, "effective_from": "2020-01-01"},
        ],
        "accounts": [{"name": n, "institution": i, "tax_treatment": t, "account_type": k,
                      "status": "closed" if c else "active", "holdings_complete": n in HOLDINGS,
                      "opened_on": o.isoformat(), "closed_on": c.isoformat() if c else None}
                     for n, i, t, k, o, c, _, _ in ACCOUNTS],
        "liabilities": [
            {"name": "Home Loan", "lender": "Juniper Home Lending", "liability_type": "mortgage", "rate": 0.06125,
             "rate_from": "2022-08-01"},
            {"name": "Car Loan", "lender": "Kestrel Credit Union", "liability_type": "auto loan", "rate": 0.0425,
             "rate_from": "2023-05-01"},
        ],
        "history": monthly_history(history),
        "opening": {"as_of": GO_LIVE.isoformat(), **{k: v for k, v in runs.pop(GO_LIVE).items() if k != "flows"}},
    }

    out = Path(out)
    if (out / "weeks").exists():
        shutil.rmtree(out / "weeks")
    (out / "weeks").mkdir(parents=True)
    (out / "seed.json").write_text(json.dumps(seed_doc, indent=1) + "\n", encoding="utf-8")
    for sunday, week in runs.items():
        readings = {"as_of": sunday.isoformat(), **week}
        if sunday == FORGOTTEN[0]:
            fix = {"as_of": sunday.isoformat(), "accounts": {FORGOTTEN[1]: week["accounts"][FORGOTTEN[1]]},
                   "flows": [{"account": FORGOTTEN[1], "type": "contribution", "amount": FORGOTTEN[2],
                              "date": (sunday - timedelta(days=3)).isoformat(),
                              "note": "Transfer from checking, missed in the first save"}]}
            (out / "weeks" / f"{sunday}-b-fix.json").write_text(json.dumps(fix, indent=1) + "\n", encoding="utf-8")
            readings_name = f"{sunday}-a.json"
        else:
            readings_name = f"{sunday}.json"
        for f in readings["flows"]:          # the run takes amounts positive; the type sets the sign
            f["amount"] = abs(f["amount"])
        if not readings["flows"]:
            del readings["flows"]
        (out / "weeks" / readings_name).write_text(json.dumps(readings, indent=1) + "\n", encoding="utf-8")
    return out / "seed.json", sorted((out / "weeks").glob("*.json"))


def d_closed(closed, sunday):
    return sunday >= closed - timedelta(days=30)   # contributions stop a month before closing


def monthly_history(flows):
    """Pre-go-live flows summed per account per month, as an old spreadsheet's monthly columns hold them."""
    sums = {}
    for f in flows:
        key = (f["account"], f["date"][:7])
        sums[key] = sums.get(key, 0.0) + f["amount"]
    out = []
    for (account, month), amt in sorted(sums.items()):
        if round(amt, 2):
            y, m = map(int, month.split("-"))
            last = min(date(y + (m == 12), m % 12 + 1, 1) - timedelta(days=1), GO_LIVE).isoformat()
            out.append({"account": account, "date": last, "irr_month": month, "amount": r2(amt)})
    return out


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--seed", type=int, default=2025)
    ap.add_argument("--weeks", type=int, default=26)
    ap.add_argument("--out", default=str(Path(__file__).resolve().parent.parent / "sample"))
    args = ap.parse_args()
    seed_path, weeks = generate(args.seed, args.weeks, Path(args.out))
    print(f"Wrote {seed_path} and {len(weeks)} readings files in {seed_path.parent / 'weeks'}")
