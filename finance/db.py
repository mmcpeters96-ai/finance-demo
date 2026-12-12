"""Database access: connections, migrations, all-or-nothing saves, backups."""
import sqlite3
import tempfile
import zipfile
from contextlib import contextmanager
from datetime import date
from pathlib import Path

from . import config

MIGRATIONS_DIR = Path(__file__).parent / "migrations"


def connect(path=None):
    path = Path(path or config.DB_PATH)
    if str(path) != ":memory:":
        path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, isolation_level=None)  # transactions are explicit
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def migrate(conn):
    """Apply numbered migrations that haven't run yet. Each runs in its own transaction.

    Foreign keys are off while a migration runs (SQLite's table-rebuild procedure needs it) and
    every reference is checked before it commits; a broken reference rolls the migration back."""
    conn.execute("CREATE TABLE IF NOT EXISTS schema_version (version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL)")
    applied = {r[0] for r in conn.execute("SELECT version FROM schema_version")}
    conn.execute("PRAGMA foreign_keys = OFF")
    try:
        for path in sorted(MIGRATIONS_DIR.glob("*.sql")):
            version = int(path.name.split("_", 1)[0])
            if version in applied:
                continue
            try:
                conn.executescript("BEGIN;\n" + path.read_text(encoding="utf-8")
                                   + f"\nINSERT INTO schema_version VALUES ({version}, datetime('now', 'localtime'));")
                broken = conn.execute("PRAGMA foreign_key_check").fetchall()
                if broken:
                    raise sqlite3.IntegrityError(f"migration {path.name} broke references: {[tuple(b) for b in broken]}")
                conn.execute("COMMIT")
            except sqlite3.Error:
                if conn.in_transaction:
                    conn.execute("ROLLBACK")
                raise
    finally:
        conn.execute("PRAGMA foreign_keys = ON")
    return conn


class CheckFailed(Exception):
    """A validation check failed; the save has been rolled back."""


@contextmanager
def save(conn, checks=(), backup_to=None):
    """All-or-nothing save.

    Runs the body in one transaction, then every check (a callable taking conn and returning a list
    of problems). Any problem rolls back everything and raises CheckFailed; nothing is backed up.
    On success, commits and backs up. "Incomplete" is allowed (a run can be saved half-collected);
    "invalid" never is.
    """
    conn.execute("BEGIN")
    try:
        yield conn
        problems = [p for check in checks for p in check(conn)]
        if problems:
            raise CheckFailed("\n".join(problems))
    except BaseException:
        conn.rollback()
        raise
    conn.commit()
    if backup_to is not None:
        backup(conn, backup_to)


def backup(conn, backup_dir, today=None):
    """Write finance_latest.zip and this month's zip using SQLite's backup API (a consistent snapshot,
    never a raw file copy). The monthly zip is rewritten on every save, so once the month ends it is
    frozen as that month's snapshot. Keeps the last MONTHLY_BACKUPS_KEPT months."""
    backup_dir = Path(backup_dir)
    monthly_dir = backup_dir / "monthly"
    monthly_dir.mkdir(parents=True, exist_ok=True)
    today = today or date.today()
    with tempfile.TemporaryDirectory() as tmp:
        snap = Path(tmp) / "finance.db"
        dest = sqlite3.connect(snap)
        conn.backup(dest)
        dest.close()
        for target in (backup_dir / "finance_latest.zip", monthly_dir / f"finance_{today:%Y-%m}.zip"):
            part = target.with_suffix(".zip.tmp")
            with zipfile.ZipFile(part, "w", zipfile.ZIP_DEFLATED) as z:
                z.write(snap, "finance.db")
            part.replace(target)  # atomic: a half-written zip never replaces a good one
    for old in sorted(monthly_dir.glob("finance_*.zip"))[:-config.MONTHLY_BACKUPS_KEPT]:
        old.unlink()
