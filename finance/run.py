"""The weekly run: start it, save what was read in all-or-nothing saves, reconcile each account against
last week, see what's left, complete it.

A run counts for the earliest Sunday that hasn't been measured. A run's date is a label: a run started
late still counts for that Sunday, and the finances date only moves forward once every account and
liability has a value. Readings come from a JSON file (in the original system, written by Claude from
what it read on each institution's site and shown to the owner before saving), e.g.

    {"as_of": "2025-02-09",
     "accounts": {"Alder Brokerage": 18234.55, "Ember Savings": {"value": 9120.04, "source": "manual", "note": "site down"}},
     "holdings": {"Alder Brokerage": {"TOTALMKT": {"shares": 41.2, "amount": 12011.40}, "CASH": 6223.15}},
     "liabilities": {"Home Loan": {"principal": 286412.18, "next_due": "2025-03-01"},
                     "Car Loan": {"principal": 14260.33, "accrued": 18.42}},
     "flows": [{"account": "Ember Savings", "type": "contribution", "amount": 500, "date": "2025-02-07"}]}

Accounts: the value read off the site (source `browser`), or {"value", "source": "manual", "note"} when typed in.
Holdings: the account's whole list that week (it replaces what was saved before for that account); accounts
whose holdings are complete must add up to the account's value.
Liabilities: a mortgage's principal and next due date (its accrued interest is calculated); any other loan's
principal and accrued interest, both read.
Flows: cash flows a person reports (amounts positive; the type sets the sign). They count from this run's week;
the IRR month defaults to the month of `date`.
"""
import json
from datetime import date, datetime, timedelta

from . import calc, checks, db, engine

SECTIONS = ("as_of", "accounts", "holdings", "liabilities", "flows")
FLOW_SIGNS = {"contribution": -1, "fee": -1, "withdrawal": 1, "dividend paid out": 1}


def _now():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _number(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool)


def _cents(label, x):
    """Dollar amounts read in a run are whole cents."""
    if _number(x) and abs(round(x, 2) - x) > 1e-9:
        raise ValueError(f"{label}: {x!r} has fractions of a cent; enter it rounded to the cent")


def _date(label, s):
    try:
        return date.fromisoformat(s)
    except (TypeError, ValueError):
        raise ValueError(f"{label}: expected a date YYYY-MM-DD, got {s!r}") from None


def in_progress(conn):
    row = conn.execute("SELECT as_of FROM runs WHERE status = 'in progress' ORDER BY as_of").fetchone()
    return row[0] if row else None


def next_sunday(conn):
    """The earliest Sunday not yet measured: the week after the latest complete run."""
    latest = conn.execute("SELECT MAX(as_of) FROM runs WHERE status = 'complete'").fetchone()[0]
    if latest is None:
        raise ValueError("no complete run yet; load the opening run first (python -m finance init SEED)")
    return (date.fromisoformat(latest) + timedelta(days=7)).isoformat()


def start(conn, backup_to=None):
    """Open the run for the earliest unmeasured Sunday, whatever day it is."""
    open_run = in_progress(conn)
    if open_run:
        raise ValueError(f"the run for {open_run} is already in progress")
    as_of = next_sunday(conn)
    with db.save(conn, checks=checks.ALL, backup_to=backup_to):
        conn.execute("INSERT INTO runs (as_of, status, started_at) VALUES (?, 'in progress', ?)", (as_of, _now()))
    return as_of


# ---------------------------------------------------------------- saving readings

def _active_account(conn, name):
    a = conn.execute("SELECT * FROM accounts WHERE name = ? AND status = 'active'", (name,)).fetchone()
    if a is None:
        raise ValueError(f"'{name}' isn't an active account")
    return a


def save_accounts(conn, as_of, readings, changes, default_source="browser"):
    for name, reading in readings.items():
        a = _active_account(conn, name)
        source, note = default_source, None
        if isinstance(reading, dict):
            value, source, note = reading.get("value"), reading.get("source", "manual"), reading.get("note")
        else:
            value = reading
        if not _number(value) or value < 0:
            raise ValueError(f"'{name}': expected a value of $0 or more, got {value!r}")
        _cents(f"'{name}'", value)
        old = conn.execute("SELECT value, source FROM account_snapshots WHERE account_id = ? AND as_of = ?",
                           (a["id"], as_of)).fetchone()
        if old and (old[0], old[1]) != (value, source):
            changes.append(f"{name}: {old[0]:,.2f} ({old[1]}) -> {value:,.2f} ({source})")
        conn.execute("INSERT OR REPLACE INTO account_snapshots (account_id, as_of, value, source, note) VALUES (?,?,?,?,?)",
                     (a["id"], as_of, float(value), source, note))


