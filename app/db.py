import os
import shutil
import sqlite3
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Iterator

from .config import (
    BACKUPS_DIR,
    DB_PATH,
    DEFAULT_FAST_MODEL,
    DEFAULT_THEORY_MODEL,
    DEFAULT_VAULT_PATH,
    DEFAULT_VISION_MODEL,
    ensure_dirs,
)


def now_iso() -> str:
    """Return current UTC timestamp in ISO-8601 format."""
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def new_id() -> str:
    """Generate a time-ordered UUIDv7 string (RFC 9562) for collision-free multi-PC sync."""
    ts_ms = time.time_ns() // 1_000_000
    rand_bytes = os.urandom(10)
    b = bytearray(16)
    b[0:6] = ts_ms.to_bytes(6, "big")
    b[6:16] = rand_bytes
    b[6] = (b[6] & 0x0F) | 0x70  # version 7
    b[8] = (b[8] & 0x3F) | 0x80  # RFC 4122 variant
    return str(uuid.UUID(bytes=bytes(b)))


SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    updated_at TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS courses (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    obsidian_folder TEXT DEFAULT '',
    description TEXT DEFAULT '',
    notation_md TEXT DEFAULT '',
    notation_updated_at TEXT DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS lessons (
    id TEXT PRIMARY KEY,
    course_id TEXT NOT NULL REFERENCES courses(id) ON DELETE CASCADE,
    position INTEGER NOT NULL,
    number_prefix TEXT DEFAULT '',
    title TEXT NOT NULL,
    status TEXT DEFAULT 'da_fare',
    obsidian_rel_path TEXT DEFAULT '',
    content_md TEXT DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS lesson_sources (
    id TEXT PRIMARY KEY,
    lesson_id TEXT NOT NULL REFERENCES lessons(id) ON DELETE CASCADE,
    source_type TEXT NOT NULL,
    label TEXT NOT NULL,
    path TEXT NOT NULL,
    page_start INTEGER,
    page_end INTEGER,
    extracted_md TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS chat_messages (
    id TEXT PRIMARY KEY,
    lesson_id TEXT NOT NULL REFERENCES lessons(id) ON DELETE CASCADE,
    role TEXT NOT NULL,
    content TEXT NOT NULL,
    is_doubt INTEGER DEFAULT 0,
    model TEXT DEFAULT '',
    tokens INTEGER DEFAULT 0,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS lesson_doubts (
    id TEXT PRIMARY KEY,
    lesson_id TEXT NOT NULL REFERENCES lessons(id) ON DELETE CASCADE,
    topic TEXT NOT NULL,
    detail TEXT NOT NULL,
    source TEXT DEFAULT 'chat',
    integrated INTEGER DEFAULT 0,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS quizzes (
    id TEXT PRIMARY KEY,
    lesson_id TEXT NOT NULL REFERENCES lessons(id) ON DELETE CASCADE,
    title TEXT NOT NULL,
    questions_json TEXT NOT NULL,
    model TEXT DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS quiz_attempts (
    id TEXT PRIMARY KEY,
    quiz_id TEXT NOT NULL REFERENCES quizzes(id) ON DELETE CASCADE,
    lesson_id TEXT NOT NULL REFERENCES lessons(id) ON DELETE CASCADE,
    score INTEGER NOT NULL,
    total INTEGER NOT NULL,
    answers_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS token_usage (
    id TEXT PRIMARY KEY,
    created_at TEXT NOT NULL,
    local_ts TEXT NOT NULL,
    model TEXT DEFAULT '',
    purpose TEXT DEFAULT '',
    input_tokens INTEGER DEFAULT 0,
    output_tokens INTEGER DEFAULT 0,
    thinking_tokens INTEGER DEFAULT 0,
    cache_read_tokens INTEGER DEFAULT 0,
    total_tokens INTEGER DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_token_usage_ts ON token_usage(local_ts);

CREATE TABLE IF NOT EXISTS quota_snapshots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    quota_key TEXT NOT NULL,
    remaining_fraction REAL NOT NULL,
    reset_time TEXT DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_quota_snap ON quota_snapshots(quota_key, ts);

CREATE TABLE IF NOT EXISTS sync_deletions (
    table_name TEXT NOT NULL,
    record_id TEXT NOT NULL,
    deleted_at TEXT NOT NULL,
    PRIMARY KEY (table_name, record_id)
);
CREATE INDEX IF NOT EXISTS idx_sync_deletions_ts ON sync_deletions(deleted_at);

CREATE TABLE IF NOT EXISTS capture_jobs (
    id TEXT PRIMARY KEY,
    status TEXT NOT NULL DEFAULT 'uploaded',
    course_id TEXT DEFAULT NULL,
    target_lesson_id TEXT DEFAULT NULL,
    course_name TEXT DEFAULT '',
    lesson_date TEXT DEFAULT '',
    requested_title TEXT DEFAULT '',
    user_notes TEXT DEFAULT '',
    model TEXT DEFAULT '',
    user_tags_json TEXT NOT NULL DEFAULT '[]',
    original_names_json TEXT NOT NULL DEFAULT '[]',
    source_files_json TEXT NOT NULL DEFAULT '[]',
    extracted_text TEXT DEFAULT '',
    markdown TEXT DEFAULT '',
    result_json TEXT DEFAULT NULL,
    warnings_json TEXT NOT NULL DEFAULT '[]',
    confidence REAL DEFAULT NULL,
    error TEXT DEFAULT NULL,
    saved_lesson_ids_json TEXT NOT NULL DEFAULT '[]',
    vault_paths_json TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    processed_at TEXT DEFAULT NULL
);
CREATE INDEX IF NOT EXISTS idx_capture_jobs_status ON capture_jobs(status);
CREATE INDEX IF NOT EXISTS idx_capture_jobs_course ON capture_jobs(course_id);
CREATE INDEX IF NOT EXISTS idx_capture_jobs_created ON capture_jobs(created_at DESC);
"""

DELETABLE_TABLES = frozenset({
    "courses",
    "lessons",
    "lesson_sources",
    "chat_messages",
    "lesson_doubts",
    "quizzes",
    "quiz_attempts",
})


def record_deletion(
    conn: sqlite3.Connection,
    table_name: str,
    record_id: str,
    deleted_at: str | None = None,
) -> None:
    """Record a tombstone so deletions propagate across synced PCs."""
    if table_name not in DELETABLE_TABLES:
        raise ValueError(f"Tabella non supportata per sync_deletions: {table_name}")
    ts = deleted_at or now_iso()
    conn.execute(
        "INSERT INTO sync_deletions (table_name, record_id, deleted_at) VALUES (?, ?, ?) "
        "ON CONFLICT(table_name, record_id) DO UPDATE SET deleted_at = CASE "
        "WHEN excluded.deleted_at > sync_deletions.deleted_at THEN excluded.deleted_at "
        "ELSE sync_deletions.deleted_at END",
        (table_name, str(record_id), ts),
    )


def apply_deletions(conn: sqlite3.Connection, deletions: list[dict]) -> None:
    """Store incoming tombstones and delete matching local rows (cascading via FK)."""
    for row in deletions or []:
        tname = row.get("table_name")
        rid = str(row.get("record_id") or "")
        if tname not in DELETABLE_TABLES or not rid:
            continue
        ts = row.get("deleted_at") or now_iso()
        record_deletion(conn, tname, rid, ts)
        conn.execute(f"DELETE FROM {tname} WHERE id = ?", (rid,))


def get_deleted_set(conn: sqlite3.Connection) -> set[tuple[str, str]]:
    """Return {(table_name, record_id)} for all recorded tombstones."""
    rows = conn.execute("SELECT table_name, record_id FROM sync_deletions").fetchall()
    return {(r["table_name"], r["record_id"]) for r in rows}


@contextmanager
def get_db() -> Iterator[sqlite3.Connection]:
    """Yield an initialized SQLite connection with foreign keys enabled."""
    ensure_dirs()
    conn = sqlite3.connect(DB_PATH, timeout=30.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 30000")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _needs_uuid_migration(conn: sqlite3.Connection) -> bool:
    """Return True if an existing courses table still uses INTEGER primary keys."""
    cols = conn.execute("PRAGMA table_info(courses)").fetchall()
    if not cols:
        return False
    for col in cols:
        if col["name"] == "id":
            return (col["type"] or "").upper().startswith("INT")
    return False


def _migrate_integer_ids_to_uuid(conn: sqlite3.Connection) -> None:
    """Migrate an existing INTEGER-ID database to UUID TEXT primary keys in-place."""
    if DB_PATH.is_file():
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
        backup_path = BACKUPS_DIR / f"study_pre_uuid_{stamp}.db"
        shutil.copy2(DB_PATH, backup_path)

    def _fetch_all(table: str) -> list[dict]:
        exists = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)
        ).fetchone()
        if not exists:
            return []
        return [dict(r) for r in conn.execute(f"SELECT * FROM {table} ORDER BY id ASC").fetchall()]

    courses = _fetch_all("courses")
    lessons = _fetch_all("lessons")
    lesson_sources = _fetch_all("lesson_sources")
    chat_messages = _fetch_all("chat_messages")
    lesson_doubts = _fetch_all("lesson_doubts")
    quizzes = _fetch_all("quizzes")
    quiz_attempts = _fetch_all("quiz_attempts")
    token_usage = _fetch_all("token_usage")

    course_map = {r["id"]: new_id() for r in courses}
    lesson_map = {r["id"]: new_id() for r in lessons}
    quiz_map = {r["id"]: new_id() for r in quizzes}

    conn.execute("PRAGMA foreign_keys = OFF")
    for table in (
        "quiz_attempts",
        "quizzes",
        "lesson_doubts",
        "chat_messages",
        "lesson_sources",
        "lessons",
        "courses",
        "token_usage",
    ):
        conn.execute(f"DROP TABLE IF EXISTS {table}")

    conn.executescript(SCHEMA_SQL)

    for r in courses:
        conn.execute(
            "INSERT INTO courses (id, name, obsidian_folder, description, notation_md, notation_updated_at, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                course_map[r["id"]],
                r["name"],
                r.get("obsidian_folder", ""),
                r.get("description", ""),
                r.get("notation_md", ""),
                r.get("notation_updated_at", ""),
                r["created_at"],
            ),
        )

    for r in lessons:
        cid = course_map.get(r["course_id"])
        if not cid:
            continue
        conn.execute(
            "INSERT INTO lessons (id, course_id, position, number_prefix, title, status, "
            "obsidian_rel_path, content_md, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                lesson_map[r["id"]],
                cid,
                r["position"],
                r.get("number_prefix", ""),
                r["title"],
                r.get("status", "da_fare"),
                r.get("obsidian_rel_path", ""),
                r.get("content_md", ""),
                r["created_at"],
                r["updated_at"],
            ),
        )

    for r in lesson_sources:
        lid = lesson_map.get(r["lesson_id"])
        if not lid:
            continue
        conn.execute(
            "INSERT INTO lesson_sources (id, lesson_id, source_type, label, path, "
            "page_start, page_end, extracted_md, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                new_id(),
                lid,
                r["source_type"],
                r["label"],
                r["path"],
                r.get("page_start"),
                r.get("page_end"),
                r.get("extracted_md", "") or "",
                r["created_at"],
            ),
        )

    for r in chat_messages:
        lid = lesson_map.get(r["lesson_id"])
        if not lid:
            continue
        conn.execute(
            "INSERT INTO chat_messages (id, lesson_id, role, content, is_doubt, model, tokens, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                new_id(),
                lid,
                r["role"],
                r["content"],
                r.get("is_doubt", 0),
                r.get("model", ""),
                r.get("tokens", 0),
                r["created_at"],
            ),
        )

    for r in lesson_doubts:
        lid = lesson_map.get(r["lesson_id"])
        if not lid:
            continue
        conn.execute(
            "INSERT INTO lesson_doubts (id, lesson_id, topic, detail, source, integrated, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                new_id(),
                lid,
                r["topic"],
                r["detail"],
                r.get("source", "chat"),
                r.get("integrated", 0),
                r["created_at"],
            ),
        )

    for r in quizzes:
        lid = lesson_map.get(r["lesson_id"])
        if not lid:
            continue
        conn.execute(
            "INSERT INTO quizzes (id, lesson_id, title, questions_json, model, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (
                quiz_map[r["id"]],
                lid,
                r["title"],
                r["questions_json"],
                r.get("model", ""),
                r["created_at"],
            ),
        )

    for r in quiz_attempts:
        qid = quiz_map.get(r["quiz_id"])
        lid = lesson_map.get(r["lesson_id"])
        if not qid or not lid:
            continue
        conn.execute(
            "INSERT INTO quiz_attempts (id, quiz_id, lesson_id, score, total, answers_json, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                new_id(),
                qid,
                lid,
                r["score"],
                r["total"],
                r["answers_json"],
                r["created_at"],
            ),
        )

    for r in token_usage:
        conn.execute(
            "INSERT INTO token_usage (id, created_at, local_ts, model, purpose, input_tokens, "
            "output_tokens, thinking_tokens, cache_read_tokens, total_tokens) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                new_id(),
                r["created_at"],
                r["local_ts"],
                r.get("model", ""),
                r.get("purpose", ""),
                r.get("input_tokens", 0),
                r.get("output_tokens", 0),
                r.get("thinking_tokens", 0),
                r.get("cache_read_tokens", 0),
                r.get("total_tokens", 0),
            ),
        )

    # Ensure settings.updated_at exists before set_setting (legacy DBs may lack it)
    _ensure_settings_updated_at_column(conn)
    # Reset sync cursor so migrated UUID rows are pushed to the server on next sync
    set_setting(conn, "sync_last_at", "2000-01-01T00:00:00Z")
    conn.execute("PRAGMA foreign_keys = ON")


def _ensure_course_notation_columns(conn: sqlite3.Connection) -> None:
    """Safely add notation_md and notation_updated_at columns to existing courses tables."""
    cols = {row["name"] for row in conn.execute("PRAGMA table_info(courses)").fetchall()}
    if cols and "notation_md" not in cols:
        conn.execute("ALTER TABLE courses ADD COLUMN notation_md TEXT DEFAULT ''")
    if cols and "notation_updated_at" not in cols:
        conn.execute("ALTER TABLE courses ADD COLUMN notation_updated_at TEXT DEFAULT ''")


def _ensure_settings_updated_at_column(conn: sqlite3.Connection) -> None:
    """Safely add updated_at column to existing settings tables."""
    cols = {row["name"] for row in conn.execute("PRAGMA table_info(settings)").fetchall()}
    if cols and "updated_at" not in cols:
        conn.execute("ALTER TABLE settings ADD COLUMN updated_at TEXT NOT NULL DEFAULT ''")


def _ensure_lesson_sources_extracted_md_column(conn: sqlite3.Connection) -> None:
    """Safely add extracted_md column to existing lesson_sources tables."""
    cols = {row["name"] for row in conn.execute("PRAGMA table_info(lesson_sources)").fetchall()}
    if cols and "extracted_md" not in cols:
        conn.execute("ALTER TABLE lesson_sources ADD COLUMN extracted_md TEXT NOT NULL DEFAULT ''")


def _ensure_capture_jobs_model_column(conn: sqlite3.Connection) -> None:
    """Safely add model column to existing capture_jobs tables."""
    cols = {row["name"] for row in conn.execute("PRAGMA table_info(capture_jobs)").fetchall()}
    if cols and "model" not in cols:
        conn.execute("ALTER TABLE capture_jobs ADD COLUMN model TEXT DEFAULT ''")


def init_db() -> None:
    """Create database schema, migrate INTEGER IDs to UUID if needed, and seed default settings."""
    with get_db() as conn:
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("PRAGMA synchronous = NORMAL")
        _ensure_settings_updated_at_column(conn)
        if _needs_uuid_migration(conn):
            _migrate_integer_ids_to_uuid(conn)
        else:
            conn.executescript(SCHEMA_SQL)
        _ensure_course_notation_columns(conn)
        _ensure_settings_updated_at_column(conn)
        _ensure_lesson_sources_extracted_md_column(conn)
        _ensure_capture_jobs_model_column(conn)

        defaults = {
            "vault_path": DEFAULT_VAULT_PATH,
            "theory_model": DEFAULT_THEORY_MODEL,
            "fast_model": DEFAULT_FAST_MODEL,
            "vision_model": DEFAULT_VISION_MODEL,
            "theory_expansion": "bilanciato",
            "auto_save_obsidian": "true",
            "auto_save_capture": "false",
            "token_budget_daily": "2000000",
            "token_budget_weekly": "10000000",
            "token_reset_hour": "0",
            "token_week_reset_day": "0",
        }
        for key, value in defaults.items():
            conn.execute(
                "INSERT OR IGNORE INTO settings (key, value, updated_at) VALUES (?, ?, '')",
                (key, value),
            )

        # Safely upgrade unedited legacy defaults (gemini-3.8-flash-*) to DEFAULT_FAST_MODEL
        conn.execute(
            "UPDATE settings SET value = ? "
            "WHERE key IN ('fast_model', 'quiz_model') "
            "AND value IN ('gemini-3.8-flash-medium', 'gemini-3.8-flash-low') "
            "AND (updated_at = '' OR updated_at IS NULL)",
            (DEFAULT_FAST_MODEL,),
        )

        current_theory = get_setting(conn, "theory_model", DEFAULT_THEORY_MODEL) or DEFAULT_THEORY_MODEL
        current_fast = get_setting(conn, "fast_model", DEFAULT_FAST_MODEL) or DEFAULT_FAST_MODEL
        task_model_defaults = {
            "chat_model": current_theory,
            "quiz_model": current_fast,
            "quiz_ask_model": current_theory,
        }
        for key, value in task_model_defaults.items():
            conn.execute(
                "INSERT OR IGNORE INTO settings (key, value, updated_at) VALUES (?, ?, '')",
                (key, value),
            )


def is_syncable_setting(key: str) -> bool:
    """Return True if a settings key should be synchronized across clients."""
    return bool(key) and key != "vault_path" and not key.startswith("sync_")


def get_all_settings(conn: sqlite3.Connection) -> dict[str, str]:
    rows = conn.execute("SELECT key, value FROM settings").fetchall()
    return {row["key"]: row["value"] for row in rows}


def get_all_settings_with_ts(conn: sqlite3.Connection) -> dict[str, tuple[str, str]]:
    """Return {key: (value, updated_at)} for all rows in settings."""
    rows = conn.execute("SELECT key, value, updated_at FROM settings").fetchall()
    return {row["key"]: (row["value"], row["updated_at"] or "") for row in rows}


def get_setting(conn: sqlite3.Connection, key: str, default: str = "") -> str:
    row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else default


def set_setting(
    conn: sqlite3.Connection,
    key: str,
    value: str,
    updated_at: str | None = None,
) -> None:
    ts = now_iso() if updated_at is None else updated_at
    conn.execute(
        "INSERT INTO settings (key, value, updated_at) VALUES (?, ?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at",
        (key, value, ts),
    )


def set_setting_lww(
    conn: sqlite3.Connection,
    key: str,
    value: str,
    updated_at: str = "",
) -> bool:
    """Apply a remote setting using per-key Last-Write-Wins on updated_at."""
    remote_ts = updated_at or ""
    row = conn.execute("SELECT value, updated_at FROM settings WHERE key = ?", (key,)).fetchone()
    if row is None:
        conn.execute(
            "INSERT INTO settings (key, value, updated_at) VALUES (?, ?, ?)",
            (key, value, remote_ts),
        )
        return True

    local_ts = row["updated_at"] or ""
    if remote_ts:
        if not local_ts or remote_ts > local_ts:
            conn.execute(
                "UPDATE settings SET value = ?, updated_at = ? WHERE key = ?",
                (value, remote_ts, key),
            )
            return True
        return False

    # Legacy peer without timestamps: update only if local has no timestamp either
    if not local_ts and row["value"] != value:
        conn.execute(
            "UPDATE settings SET value = ?, updated_at = '' WHERE key = ?",
            (value, key),
        )
        return True
    return False
