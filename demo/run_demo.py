"""Run the whole pipeline on the synthetic data, end to end, the same way the weekly run is used for real:

  1. generate the sample data (demo/generate.py),
  2. create a fresh database and load the opening run (`python -m finance init`),
  3. for each week: `run start`, `run save` each readings file (every save checked, all-or-nothing, backed up),
     `run complete`,
  4. write the net worth report.

Output: the console log of every run (also saved to sample/run-log.txt) and the report (out/reports/report.md,
copied to sample/report.md so it can be read on GitHub). The database and backups go to ./out (git-ignored).

    python -m demo.run_demo
"""
import contextlib
import io
import os
import shutil
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
SAMPLE = REPO / "sample"
os.environ.setdefault("FINANCE_DATA_DIR", str(REPO / "out"))

from finance import __main__ as cli, config  # noqa: E402  (after FINANCE_DATA_DIR is set)

from . import generate  # noqa: E402


def sh(*args):
    """Run one CLI command, echoing it like a terminal session."""
    print(f"\n$ python -m finance {' '.join(args)}")
    code = cli.main(["finance", *args])
    if code:
        raise SystemExit(f"command failed: {args}")


def main():
    seed_path, files = generate.generate(out=SAMPLE)
    if config.DATA_DIR.exists():
        shutil.rmtree(config.DATA_DIR)
    rel = lambda p: p.relative_to(REPO).as_posix()   # noqa: E731
    sh("init", rel(seed_path))
    by_week = {}
    for f in files:
        by_week.setdefault(f.name[:10], []).append(f)
    for week, week_files in by_week.items():
        sh("run", "start")
        for f in week_files:
            sh("run", "save", rel(f))
        sh("run", "complete")
    sh("report")
    shutil.copy(config.REPORTS_DIR / "report.md", SAMPLE / "report.md")


if __name__ == "__main__":
    os.chdir(REPO)
    log = io.StringIO()

    class Tee(io.TextIOBase):
        def write(self, s):
            sys.__stdout__.write(s)
            log.write(s)
            return len(s)

    with contextlib.redirect_stdout(Tee()):
        main()
    (SAMPLE / "run-log.txt").write_text(log.getvalue().lstrip(), encoding="utf-8")
    print(f"\nRun log saved to {SAMPLE / 'run-log.txt'}; report copied to {SAMPLE / 'report.md'}.")