def save_holdings(conn, as_of, readings, changes):
    for name, positions in readings.items():
        a = _active_account(conn, name)
        old = conn.execute("SELECT COUNT(*) FROM security_holdings WHERE account_id = ? AND as_of = ?",
                           (a["id"], as_of)).fetchone()[0]
        if old:
            changes.append(f"{name} holdings replaced ({old} -> {len(positions)} positions)")
        conn.execute("DELETE FROM security_holdings WHERE account_id = ? AND as_of = ?", (a["id"], as_of))
        for ticker, p in positions.items():
            shares, amount = (p.get("shares"), p.get("amount")) if isinstance(p, dict) else (None, p)
            if not _number(amount) or (shares is not None and not _number(shares)):
                raise ValueError(f"'{name}' {ticker}: expected an amount (and optionally shares), got {p!r}")
            _cents(f"'{name}' {ticker}", amount)
            conn.execute("INSERT INTO security_holdings (account_id, as_of, ticker, shares, amount) VALUES (?,?,?,?,?)",
                         (a["id"], as_of, ticker, shares, float(amount)))


def save_liabilities(conn, as_of, readings, changes, default_source="browser"):
    for name, r in readings.items():
        l = conn.execute("SELECT * FROM liabilities WHERE name = ? AND status = 'active'", (name,)).fetchone()
        if l is None:
            raise ValueError(f"'{name}' isn't an active liability")
        principal = r.get("principal") if isinstance(r, dict) else None
        if not _number(principal) or principal < 0:
            raise ValueError(f"'{name}': expected a principal of $0 or more, got {principal!r}")
        _cents(f"'{name}' principal", principal)
        accrued, interest_from = None, None
        if l["liability_type"] == "mortgage":
            # Interest runs from the due date of the last payment applied: the next due date minus one month.
            interest_from = calc.add_months(_date(f"'{name}' next_due", r.get("next_due")), -1).isoformat()
        else:
            accrued = r.get("accrued")
            if not _number(accrued) or accrued < 0:
                raise ValueError(f"'{name}': expected accrued interest of $0 or more, got {accrued!r}")
            _cents(f"'{name}' accrued", accrued)
        old = conn.execute("SELECT principal FROM liability_snapshots WHERE liability_id = ? AND as_of = ?",
                           (l["id"], as_of)).fetchone()
        if old and old[0] != principal:
            changes.append(f"{name}: principal {old[0]:,.2f} -> {principal:,.2f}")
        conn.execute("INSERT OR REPLACE INTO liability_snapshots (liability_id, as_of, principal, accrued_interest, "
                     "interest_from, source, note) VALUES (?,?,?,?,?,?,?)",
                     (l["id"], as_of, float(principal), accrued, interest_from, r.get("source", default_source),
                      r.get("note")))


def save_flows(conn, as_of, flows, changes, flow_type=None):
    """Cash flows a person reported. Amounts are entered positive; the type sets the sign (wallet convention)."""
    for f in flows:
        a = conn.execute("SELECT * FROM accounts WHERE name = ?", (f.get("account"),)).fetchone()
        if a is None:
            raise ValueError(f"cash flow for unknown account {f.get('account')!r}")
        kind = flow_type or f.get("type")
        amount = f.get("amount")
        if not _number(amount) or amount == 0:
            raise ValueError(f"'{a['name']}': expected a non-zero amount, got {amount!r}")
        _cents(f"'{a['name']}' cash flow", amount)
        if kind in FLOW_SIGNS:
            amount = FLOW_SIGNS[kind] * abs(amount)
        elif kind not in ("adjustment", "history import"):
            raise ValueError(f"'{a['name']}': unknown cash-flow type {kind!r}")
        when = _date(f"'{a['name']}' cash flow date", f.get("date"))
        irr_month = f.get("irr_month") or calc.month_key(when)
        conn.execute("INSERT INTO cash_flows (account_id, date, week, irr_month, amount, flow_type, note) "
                     "VALUES (?,?,?,?,?,?,?)", (a["id"], when.isoformat(), as_of, irr_month, float(amount), kind,
                                                f.get("note")))
        changes.append(f"cash flow: {a['name']} {kind} {amount:+,.2f} (IRR month {irr_month})")


