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
from fastapi.responses import JSONResponse
from fastapi.middleware.cors import CORSMiddleware

from app.db import get_db, init_db, now_iso, get_all_settings, set_setting
from app.config import ensure_dirs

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

app = FastAPI(title="Teo Sync Server", version="1.0.0")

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
    return {"status": "ok", "version": "1.0.0"}


# ---------------------------------------------------------------------------
# Full dump — il client scarica tutto il DB in una chiamata
# ---------------------------------------------------------------------------


@app.get("/sync/dump")
def dump_db(_: None = Depends(require_token)):
    """Restituisce l'intero stato del DB come JSON strutturato."""
    with get_db() as conn:
        settings = dict(conn.execute("SELECT key, value FROM settings").fetchall() or [])

        courses = [dict(r) for r in conn.execute("SELECT * FROM courses ORDER BY id ASC").fetchall()]
        lessons = [dict(r) for r in conn.execute("SELECT * FROM lessons ORDER BY id ASC").fetchall()]
        lesson_sources = [dict(r) for r in conn.execute("SELECT * FROM lesson_sources ORDER BY id ASC").fetchall()]
        chat_messages = [dict(r) for r in conn.execute("SELECT * FROM chat_messages ORDER BY id ASC").fetchall()]
        lesson_doubts = [dict(r) for r in conn.execute("SELECT * FROM lesson_doubts ORDER BY id ASC").fetchall()]
        quizzes = [dict(r) for r in conn.execute("SELECT * FROM quizzes ORDER BY id ASC").fetchall()]
        quiz_attempts = [dict(r) for r in conn.execute("SELECT * FROM quiz_attempts ORDER BY id ASC").fetchall()]
        token_usage = [dict(r) for r in conn.execute("SELECT * FROM token_usage ORDER BY id ASC").fetchall()]

    return {
        "settings": settings,
        "courses": courses,
        "lessons": lessons,
        "lesson_sources": lesson_sources,
        "chat_messages": chat_messages,
        "lesson_doubts": lesson_doubts,
        "quizzes": quizzes,
        "quiz_attempts": quiz_attempts,
        "token_usage": token_usage,
    }


# ---------------------------------------------------------------------------
# Push — il client carica le righe modificate/nuove
# ---------------------------------------------------------------------------


@app.post("/sync/push")
def push_db(payload: dict = Body(...), _: None = Depends(require_token)):
    """
    Il client invia le righe che ha modificato localmente (con updated_at > last_sync).
    Strategia: "last-write-wins" basata sul campo updated_at (ISO-8601 UTC).

    Payload atteso:
    {
      "lessons": [ {...lesson row...}, ... ],
      "lesson_doubts": [ {...}, ... ],
      "quiz_attempts": [ {...}, ... ],
      "settings": { "key": "value", ... }   # opzionale
    }
    """
    with get_db() as conn:
        # --- lessons ---
        for row in payload.get("lessons", []):
            existing = conn.execute("SELECT updated_at FROM lessons WHERE id = ?", (row["id"],)).fetchone()
            if existing is None:
                # nuova riga: insert
                conn.execute(
                    """INSERT OR IGNORE INTO lessons
                       (id, course_id, position, number_prefix, title, status,
                        obsidian_rel_path, content_md, created_at, updated_at)
                       VALUES (?,?,?,?,?,?,?,?,?,?)""",
                    (
                        row["id"], row["course_id"], row["position"],
                        row.get("number_prefix", ""), row["title"], row.get("status", "da_fare"),
                        row.get("obsidian_rel_path", ""), row.get("content_md", ""),
                        row.get("created_at", now_iso()), row["updated_at"],
                    ),
                )
            elif row["updated_at"] > existing["updated_at"]:
                # il client è più aggiornato: aggiorna
                conn.execute(
                    """UPDATE lessons SET
                       position=?, number_prefix=?, title=?, status=?,
                       obsidian_rel_path=?, content_md=?, updated_at=?
                       WHERE id=?""",
                    (
                        row["position"], row.get("number_prefix", ""), row["title"],
                        row.get("status", "da_fare"), row.get("obsidian_rel_path", ""),
                        row.get("content_md", ""), row["updated_at"], row["id"],
                    ),
                )

        # --- lesson_doubts ---
        for row in payload.get("lesson_doubts", []):
            conn.execute(
                """INSERT OR IGNORE INTO lesson_doubts
                   (id, lesson_id, topic, detail, source, integrated, created_at)
                   VALUES (?,?,?,?,?,?,?)""",
                (
                    row["id"], row["lesson_id"], row["topic"], row["detail"],
                    row.get("source", "manual"), row.get("integrated", 0),
                    row.get("created_at", now_iso()),
                ),
            )
            # Se il client lo ha integrato e il server non ancora, aggiorna
            if row.get("integrated"):
                conn.execute(
                    "UPDATE lesson_doubts SET integrated=1 WHERE id=? AND integrated=0",
                    (row["id"],),
                )

        # --- quiz_attempts ---
        for row in payload.get("quiz_attempts", []):
            conn.execute(
                """INSERT OR IGNORE INTO quiz_attempts
                   (id, quiz_id, lesson_id, score, total, answers_json, created_at)
                   VALUES (?,?,?,?,?,?,?)""",
                (
                    row["id"], row["quiz_id"], row["lesson_id"], row["score"],
                    row["total"], row["answers_json"], row.get("created_at", now_iso()),
                ),
            )

        # --- settings (selettivi: solo quelli esplicitamente mandati) ---
        for key, value in payload.get("settings", {}).items():
            # Non sovrascrivere vault_path del server con quello del client
            if key == "vault_path":
                continue
            set_setting(conn, key, str(value))

    return {"ok": True, "pushed_at": now_iso()}


# ---------------------------------------------------------------------------
# Courses sync (insert-only: non cancelliamo mai dal server)
# ---------------------------------------------------------------------------


@app.post("/sync/courses")
def sync_courses(payload: dict = Body(...), _: None = Depends(require_token)):
    """Upsert di corsi dal client."""
    with get_db() as conn:
        for row in payload.get("courses", []):
            conn.execute(
                """INSERT OR IGNORE INTO courses
                   (id, name, obsidian_folder, description, created_at)
                   VALUES (?,?,?,?,?)""",
                (
                    row["id"], row["name"], row.get("obsidian_folder", ""),
                    row.get("description", ""), row.get("created_at", now_iso()),
                ),
            )
    return {"ok": True}
