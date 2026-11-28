"""
Teo Sync Server — micro-servizio REST che espone il database SQLite di Teo
ai client remoti (portatile, altri PC sulla LAN).

Autenticazione: header  X-Teo-Token: <token>
Il token viene letto dalla variabile d'ambiente TEO_SYNC_TOKEN.

Avvio rapido:
    TEO_SYNC_TOKEN=segreto uvicorn sync_server.main:app --host 0.0.0.0 --port 8765
"""

import os
import sys
from pathlib import Path

# Aggiungiamo la root del progetto al path in modo da poter importare app.*
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from fastapi import FastAPI, HTTPException, Request, Depends, Body
from fastapi.middleware.cors import CORSMiddleware

from app.db import (
    apply_deletions,
    get_all_settings_with_ts,
    get_db,
    get_deleted_set,
    init_db,
    is_syncable_setting,
    now_iso,
    set_setting_lww,
)
from app.config import ensure_dirs

SYNC_VERSION = "2.1.0"

# ---------------------------------------------------------------------------
# Auth
# ---------------------------------------------------------------------------

SYNC_TOKEN = os.environ.get("TEO_SYNC_TOKEN", "")

if not SYNC_TOKEN:
    print(
        "[teo-sync] WARNING: TEO_SYNC_TOKEN non impostato! "
        "Il server accetterà qualsiasi connessione — imposta la variabile prima di esporre sulla rete.",
        file=sys.stderr,
    )


def require_token(request: Request):
    if not SYNC_TOKEN:
        return  # nessuna auth configurata (sviluppo)
    token = request.headers.get("X-Teo-Token", "")
    if token != SYNC_TOKEN:
        raise HTTPException(status_code=401, detail="Token non valido")


# ---------------------------------------------------------------------------
# App
# ---------------------------------------------------------------------------

app = FastAPI(title="Teo Sync Server", version=SYNC_VERSION)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.on_event("startup")
def startup():
    ensure_dirs()
    init_db()


# ---------------------------------------------------------------------------
# Health
# ---------------------------------------------------------------------------


@app.get("/sync/health")
def health(_: None = Depends(require_token)):
    return {"status": "ok", "version": SYNC_VERSION, "id_format": "uuid"}


# ---------------------------------------------------------------------------
# Full dump — il client scarica tutto il DB in una chiamata
# ---------------------------------------------------------------------------


@app.get("/sync/dump")
def dump_db(_: None = Depends(require_token)):
    """Restituisce l'intero stato del DB come JSON strutturato."""
    with get_db() as conn:
        settings_full = get_all_settings_with_ts(conn)
        settings = {k: v for k, (v, _) in settings_full.items() if is_syncable_setting(k)}
        settings_updated_at = {k: ts for k, (_, ts) in settings_full.items() if is_syncable_setting(k)}

        courses = [
            dict(r) for r in conn.execute("SELECT * FROM courses ORDER BY created_at ASC, id ASC").fetchall()
        ]
        lessons = [
            dict(r) for r in conn.execute("SELECT * FROM lessons ORDER BY created_at ASC, id ASC").fetchall()
        ]
        lesson_sources = [
            dict(r) for r in conn.execute("SELECT * FROM lesson_sources ORDER BY created_at ASC, id ASC").fetchall()
        ]
        chat_messages = [
            dict(r) for r in conn.execute("SELECT * FROM chat_messages ORDER BY created_at ASC, id ASC").fetchall()
        ]
        lesson_doubts = [
            dict(r) for r in conn.execute("SELECT * FROM lesson_doubts ORDER BY created_at ASC, id ASC").fetchall()
        ]
        quizzes = [
            dict(r) for r in conn.execute("SELECT * FROM quizzes ORDER BY created_at ASC, id ASC").fetchall()
        ]
        quiz_attempts = [
            dict(r) for r in conn.execute("SELECT * FROM quiz_attempts ORDER BY created_at ASC, id ASC").fetchall()
        ]
        token_usage = [
            dict(r) for r in conn.execute("SELECT * FROM token_usage ORDER BY created_at ASC, id ASC").fetchall()
        ]
        deletions = [
            dict(r)
            for r in conn.execute(
                "SELECT table_name, record_id, deleted_at FROM sync_deletions ORDER BY deleted_at ASC"
            ).fetchall()
        ]

    return {
        "version": SYNC_VERSION,
        "id_format": "uuid",
        "settings": settings,
        "settings_updated_at": settings_updated_at,
        "courses": courses,
        "lessons": lessons,
        "lesson_sources": lesson_sources,
        "chat_messages": chat_messages,
        "lesson_doubts": lesson_doubts,
        "quizzes": quizzes,
        "quiz_attempts": quiz_attempts,
        "token_usage": token_usage,
        "deletions": deletions,
    }


# ---------------------------------------------------------------------------
# Push — il client carica le righe modificate/nuove in ordine di dipendenza FK
# ---------------------------------------------------------------------------