def _apply(conn, as_of, readings, changes):
    unknown = set(readings) - set(SECTIONS)
    if unknown:
        raise ValueError(f"not handled: {sorted(unknown)}")
    if "accounts" in readings:
        save_accounts(conn, as_of, readings["accounts"], changes)
    if "holdings" in readings:
        save_holdings(conn, as_of, readings["holdings"], changes)
    if "liabilities" in readings:
        save_liabilities(conn, as_of, readings["liabilities"], changes)
    if "flows" in readings:
        save_flows(conn, as_of, readings["flows"], changes)


def save(conn, readings, backup_to=None):
    """One in-progress save of a readings dict. Any problem rolls the whole save back."""
    as_of = readings.get("as_of")
    if as_of is None or as_of != in_progress(conn):
        raise ValueError(f"readings are for {as_of}, but the run in progress is {in_progress(conn)}")
    changes = []
    with db.save(conn, checks=checks.ALL, backup_to=backup_to):
        _apply(conn, as_of, readings, changes)
    return as_of, changes


def preview(conn, readings):
    """The whole save, its checks and its summary, then rolled back: nothing is kept."""
    as_of = readings.get("as_of")
    if as_of is None or as_of != in_progress(conn):
        raise ValueError(f"readings are for {as_of}, but the run in progress is {in_progress(conn)}")
    changes = []
    conn.execute("BEGIN")
    try:
        _apply(conn, as_of, readings, changes)
        problems = [p for check in checks.ALL for p in check(conn)]
        lines = summary_lines(conn, as_of, readings)
    finally:
        conn.rollback()
    return as_of, changes, problems, lines


def save_file(conn, path, backup_to=None):
    readings = json.loads(open(path, encoding="utf-8").read())
    as_of, changes = save(conn, readings, backup_to=backup_to)
    return as_of, changes, summary_lines(conn, as_of, readings)


def preview_file(conn, path):
    return preview(conn, json.loads(open(path, encoding="utf-8").read()))


# ---------------------------------------------------------------- reconciling against history

def _previous_value(conn, account, as_of):
    prev = conn.execute("SELECT MAX(as_of) FROM runs WHERE as_of < ?", (as_of,)).fetchone()[0]
    return engine.account_value(conn, account, prev) if prev else None


def unexplained(conn, account, as_of):
    """This week's change not explained by the week's recorded cash flows: (value - last week's) + the week's
    flows (contributions are negative, so they're taken back out). A savings account should only move by its
    interest, so a small unexplained change is flagged; a market account is flagged only when the move is big in
    both dollars and percent. The run never guesses a cash flow: it flags and asks.
    Returns (value, previous, flows, unexplained, flag)."""
    value, prev = engine.account_value(conn, account, as_of), _previous_value(conn, account, as_of)
    flows = conn.execute("SELECT COALESCE(SUM(amount), 0) FROM cash_flows WHERE account_id = ? AND week = ?",
                         (account["id"], as_of)).fetchone()[0]
    if value is None or prev is None:
        return value, prev, flows, None, None
    u = value - prev + flows
    kind = "savings" if account["account_type"] == "savings" else "market"
    dollars = engine.assumption(conn, "unexplained_dollars", as_of, subject=kind)
    pct = engine.assumption(conn, "unexplained_pct", as_of, subject=kind)
    over_d = abs(u) > dollars
    over_p = abs(u) > pct * abs(prev) if prev else abs(u) >= 0.005
    if kind == "savings" and (over_d or over_p):
        return value, prev, flows, u, f"over ${dollars:,.0f} or {pct:.1%} (savings): check for a missing cash flow"
    if kind == "market" and over_d and over_p:
        return value, prev, flows, u, f"over ${dollars:,.0f} and {pct:.0%} (market): check for a missing cash flow"
    return value, prev, flows, u, None


def account_lines(conn, as_of, names):
    """One line per account, grouped by institution: value, weekly change, the week's cash flows, unexplained, flag."""
    rows = [conn.execute("SELECT * FROM accounts WHERE name = ?", (n,)).fetchone() for n in names]
    out = []
    for inst in dict.fromkeys(r["institution"] or r["name"] for r in rows):
        out.append(inst)
        for a in (r for r in rows if (r["institution"] or r["name"]) == inst):
            value, prev, flows, u, flag = unexplained(conn, a, as_of)
            if prev is None:
                out.append(f"  {a['name']}: {value:,.2f} (no previous value)")
                continue
            share = f", {u / prev:+.2%}" if prev else ""
            out.append(f"  {a['name']}: {value:,.2f} (last {prev:,.2f}, change {value - prev:+,.2f}; "
                       f"cash flows {flows:+,.2f}; unexplained {u:+,.2f}{share})" + (f"  FLAG: {flag}" if flag else ""))
    return out


