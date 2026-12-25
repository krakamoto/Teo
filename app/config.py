import os
from pathlib import Path

try:
    from dotenv import load_dotenv

    load_dotenv(Path(__file__).resolve().parent.parent / ".env", override=False)
except ImportError:
    pass


def _env_bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    val = raw.strip().lower()
    if val in {"1", "true", "yes", "on"}:
        return True
    if val in {"0", "false", "no", "off"}:
        return False
    return default


def _env_int(
    name: str,
    default: int,
    min_val: int | None = None,
    max_val: int | None = None,
) -> int:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        val = default
    else:
        try:
            val = int(raw.strip())
        except ValueError:
            val = default
    if min_val is not None:
        val = max(min_val, val)
    if max_val is not None:
        val = min(max_val, val)
    return val


def _env_float(
    name: str,
    default: float,
    min_val: float | None = None,
    max_val: float | None = None,
) -> float:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        val = default
    else:
        try:
            val = float(raw.strip())
        except ValueError:
            val = default
    if min_val is not None:
        val = max(min_val, val)
    if max_val is not None:
        val = min(max_val, val)
    return val


def _normalize_url_path(raw: str, default: str = "/webdav") -> str:
    val = (raw or "").strip()
    if not val:
        return default
    if not val.startswith("/"):
        val = "/" + val
    val = val.rstrip("/")
    return val or "/"


BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
DB_PATH = Path(os.environ.get("TEO_DB_PATH", str(DATA_DIR / "study.db"))).expanduser()
GOOGLE_OAUTH_PATH = Path(
    os.environ.get("TEO_GOOGLE_OAUTH_PATH", str(DATA_DIR / "google_oauth.json"))
).expanduser()
BACKUPS_DIR = DATA_DIR / "backups"
UPLOADS_DIR = DATA_DIR / "uploads"
CAPTURE_DIR = Path(os.environ.get("CAPTURE_DIR", str(DATA_DIR / "capture"))).expanduser()
STATIC_DIR = BASE_DIR / "static"

DEFAULT_VAULT_PATH = os.environ.get("TEO_VAULT_PATH", str(Path.home() / "Documents"))
DEFAULT_THEORY_MODEL = "gemini-4-neon-medium"
DEFAULT_FAST_MODEL = "gemini-4-hydrogen-medium"
DEFAULT_VISION_MODEL = "gemini-4-carbon-medium"
MAX_CONCURRENT_AGY = _env_int("TEO_MAX_CONCURRENT_AGY", 2, min_val=1, max_val=8)

# Unified server, sync & auth
TEO_HOST = os.environ.get("TEO_HOST", "127.0.0.1").strip() or "127.0.0.1"
TEO_PORT = _env_int("TEO_PORT", 8765, min_val=1, max_val=65535)
TEO_SYNC_TOKEN = os.environ.get("TEO_SYNC_TOKEN", "").strip()
APP_PASSWORD = os.environ.get("APP_PASSWORD", "")
COOKIE_SECURE = _env_bool("COOKIE_SECURE", False)
TRUST_PROXY = _env_bool("TRUST_PROXY", False)

# WebDAV (Obsidian Mobile / Remotely Save)
WEBDAV_ENABLED = _env_bool("WEBDAV_ENABLED", False)
WEBDAV_PATH = _normalize_url_path(os.environ.get("WEBDAV_PATH", "/webdav"), "/webdav")
WEBDAV_USERNAME = os.environ.get("WEBDAV_USERNAME", "teo").strip() or "teo"
WEBDAV_PASSWORD = os.environ.get("WEBDAV_PASSWORD", "")
WEBDAV_AUTO_CLEAN_LINKS = _env_bool("WEBDAV_AUTO_CLEAN_LINKS", True)
WEBDAV_MAX_UPLOAD_MB = _env_int("WEBDAV_MAX_UPLOAD_MB", 50, min_val=1)
WEBDAV_ROOT = os.environ.get("WEBDAV_ROOT", "").strip()

