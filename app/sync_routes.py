"""Unified /sync/* router for Teo (shared by main unified server and standalone sync_server)."""

import hmac
import os

from fastapi import APIRouter, Body, Depends, HTTPException, Request

from . import config
from .db import (
    get_all_settings_with_ts,
    get_db,
    get_deleted_set,
    is_syncable_setting,
    merge_sync_payload,
    now_iso,
)

SYNC_VERSION = "2.1.0"


def get_sync_token() -> str:
    """Return configured TEO_SYNC_TOKEN (reading os.environ dynamically if set)."""
    if "TEO_SYNC_TOKEN" in os.environ:
        return os.environ["TEO_SYNC_TOKEN"].strip()
    return config.TEO_SYNC_TOKEN


def require_token(request: Request) -> None:
    """Validate X-Teo-Token header with constant-time comparison (fail-closed if unset)."""
    expected = get_sync_token()
    if not expected:
        raise HTTPException(
            status_code=503,
            detail="Sincronizzazione disabilitata: TEO_SYNC_TOKEN non configurato sul server.",
        )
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
            merge_sync_payload(conn, payload)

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
