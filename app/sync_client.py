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
    get_db,
    get_setting,
    is_syncable_setting,
    merge_sync_payload,
    now_iso,
    set_setting,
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
        merge_sync_payload(conn, remote)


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
