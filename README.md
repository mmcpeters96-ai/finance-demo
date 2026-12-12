# Personal finance system (demo edition)

A small Python and SQLite system that collects every account's balance once a week, reconciles each one
against the week before, and calculates net worth and money-weighted returns (IRR) for every account and
the whole portfolio.

I built it for my own household finances, to replace a set of spreadsheets I'd been maintaining by hand.
This repository is a public edition: the same engine, run on **synthetic data**. Every account name,
institution, amount and date in it is made up by `demo/generate.py`.

## What it does

Each week is a **run** for one Sunday:

1. **Collect.** Every account's value, an investment account's holdings, and each loan's principal are
   read and saved. In the original system, Claude read each institution's site and wrote a readings file,
   which I checked before saving. Here the readings files are generated.
2. **Reconcile.** Every account's change is compared with last week's value and the cash flows recorded for
   the week. Whatever the cash flows don't explain is the **unexplained change**. If it's too large, the
   account is flagged for a person to check: a deposit nobody recorded, a misread balance, a missing fee.
3. **Check and save.** Every save runs the full set of validation checks and is all-or-nothing: one
   problem rolls back the whole save.
4. **Complete.** Once every active account and loan has a value, the run is completed and the finances
   date moves forward a week.
5. **Report.** Net worth, profit and IRR per account and in total, loan interest at true effective rates,
   and a weekly tracker that splits each week's net worth change into market gains, new money, interest
   and debt paydown.

## Run it on the sample data

Python 3.10 or later; the system itself uses only the standard library.

```
python -m demo.run_demo
```

This regenerates the synthetic data in `sample/`, builds a fresh database in `out/` (git-ignored), loads the
opening position, runs 26 weekly runs through the real command-line interface (start, save, complete),
and writes the report. The output is committed so you can read it without running anything:

- [`sample/report.md`](sample/report.md): the final net worth report and weekly tracker
- [`sample/run-log.txt`](sample/run-log.txt): every command and what it printed
- [`sample/seed.json`](sample/seed.json) and [`sample/weeks/`](sample/weeks/): the inputs

The week of 2025-03-16 shows reconciliation at work. A $1,250 transfer lands in savings, but nobody
records it, so the first save flags it:

```
Ember Savings: 10,948.90 (last 9,691.45, change +1,257.45; cash flows +0.00; unexplained +1,257.45, +12.97%)
  FLAG: over $50 or 0.5% (savings): check for a missing cash flow
```

A second save adds the missing cash flow, and what's left is the week's interest:

```
Ember Savings: 10,948.90 (last 9,691.45, change +1,257.45; cash flows -1,250.00; unexplained +7.45, +0.08%)
```

To drive it by hand:

```
python -m finance init sample/seed.json
python -m finance run start
python -m finance run save sample/weeks/2025-01-12.json --preview   # see the save, keep nothing
python -m finance run save sample/weeks/2025-01-12.json
python -m finance run status
python -m finance run complete
python -m finance report
```

Tests: `pip install -r requirements.txt`, then `python -m pytest`.

To generate a different household, use `python -m demo.generate --seed 7`. Note that `run_demo` regenerates
the default sample.

## Design choices

**Store facts, calculate everything else.** The database holds only what was entered or read: balances,
holdings, loan principal, cash flows, assumptions. Profit, IRR, accrued mortgage interest, net worth and
every total are recalculated from full history on each read. A fix to a rule or an assumption then flows
through every past week, with no stored copies left to fall out of sync.

**Reconciliation never guesses.** Cash flows into and out of investment accounts are always entered by a
person, never inferred, because a misread transfer would silently corrupt the IRR. The run's job is to
notice when a balance moved more than the recorded cash flows explain. The thresholds differ by account
kind and live in the assumptions register:

- A savings account should only move by its interest. It's flagged if the unexplained change is over
  $50 *or* over 0.5%.
