import os
import shutil
import sqlite3
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any, Iterator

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
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS chat_messages (
    id TEXT PRIMARY KEY,
    lesson_id TEXT NOT NULL REFERENCES lessons(id) ON DELETE CASCADE,
    role TEXT NOT NULL,
    content TEXT NOT NULL,
    is_doubt INTEGER DEFAULT 0,
    model TEXT DEFAULT '',
    tokens INTEGER DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS lesson_doubts (
    id TEXT PRIMARY KEY,
    lesson_id TEXT NOT NULL REFERENCES lessons(id) ON DELETE CASCADE,
    topic TEXT NOT NULL,
    detail TEXT NOT NULL,
    source TEXT DEFAULT 'chat',
    integrated INTEGER DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL DEFAULT ''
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

CREATE INDEX IF NOT EXISTS idx_lessons_course_pos ON lessons(course_id, position);
CREATE INDEX IF NOT EXISTS idx_lesson_sources_lesson ON lesson_sources(lesson_id);
CREATE INDEX IF NOT EXISTS idx_chat_messages_lesson ON chat_messages(lesson_id, created_at);
CREATE INDEX IF NOT EXISTS idx_lesson_doubts_lesson ON lesson_doubts(lesson_id, integrated);
CREATE INDEX IF NOT EXISTS idx_quizzes_lesson ON quizzes(lesson_id);
CREATE INDEX IF NOT EXISTS idx_quiz_attempts_quiz ON quiz_attempts(quiz_id);
CREATE INDEX IF NOT EXISTS idx_quiz_attempts_lesson ON quiz_attempts(lesson_id);

CREATE TABLE IF NOT EXISTS exam_materials (
    id TEXT PRIMARY KEY,
    course_id TEXT NOT NULL REFERENCES courses(id) ON DELETE CASCADE,
    title TEXT NOT NULL,
    exam_type TEXT NOT NULL DEFAULT 'scritto',
    exam_date TEXT DEFAULT '',
    duration_minutes INTEGER DEFAULT NULL,
    has_solution INTEGER NOT NULL DEFAULT 0,
    source_type TEXT NOT NULL,
    source_files_json TEXT NOT NULL DEFAULT '[]',
    raw_text TEXT NOT NULL DEFAULT '',
    extraction_status TEXT NOT NULL DEFAULT 'ready',
    extraction_error TEXT DEFAULT '',
    model TEXT DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_exam_materials_course ON exam_materials(course_id, created_at DESC);

CREATE TABLE IF NOT EXISTS exam_bank_items (
    id TEXT PRIMARY KEY,
    course_id TEXT NOT NULL REFERENCES courses(id) ON DELETE CASCADE,
    material_id TEXT REFERENCES exam_materials(id) ON DELETE CASCADE,
    item_type TEXT NOT NULL DEFAULT 'scritto',
    order_index INTEGER NOT NULL DEFAULT 0,
    title TEXT NOT NULL,
    prompt_md TEXT NOT NULL,
    solution_md TEXT NOT NULL DEFAULT '',
    figures_json TEXT NOT NULL DEFAULT '[]',
    topics_json TEXT NOT NULL DEFAULT '[]',
    lesson_ids_json TEXT NOT NULL DEFAULT '[]',
    points TEXT DEFAULT '',
    difficulty TEXT NOT NULL DEFAULT 'esame',
    strategy_json TEXT DEFAULT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_exam_bank_course ON exam_bank_items(course_id, item_type);
CREATE INDEX IF NOT EXISTS idx_exam_bank_material ON exam_bank_items(material_id, order_index);

CREATE TABLE IF NOT EXISTS exam_sessions (
    id TEXT PRIMARY KEY,
    course_id TEXT NOT NULL REFERENCES courses(id) ON DELETE CASCADE,
    mode TEXT NOT NULL,
    title TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'in_corso',
    scope_mode TEXT NOT NULL DEFAULT 'completed',
    scope_lesson_ids_json TEXT NOT NULL DEFAULT '[]',
    source_item_ids_json TEXT NOT NULL DEFAULT '[]',
    difficulty TEXT NOT NULL DEFAULT 'esame',
    adapt_mixed INTEGER NOT NULL DEFAULT 1,
    prioritize_weak INTEGER NOT NULL DEFAULT 1,
    timer_minutes INTEGER DEFAULT NULL,
    strategy_prefs_json TEXT NOT NULL DEFAULT '[]',
    exercises_json TEXT NOT NULL DEFAULT '[]',
    evaluation_json TEXT DEFAULT NULL,
    generation_error TEXT NOT NULL DEFAULT '',
    generation_params_json TEXT NOT NULL DEFAULT '{}',
    model TEXT DEFAULT '',
    obsidian_rel_path TEXT DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_exam_sessions_course ON exam_sessions(course_id, created_at DESC);

CREATE TABLE IF NOT EXISTS course_exam_profiles (
    course_id TEXT PRIMARY KEY REFERENCES courses(id) ON DELETE CASCADE,
    default_written_duration_minutes INTEGER DEFAULT NULL,
    default_strategy_prefs_json TEXT NOT NULL DEFAULT '[]',
    default_strategy_notes TEXT NOT NULL DEFAULT '',
    profile_json TEXT DEFAULT NULL,
    profile_updated_at TEXT NOT NULL DEFAULT '',
    analyzed_material_count INTEGER NOT NULL DEFAULT 0,
    analyzed_item_count INTEGER NOT NULL DEFAULT 0,
    playbook_json TEXT DEFAULT NULL,
    playbook_updated_at TEXT NOT NULL DEFAULT '',
    obsidian_rel_path TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS exam_session_messages (
    id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL REFERENCES exam_sessions(id) ON DELETE CASCADE,
    exercise_index INTEGER DEFAULT NULL,
    role TEXT NOT NULL,
    content TEXT NOT NULL,
    attachments_json TEXT NOT NULL DEFAULT '[]',
    model TEXT DEFAULT '',
    tokens INTEGER DEFAULT 0,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_exam_sess_msgs_session ON exam_session_messages(session_id, created_at ASC);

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

CREATE TABLE IF NOT EXISTS semesters (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    start_date TEXT NOT NULL,
    end_date TEXT NOT NULL,
    breaks_json TEXT NOT NULL DEFAULT '[]',
    notes TEXT NOT NULL DEFAULT '',
    is_active INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS schedule_rules (
    id TEXT PRIMARY KEY,
    semester_id TEXT NOT NULL REFERENCES semesters(id) ON DELETE CASCADE,
    course_id TEXT DEFAULT NULL REFERENCES courses(id) ON DELETE SET NULL,
    course_label TEXT NOT NULL DEFAULT '',
    weekday INTEGER NOT NULL,
    start_time TEXT NOT NULL,
    end_time TEXT NOT NULL,
    lesson_type TEXT NOT NULL DEFAULT 'lezione',
    location TEXT NOT NULL DEFAULT '',
    color TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_schedule_rules_sem ON schedule_rules(semester_id, weekday, start_time);

CREATE TABLE IF NOT EXISTS schedule_exceptions (
    id TEXT PRIMARY KEY,
    semester_id TEXT NOT NULL REFERENCES semesters(id) ON DELETE CASCADE,
    rule_id TEXT DEFAULT NULL REFERENCES schedule_rules(id) ON DELETE SET NULL,
    course_id TEXT DEFAULT NULL REFERENCES courses(id) ON DELETE SET NULL,
    course_label TEXT NOT NULL DEFAULT '',
    exception_date TEXT NOT NULL,
    action TEXT NOT NULL DEFAULT 'skip',
    new_date TEXT NOT NULL DEFAULT '',
    start_time TEXT NOT NULL DEFAULT '',
    end_time TEXT NOT NULL DEFAULT '',
    lesson_type TEXT NOT NULL DEFAULT 'lezione',
    location TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_schedule_exc_sem_date ON schedule_exceptions(semester_id, exception_date);

CREATE TABLE IF NOT EXISTS calendar_exams (
    id TEXT PRIMARY KEY,
    semester_id TEXT DEFAULT NULL REFERENCES semesters(id) ON DELETE SET NULL,
    course_id TEXT DEFAULT NULL REFERENCES courses(id) ON DELETE SET NULL,
    course_label TEXT NOT NULL DEFAULT '',
    title TEXT NOT NULL,
    exam_type TEXT NOT NULL DEFAULT 'scritto',
    exam_date TEXT NOT NULL,
    start_time TEXT NOT NULL DEFAULT '',
    end_time TEXT NOT NULL DEFAULT '',
    location TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'pianificato',
    priority TEXT NOT NULL DEFAULT 'alta',
    linked_exam_id TEXT DEFAULT NULL,
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_calendar_exams_date ON calendar_exams(exam_date, start_time);
CREATE INDEX IF NOT EXISTS idx_calendar_exams_course ON calendar_exams(course_id, exam_date);

CREATE TABLE IF NOT EXISTS study_goals (
    id TEXT PRIMARY KEY,
    granularity TEXT NOT NULL DEFAULT 'daily',
    target_date TEXT NOT NULL DEFAULT '',
    week_start TEXT NOT NULL DEFAULT '',
    start_time TEXT NOT NULL DEFAULT '',
    estimated_minutes INTEGER DEFAULT NULL,
    course_id TEXT DEFAULT NULL REFERENCES courses(id) ON DELETE SET NULL,
    exam_id TEXT DEFAULT NULL REFERENCES calendar_exams(id) ON DELETE SET NULL,
    prep_focus TEXT NOT NULL DEFAULT 'generale',
    title TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    lesson_ids_json TEXT NOT NULL DEFAULT '[]',
    status TEXT NOT NULL DEFAULT 'todo',
    source TEXT NOT NULL DEFAULT 'manual',
    plan_batch_id TEXT NOT NULL DEFAULT '',
    sort_order INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_study_goals_date ON study_goals(granularity, target_date, sort_order);
CREATE INDEX IF NOT EXISTS idx_study_goals_week ON study_goals(week_start, sort_order);
CREATE INDEX IF NOT EXISTS idx_study_goals_exam ON study_goals(exam_id, status);

CREATE TABLE IF NOT EXISTS planner_threads (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    focus_course_ids_json TEXT NOT NULL DEFAULT '[]',
    focus_exam_id TEXT DEFAULT NULL REFERENCES calendar_exams(id) ON DELETE SET NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_planner_threads_updated ON planner_threads(updated_at DESC);

CREATE TABLE IF NOT EXISTS planner_messages (
    id TEXT PRIMARY KEY,
    thread_id TEXT NOT NULL REFERENCES planner_threads(id) ON DELETE CASCADE,
    role TEXT NOT NULL,
    content TEXT NOT NULL,
    proposed_plan_json TEXT DEFAULT NULL,
    applied_at TEXT NOT NULL DEFAULT '',
    model TEXT NOT NULL DEFAULT '',
    tokens INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_planner_messages_thread ON planner_messages(thread_id, created_at ASC);

CREATE TABLE IF NOT EXISTS google_sync_links (
    id TEXT PRIMARY KEY,
    entity_type TEXT NOT NULL,
    entity_id TEXT NOT NULL,
    target_kind TEXT NOT NULL,
    google_container_id TEXT NOT NULL DEFAULT '',
    google_item_id TEXT NOT NULL DEFAULT '',
    last_pushed_hash TEXT NOT NULL DEFAULT '',
    last_remote_updated TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'active',
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_google_sync_links_entity ON google_sync_links(entity_type, entity_id);
CREATE INDEX IF NOT EXISTS idx_google_sync_links_remote ON google_sync_links(target_kind, google_container_id, google_item_id);
"""

DELETABLE_TABLES = frozenset({
    "courses",
    "lessons",
    "lesson_sources",
    "chat_messages",
    "lesson_doubts",
    "quizzes",
    "quiz_attempts",
    "exam_materials",
    "exam_bank_items",
    "exam_sessions",
    "exam_session_messages",
    "course_exam_profiles",
    "semesters",
    "schedule_rules",
    "schedule_exceptions",
    "calendar_exams",
    "study_goals",
    "planner_threads",
    "planner_messages",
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


def record_deletion_cascade(
    conn: sqlite3.Connection,
    table_name: str,
    record_id: str,
    deleted_at: str | None = None,
) -> None:
    """Record tombstones for a row and all its FK-cascading descendants before deletion."""
    if table_name not in DELETABLE_TABLES:
        raise ValueError(f"Tabella non supportata per sync_deletions: {table_name}")
    ts = deleted_at or now_iso()
    rid = str(record_id)

    if table_name == "courses":
        for row in conn.execute("SELECT id FROM lessons WHERE course_id = ?", (rid,)).fetchall():
            record_deletion_cascade(conn, "lessons", row["id"], ts)
        for row in conn.execute("SELECT id FROM exam_materials WHERE course_id = ?", (rid,)).fetchall():
            record_deletion_cascade(conn, "exam_materials", row["id"], ts)
        for row in conn.execute("SELECT id FROM exam_bank_items WHERE course_id = ?", (rid,)).fetchall():
            record_deletion(conn, "exam_bank_items", row["id"], ts)
        for row in conn.execute("SELECT id FROM exam_sessions WHERE course_id = ?", (rid,)).fetchall():
            record_deletion_cascade(conn, "exam_sessions", row["id"], ts)
        if conn.execute("SELECT 1 FROM course_exam_profiles WHERE course_id = ?", (rid,)).fetchone():
            record_deletion(conn, "course_exam_profiles", rid, ts)
        record_deletion(conn, "courses", rid, ts)
    elif table_name == "exam_materials":
        for row in conn.execute("SELECT id FROM exam_bank_items WHERE material_id = ?", (rid,)).fetchall():
            record_deletion(conn, "exam_bank_items", row["id"], ts)
        record_deletion(conn, "exam_materials", rid, ts)
    elif table_name == "exam_sessions":
        for row in conn.execute("SELECT id FROM exam_session_messages WHERE session_id = ?", (rid,)).fetchall():
            record_deletion(conn, "exam_session_messages", row["id"], ts)
        record_deletion(conn, "exam_sessions", rid, ts)
    elif table_name == "lessons":
        for row in conn.execute("SELECT id FROM quizzes WHERE lesson_id = ?", (rid,)).fetchall():
            record_deletion_cascade(conn, "quizzes", row["id"], ts)
        for child_table in ("quiz_attempts", "lesson_doubts", "chat_messages", "lesson_sources"):
            for row in conn.execute(f"SELECT id FROM {child_table} WHERE lesson_id = ?", (rid,)).fetchall():
                record_deletion(conn, child_table, row["id"], ts)
        record_deletion(conn, "lessons", rid, ts)
    elif table_name == "quizzes":
        for row in conn.execute("SELECT id FROM quiz_attempts WHERE quiz_id = ?", (rid,)).fetchall():
            record_deletion(conn, "quiz_attempts", row["id"], ts)
        record_deletion(conn, "quizzes", rid, ts)
    elif table_name == "semesters":
        for row in conn.execute("SELECT id FROM schedule_exceptions WHERE semester_id = ?", (rid,)).fetchall():
            record_deletion(conn, "schedule_exceptions", row["id"], ts)
        for row in conn.execute("SELECT id FROM schedule_rules WHERE semester_id = ?", (rid,)).fetchall():
            record_deletion(conn, "schedule_rules", row["id"], ts)
        record_deletion(conn, "semesters", rid, ts)
    elif table_name == "planner_threads":
        for row in conn.execute("SELECT id FROM planner_messages WHERE thread_id = ?", (rid,)).fetchall():
            record_deletion(conn, "planner_messages", row["id"], ts)
        record_deletion(conn, "planner_threads", rid, ts)
    else:
        record_deletion(conn, table_name, rid, ts)


def apply_deletions(conn: sqlite3.Connection, deletions: list[dict]) -> None:
    """Store incoming tombstones (including descendants) and delete matching local rows."""
    for row in deletions or []:
        tname = row.get("table_name")
        rid = str(row.get("record_id") or "")
        if tname not in DELETABLE_TABLES or not rid:
            continue
        ts = row.get("deleted_at") or now_iso()
        record_deletion_cascade(conn, tname, rid, ts)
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


def _ensure_table_updated_at(conn: sqlite3.Connection, table: str) -> None:
    """Safely add updated_at column to existing mutable sync tables."""
    if table not in ("lesson_sources", "chat_messages", "lesson_doubts"):
        return
    cols = {row["name"] for row in conn.execute(f"PRAGMA table_info({table})").fetchall()}
    if cols and "updated_at" not in cols:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN updated_at TEXT NOT NULL DEFAULT ''")


def _ensure_exam_v2_columns(conn: sqlite3.Connection) -> None:
    """Safely add Exam v2 columns (duration, strategies, course_exam_profiles) to existing DBs."""
    mat_cols = {row["name"] for row in conn.execute("PRAGMA table_info(exam_materials)").fetchall()}
    if mat_cols and "duration_minutes" not in mat_cols:
        conn.execute("ALTER TABLE exam_materials ADD COLUMN duration_minutes INTEGER DEFAULT NULL")

    item_cols = {row["name"] for row in conn.execute("PRAGMA table_info(exam_bank_items)").fetchall()}
    if item_cols and "strategy_json" not in item_cols:
        conn.execute("ALTER TABLE exam_bank_items ADD COLUMN strategy_json TEXT DEFAULT NULL")

    sess_cols = {row["name"] for row in conn.execute("PRAGMA table_info(exam_sessions)").fetchall()}
    if sess_cols and "strategy_prefs_json" not in sess_cols:
        conn.execute("ALTER TABLE exam_sessions ADD COLUMN strategy_prefs_json TEXT NOT NULL DEFAULT '[]'")
    if sess_cols and "generation_error" not in sess_cols:
        conn.execute("ALTER TABLE exam_sessions ADD COLUMN generation_error TEXT NOT NULL DEFAULT ''")
    if sess_cols and "generation_params_json" not in sess_cols:
        conn.execute("ALTER TABLE exam_sessions ADD COLUMN generation_params_json TEXT NOT NULL DEFAULT '{}'")

    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS course_exam_profiles (
            course_id TEXT PRIMARY KEY REFERENCES courses(id) ON DELETE CASCADE,
            default_written_duration_minutes INTEGER DEFAULT NULL,
            default_strategy_prefs_json TEXT NOT NULL DEFAULT '[]',
            default_strategy_notes TEXT NOT NULL DEFAULT '',
            profile_json TEXT DEFAULT NULL,
            profile_updated_at TEXT NOT NULL DEFAULT '',
            analyzed_material_count INTEGER NOT NULL DEFAULT 0,
            analyzed_item_count INTEGER NOT NULL DEFAULT 0,
            playbook_json TEXT DEFAULT NULL,
            playbook_updated_at TEXT NOT NULL DEFAULT '',
            obsidian_rel_path TEXT NOT NULL DEFAULT '',
            updated_at TEXT NOT NULL
        )
        """
    )


def _ensure_google_sync_tables(conn: sqlite3.Connection) -> None:
    """Safely create google_sync_links table and indexes on existing DBs."""
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS google_sync_links (
            id TEXT PRIMARY KEY,
            entity_type TEXT NOT NULL,
            entity_id TEXT NOT NULL,
            target_kind TEXT NOT NULL,
            google_container_id TEXT NOT NULL DEFAULT '',
            google_item_id TEXT NOT NULL DEFAULT '',
            last_pushed_hash TEXT NOT NULL DEFAULT '',
            last_remote_updated TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'active',
            updated_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_google_sync_links_entity
            ON google_sync_links(entity_type, entity_id);
        CREATE INDEX IF NOT EXISTS idx_google_sync_links_remote
            ON google_sync_links(target_kind, google_container_id, google_item_id);
        """
    )


def _ensure_indexes(conn: sqlite3.Connection) -> None:
    """Ensure FK and query performance indexes exist on existing databases."""
    conn.executescript(
        """
        CREATE INDEX IF NOT EXISTS idx_lessons_course_pos ON lessons(course_id, position);
        CREATE INDEX IF NOT EXISTS idx_lesson_sources_lesson ON lesson_sources(lesson_id);
        CREATE INDEX IF NOT EXISTS idx_chat_messages_lesson ON chat_messages(lesson_id, created_at);
        CREATE INDEX IF NOT EXISTS idx_lesson_doubts_lesson ON lesson_doubts(lesson_id, integrated);
        CREATE INDEX IF NOT EXISTS idx_quizzes_lesson ON quizzes(lesson_id);
        CREATE INDEX IF NOT EXISTS idx_quiz_attempts_quiz ON quiz_attempts(quiz_id);
        CREATE INDEX IF NOT EXISTS idx_quiz_attempts_lesson ON quiz_attempts(lesson_id);
        """
    )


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
        for tbl in ("lesson_sources", "chat_messages", "lesson_doubts"):
            _ensure_table_updated_at(conn, tbl)
        _ensure_exam_v2_columns(conn)
        _ensure_google_sync_tables(conn)
        _ensure_indexes(conn)

        defaults = {
            "vault_path": DEFAULT_VAULT_PATH,
            "materials_path": "",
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
            "exam_model": current_theory,
            "planner_model": current_theory,
            "study_profile_json": (
                '{"lecture_day_hours":2.5,"free_day_hours":6.0,'
                '"rest_days":[6],"preferred_slot":"misto","notes":""}'
            ),
            # Google Calendar & Tasks shared preferences (non-secret, synced across PC/laptop)
            "gcal_calendar_id": "",
            "gcal_calendar_name": "",
            "gcal_tasklist_id": "",
            "gcal_tasklist_name": "",
            "gcal_sync_lessons": "true",
            "gcal_sync_exams": "true",
            "gcal_sync_goals_tasks": "true",
            "gcal_sync_goals_calendar": "timed",
            "gcal_bidir_tasks": "true",
            "gcal_import_new_tasks": "true",
            "gcal_bidir_exams": "false",
            "gcal_timezone": "",
            # Local-only Google sync settings (not synced across machines)
            "google_local_auto_sync": "true",
            "google_local_last_sync_at": "",
            "google_local_last_error": "",
            # UI & Obsidian companion defaults
            "obsidian_vault_name": "",
            "ui_theme": "dark",
        }
        for key, value in task_model_defaults.items():
            conn.execute(
                "INSERT OR IGNORE INTO settings (key, value, updated_at) VALUES (?, ?, '')",
                (key, value),
            )


def is_syncable_setting(key: str) -> bool:
    """Return True if a settings key should be synchronized across clients."""
    return (
        bool(key)
        and key not in ("vault_path", "materials_path", "obsidian_vault_name")
        and not key.startswith("sync_")
        and not key.startswith("google_local_")
        and not key.startswith("google_auth_")
    )


def get_sync_dump_payload(conn: sqlite3.Connection) -> dict[str, Any]:
    """Build the full syncable DB snapshot dict compatible with merge_sync_payload()."""
    settings_full = get_all_settings_with_ts(conn)
    settings = {
        k: v for k, (v, _) in settings_full.items() if is_syncable_setting(k)
    }
    settings_updated_at = {
        k: ts for k, (_, ts) in settings_full.items() if is_syncable_setting(k)
    }

    return {
        "settings": settings,
        "settings_updated_at": settings_updated_at,
        "courses": [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM courses ORDER BY created_at ASC, id ASC"
            ).fetchall()
        ],
        "lessons": [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM lessons ORDER BY created_at ASC, id ASC"
            ).fetchall()
        ],
        "lesson_sources": [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM lesson_sources ORDER BY created_at ASC, id ASC"
            ).fetchall()
        ],
        "chat_messages": [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM chat_messages ORDER BY created_at ASC, id ASC"
            ).fetchall()
        ],
        "lesson_doubts": [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM lesson_doubts ORDER BY created_at ASC, id ASC"
            ).fetchall()
        ],
        "quizzes": [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM quizzes ORDER BY created_at ASC, id ASC"
            ).fetchall()
        ],
        "quiz_attempts": [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM quiz_attempts ORDER BY created_at ASC, id ASC"
            ).fetchall()
        ],
        "token_usage": [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM token_usage ORDER BY created_at ASC, id ASC"
            ).fetchall()
        ],
        "exam_materials": [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM exam_materials ORDER BY created_at ASC, id ASC"
            ).fetchall()
        ],
        "exam_bank_items": [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM exam_bank_items ORDER BY created_at ASC, id ASC"
            ).fetchall()
        ],
        "exam_sessions": [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM exam_sessions ORDER BY created_at ASC, id ASC"
            ).fetchall()
        ],
        "exam_session_messages": [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM exam_session_messages ORDER BY created_at ASC, id ASC"
            ).fetchall()
        ],
        "course_exam_profiles": [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM course_exam_profiles ORDER BY course_id ASC"
            ).fetchall()
        ],
        "semesters": [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM semesters ORDER BY created_at ASC, id ASC"
            ).fetchall()
        ],
        "schedule_rules": [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM schedule_rules ORDER BY created_at ASC, id ASC"
            ).fetchall()
        ],
        "schedule_exceptions": [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM schedule_exceptions ORDER BY created_at ASC, id ASC"
            ).fetchall()
        ],
        "calendar_exams": [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM calendar_exams ORDER BY created_at ASC, id ASC"
            ).fetchall()
        ],
        "study_goals": [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM study_goals ORDER BY created_at ASC, id ASC"
            ).fetchall()
        ],
        "planner_threads": [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM planner_threads ORDER BY created_at ASC, id ASC"
            ).fetchall()
        ],
        "planner_messages": [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM planner_messages ORDER BY created_at ASC, id ASC"
            ).fetchall()
        ],
        "google_sync_links": [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM google_sync_links ORDER BY updated_at ASC, id ASC"
            ).fetchall()
        ],
        "deletions": [
            dict(r)
            for r in conn.execute(
                "SELECT table_name, record_id, deleted_at FROM sync_deletions ORDER BY deleted_at ASC"
            ).fetchall()
        ],
    }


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


def merge_sync_payload(conn: sqlite3.Connection, payload: dict) -> None:
    """Merge an incoming sync payload into SQLite in FK order with tombstones and LWW."""
    # 0. Deletions (apply tombstones first to prevent resurrections)
    apply_deletions(conn, payload.get("deletions") or [])
    deleted = get_deleted_set(conn)

    # 1. Courses (insert + LWW on notation_updated_at)
    for row in payload.get("courses") or []:
        cid = str(row["id"])
        if ("courses", cid) in deleted:
            continue
        remote_notation = row.get("notation_md") or ""
        remote_notation_ts = row.get("notation_updated_at") or ""
        existing_course = conn.execute(
            "SELECT notation_md, notation_updated_at FROM courses WHERE id = ?",
            (cid,),
        ).fetchone()
        if existing_course is None:
            conn.execute(
                """INSERT OR IGNORE INTO courses
                   (id, name, obsidian_folder, description, notation_md, notation_updated_at, created_at)
                   VALUES (?,?,?,?,?,?,?)""",
                (
                    cid,
                    row["name"],
                    row.get("obsidian_folder", ""),
                    row.get("description", ""),
                    remote_notation,
                    remote_notation_ts,
                    row.get("created_at", now_iso()),
                ),
            )
        elif remote_notation.strip():
            local_notation = existing_course["notation_md"] or ""
            local_ts = existing_course["notation_updated_at"] or ""
            if not local_notation.strip() or (
                remote_notation_ts and remote_notation_ts > local_ts
            ):
                conn.execute(
                    "UPDATE courses SET notation_md = ?, notation_updated_at = ? WHERE id = ?",
                    (remote_notation, remote_notation_ts or now_iso(), cid),
                )

    existing_courses = {r[0] for r in conn.execute("SELECT id FROM courses").fetchall()}

    # 2. Lessons (LWW on updated_at)
    for row in payload.get("lessons") or []:
        rid = str(row["id"])
        cid = str(row["course_id"])
        if ("lessons", rid) in deleted or ("courses", cid) in deleted or cid not in existing_courses:
            continue
        existing = conn.execute(
            "SELECT updated_at FROM lessons WHERE id = ?", (rid,)
        ).fetchone()
        if existing is None:
            conn.execute(
                """INSERT OR IGNORE INTO lessons
                   (id, course_id, position, number_prefix, title, status,
                    obsidian_rel_path, content_md, created_at, updated_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?)""",
                (
                    rid,
                    cid,
                    row["position"],
                    row.get("number_prefix", ""),
                    row["title"],
                    row.get("status", "da_fare"),
                    row.get("obsidian_rel_path", ""),
                    row.get("content_md", ""),
                    row.get("created_at", now_iso()),
                    row["updated_at"],
                ),
            )
        elif row["updated_at"] > existing["updated_at"]:
            conn.execute(
                """UPDATE lessons SET
                   position=?, number_prefix=?, title=?, status=?,
                   obsidian_rel_path=?, content_md=?, updated_at=?
                   WHERE id=?""",
                (
                    row["position"],
                    row.get("number_prefix", ""),
                    row["title"],
                    row.get("status", "da_fare"),
                    row.get("obsidian_rel_path", ""),
                    row.get("content_md", ""),
                    row["updated_at"],
                    rid,
                ),
            )

    existing_lessons = {r[0] for r in conn.execute("SELECT id FROM lessons").fetchall()}

    # 3. Lesson sources (insert + backfill/LWW extracted_md)
    for row in payload.get("lesson_sources") or []:
        rid = str(row["id"])
        lid = str(row["lesson_id"])
        if ("lesson_sources", rid) in deleted or ("lessons", lid) in deleted or lid not in existing_lessons:
            continue
        extracted_md = row.get("extracted_md") or ""
        remote_ts = row.get("updated_at") or ""
        existing_src = conn.execute(
            "SELECT extracted_md, updated_at FROM lesson_sources WHERE id = ?",
            (rid,),
        ).fetchone()
        if existing_src is None:
            conn.execute(
                """INSERT OR IGNORE INTO lesson_sources
                   (id, lesson_id, source_type, label, path, page_start, page_end, extracted_md, created_at, updated_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?)""",
                (
                    rid,
                    lid,
                    row["source_type"],
                    row["label"],
                    row["path"],
                    row.get("page_start"),
                    row.get("page_end"),
                    extracted_md,
                    row.get("created_at", now_iso()),
                    remote_ts,
                ),
            )
        elif extracted_md:
            local_md = existing_src["extracted_md"] or ""
            local_ts = existing_src["updated_at"] or ""
            if not local_md or (remote_ts and remote_ts > local_ts):
                conn.execute(
                    "UPDATE lesson_sources SET extracted_md = ?, updated_at = ? WHERE id = ?",
                    (extracted_md, remote_ts or local_ts, rid),
                )

    # 4. Chat messages (insert-only, update is_doubt)
    for row in payload.get("chat_messages") or []:
        rid = str(row["id"])
        lid = str(row["lesson_id"])
        if ("chat_messages", rid) in deleted or ("lessons", lid) in deleted or lid not in existing_lessons:
            continue
        remote_ts = row.get("updated_at") or ""
        conn.execute(
            """INSERT OR IGNORE INTO chat_messages
               (id, lesson_id, role, content, is_doubt, model, tokens, created_at, updated_at)
               VALUES (?,?,?,?,?,?,?,?,?)""",
            (
                rid,
                lid,
                row["role"],
                row["content"],
                row.get("is_doubt", 0),
                row.get("model", ""),
                row.get("tokens", 0),
                row.get("created_at", now_iso()),
                remote_ts,
            ),
        )
        if row.get("is_doubt"):
            conn.execute(
                "UPDATE chat_messages SET is_doubt=1, updated_at=CASE WHEN ? > updated_at THEN ? ELSE updated_at END WHERE id=? AND is_doubt=0",
                (remote_ts, remote_ts, rid),
            )

    # 5. Lesson doubts (insert-only, update integrated)
    for row in payload.get("lesson_doubts") or []:
        rid = str(row["id"])
        lid = str(row["lesson_id"])
        if ("lesson_doubts", rid) in deleted or ("lessons", lid) in deleted or lid not in existing_lessons:
            continue
        remote_ts = row.get("updated_at") or ""
        conn.execute(
            """INSERT OR IGNORE INTO lesson_doubts
               (id, lesson_id, topic, detail, source, integrated, created_at, updated_at)
               VALUES (?,?,?,?,?,?,?,?)""",
            (
                rid,
                lid,
                row["topic"],
                row["detail"],
                row.get("source", "manual"),
                row.get("integrated", 0),
                row.get("created_at", now_iso()),
                remote_ts,
            ),
        )
        if row.get("integrated"):
            conn.execute(
                "UPDATE lesson_doubts SET integrated=1, updated_at=CASE WHEN ? > updated_at THEN ? ELSE updated_at END WHERE id=? AND integrated=0",
                (remote_ts, remote_ts, rid),
            )

    # 6. Quizzes (insert-only, before quiz_attempts for FK)
    for row in payload.get("quizzes") or []:
        rid = str(row["id"])
        lid = str(row["lesson_id"])
        if ("quizzes", rid) in deleted or ("lessons", lid) in deleted or lid not in existing_lessons:
            continue
        conn.execute(
            """INSERT OR IGNORE INTO quizzes
               (id, lesson_id, title, questions_json, model, created_at)
               VALUES (?,?,?,?,?,?)""",
            (
                rid,
                lid,
                row["title"],
                row["questions_json"],
                row.get("model", ""),
                row.get("created_at", now_iso()),
            ),
        )

    existing_quizzes = {r[0] for r in conn.execute("SELECT id FROM quizzes").fetchall()}

    # 7. Quiz attempts (insert-only)
    for row in payload.get("quiz_attempts") or []:
        rid = str(row["id"])
        qid = str(row["quiz_id"])
        lid = str(row["lesson_id"])
        if (
            ("quiz_attempts", rid) in deleted
            or ("quizzes", qid) in deleted
            or ("lessons", lid) in deleted
            or qid not in existing_quizzes
            or lid not in existing_lessons
        ):
            continue
        conn.execute(
            """INSERT OR IGNORE INTO quiz_attempts
               (id, quiz_id, lesson_id, score, total, answers_json, created_at)
               VALUES (?,?,?,?,?,?,?)""",
            (
                rid,
                qid,
                lid,
                row["score"],
                row["total"],
                row["answers_json"],
                row.get("created_at", now_iso()),
            ),
        )

    # 8. Token usage (insert-only)
    for row in payload.get("token_usage") or []:
        conn.execute(
            """INSERT OR IGNORE INTO token_usage
               (id, created_at, local_ts, model, purpose, input_tokens, output_tokens,
                thinking_tokens, cache_read_tokens, total_tokens)
               VALUES (?,?,?,?,?,?,?,?,?,?)""",
            (
                str(row["id"]),
                row["created_at"],
                row.get("local_ts", row["created_at"]),
                row.get("model", ""),
                row.get("purpose", ""),
                row.get("input_tokens", 0),
                row.get("output_tokens", 0),
                row.get("thinking_tokens", 0),
                row.get("cache_read_tokens", 0),
                row.get("total_tokens", 0),
            ),
        )

    # 8b. Exam materials (LWW on updated_at)
    for row in payload.get("exam_materials") or []:
        rid = str(row["id"])
        cid = str(row["course_id"])
        if ("exam_materials", rid) in deleted or ("courses", cid) in deleted or cid not in existing_courses:
            continue
        existing = conn.execute("SELECT updated_at FROM exam_materials WHERE id = ?", (rid,)).fetchone()
        remote_ts = row.get("updated_at") or row.get("created_at") or now_iso()
        if existing is None:
            conn.execute(
                """INSERT OR IGNORE INTO exam_materials
                   (id, course_id, title, exam_type, exam_date, duration_minutes, has_solution, source_type,
                    source_files_json, raw_text, extraction_status, extraction_error, model, created_at, updated_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    rid,
                    cid,
                    row["title"],
                    row.get("exam_type", "scritto"),
                    row.get("exam_date", ""),
                    row.get("duration_minutes"),
                    int(row.get("has_solution", 0)),
                    row.get("source_type", "text"),
                    row.get("source_files_json", "[]"),
                    row.get("raw_text", ""),
                    row.get("extraction_status", "ready"),
                    row.get("extraction_error", ""),
                    row.get("model", ""),
                    row.get("created_at", now_iso()),
                    remote_ts,
                ),
            )
        elif remote_ts > (existing["updated_at"] or ""):
            conn.execute(
                """UPDATE exam_materials SET
                   title=?, exam_type=?, exam_date=?, duration_minutes=?, has_solution=?, raw_text=?,
                   extraction_status=?, extraction_error=?, model=?, updated_at=?
                   WHERE id=?""",
                (
                    row["title"],
                    row.get("exam_type", "scritto"),
                    row.get("exam_date", ""),
                    row.get("duration_minutes"),
                    int(row.get("has_solution", 0)),
                    row.get("raw_text", ""),
                    row.get("extraction_status", "ready"),
                    row.get("extraction_error", ""),
                    row.get("model", ""),
                    remote_ts,
                    rid,
                ),
            )

    existing_exam_materials = {r[0] for r in conn.execute("SELECT id FROM exam_materials").fetchall()}

    # 8c. Exam bank items (LWW on updated_at)
    for row in payload.get("exam_bank_items") or []:
        rid = str(row["id"])
        cid = str(row["course_id"])
        mid = row.get("material_id")
        if ("exam_bank_items", rid) in deleted or ("courses", cid) in deleted or cid not in existing_courses:
            continue
        if mid is not None:
            mid_str = str(mid)
            if ("exam_materials", mid_str) in deleted or mid_str not in existing_exam_materials:
                continue
        else:
            mid_str = None
        existing = conn.execute("SELECT updated_at FROM exam_bank_items WHERE id = ?", (rid,)).fetchone()
        remote_ts = row.get("updated_at") or row.get("created_at") or now_iso()
        if existing is None:
            conn.execute(
                """INSERT OR IGNORE INTO exam_bank_items
                   (id, course_id, material_id, item_type, order_index, title, prompt_md, solution_md,
                    figures_json, topics_json, lesson_ids_json, points, difficulty, strategy_json, created_at, updated_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    rid,
                    cid,
                    mid_str,
                    row.get("item_type", "scritto"),
                    int(row.get("order_index", 0)),
                    row["title"],
                    row.get("prompt_md", ""),
                    row.get("solution_md", ""),
                    row.get("figures_json", "[]"),
                    row.get("topics_json", "[]"),
                    row.get("lesson_ids_json", "[]"),
                    row.get("points", ""),
                    row.get("difficulty", "esame"),
                    row.get("strategy_json"),
                    row.get("created_at", now_iso()),
                    remote_ts,
                ),
            )
        elif remote_ts > (existing["updated_at"] or ""):
            conn.execute(
                """UPDATE exam_bank_items SET
                   item_type=?, order_index=?, title=?, prompt_md=?, solution_md=?,
                   figures_json=?, topics_json=?, lesson_ids_json=?, points=?, difficulty=?, strategy_json=?, updated_at=?
                   WHERE id=?""",
                (
                    row.get("item_type", "scritto"),
                    int(row.get("order_index", 0)),
                    row["title"],
                    row.get("prompt_md", ""),
                    row.get("solution_md", ""),
                    row.get("figures_json", "[]"),
                    row.get("topics_json", "[]"),
                    row.get("lesson_ids_json", "[]"),
                    row.get("points", ""),
                    row.get("difficulty", "esame"),
                    row.get("strategy_json"),
                    remote_ts,
                    rid,
                ),
            )

    # 8d. Exam sessions (LWW on updated_at)
    for row in payload.get("exam_sessions") or []:
        rid = str(row["id"])
        cid = str(row["course_id"])
        if ("exam_sessions", rid) in deleted or ("courses", cid) in deleted or cid not in existing_courses:
            continue
        existing = conn.execute("SELECT updated_at FROM exam_sessions WHERE id = ?", (rid,)).fetchone()
        remote_ts = row.get("updated_at") or row.get("created_at") or now_iso()
        if existing is None:
            conn.execute(
                """INSERT OR IGNORE INTO exam_sessions
                   (id, course_id, mode, title, status, scope_mode, scope_lesson_ids_json,
                    source_item_ids_json, difficulty, adapt_mixed, prioritize_weak, timer_minutes,
                    strategy_prefs_json, exercises_json, evaluation_json, generation_error, generation_params_json, model, obsidian_rel_path, created_at, updated_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    rid,
                    cid,
                    row["mode"],
                    row["title"],
                    row.get("status", "in_corso"),
                    row.get("scope_mode", "completed"),
                    row.get("scope_lesson_ids_json", "[]"),
                    row.get("source_item_ids_json", "[]"),
                    row.get("difficulty", "esame"),
                    int(row.get("adapt_mixed", 1)),
                    int(row.get("prioritize_weak", 1)),
                    row.get("timer_minutes"),
                    row.get("strategy_prefs_json", "[]"),
                    row.get("exercises_json", "[]"),
                    row.get("evaluation_json"),
                    row.get("generation_error", ""),
                    row.get("generation_params_json", "{}"),
                    row.get("model", ""),
                    row.get("obsidian_rel_path", ""),
                    row.get("created_at", now_iso()),
                    remote_ts,
                ),
            )
        elif remote_ts > (existing["updated_at"] or ""):
            conn.execute(
                """UPDATE exam_sessions SET
                   title=?, status=?, strategy_prefs_json=?, exercises_json=?, evaluation_json=?, generation_error=?, generation_params_json=?, obsidian_rel_path=?, updated_at=?
                   WHERE id=?""",
                (
                    row["title"],
                    row.get("status", "in_corso"),
                    row.get("strategy_prefs_json", "[]"),
                    row.get("exercises_json", "[]"),
                    row.get("evaluation_json"),
                    row.get("generation_error", ""),
                    row.get("generation_params_json", "{}"),
                    row.get("obsidian_rel_path", ""),
                    remote_ts,
                    rid,
                ),
            )

    existing_exam_sessions = {r[0] for r in conn.execute("SELECT id FROM exam_sessions").fetchall()}

    # 8e. Exam session messages (insert-only)
    for row in payload.get("exam_session_messages") or []:
        rid = str(row["id"])
        sid = str(row["session_id"])
        if ("exam_session_messages", rid) in deleted or ("exam_sessions", sid) in deleted or sid not in existing_exam_sessions:
            continue
        conn.execute(
            """INSERT OR IGNORE INTO exam_session_messages
               (id, session_id, exercise_index, role, content, attachments_json, model, tokens, created_at)
               VALUES (?,?,?,?,?,?,?,?,?)""",
            (
                rid,
                sid,
                row.get("exercise_index"),
                row["role"],
                row["content"],
                row.get("attachments_json", "[]"),
                row.get("model", ""),
                int(row.get("tokens", 0)),
                row.get("created_at", now_iso()),
            ),
        )

    # 8f. Course exam profiles (LWW on updated_at)
    for row in payload.get("course_exam_profiles") or []:
        cid = str(row["course_id"])
        if ("course_exam_profiles", cid) in deleted or ("courses", cid) in deleted or cid not in existing_courses:
            continue
        existing = conn.execute(
            "SELECT updated_at FROM course_exam_profiles WHERE course_id = ?", (cid,)
        ).fetchone()
        remote_ts = row.get("updated_at") or now_iso()
        if existing is None:
            conn.execute(
                """INSERT OR IGNORE INTO course_exam_profiles
                   (course_id, default_written_duration_minutes, default_strategy_prefs_json,
                    default_strategy_notes, profile_json, profile_updated_at, analyzed_material_count,
                    analyzed_item_count, playbook_json, playbook_updated_at, obsidian_rel_path, updated_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    cid,
                    row.get("default_written_duration_minutes"),
                    row.get("default_strategy_prefs_json", "[]"),
                    row.get("default_strategy_notes", ""),
                    row.get("profile_json"),
                    row.get("profile_updated_at", ""),
                    int(row.get("analyzed_material_count", 0)),
                    int(row.get("analyzed_item_count", 0)),
                    row.get("playbook_json"),
                    row.get("playbook_updated_at", ""),
                    row.get("obsidian_rel_path", ""),
                    remote_ts,
                ),
            )
        elif remote_ts > (existing["updated_at"] or ""):
            conn.execute(
                """UPDATE course_exam_profiles SET
                   default_written_duration_minutes=?, default_strategy_prefs_json=?,
                   default_strategy_notes=?, profile_json=?, profile_updated_at=?,
                   analyzed_material_count=?, analyzed_item_count=?, playbook_json=?,
                   playbook_updated_at=?, obsidian_rel_path=?, updated_at=?
                   WHERE course_id=?""",
                (
                    row.get("default_written_duration_minutes"),
                    row.get("default_strategy_prefs_json", "[]"),
                    row.get("default_strategy_notes", ""),
                    row.get("profile_json"),
                    row.get("profile_updated_at", ""),
                    int(row.get("analyzed_material_count", 0)),
                    int(row.get("analyzed_item_count", 0)),
                    row.get("playbook_json"),
                    row.get("playbook_updated_at", ""),
                    row.get("obsidian_rel_path", ""),
                    remote_ts,
                    cid,
                ),
            )

    # 8g. Semesters (LWW on updated_at)
    for row in payload.get("semesters") or []:
        rid = str(row["id"])
        if ("semesters", rid) in deleted:
            continue
        existing = conn.execute("SELECT updated_at FROM semesters WHERE id = ?", (rid,)).fetchone()
        remote_ts = row.get("updated_at") or row.get("created_at") or now_iso()
        if existing is None:
            conn.execute(
                """INSERT OR IGNORE INTO semesters
                   (id, name, start_date, end_date, breaks_json, notes, is_active, created_at, updated_at)
                   VALUES (?,?,?,?,?,?,?,?,?)""",
                (
                    rid,
                    row["name"],
                    row["start_date"],
                    row["end_date"],
                    row.get("breaks_json", "[]"),
                    row.get("notes", ""),
                    int(row.get("is_active", 1)),
                    row.get("created_at", now_iso()),
                    remote_ts,
                ),
            )
        elif remote_ts > (existing["updated_at"] or ""):
            conn.execute(
                """UPDATE semesters SET
                   name=?, start_date=?, end_date=?, breaks_json=?, notes=?, is_active=?, updated_at=?
                   WHERE id=?""",
                (
                    row["name"],
                    row["start_date"],
                    row["end_date"],
                    row.get("breaks_json", "[]"),
                    row.get("notes", ""),
                    int(row.get("is_active", 1)),
                    remote_ts,
                    rid,
                ),
            )

    existing_semesters = {r[0] for r in conn.execute("SELECT id FROM semesters").fetchall()}

    # 8h. Schedule rules (LWW on updated_at)
    for row in payload.get("schedule_rules") or []:
        rid = str(row["id"])
        sid = str(row["semester_id"])
        if ("schedule_rules", rid) in deleted or ("semesters", sid) in deleted or sid not in existing_semesters:
            continue
        cid = row.get("course_id")
        if cid is not None:
            cid = str(cid)
            if ("courses", cid) in deleted or cid not in existing_courses:
                cid = None
        existing = conn.execute("SELECT updated_at FROM schedule_rules WHERE id = ?", (rid,)).fetchone()
        remote_ts = row.get("updated_at") or row.get("created_at") or now_iso()
        if existing is None:
            conn.execute(
                """INSERT OR IGNORE INTO schedule_rules
                   (id, semester_id, course_id, course_label, weekday, start_time, end_time,
                    lesson_type, location, color, notes, created_at, updated_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    rid,
                    sid,
                    cid,
                    row.get("course_label", ""),
                    int(row["weekday"]),
                    row["start_time"],
                    row["end_time"],
                    row.get("lesson_type", "lezione"),
                    row.get("location", ""),
                    row.get("color", ""),
                    row.get("notes", ""),
                    row.get("created_at", now_iso()),
                    remote_ts,
                ),
            )
        elif remote_ts > (existing["updated_at"] or ""):
            conn.execute(
                """UPDATE schedule_rules SET
                   semester_id=?, course_id=?, course_label=?, weekday=?, start_time=?, end_time=?,
                   lesson_type=?, location=?, color=?, notes=?, updated_at=?
                   WHERE id=?""",
                (
                    sid,
                    cid,
                    row.get("course_label", ""),
                    int(row["weekday"]),
                    row["start_time"],
                    row["end_time"],
                    row.get("lesson_type", "lezione"),
                    row.get("location", ""),
                    row.get("color", ""),
                    row.get("notes", ""),
                    remote_ts,
                    rid,
                ),
            )

    existing_rules = {r[0] for r in conn.execute("SELECT id FROM schedule_rules").fetchall()}

    # 8i. Schedule exceptions (LWW on updated_at)
    for row in payload.get("schedule_exceptions") or []:
        rid = str(row["id"])
        sid = str(row["semester_id"])
        if ("schedule_exceptions", rid) in deleted or ("semesters", sid) in deleted or sid not in existing_semesters:
            continue
        rule_id = row.get("rule_id")
        if rule_id is not None:
            rule_id = str(rule_id)
            if ("schedule_rules", rule_id) in deleted or rule_id not in existing_rules:
                rule_id = None
        cid = row.get("course_id")
        if cid is not None:
            cid = str(cid)
            if ("courses", cid) in deleted or cid not in existing_courses:
                cid = None
        existing = conn.execute("SELECT updated_at FROM schedule_exceptions WHERE id = ?", (rid,)).fetchone()
        remote_ts = row.get("updated_at") or row.get("created_at") or now_iso()
        if existing is None:
            conn.execute(
                """INSERT OR IGNORE INTO schedule_exceptions
                   (id, semester_id, rule_id, course_id, course_label, exception_date, action,
                    new_date, start_time, end_time, lesson_type, location, notes, created_at, updated_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    rid,
                    sid,
                    rule_id,
                    cid,
                    row.get("course_label", ""),
                    row["exception_date"],
                    row.get("action", "skip"),
                    row.get("new_date", ""),
                    row.get("start_time", ""),
                    row.get("end_time", ""),
                    row.get("lesson_type", "lezione"),
                    row.get("location", ""),
                    row.get("notes", ""),
                    row.get("created_at", now_iso()),
                    remote_ts,
                ),
            )
        elif remote_ts > (existing["updated_at"] or ""):
            conn.execute(
                """UPDATE schedule_exceptions SET
                   semester_id=?, rule_id=?, course_id=?, course_label=?, exception_date=?, action=?,
                   new_date=?, start_time=?, end_time=?, lesson_type=?, location=?, notes=?, updated_at=?
                   WHERE id=?""",
                (
                    sid,
                    rule_id,
                    cid,
                    row.get("course_label", ""),
                    row["exception_date"],
                    row.get("action", "skip"),
                    row.get("new_date", ""),
                    row.get("start_time", ""),
                    row.get("end_time", ""),
                    row.get("lesson_type", "lezione"),
                    row.get("location", ""),
                    row.get("notes", ""),
                    remote_ts,
                    rid,
                ),
            )

    # 8j. Calendar exams (LWW on updated_at)
    for row in payload.get("calendar_exams") or []:
        rid = str(row["id"])
        if ("calendar_exams", rid) in deleted:
            continue
        sid = row.get("semester_id")
        if sid is not None:
            sid = str(sid)
            if ("semesters", sid) in deleted or sid not in existing_semesters:
                sid = None
        cid = row.get("course_id")
        if cid is not None:
            cid = str(cid)
            if ("courses", cid) in deleted or cid not in existing_courses:
                cid = None
        linked_id = row.get("linked_exam_id")
        if linked_id is not None:
            linked_id = str(linked_id)
            if ("calendar_exams", linked_id) in deleted:
                linked_id = None
        existing = conn.execute("SELECT updated_at FROM calendar_exams WHERE id = ?", (rid,)).fetchone()
        remote_ts = row.get("updated_at") or row.get("created_at") or now_iso()
        if existing is None:
            conn.execute(
                """INSERT OR IGNORE INTO calendar_exams
                   (id, semester_id, course_id, course_label, title, exam_type, exam_date,
                    start_time, end_time, location, status, priority, linked_exam_id, notes, created_at, updated_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    rid,
                    sid,
                    cid,
                    row.get("course_label", ""),
                    row["title"],
                    row.get("exam_type", "scritto"),
                    row["exam_date"],
                    row.get("start_time", ""),
                    row.get("end_time", ""),
                    row.get("location", ""),
                    row.get("status", "pianificato"),
                    row.get("priority", "alta"),
                    linked_id,
                    row.get("notes", ""),
                    row.get("created_at", now_iso()),
                    remote_ts,
                ),
            )
        elif remote_ts > (existing["updated_at"] or ""):
            conn.execute(
                """UPDATE calendar_exams SET
                   semester_id=?, course_id=?, course_label=?, title=?, exam_type=?, exam_date=?,
                   start_time=?, end_time=?, location=?, status=?, priority=?, linked_exam_id=?, notes=?, updated_at=?
                   WHERE id=?""",
                (
                    sid,
                    cid,
                    row.get("course_label", ""),
                    row["title"],
                    row.get("exam_type", "scritto"),
                    row["exam_date"],
                    row.get("start_time", ""),
                    row.get("end_time", ""),
                    row.get("location", ""),
                    row.get("status", "pianificato"),
                    row.get("priority", "alta"),
                    linked_id,
                    row.get("notes", ""),
                    remote_ts,
                    rid,
                ),
            )

    existing_exams = {r[0] for r in conn.execute("SELECT id FROM calendar_exams").fetchall()}

    # 8k. Study goals (LWW on updated_at)
    for row in payload.get("study_goals") or []:
        rid = str(row["id"])
        if ("study_goals", rid) in deleted:
            continue
        cid = row.get("course_id")
        if cid is not None:
            cid = str(cid)
            if ("courses", cid) in deleted or cid not in existing_courses:
                cid = None
        eid = row.get("exam_id")
        if eid is not None:
            eid = str(eid)
            if ("calendar_exams", eid) in deleted or eid not in existing_exams:
                eid = None
        existing = conn.execute("SELECT updated_at FROM study_goals WHERE id = ?", (rid,)).fetchone()
        remote_ts = row.get("updated_at") or row.get("created_at") or now_iso()
        if existing is None:
            conn.execute(
                """INSERT OR IGNORE INTO study_goals
                   (id, granularity, target_date, week_start, start_time, estimated_minutes,
                    course_id, exam_id, prep_focus, title, description, lesson_ids_json,
                    status, source, plan_batch_id, sort_order, created_at, updated_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    rid,
                    row.get("granularity", "daily"),
                    row.get("target_date", ""),
                    row.get("week_start", ""),
                    row.get("start_time", ""),
                    row.get("estimated_minutes"),
                    cid,
                    eid,
                    row.get("prep_focus", "generale"),
                    row["title"],
                    row.get("description", ""),
                    row.get("lesson_ids_json", "[]"),
                    row.get("status", "todo"),
                    row.get("source", "manual"),
                    row.get("plan_batch_id", ""),
                    int(row.get("sort_order", 0)),
                    row.get("created_at", now_iso()),
                    remote_ts,
                ),
            )
        elif remote_ts > (existing["updated_at"] or ""):
            conn.execute(
                """UPDATE study_goals SET
                   granularity=?, target_date=?, week_start=?, start_time=?, estimated_minutes=?,
                   course_id=?, exam_id=?, prep_focus=?, title=?, description=?, lesson_ids_json=?,
                   status=?, source=?, plan_batch_id=?, sort_order=?, updated_at=?
                   WHERE id=?""",
                (
                    row.get("granularity", "daily"),
                    row.get("target_date", ""),
                    row.get("week_start", ""),
                    row.get("start_time", ""),
                    row.get("estimated_minutes"),
                    cid,
                    eid,
                    row.get("prep_focus", "generale"),
                    row["title"],
                    row.get("description", ""),
                    row.get("lesson_ids_json", "[]"),
                    row.get("status", "todo"),
                    row.get("source", "manual"),
                    row.get("plan_batch_id", ""),
                    int(row.get("sort_order", 0)),
                    remote_ts,
                    rid,
                ),
            )

    # 8l. Planner threads (LWW on updated_at)
    for row in payload.get("planner_threads") or []:
        rid = str(row["id"])
        if ("planner_threads", rid) in deleted:
            continue
        feid = row.get("focus_exam_id")
        if feid is not None:
            feid = str(feid)
            if ("calendar_exams", feid) in deleted or feid not in existing_exams:
                feid = None
        existing = conn.execute("SELECT updated_at FROM planner_threads WHERE id = ?", (rid,)).fetchone()
        remote_ts = row.get("updated_at") or row.get("created_at") or now_iso()
        if existing is None:
            conn.execute(
                """INSERT OR IGNORE INTO planner_threads
                   (id, title, focus_course_ids_json, focus_exam_id, created_at, updated_at)
                   VALUES (?,?,?,?,?,?)""",
                (
                    rid,
                    row["title"],
                    row.get("focus_course_ids_json", "[]"),
                    feid,
                    row.get("created_at", now_iso()),
                    remote_ts,
                ),
            )
        elif remote_ts > (existing["updated_at"] or ""):
            conn.execute(
                """UPDATE planner_threads SET
                   title=?, focus_course_ids_json=?, focus_exam_id=?, updated_at=?
                   WHERE id=?""",
                (
                    row["title"],
                    row.get("focus_course_ids_json", "[]"),
                    feid,
                    remote_ts,
                    rid,
                ),
            )

    existing_planner_threads = {r[0] for r in conn.execute("SELECT id FROM planner_threads").fetchall()}

    # 8m. Planner messages (LWW on updated_at)
    for row in payload.get("planner_messages") or []:
        rid = str(row["id"])
        tid = str(row["thread_id"])
        if ("planner_messages", rid) in deleted or ("planner_threads", tid) in deleted or tid not in existing_planner_threads:
            continue
        existing = conn.execute("SELECT updated_at FROM planner_messages WHERE id = ?", (rid,)).fetchone()
        remote_ts = row.get("updated_at") or row.get("created_at") or now_iso()
        if existing is None:
            conn.execute(
                """INSERT OR IGNORE INTO planner_messages
                   (id, thread_id, role, content, proposed_plan_json, applied_at, model, tokens, created_at, updated_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?)""",
                (
                    rid,
                    tid,
                    row["role"],
                    row["content"],
                    row.get("proposed_plan_json"),
                    row.get("applied_at", ""),
                    row.get("model", ""),
                    int(row.get("tokens", 0)),
                    row.get("created_at", now_iso()),
                    remote_ts,
                ),
            )
        elif remote_ts > (existing["updated_at"] or ""):
            conn.execute(
                """UPDATE planner_messages SET
                   content=?, proposed_plan_json=?, applied_at=?, model=?, tokens=?, updated_at=?
                   WHERE id=?""",
                (
                    row["content"],
                    row.get("proposed_plan_json"),
                    row.get("applied_at", ""),
                    row.get("model", ""),
                    int(row.get("tokens", 0)),
                    remote_ts,
                    rid,
                ),
            )

    # 8n. Google Calendar & Tasks sync links (LWW on updated_at, soft status='active'|'deleted')
    for row in payload.get("google_sync_links") or []:
        rid = str(row.get("id") or "")
        if not rid:
            continue
        existing = conn.execute(
            "SELECT updated_at FROM google_sync_links WHERE id = ?", (rid,)
        ).fetchone()
        remote_ts = row.get("updated_at") or now_iso()
        if existing is None:
            conn.execute(
                """INSERT OR IGNORE INTO google_sync_links
                   (id, entity_type, entity_id, target_kind, google_container_id,
                    google_item_id, last_pushed_hash, last_remote_updated, status, updated_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?)""",
                (
                    rid,
                    row.get("entity_type", ""),
                    str(row.get("entity_id", "")),
                    row.get("target_kind", ""),
                    row.get("google_container_id", ""),
                    row.get("google_item_id", ""),
                    row.get("last_pushed_hash", ""),
                    row.get("last_remote_updated", ""),
                    row.get("status", "active"),
                    remote_ts,
                ),
            )
        elif remote_ts > (existing["updated_at"] or ""):
            conn.execute(
                """UPDATE google_sync_links SET
                   entity_type=?, entity_id=?, target_kind=?, google_container_id=?,
                   google_item_id=?, last_pushed_hash=?, last_remote_updated=?, status=?, updated_at=?
                   WHERE id=?""",
                (
                    row.get("entity_type", ""),
                    str(row.get("entity_id", "")),
                    row.get("target_kind", ""),
                    row.get("google_container_id", ""),
                    row.get("google_item_id", ""),
                    row.get("last_pushed_hash", ""),
                    row.get("last_remote_updated", ""),
                    row.get("status", "active"),
                    remote_ts,
                    rid,
                ),
            )

    # 9. Settings (selective + LWW: never overwrite vault_path or sync_*)
    remote_settings = payload.get("settings") or {}
    remote_settings_ts = payload.get("settings_updated_at") or {}
    for key, value in remote_settings.items():
        if not is_syncable_setting(key):
            continue
        ts = str(remote_settings_ts.get(key) or "")
        set_setting_lww(conn, key, str(value), ts)
