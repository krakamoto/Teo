import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
DB_PATH = DATA_DIR / "study.db"
BACKUPS_DIR = DATA_DIR / "backups"
UPLOADS_DIR = DATA_DIR / "uploads"
STATIC_DIR = BASE_DIR / "static"

DEFAULT_VAULT_PATH = os.environ.get("TEO_VAULT_PATH", str(Path.home() / "Documents"))
DEFAULT_THEORY_MODEL = "gemini-4-neon-medium"
DEFAULT_FAST_MODEL = "gemini-3.8-flash-medium"


def ensure_dirs() -> None:
    """Create required local storage directories if missing."""
    for d in (DATA_DIR, BACKUPS_DIR, UPLOADS_DIR, STATIC_DIR):
        d.mkdir(parents=True, exist_ok=True)