def liability_lines(conn, as_of, names):
    """Each liability step by step: principal, accrued interest (and how), total, and the change since last week."""
    res = {l.name: l for l in engine.results(conn, as_of).liabilities}
    out = []
    for name in names:
        l = conn.execute("SELECT * FROM liabilities WHERE name = ?", (name,)).fetchone()
        s = conn.execute("SELECT * FROM liability_snapshots WHERE liability_id = ? AND as_of = ?", (l["id"], as_of)).fetchone()
        p = conn.execute("SELECT principal FROM liability_snapshots WHERE liability_id = ? AND as_of < ? "
                         "ORDER BY as_of DESC LIMIT 1", (l["id"], as_of)).fetchone()
        r = res.get(name)
        if r is None:
            continue
        how = (f"calculated: {r.principal:,.2f} x {r.rate:.3%} / 12 x months since {s['interest_from']}"
               if s["accrued_interest"] is None else "read")
        out.append(f"{name}: principal {r.principal:,.2f}" + (f" (last {p[0]:,.2f}, paid down {p[0] - r.principal:,.2f})"
                                                              if p else "")
                   + f"; accrued {r.accrued_interest:,.2f} ({how}); value {r.value:,.2f}")
    return out


def summary_lines(conn, as_of, readings):
    lines = account_lines(conn, as_of, list(readings.get("accounts", {})))
    if readings.get("liabilities"):
        lines += liability_lines(conn, as_of, list(readings["liabilities"]))
    return lines


# ---------------------------------------------------------------- status and completion

def missing(conn, as_of):
    """What the run still needs before it can be completed."""
    return engine.results(conn, as_of).missing


def status(conn):
    as_of = in_progress(conn)
    if as_of is None:
        latest = conn.execute("SELECT MAX(as_of) FROM runs WHERE status = 'complete'").fetchone()[0]
        return f"No run in progress. Latest complete run: {latest}. Next run counts for {next_sunday(conn)}."
    left = missing(conn, as_of)
    n_acc = conn.execute("SELECT COUNT(*) FROM accounts WHERE status = 'active'").fetchone()[0]
    n_liab = conn.execute("SELECT COUNT(*) FROM liabilities WHERE status = 'active'").fetchone()[0]
    return "\n".join([f"Run {as_of}: in progress.",
                      f"Accounts and liabilities with a value: {n_acc + n_liab - len(left)} of {n_acc + n_liab}."]
                     + (["Still needed: " + ", ".join(left)] if left else ["Everything is in: ready to complete."]))


def complete(conn, backup_to=None, now=None):
    """Complete the run in progress once every active account and liability has a value. Advances the finances date."""
    as_of = in_progress(conn)
    if as_of is None:
        raise ValueError("no run in progress")
    left = missing(conn, as_of)
    if left:
        raise ValueError(f"run {as_of} still needs: {', '.join(left)}")
    with db.save(conn, checks=checks.ALL, backup_to=backup_to):
        conn.execute("UPDATE runs SET status = 'complete', completed_at = ? WHERE as_of = ?", (now or _now(), as_of))
    return as_of


def completion_lines(conn, as_of):
    """The end-of-run summary: headline numbers against the previous complete run, and open flags."""
    res = engine.results(conn, as_of)
    prev = conn.execute("SELECT MAX(as_of) FROM runs WHERE status = 'complete' AND as_of < ?", (as_of,)).fetchone()[0]
    old = engine.results(conn, prev) if prev else None
    out = [f"Run {as_of}" + (f" (previous {prev})" if prev else "")]
    for label, attr in [("After-tax assets", "total_after_tax_value"), ("LT liabilities", "lt_liabilities"),
                        ("Net worth", "net_worth"), ("Total profit", "total_profit"), ("Weekly interest", "weekly_interest")]:
        v = getattr(res, attr)
        out.append(f"  {label}: {v:,.2f}" + (f" (change {v - getattr(old, attr):+,.2f})" if old else ""))
    out.append(f"  Total IRR: {res.total_irr.annual:.4%}" if res.total_irr.annual is not None else "  Total IRR: NA")
    if res.effective_rate is not None:
        out.append(f"  Effective rate on LT liabilities: {res.effective_rate:.4%}")
    out += [f"  FLAG: {f}" for f in res.flags]
    return out
