"""Locations. Everything the system writes goes under DATA_DIR (default: ./out in the repo, which git ignores).
Set FINANCE_DATA_DIR to keep a real database somewhere else."""
import os
from pathlib import Path

REPO_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.environ.get("FINANCE_DATA_DIR", REPO_DIR / "out"))
DB_PATH = DATA_DIR / "finance.db"
BACKUP_DIR = DATA_DIR / "backups"
REPORTS_DIR = DATA_DIR / "reports"
MONTHLY_BACKUPS_KEPT = 12
