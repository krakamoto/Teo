"""
Teo Sync Client — si occupa di sincronizzare il DB locale con il server remoto.

Configurazione (impostazioni Teo):
    sync_server_url   = http://192.168.1.100:8765   (URL del fisso)
    sync_token        = <token segreto>
    sync_enabled      = true | false
    sync_last_at      = <ISO timestamp dell'ultima sync riuscita>

La sync avviene:
  - all'avvio dell'app (pull dal server)
  - ogni volta che si chiama sync_now() (pull + push)
  - automaticamente ogni SYNC_INTERVAL secondi in background

Modalità ibrida: se il server non è raggiungibile, si usa il DB locale senza errori.
"""

import asyncio
import json
import logging
from typing import Any

import urllib.request
import urllib.error

from .db import (
    apply_deletions,
    get_db,
    get_deleted_set,
    get_setting,
    is_syncable_setting,
    now_iso,
    set_setting,
    set_setting_lww,
)

logger = logging.getLogger("teo.sync")

SYNC_INTERVAL = 300  # 5 minuti
_sync_lock = asyncio.Lock()
_pending_push_task: asyncio.Task | None = None


# ---------------------------------------------------------------------------
# Helpers HTTP (urllib puro, nessuna dipendenza extra)
# ---------------------------------------------------------------------------


def _http_get(url: str, token: str, timeout: float = 10.0) -> dict[str, Any]:
    req = urllib.request.Request(url, headers={"X-Teo-Token": token})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read())


