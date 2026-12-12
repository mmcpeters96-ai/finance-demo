"""Command line: python -m finance <command>

  init SEED.json   Create the database and load the starting point: accounts, liabilities, assumptions, cash-flow
                   history and the opening run (see finance/seed.py). Only on an empty database.
  run start        Open the run for the earliest unmeasured Sunday. Backs up.
  run save FILE [--preview]
                   Save readings (JSON: as_of, accounts, holdings, liabilities, flows) in one all-or-nothing save,
                   then back up. Prints each account against last week (cash flows and the unexplained change, with
                   flags) and each liability step by step. --preview does the whole save, prints it and rolls back.
  run status       What the run in progress has and what it still needs.
  run complete     Complete the run (every active account and liability in), back up, print the summary.
  report           Write the net worth report for the latest complete run to out/reports/report.md.

The data folder defaults to ./out (git-ignored); set FINANCE_DATA_DIR to use another.
"""
import sys
from pathlib import Path

from . import checks, config, db, report, run, seed


def main(argv):
    cmd = argv[1] if len(argv) > 1 else ""
    if cmd == "init" and len(argv) > 2:
        conn = db.migrate(db.connect())
        as_of, n = seed.load_file(conn, argv[2], backup_to=config.BACKUP_DIR)
        print(f"Loaded the opening run {as_of} with {n} historical cash flows. All {len(checks.ALL)} checks passed.")
        return 0
    if cmd == "run":
        sub = argv[2] if len(argv) > 2 else ""
        conn = db.migrate(db.connect())
        if sub == "start":
            print(f"Run {run.start(conn, backup_to=config.BACKUP_DIR)} started (in progress). Backup written.")
        elif sub == "save" and len(argv) > 3 and "--preview" in argv:
            as_of, changes, problems, lines = run.preview_file(conn, argv[3])
            print(f"PREVIEW of a save to run {as_of}: nothing was kept.")
            for p in problems:
                print(f"  CHECK WOULD FAIL: {p}")
            for line in changes + [""] + lines:
                print(line)
        elif sub == "save" and len(argv) > 3:
            as_of, changes, lines = run.save_file(conn, argv[3], backup_to=config.BACKUP_DIR)
            print(f"Saved to run {as_of} (in progress). All {len(checks.ALL)} checks passed. Backup written.")
            for line in changes + [""] + lines:
                print(line)
        elif sub == "status":
            print(run.status(conn))
        elif sub == "complete":
            as_of = run.complete(conn, backup_to=config.BACKUP_DIR)
            print(f"Run {as_of} complete. All {len(checks.ALL)} checks passed. Backup written.")
            for line in run.completion_lines(conn, as_of):
                print(line)
        else:
            print(__doc__)
            return 2
        return 0
    if cmd == "report":
        path = config.REPORTS_DIR / "report.md"
        report.write(db.connect(), path)
        try:
            shown = path.relative_to(Path.cwd()).as_posix()
        except ValueError:
            shown = path
        print(f"Report written to {shown}")
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