- A market account moves on its own. It's flagged only if the unexplained change is over $1,000 *and*
  over 5%.

**All-or-nothing saves with checks.** Every save runs inside one transaction followed by every check in
`finance/checks.py`. Holdings must add up to the account's value to the cent, closed accounts carry no
value, cash flows can't count before they happened, and a cash flow's sign must match its type. Any
failure rolls back the whole save. An *incomplete* run can be saved (a site is down, so finish tomorrow);
an *invalid* one never can. Each successful save writes a consistent backup using SQLite's backup API.

**A run's date is a label.** A run counts for the earliest Sunday not yet measured, whatever day it's
actually done on. A completed week never changes: a cash flow counts from the week it was entered in, so
last month's numbers stay put when a late entry arrives.

**IRR: monthly, money-weighted, solved by bracketing.**

- Cash flows are grouped by month, the current value is added in the as-of month, and the monthly IRR is
  annualized as (1 + r)^12 - 1. The portfolio IRR solves the sum of every account's flows (closed
  accounts included) plus the total value.
- The solver doesn't use Newton's method, which needs a starting guess and can fail to converge. It scans
  a grid of rates from -99% to +1000% a month for sign changes of the NPV and solves each bracket with
  Brent's method, so it always converges once a root exists.
- No money out and back (no cash flows yet, or a total loss) shows as **NA**, not a misleading number.
- A series with more than one valid IRR is never resolved silently: the rate closest to 0% is chosen and
  **flagged** for review.

**Returns are unlevered; pre-tax money is compared after tax.** Loans are kept separate from assets, so a
mortgage changes net worth but never an asset's return. The home's IRR is measured on its full price.
Pre-tax accounts (traditional 401(k), HSA) have their value and cash flows multiplied by (1 - tax rate),
so a pre-tax dollar and a Roth dollar are compared fairly.

**Interest the way lenders charge it; metrics at true rates.**

- A mortgage's accrued interest is calculated the way the lender charges it: principal x rate / 12 per
  month, from the due date of the last payment applied, with the part month spread over its days.
- Every rate reported is a true effective (compounded) rate: the cost of debt, the IRR, and the monthly
  draw the portfolio could fund to a planning age.

**An effective-dated assumptions register.** Tax rates, loan rates, planning assumptions and the
reconciliation thresholds are effective-dated and never overwritten, so any past week recalculates
exactly as it was.

## Layout

| Path | What's there |
|---|---|
| `finance/calc.py` | Pure calculations: IRR (grid + Brent's method), profit, pre-tax adjustment, mortgage accrual, effective rates, the weekly attribution |
| `finance/engine.py` | Stored facts to results for one Sunday: per-account and total value, profit, IRR, liabilities, net worth |
| `finance/run.py` | The weekly run: start, save readings, reconcile (unexplained change), status, complete |
| `finance/checks.py` | Validation checks run on every save |
| `finance/db.py` | Connections, numbered migrations, all-or-nothing saves, backups |
| `finance/seed.py` | Loads the starting point: accounts, loans, assumptions, cash-flow history, opening run |
| `finance/report.py` | The net worth report and weekly tracker |
| `finance/migrations/` | The schema |
| `demo/generate.py` | The synthetic household: 8 accounts (one closed), a mortgage, a car loan, four years of history |
| `demo/run_demo.py` | Runs the whole pipeline on the synthetic data |
| `tests/` | Calculation and run tests (pytest) |

The private version also covers credit cards and checking (transactions, statements, bill matching),
fee rules, and a local dashboard. This edition keeps the core: collection, reconciliation, net worth and
IRR.

## Built with Claude Code

I designed and built this system with [Claude Code](https://claude.com/claude-code). I made every rule
decision: what counts as a cash flow, how IRR handles edge cases, when to flag. Claude Code wrote and
tested the implementation, and in the original system it also does the weekly collection by reading
each site and preparing the readings for my review.