# Uploads, image preparation & PDF hybrid pipeline
MAX_UPLOAD_MB = _env_int("MAX_UPLOAD_MB", 500, min_val=0)
CAPTURE_MAX_UPLOAD_MB = _env_int("CAPTURE_MAX_UPLOAD_MB", MAX_UPLOAD_MB, min_val=0)
MAX_FILES_PER_UPLOAD = _env_int("MAX_FILES_PER_UPLOAD", 50, min_val=1)
IMAGE_MAX_SIDE = _env_int("IMAGE_MAX_SIDE", 1600, min_val=512)
IMAGE_JPEG_QUALITY = _env_int("IMAGE_JPEG_QUALITY", 88, min_val=40, max_val=100)
IMAGE_CROP_ENABLED = _env_bool("IMAGE_CROP_ENABLED", True)
IMAGE_CROP_ANALYSIS_SIDE = _env_int("IMAGE_CROP_ANALYSIS_SIDE", 640, min_val=256, max_val=1200)
IMAGE_CROP_THRESHOLD = _env_int("IMAGE_CROP_THRESHOLD", 24, min_val=8, max_val=80)
IMAGE_CROP_PADDING_RATIO = _env_float("IMAGE_CROP_PADDING_RATIO", 0.02, min_val=0.0, max_val=0.1)
IMAGE_CROP_MAX_INK_LOSS_RATIO = _env_float("IMAGE_CROP_MAX_INK_LOSS_RATIO", 0.02, min_val=0.0, max_val=0.1)
IMAGE_CROP_MIN_CONTENT_RATIO = _env_float("IMAGE_CROP_MIN_CONTENT_RATIO", 0.08, min_val=0.01, max_val=0.8)

PDF_TEXT_EXTRACTION_ENABLED = _env_bool("PDF_TEXT_EXTRACTION_ENABLED", True)
PDF_TEXT_PAGE_MIN_CHARS = _env_int("PDF_TEXT_PAGE_MIN_CHARS", 80, min_val=20)
PDF_MAX_TEXT_CHARS_PER_JOB = _env_int("PDF_MAX_TEXT_CHARS_PER_JOB", 120000, min_val=1000)
PDF_MAX_PAGES_PER_FILE = _env_int("PDF_MAX_PAGES_PER_FILE", 60, min_val=1)
PDF_MAX_PAGES_PER_JOB = _env_int("PDF_MAX_PAGES_PER_JOB", 60, min_val=1)
PDF_RECOMMENDED_PAGES_PER_JOB = _env_int("PDF_RECOMMENDED_PAGES_PER_JOB", 6, min_val=1)
PDF_PAGES_PER_ANALYSIS = _env_int("PDF_PAGES_PER_ANALYSIS", PDF_RECOMMENDED_PAGES_PER_JOB, min_val=1)
PDF_MAX_ANALYSIS_PARTS = _env_int("PDF_MAX_ANALYSIS_PARTS", 10, min_val=1)
PDF_RENDER_MAX_SIDE = _env_int("PDF_RENDER_MAX_SIDE", IMAGE_MAX_SIDE, min_val=512, max_val=4096)
PDF_RENDER_FIGURE_PAGES = _env_bool("PDF_RENDER_FIGURE_PAGES", True)
PDF_FIGURE_RENDER_MAX_SIDE = _env_int("PDF_FIGURE_RENDER_MAX_SIDE", 1400, min_val=512, max_val=4096)
AI_MAX_IMAGES_PER_JOB = _env_int("AI_MAX_IMAGES_PER_JOB", 50, min_val=1)


def is_webdav_enabled() -> bool:
    """Read WEBDAV_ENABLED dynamically from environment if set, else module constant."""
    if "WEBDAV_ENABLED" in os.environ:
        return _env_bool("WEBDAV_ENABLED", WEBDAV_ENABLED)
    return WEBDAV_ENABLED


def get_webdav_path() -> str:
    """Read WEBDAV_PATH dynamically from environment if set, else module constant."""
    if "WEBDAV_PATH" in os.environ:
        return _normalize_url_path(os.environ.get("WEBDAV_PATH", WEBDAV_PATH), "/webdav")
    return WEBDAV_PATH


def ensure_dirs() -> None:
    """Create required local storage directories if missing."""
    for d in (DATA_DIR, BACKUPS_DIR, UPLOADS_DIR, CAPTURE_DIR, STATIC_DIR):
        d.mkdir(parents=True, exist_ok=True)
