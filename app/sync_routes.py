"""Unified /sync/* router for Teo (shared by main unified server and standalone sync_server)."""

import hmac
import os

from fastapi import APIRouter, Body, Depends, HTTPException, Request

from . import config
from .db import (
    apply_deletions,
    get_all_settings_with_ts,
    get_db,
    get_deleted_set,
    is_syncable_setting,
    now_iso,
    set_setting_lww,
)

SYNC_VERSION = "2.1.0"


def get_sync_token() -> str:
    """Return configured TEO_SYNC_TOKEN (reading os.environ dynamically if set)."""
    if "TEO_SYNC_TOKEN" in os.environ:
        return os.environ["TEO_SYNC_TOKEN"].strip()
    return config.TEO_SYNC_TOKEN


def require_token(request: Request) -> None:
    """Validate X-Teo-Token header with constant-time comparison when TEO_SYNC_TOKEN is set."""
    expected = get_sync_token()
    if not expected:
        return
    token = request.headers.get("X-Teo-Token", "")
    if not hmac.compare_digest(token.encode("utf-8"), expected.encode("utf-8")):
        raise HTTPException(status_code=401, detail="Token non valido")


def create_sync_router(role: str = "unified-server") -> APIRouter:
    """Create the /sync/* APIRouter with the given server role identifier."""
    sync_router = APIRouter()

    @sync_router.get("/sync/health")
    def sync_health(_: None = Depends(require_token)):
        return {
            "status": "ok",
            "version": SYNC_VERSION,
            "id_format": "uuid",
            "role": role,
        }

    @sync_router.get("/sync/dump")
    def sync_dump(_: None = Depends(require_token)):
        """Restituisce l'intero stato sincronizzabile del DB come JSON strutturato."""
        with get_db() as conn:
            settings_full = get_all_settings_with_ts(conn)
            settings = {
                k: v for k, (v, _) in settings_full.items() if is_syncable_setting(k)
            }
            settings_updated_at = {
                k: ts for k, (_, ts) in settings_full.items() if is_syncable_setting(k)
            }

            courses = [
                dict(r)
                for r in conn.execute(
                    "SELECT * FROM courses ORDER BY created_at ASC, id ASC"
                ).fetchall()
            ]
            lessons = [
                dict(r)
                for r in conn.execute(
                    "SELECT * FROM lessons ORDER BY created_at ASC, id ASC"
                ).fetchall()
            ]
            lesson_sources = [
                dict(r)
                for r in conn.execute(
                    "SELECT * FROM lesson_sources ORDER BY created_at ASC, id ASC"
                ).fetchall()
            ]
            chat_messages = [
                dict(r)
                for r in conn.execute(
                    "SELECT * FROM chat_messages ORDER BY created_at ASC, id ASC"
                ).fetchall()
            ]
            lesson_doubts = [
                dict(r)
                for r in conn.execute(
                    "SELECT * FROM lesson_doubts ORDER BY created_at ASC, id ASC"
                ).fetchall()
            ]
            quizzes = [
                dict(r)
                for r in conn.execute(
                    "SELECT * FROM quizzes ORDER BY created_at ASC, id ASC"
                ).fetchall()
            ]
            quiz_attempts = [
                dict(r)
                for r in conn.execute(
                    "SELECT * FROM quiz_attempts ORDER BY created_at ASC, id ASC"
                ).fetchall()
            ]
            token_usage = [
                dict(r)
                for r in conn.execute(
                    "SELECT * FROM token_usage ORDER BY created_at ASC, id ASC"
                ).fetchall()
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

    @sync_router.post("/sync/push")
    def sync_push(payload: dict = Body(...), _: None = Depends(require_token)):
        """
        Il client invia le righe nuove/modificate localmente e le cancellazioni (tombstone).
        Strategia: UUID univoci globali + tombstones + "last-write-wins" su updated_at per lessons.
        """
        with get_db() as conn:
            # 0. deletions (prima di tutto: applica tombstone ed evita resurrezioni)
            apply_deletions(conn, payload.get("deletions") or [])
            deleted = get_deleted_set(conn)

            # 1. courses (insert + last-write-wins su notation_updated_at)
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

            # 2. lessons (last-write-wins su updated_at)
            for row in payload.get("lessons") or []:
                rid = str(row["id"])
                cid = str(row["course_id"])
                if ("lessons", rid) in deleted or ("courses", cid) in deleted:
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

            # 3. lesson_sources (insert-only + backfill extracted_md)
            for row in payload.get("lesson_sources") or []:
                rid = str(row["id"])
                lid = str(row["lesson_id"])
                if ("lesson_sources", rid) in deleted or ("lessons", lid) in deleted:
                    continue
                extracted_md = row.get("extracted_md") or ""
                conn.execute(
                    """INSERT OR IGNORE INTO lesson_sources
                       (id, lesson_id, source_type, label, path, page_start, page_end, extracted_md, created_at)
                       VALUES (?,?,?,?,?,?,?,?,?)""",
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
                    ),
                )
                if extracted_md:
                    conn.execute(
                        "UPDATE lesson_sources SET extracted_md = ? WHERE id = ? AND extracted_md = ''",
                        (extracted_md, rid),
                    )

            # 4. chat_messages (insert-only, aggiorna is_doubt)
            for row in payload.get("chat_messages") or []:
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
            for row in payload.get("lesson_doubts") or []:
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
            for row in payload.get("quizzes") or []:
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
            for row in payload.get("quiz_attempts") or []:
                rid = str(row["id"])
                qid = str(row["quiz_id"])
                lid = str(row["lesson_id"])
                if (
                    ("quiz_attempts", rid) in deleted
                    or ("quizzes", qid) in deleted
                    or ("lessons", lid) in deleted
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

            # 8. token_usage (insert-only)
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

            # 9. settings (selettivi + LWW: mai sovrascrivere vault_path o sync_*)
            remote_settings = payload.get("settings") or {}
            remote_settings_ts = payload.get("settings_updated_at") or {}
            for key, value in remote_settings.items():
                if not is_syncable_setting(key):
                    continue
                ts = str(remote_settings_ts.get(key) or "")
                set_setting_lww(conn, key, str(value), ts)

        return {"ok": True, "pushed_at": now_iso()}

    @sync_router.post("/sync/courses")
    def sync_courses(payload: dict = Body(...), _: None = Depends(require_token)):
        """Upsert di corsi dal client."""
        with get_db() as conn:
            deleted = get_deleted_set(conn)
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
        return {"ok": True}

    return sync_router


router = create_sync_router(role="unified-server")