@app.post("/sync/push")
def push_db(payload: dict = Body(...), _: None = Depends(require_token)):
    """
    Il client invia le righe nuove/modificate localmente e le cancellazioni (tombstone).
    Strategia: UUID univoci globali + tombstones + "last-write-wins" su updated_at per lessons.
    """
    with get_db() as conn:
        # 0. deletions (prima di tutto: applica tombstone ed evita resurrezioni)
        apply_deletions(conn, payload.get("deletions") or [])
        deleted = get_deleted_set(conn)

        # 1. courses (insert + last-write-wins su notation_updated_at)
        for row in payload.get("courses", []):
            cid = str(row["id"])
            if ("courses", cid) in deleted:
                continue
            remote_notation = row.get("notation_md") or ""
            remote_notation_ts = row.get("notation_updated_at") or ""
            existing_course = conn.execute(
                "SELECT notation_md, notation_updated_at FROM courses WHERE id = ?", (cid,)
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
                if not local_notation.strip() or (remote_notation_ts and remote_notation_ts > local_ts):
                    conn.execute(
                        "UPDATE courses SET notation_md = ?, notation_updated_at = ? WHERE id = ?",
                        (remote_notation, remote_notation_ts or now_iso(), cid),
                    )

        # 2. lessons (last-write-wins su updated_at)
        for row in payload.get("lessons", []):
            rid = str(row["id"])
            cid = str(row["course_id"])
            if ("lessons", rid) in deleted or ("courses", cid) in deleted:
                continue
            existing = conn.execute("SELECT updated_at FROM lessons WHERE id = ?", (rid,)).fetchone()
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

        # 3. lesson_sources (insert-only)
        for row in payload.get("lesson_sources", []):
            rid = str(row["id"])
            lid = str(row["lesson_id"])
            if ("lesson_sources", rid) in deleted or ("lessons", lid) in deleted:
                continue
            conn.execute(
                """INSERT OR IGNORE INTO lesson_sources
                   (id, lesson_id, source_type, label, path, page_start, page_end, created_at)
                   VALUES (?,?,?,?,?,?,?,?)""",
                (
                    rid,
                    lid,
                    row["source_type"],
                    row["label"],
                    row["path"],
                    row.get("page_start"),
                    row.get("page_end"),
                    row.get("created_at", now_iso()),
                ),
            )

        # 4. chat_messages (insert-only, aggiorna is_doubt)
        for row in payload.get("chat_messages", []):
            rid = str(row["id"])
            lid = str(row["lesson_id"])
            if ("chat_messages", rid) in deleted or ("lessons", lid) in deleted:
                continue
            conn.execute(
                """INSERT OR IGNORE INTO chat_messages
                   (id, lesson_id, role, content, is_doubt, model, tokens, created_at)
                   VALUES (?,?,?,?,?,?,?,?)""",
                (
                    rid,
                    lid,
                    row["role"],
                    row["content"],
                    row.get("is_doubt", 0),
                    row.get("model", ""),
                    row.get("tokens", 0),
                    row.get("created_at", now_iso()),
                ),
            )
            if row.get("is_doubt"):
                conn.execute(
                    "UPDATE chat_messages SET is_doubt=1 WHERE id=? AND is_doubt=0",
                    (rid,),
                )

        # 5. lesson_doubts (insert-only, aggiorna integrated)
        for row in payload.get("lesson_doubts", []):
            rid = str(row["id"])
            lid = str(row["lesson_id"])
            if ("lesson_doubts", rid) in deleted or ("lessons", lid) in deleted:
                continue
            conn.execute(
                """INSERT OR IGNORE INTO lesson_doubts
                   (id, lesson_id, topic, detail, source, integrated, created_at)
                   VALUES (?,?,?,?,?,?,?)""",
                (
                    rid,
                    lid,
                    row["topic"],
                    row["detail"],
                    row.get("source", "manual"),
                    row.get("integrated", 0),
                    row.get("created_at", now_iso()),
                ),
            )
            if row.get("integrated"):
                conn.execute(
                    "UPDATE lesson_doubts SET integrated=1 WHERE id=? AND integrated=0",
                    (rid,),
                )

        # 6. quizzes (insert-only, prima di quiz_attempts per FK)
        for row in payload.get("quizzes", []):
            rid = str(row["id"])
            lid = str(row["lesson_id"])
            if ("quizzes", rid) in deleted or ("lessons", lid) in deleted:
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

        # 7. quiz_attempts (insert-only)
        for row in payload.get("quiz_attempts", []):
            rid = str(row["id"])
            qid = str(row["quiz_id"])
            lid = str(row["lesson_id"])
            if ("quiz_attempts", rid) in deleted or ("quizzes", qid) in deleted or ("lessons", lid) in deleted:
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

        # 8. token_usage (insert-only)
        for row in payload.get("token_usage", []):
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

        # 9. settings (selettivi + LWW: mai sovrascrivere vault_path o sync_*)
        remote_settings = payload.get("settings") or {}
        remote_settings_ts = payload.get("settings_updated_at") or {}
        for key, value in remote_settings.items():
            if not is_syncable_setting(key):
                continue
            ts = str(remote_settings_ts.get(key) or "")
            set_setting_lww(conn, key, str(value), ts)

    return {"ok": True, "pushed_at": now_iso()}


# ---------------------------------------------------------------------------
# Courses sync (compatibilità endpoint dedicato)
# ---------------------------------------------------------------------------


@app.post("/sync/courses")
def sync_courses(payload: dict = Body(...), _: None = Depends(require_token)):
    """Upsert di corsi dal client."""
    with get_db() as conn:
        for row in payload.get("courses", []):
            cid = str(row["id"])
            remote_notation = row.get("notation_md") or ""
            remote_notation_ts = row.get("notation_updated_at") or ""
            existing_course = conn.execute(
                "SELECT notation_md, notation_updated_at FROM courses WHERE id = ?", (cid,)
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
                if not local_notation.strip() or (remote_notation_ts and remote_notation_ts > local_ts):
                    conn.execute(
                        "UPDATE courses SET notation_md = ?, notation_updated_at = ? WHERE id = ?",
                        (remote_notation, remote_notation_ts or now_iso(), cid),
                    )
    return {"ok": True}
