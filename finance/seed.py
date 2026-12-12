"""Load the starting point: accounts, liabilities, the assumptions register, cash-flow history from before
go-live, and the opening run (go-live's values), all in one checked save.

In the original system this came from a one-time import of years of spreadsheet history; here it comes from
a JSON file (sample/seed.json, written by demo/generate.py). Format:

    {"assumptions": [{"key": "fed_tax_rate", "value": 0.22, "effective_from": "2020-01-01", "reason": "..."}, ...],
     "accounts": [{"name", "institution", "tax_treatment", "account_type", "status", "holdings_complete",
                   "opened_on", "closed_on"}, ...],
     "liabilities": [{"name", "lender", "liability_type", "rate", "rate_from"}, ...],
     "history": [{"account", "date", "irr_month", "amount", "note"}, ...],   # wallet sign
     "opening": {"as_of": "2025-01-05", "accounts": {...}, "holdings": {...}, "liabilities": {...}}}
"""
import json

from . import checks, db, run

HISTORY = "history import"


def load(conn, seed, backup_to=None):
    if conn.execute("SELECT 1 FROM runs LIMIT 1").fetchone():
        raise ValueError("the database already has runs; init only loads an empty one")
    opening = seed["opening"]
    as_of = opening["as_of"]
    changes = []
    with db.save(conn, checks=checks.ALL, backup_to=backup_to):
        for i, a in enumerate(seed["accounts"], 1):
            conn.execute("INSERT INTO accounts (name, institution, tax_treatment, account_type, status, holdings_complete, "
                         "opened_on, closed_on, display_order) VALUES (?,?,?,?,?,?,?,?,?)",
                         (a["name"], a.get("institution"), a["tax_treatment"], a["account_type"], a["status"],
                          int(a.get("holdings_complete", 0)), a.get("opened_on"), a.get("closed_on"), i))
        for i, l in enumerate(seed["liabilities"], 1):
            cur = conn.execute("INSERT INTO liabilities (name, lender, liability_type, status, display_order) "
                               "VALUES (?,?,?, 'active', ?)", (l["name"], l.get("lender"), l["liability_type"], i))
            conn.execute("INSERT INTO assumptions (key, liability_id, value_num, effective_from, reason) VALUES "
                         "('liability_rate', ?, ?, ?, 'Stated (nominal) rate on the loan')",
                         (cur.lastrowid, l["rate"], l["rate_from"]))
        for x in seed["assumptions"]:
            v = x["value"]
            conn.execute("INSERT INTO assumptions (key, subject, value_num, value_text, effective_from, reason) "
                         "VALUES (?,?,?,?,?,?)", (x["key"], x.get("subject"), v if not isinstance(v, str) else None,
                                                  v if isinstance(v, str) else None, x["effective_from"], x.get("reason")))
        conn.execute("INSERT INTO runs (as_of, status, started_at, completed_at) VALUES (?, 'complete', ?, ?)",
                     (as_of, run._now(), run._now()))
        run.save_flows(conn, as_of, seed["history"], changes, flow_type=HISTORY)
        run.save_accounts(conn, as_of, opening["accounts"], changes, default_source=HISTORY)
        run.save_holdings(conn, as_of, opening.get("holdings", {}), changes)
        run.save_liabilities(conn, as_of, opening["liabilities"], changes, default_source=HISTORY)
    return as_of, len(seed["history"])


def load_file(conn, path, backup_to=None):
    return load(conn, json.loads(open(path, encoding="utf-8").read()), backup_to=backup_to)