def _http_post(url: str, token: str, body: dict, timeout: float = 15.0) -> dict[str, Any]:
    data = json.dumps(body, ensure_ascii=False).encode()
    req = urllib.request.Request(
        url,
        data=data,
        headers={"X-Teo-Token": token, "Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read())


# ---------------------------------------------------------------------------
# Lettura config
# ---------------------------------------------------------------------------


def _get_sync_config() -> tuple[str, str, bool]:
    """Ritorna (url, token, enabled). url è senza slash finale."""
    with get_db() as conn:
        url = get_setting(conn, "sync_server_url", "").rstrip("/")
        token = get_setting(conn, "sync_token", "")
        enabled = get_setting(conn, "sync_enabled", "false").lower() == "true"
    return url, token, enabled


# ---------------------------------------------------------------------------
# Verifica connessione
# ---------------------------------------------------------------------------


def check_server_reachable(url: str, token: str, timeout: float = 5.0) -> bool:
    """Ritorna True se il server risponde correttamente."""
    try:
        resp = _http_get(f"{url}/sync/health", token, timeout=timeout)
        return resp.get("status") == "ok"
    except Exception:
        return False


# ---------------------------------------------------------------------------
# Pull (scarica tutto dal server)
# ---------------------------------------------------------------------------


def _pull_blocking(url: str, token: str) -> dict[str, Any]:
    return _http_get(f"{url}/sync/dump", token, timeout=30.0)


def _apply_remote_data(remote: dict[str, Any]) -> None:
    """Applica i dati scaricati dal server nel DB locale (tombstones + last-write-wins)."""
    with get_db() as conn:
        # 0. Applica le cancellazioni (tombstones) prima di inserire/aggiornare
        apply_deletions(conn, remote.get("deletions") or [])
        deleted = get_deleted_set(conn)

        # Settings (LWW su updated_at; escludi vault_path del server e impostazioni di sync locali)
        remote_settings = remote.get("settings") or {}
        remote_settings_ts = remote.get("settings_updated_at") or {}
        for key, value in remote_settings.items():
            if not is_syncable_setting(key):
                continue
            ts = str(remote_settings_ts.get(key) or "")
            set_setting_lww(conn, key, str(value), ts)

        # Courses (insert + last-write-wins su notation_updated_at)
        for row in remote.get("courses") or []:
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
                    "INSERT OR IGNORE INTO courses "
                    "(id, name, obsidian_folder, description, notation_md, notation_updated_at, created_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?)",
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

        # Lessons (last-write-wins su updated_at)
        for row in remote.get("lessons") or []:
            rid = str(row["id"])
            cid = str(row["course_id"])
            if ("lessons", rid) in deleted or ("courses", cid) in deleted:
                continue
            existing = conn.execute(
                "SELECT updated_at FROM lessons WHERE id = ?", (rid,)
            ).fetchone()
            if existing is None:
                conn.execute(
                    "INSERT OR IGNORE INTO lessons "
                    "(id, course_id, position, number_prefix, title, status, "
                    "obsidian_rel_path, content_md, created_at, updated_at) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?)",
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
                    "UPDATE lessons SET position=?, number_prefix=?, title=?, status=?, "
                    "obsidian_rel_path=?, content_md=?, updated_at=? WHERE id=?",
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

        # Lesson sources (insert-only + backfill extracted_md)
        for row in remote.get("lesson_sources") or []:
            rid = str(row["id"])
            lid = str(row["lesson_id"])
            if ("lesson_sources", rid) in deleted or ("lessons", lid) in deleted:
                continue
            extracted_md = row.get("extracted_md") or ""
            conn.execute(
                "INSERT OR IGNORE INTO lesson_sources "
                "(id, lesson_id, source_type, label, path, page_start, page_end, extracted_md, created_at) "
                "VALUES (?,?,?,?,?,?,?,?,?)",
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

        # Chat messages (insert-only, aggiorna is_doubt)
        for row in remote.get("chat_messages") or []:
            rid = str(row["id"])
            lid = str(row["lesson_id"])
            if ("chat_messages", rid) in deleted or ("lessons", lid) in deleted:
                continue
            conn.execute(
                "INSERT OR IGNORE INTO chat_messages "
                "(id, lesson_id, role, content, is_doubt, model, tokens, created_at) "
                "VALUES (?,?,?,?,?,?,?,?)",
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

        # Lesson doubts (insert-only, aggiorna integrated)
        for row in remote.get("lesson_doubts") or []:
            rid = str(row["id"])
            lid = str(row["lesson_id"])
            if ("lesson_doubts", rid) in deleted or ("lessons", lid) in deleted:
                continue
            conn.execute(
                "INSERT OR IGNORE INTO lesson_doubts "
                "(id, lesson_id, topic, detail, source, integrated, created_at) "
                "VALUES (?,?,?,?,?,?,?)",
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

        # Quizzes (insert-only)
        for row in remote.get("quizzes") or []:
            rid = str(row["id"])
            lid = str(row["lesson_id"])
            if ("quizzes", rid) in deleted or ("lessons", lid) in deleted:
                continue
            conn.execute(
                "INSERT OR IGNORE INTO quizzes "
                "(id, lesson_id, title, questions_json, model, created_at) "
                "VALUES (?,?,?,?,?,?)",
                (
                    rid,
                    lid,
                    row["title"],
                    row["questions_json"],
                    row.get("model", ""),
                    row.get("created_at", now_iso()),
                ),
            )

        # Quiz attempts (insert-only)
        for row in remote.get("quiz_attempts") or []:
            rid = str(row["id"])
            qid = str(row["quiz_id"])
            lid = str(row["lesson_id"])
            if ("quiz_attempts", rid) in deleted or ("quizzes", qid) in deleted or ("lessons", lid) in deleted:
                continue
            conn.execute(
                "INSERT OR IGNORE INTO quiz_attempts "
                "(id, quiz_id, lesson_id, score, total, answers_json, created_at) "
                "VALUES (?,?,?,?,?,?,?)",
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

        # Token usage (insert-only)
        for row in remote.get("token_usage") or []:
            conn.execute(
                "INSERT OR IGNORE INTO token_usage "
                "(id, created_at, local_ts, model, purpose, input_tokens, output_tokens, "
                "thinking_tokens, cache_read_tokens, total_tokens) "
                "VALUES (?,?,?,?,?,?,?,?,?,?)",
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


# ---------------------------------------------------------------------------
# Push (carica le modifiche locali sul server)
# ---------------------------------------------------------------------------


def _collect_local_changes(last_sync_at: str) -> dict[str, Any]:
    """Raccoglie tutte le righe nuove/modificate dopo last_sync_at."""
    with get_db() as conn:
        courses = [
            dict(r) for r in conn.execute(
                "SELECT * FROM courses WHERE created_at > ? OR notation_updated_at > ? ORDER BY created_at ASC, id ASC",
                (last_sync_at, last_sync_at),
            ).fetchall()
        ]
        lessons = [
            dict(r) for r in conn.execute(
                "SELECT * FROM lessons WHERE updated_at > ? ORDER BY created_at ASC, id ASC",
                (last_sync_at,),
            ).fetchall()
        ]
        lesson_sources = [
            dict(r) for r in conn.execute(
                "SELECT * FROM lesson_sources WHERE created_at > ? ORDER BY created_at ASC, id ASC",
                (last_sync_at,),
            ).fetchall()
        ]
        chat_messages = [
            dict(r) for r in conn.execute(
                "SELECT * FROM chat_messages WHERE created_at > ? OR is_doubt = 1 ORDER BY created_at ASC, id ASC",
                (last_sync_at,),
            ).fetchall()
        ]
        doubts = [
            dict(r) for r in conn.execute(
                "SELECT * FROM lesson_doubts WHERE created_at > ? OR integrated = 1 ORDER BY created_at ASC, id ASC",
                (last_sync_at,),
            ).fetchall()
        ]
        quizzes = [
            dict(r) for r in conn.execute(
                "SELECT * FROM quizzes WHERE created_at > ? ORDER BY created_at ASC, id ASC",
                (last_sync_at,),
            ).fetchall()
        ]
        attempts = [
            dict(r) for r in conn.execute(
                "SELECT * FROM quiz_attempts WHERE created_at > ? ORDER BY created_at ASC, id ASC",
                (last_sync_at,),
            ).fetchall()
        ]
        token_usage = [
            dict(r) for r in conn.execute(
                "SELECT * FROM token_usage WHERE created_at > ? ORDER BY created_at ASC, id ASC",
                (last_sync_at,),
            ).fetchall()
        ]
        deletions = [
            dict(r) for r in conn.execute(
                "SELECT table_name, record_id, deleted_at FROM sync_deletions WHERE deleted_at > ? ORDER BY deleted_at ASC",
                (last_sync_at,),
            ).fetchall()
        ]
        setting_rows = conn.execute(
            "SELECT key, value, updated_at FROM settings WHERE updated_at != '' AND updated_at >= ? ORDER BY key ASC",
            (last_sync_at,),
        ).fetchall()
        settings_map: dict[str, str] = {}
        settings_ts_map: dict[str, str] = {}
        for r in setting_rows:
            k = r["key"]
            if not is_syncable_setting(k):
                continue
            settings_map[k] = r["value"]
            settings_ts_map[k] = r["updated_at"]
    return {
        "settings": settings_map,
        "settings_updated_at": settings_ts_map,
        "courses": courses,
        "lessons": lessons,
        "lesson_sources": lesson_sources,
        "chat_messages": chat_messages,
        "lesson_doubts": doubts,
        "quizzes": quizzes,
        "quiz_attempts": attempts,
        "token_usage": token_usage,
        "deletions": deletions,
    }


def _push_blocking(url: str, token: str, last_sync_at: str) -> None:
    changes = _collect_local_changes(last_sync_at)
    # Invia tutto in un'unica chiamata transazionale ordinata per dipendenze FK
    _http_post(f"{url}/sync/push", token, changes, timeout=30.0)


# ---------------------------------------------------------------------------
# Entry point pubblico
# ---------------------------------------------------------------------------


async def sync_now(direction: str = "both") -> dict[str, Any]:
    """
    Esegue una sync completa (pull + push).
    direction: 'pull' | 'push' | 'both'
    Ritorna {"ok": bool, "error": str|None, "synced_at": str}
    """
    async with _sync_lock:
        url, token, enabled = _get_sync_config()

        if not enabled or not url:
            return {"ok": False, "error": "Sync non configurata", "synced_at": None}

        try:
            with get_db() as conn:
                last_sync_at = get_setting(conn, "sync_last_at", "2000-01-01T00:00:00Z")

            started_at = now_iso()  # catturato prima: nulla di modificato durante la sync va perso
            if direction in ("pull", "both"):
                remote = await asyncio.to_thread(_pull_blocking, url, token)
                await asyncio.to_thread(_apply_remote_data, remote)

            if direction in ("push", "both"):
                await asyncio.to_thread(_push_blocking, url, token, last_sync_at)

            synced_at = now_iso()
            # Il cursore avanza solo dopo un push riuscito: una pull da sola non deve
            # far saltare le modifiche locali non ancora inviate.
            if direction in ("push", "both"):
                with get_db() as conn:
                    set_setting(conn, "sync_last_at", started_at)

            logger.info(f"[sync] Completata ({direction}) @ {synced_at}")
            return {"ok": True, "error": None, "synced_at": synced_at}

        except Exception as exc:
            logger.warning(f"[sync] Errore: {exc}")
            return {"ok": False, "error": str(exc), "synced_at": None}


def schedule_push(delay: float = 0.5) -> None:
    """Schedule a debounced background push when sync is enabled."""
    global _pending_push_task
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return

    if _pending_push_task is not None and not _pending_push_task.done():
        return

    async def _delayed_push() -> None:
        try:
            await asyncio.sleep(delay)
            url, _, enabled = _get_sync_config()
            if enabled and url:
                await sync_now(direction="push")
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning(f"[sync-push] {exc}")

    _pending_push_task = asyncio.create_task(_delayed_push())


async def background_sync_loop() -> None:
    """Loop in background che sincronizza ogni SYNC_INTERVAL secondi."""
    await asyncio.sleep(10)  # attendi avvio completo
    while True:
        try:
            _, _, enabled = _get_sync_config()
            if enabled:
                await sync_now(direction="both")
        except Exception as exc:
            logger.warning(f"[sync-loop] {exc}")
        await asyncio.sleep(SYNC_INTERVAL)
