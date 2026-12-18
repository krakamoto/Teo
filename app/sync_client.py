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
import threading
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

from . import sync_fallback
from .db import (
    get_db,
    get_setting,
    is_syncable_setting,
    merge_sync_payload,
    new_id,
    now_iso,
    set_setting,
)

logger = logging.getLogger("teo.sync")

SYNC_INTERVAL = 300  # 5 minuti
MAX_SYNC_BACKOFF = 1800  # 30 minuti
_sync_lock = asyncio.Lock()
_state_lock = threading.Lock()
_main_loop: asyncio.AbstractEventLoop | None = None
_pending_push_task: asyncio.Task | None = None
_pending_push_needs_rerun = False
_auth_paused_config: tuple[str, str] | None = None
_consecutive_sync_failures = 0
_local_dirty_since: str | None = None
_last_sync_result: dict[str, Any] = {
    "ok": None,
    "error": None,
    "auth_error": False,
    "via": None,
    "direction": None,
    "at": None,
}


def set_event_loop(loop: asyncio.AbstractEventLoop | None) -> None:
    """Register the main FastAPI event loop so sync endpoints can schedule pushes safely."""
    global _main_loop, _pending_push_task, _pending_push_needs_rerun
    with _state_lock:
        _main_loop = loop
    if loop is None or (
        _pending_push_task is not None and _pending_push_task.get_loop() is not loop
    ):
        _pending_push_task = None
        _pending_push_needs_rerun = False


def reset_auth_pause() -> None:
    """Clear auth pause and failure counters after sync configuration changes."""
    global _auth_paused_config, _consecutive_sync_failures
    with _state_lock:
        _auth_paused_config = None
        _consecutive_sync_failures = 0


# ---------------------------------------------------------------------------
# Helpers HTTP (urllib puro, nessuna dipendenza extra)
# ---------------------------------------------------------------------------


def _validate_http_url(url: str) -> str:
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme.lower() not in ("http", "https") or not parsed.netloc:
        raise ValueError(f"URL server sync non valido (richiesto http/https): {url}")
    return url


def _http_get(url: str, token: str, timeout: float = 10.0) -> dict[str, Any]:
    _validate_http_url(url)
    req = urllib.request.Request(url, headers={"X-Teo-Token": token})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read())


def _http_post(url: str, token: str, body: dict, timeout: float = 15.0) -> dict[str, Any]:
    _validate_http_url(url)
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


def _get_full_sync_config() -> tuple[str, str, bool, str, str]:
    """Return (url, token, enabled, fallback_rclone, device_id), creating device_id if missing."""
    with get_db() as conn:
        url = get_setting(conn, "sync_server_url", "").rstrip("/")
        token = get_setting(conn, "sync_token", "")
        enabled = get_setting(conn, "sync_enabled", "false").lower() == "true"
        fallback_rclone = get_setting(conn, "sync_fallback_rclone", "").strip().rstrip("/")
        device_id = get_setting(conn, "sync_device_id", "").strip()
        if not device_id:
            device_id = new_id()
            set_setting(conn, "sync_device_id", device_id, updated_at="")
    return url, token, enabled, fallback_rclone, device_id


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


def check_server_status(url: str, token: str, timeout: float = 5.0) -> tuple[bool, str | None]:
    """Return (reachable, error_reason) distinguishing 401/503 auth/config errors from network errors."""
    try:
        resp = _http_get(f"{url}/sync/health", token, timeout=timeout)
        if resp.get("status") == "ok":
            return True, None
        return False, "Risposta inattesa dal server di sync"
    except urllib.error.HTTPError as exc:
        if exc.code == 401:
            return False, "Token di sync non valido (HTTP 401 Unauthorized)"
        return False, f"Errore HTTP {exc.code}"
    except Exception as exc:
        return False, str(exc)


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
                "SELECT * FROM courses WHERE created_at >= ? OR notation_updated_at >= ? ORDER BY created_at ASC, id ASC",
                (last_sync_at, last_sync_at),
            ).fetchall()
        ]
        lessons = [
            dict(r) for r in conn.execute(
                "SELECT * FROM lessons WHERE updated_at >= ? ORDER BY created_at ASC, id ASC",
                (last_sync_at,),
            ).fetchall()
        ]
        lesson_sources = [
            dict(r) for r in conn.execute(
                "SELECT * FROM lesson_sources "
                "WHERE created_at >= ? OR (updated_at != '' AND updated_at >= ?) "
                "OR (updated_at = '' AND extracted_md != '') "
                "ORDER BY created_at ASC, id ASC",
                (last_sync_at, last_sync_at),
            ).fetchall()
        ]
        chat_messages = [
            dict(r) for r in conn.execute(
                "SELECT * FROM chat_messages "
                "WHERE created_at >= ? OR (updated_at != '' AND updated_at >= ?) "
                "OR (updated_at = '' AND is_doubt = 1) "
                "ORDER BY created_at ASC, id ASC",
                (last_sync_at, last_sync_at),
            ).fetchall()
        ]
        doubts = [
            dict(r) for r in conn.execute(
                "SELECT * FROM lesson_doubts "
                "WHERE created_at >= ? OR (updated_at != '' AND updated_at >= ?) "
                "OR (updated_at = '' AND integrated = 1) "
                "ORDER BY created_at ASC, id ASC",
                (last_sync_at, last_sync_at),
            ).fetchall()
        ]
        quizzes = [
            dict(r) for r in conn.execute(
                "SELECT * FROM quizzes WHERE created_at >= ? ORDER BY created_at ASC, id ASC",
                (last_sync_at,),
            ).fetchall()
        ]
        attempts = [
            dict(r) for r in conn.execute(
                "SELECT * FROM quiz_attempts WHERE created_at >= ? ORDER BY created_at ASC, id ASC",
                (last_sync_at,),
            ).fetchall()
        ]
        token_usage = [
            dict(r) for r in conn.execute(
                "SELECT * FROM token_usage WHERE created_at >= ? ORDER BY created_at ASC, id ASC",
                (last_sync_at,),
            ).fetchall()
        ]
        exam_materials = [
            dict(r) for r in conn.execute(
                "SELECT * FROM exam_materials WHERE updated_at >= ? ORDER BY created_at ASC, id ASC",
                (last_sync_at,),
            ).fetchall()
        ]
        exam_bank_items = [
            dict(r) for r in conn.execute(
                "SELECT * FROM exam_bank_items WHERE updated_at >= ? ORDER BY created_at ASC, id ASC",
                (last_sync_at,),
            ).fetchall()
        ]
        exam_sessions = [
            dict(r) for r in conn.execute(
                "SELECT * FROM exam_sessions WHERE updated_at >= ? ORDER BY created_at ASC, id ASC",
                (last_sync_at,),
            ).fetchall()
        ]
        exam_session_messages = [
            dict(r) for r in conn.execute(
                "SELECT * FROM exam_session_messages WHERE created_at >= ? ORDER BY created_at ASC, id ASC",
                (last_sync_at,),
            ).fetchall()
        ]
        course_exam_profiles = [
            dict(r) for r in conn.execute(
                "SELECT * FROM course_exam_profiles WHERE updated_at >= ? ORDER BY course_id ASC",
                (last_sync_at,),
            ).fetchall()
        ]
        deletions = [
            dict(r) for r in conn.execute(
                "SELECT table_name, record_id, deleted_at FROM sync_deletions WHERE deleted_at >= ? ORDER BY deleted_at ASC",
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
        "exam_materials": exam_materials,
        "exam_bank_items": exam_bank_items,
        "exam_sessions": exam_sessions,
        "exam_session_messages": exam_session_messages,
        "course_exam_profiles": course_exam_profiles,
        "deletions": deletions,
    }


def _push_blocking(url: str, token: str, last_sync_at: str) -> None:
    changes = _collect_local_changes(last_sync_at)
    # Invia tutto in un'unica chiamata transazionale ordinata per dipendenze FK
    _http_post(f"{url}/sync/push", token, changes, timeout=30.0)


# ---------------------------------------------------------------------------
# Entry point pubblico
# ---------------------------------------------------------------------------


async def _run_rclone_fallback(
    fallback_remote: str,
    device_id: str,
    direction: str,
    started_at: str,
    server_err: str | None = None,
    has_primary_server: bool = False,
) -> dict[str, Any]:
    global _auth_paused_config, _consecutive_sync_failures
    fb_res = await asyncio.to_thread(
        sync_fallback.sync_via_rclone,
        fallback_remote,
        device_id,
        direction,
    )
    if fb_res.get("ok"):
        if direction in ("push", "both"):
            with get_db() as conn:
                if has_primary_server:
                    # Non avanzare sync_last_at quando il server HTTP primario è temporaneamente offline,
                    # così al suo ritorno tutte le modifiche locali verranno comunque inviate.
                    set_setting(conn, "sync_fallback_last_at", started_at, updated_at="")
                else:
                    set_setting(conn, "sync_last_at", started_at)
        _auth_paused_config = None
        _consecutive_sync_failures = 0
        return fb_res

    _consecutive_sync_failures += 1
    fb_err = fb_res.get("error") or "Errore fallback rclone"
    combined = f"{server_err} | Fallback Drive: {fb_err}" if server_err else fb_err
    return {
        "ok": False,
        "error": combined,
        "auth_error": False,
        "synced_at": None,
        "via": "rclone_fallback",
    }


def _record_sync_outcome(
    result: dict[str, Any],
    direction: str,
    started_at: str,
) -> dict[str, Any]:
    """Record the latest sync outcome in memory and clear local dirty marker on successful push."""
    global _local_dirty_since
    _last_sync_result["ok"] = bool(result.get("ok"))
    _last_sync_result["error"] = result.get("error")
    _last_sync_result["auth_error"] = bool(result.get("auth_error"))
    _last_sync_result["via"] = result.get("via")
    _last_sync_result["direction"] = direction
    _last_sync_result["at"] = result.get("synced_at") or now_iso()

    if result.get("ok") and direction in ("push", "both"):
        if _local_dirty_since and _local_dirty_since <= started_at:
            _local_dirty_since = None
    return result


def get_sync_runtime_state() -> dict[str, Any]:
    """Return non-blocking in-memory sync runtime state for status endpoints."""
    return {
        "sync_in_progress": _sync_lock.locked(),
        "last_ok": _last_sync_result["ok"],
        "last_error": _last_sync_result["error"],
        "auth_error": _last_sync_result["auth_error"],
        "last_via": _last_sync_result["via"],
        "last_direction": _last_sync_result["direction"],
        "last_attempt_at": _last_sync_result["at"],
        "consecutive_failures": _consecutive_sync_failures,
        "local_dirty": bool(_local_dirty_since),
    }


def count_pending_local_changes(conn: Any, last_sync_at: str) -> int:
    """Count local records created or updated strictly after last_sync_at without false positives."""
    cursor_ts = last_sync_at or "2000-01-01T00:00:00Z"
    total = 0

    total += conn.execute(
        "SELECT COUNT(*) FROM courses "
        "WHERE created_at > ? OR (COALESCE(notation_updated_at, '') != '' AND notation_updated_at > ?)",
        (cursor_ts, cursor_ts),
    ).fetchone()[0]
    total += conn.execute(
        "SELECT COUNT(*) FROM lessons WHERE updated_at > ?",
        (cursor_ts,),
    ).fetchone()[0]
    total += conn.execute(
        "SELECT COUNT(*) FROM lesson_sources WHERE created_at > ? OR (updated_at != '' AND updated_at > ?)",
        (cursor_ts, cursor_ts),
    ).fetchone()[0]
    total += conn.execute(
        "SELECT COUNT(*) FROM chat_messages WHERE created_at > ? OR (updated_at != '' AND updated_at > ?)",
        (cursor_ts, cursor_ts),
    ).fetchone()[0]
    total += conn.execute(
        "SELECT COUNT(*) FROM lesson_doubts WHERE created_at > ? OR (updated_at != '' AND updated_at > ?)",
        (cursor_ts, cursor_ts),
    ).fetchone()[0]
    total += conn.execute(
        "SELECT COUNT(*) FROM quizzes WHERE created_at > ?",
        (cursor_ts,),
    ).fetchone()[0]
    total += conn.execute(
        "SELECT COUNT(*) FROM quiz_attempts WHERE created_at > ?",
        (cursor_ts,),
    ).fetchone()[0]
    total += conn.execute(
        "SELECT COUNT(*) FROM token_usage WHERE created_at > ?",
        (cursor_ts,),
    ).fetchone()[0]
    total += conn.execute(
        "SELECT COUNT(*) FROM exam_materials WHERE updated_at > ?",
        (cursor_ts,),
    ).fetchone()[0]
    total += conn.execute(
        "SELECT COUNT(*) FROM exam_bank_items WHERE updated_at > ?",
        (cursor_ts,),
    ).fetchone()[0]
    total += conn.execute(
        "SELECT COUNT(*) FROM exam_sessions WHERE updated_at > ?",
        (cursor_ts,),
    ).fetchone()[0]
    total += conn.execute(
        "SELECT COUNT(*) FROM exam_session_messages WHERE created_at > ?",
        (cursor_ts,),
    ).fetchone()[0]
    total += conn.execute(
        "SELECT COUNT(*) FROM course_exam_profiles WHERE updated_at > ?",
        (cursor_ts,),
    ).fetchone()[0]
    total += conn.execute(
        "SELECT COUNT(*) FROM sync_deletions WHERE deleted_at > ?",
        (cursor_ts,),
    ).fetchone()[0]

    setting_rows = conn.execute(
        "SELECT key FROM settings WHERE updated_at != '' AND updated_at > ?",
        (cursor_ts,),
    ).fetchall()
    total += sum(1 for r in setting_rows if is_syncable_setting(r["key"]))

    if _local_dirty_since and (not last_sync_at or _local_dirty_since > last_sync_at):
        total = max(total, 1)

    return int(total)


async def sync_now(direction: str = "both") -> dict[str, Any]:
    """
    Esegue una sync completa (pull + push).
    direction: 'pull' | 'push' | 'both'
    Ritorna {"ok": bool, "error": str|None, "auth_error": bool, "synced_at": str, "via": str}
    """
    global _auth_paused_config, _consecutive_sync_failures
    async with _sync_lock:
        url, token, enabled, fallback_remote, device_id = _get_full_sync_config()

        if not enabled or (not url and not fallback_remote):
            return {"ok": False, "error": "Sync non configurata", "auth_error": False, "synced_at": None}

        with get_db() as conn:
            last_sync_at = get_setting(conn, "sync_last_at", "2000-01-01T00:00:00Z")
        started_at = now_iso()  # catturato prima: nulla di modificato durante la sync va perso

        if not url and fallback_remote:
            res = await _run_rclone_fallback(
                fallback_remote, device_id, direction, started_at, has_primary_server=False
            )
            return _record_sync_outcome(res, direction, started_at)

        try:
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

            _auth_paused_config = None
            _consecutive_sync_failures = 0
            logger.info(f"[sync] Completata ({direction}) @ {synced_at}")
            return _record_sync_outcome(
                {"ok": True, "error": None, "auth_error": False, "synced_at": synced_at, "via": "server"},
                direction,
                started_at,
            )

        except urllib.error.HTTPError as exc:
            is_auth = exc.code == 401
            if is_auth:
                _auth_paused_config = (url, token)
                _consecutive_sync_failures += 1
                msg = f"HTTP Error {exc.code}: {exc.reason}"
                logger.warning(f"[sync] Errore: {msg}")
                return _record_sync_outcome(
                    {"ok": False, "error": msg, "auth_error": True, "synced_at": None, "via": "server"},
                    direction,
                    started_at,
                )

            msg = f"HTTP Error {exc.code}: {exc.reason}"
            logger.warning(f"[sync] Errore server ({msg}), valuto fallback rclone...")
            if fallback_remote and exc.code in (502, 503, 504):
                res = await _run_rclone_fallback(
                    fallback_remote, device_id, direction, started_at, msg, has_primary_server=True
                )
                return _record_sync_outcome(res, direction, started_at)
            _consecutive_sync_failures += 1
            return _record_sync_outcome(
                {"ok": False, "error": msg, "auth_error": False, "synced_at": None, "via": "server"},
                direction,
                started_at,
            )

        except Exception as exc:
            msg = str(exc)
            logger.warning(f"[sync] Errore server ({msg}), valuto fallback rclone...")
            if fallback_remote:
                res = await _run_rclone_fallback(
                    fallback_remote, device_id, direction, started_at, msg, has_primary_server=True
                )
                return _record_sync_outcome(res, direction, started_at)
            _consecutive_sync_failures += 1
            return _record_sync_outcome(
                {"ok": False, "error": msg, "auth_error": False, "synced_at": None, "via": "server"},
                direction,
                started_at,
            )


def _schedule_push_on_loop(delay: float) -> None:
    global _pending_push_task, _pending_push_needs_rerun
    cur_loop = asyncio.get_running_loop()
    if _pending_push_task is not None and _pending_push_task.get_loop() is not cur_loop:
        _pending_push_task = None
        _pending_push_needs_rerun = False
    if _pending_push_task is not None and not _pending_push_task.done():
        _pending_push_needs_rerun = True
        return

    async def _delayed_push() -> None:
        global _pending_push_task, _pending_push_needs_rerun
        try:
            await asyncio.sleep(delay)
            url, token, enabled, fallback_remote, _ = _get_full_sync_config()
            if enabled and (url or fallback_remote):
                if url and _auth_paused_config == (url, token):
                    return
                await sync_now(direction="push")
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning(f"[sync-push] {exc}")
        finally:
            _pending_push_task = None
            if _pending_push_needs_rerun:
                _pending_push_needs_rerun = False
                _schedule_push_on_loop(delay)

    _pending_push_task = asyncio.create_task(_delayed_push())


def schedule_push(delay: float = 0.5) -> None:
    """Schedule a debounced background push safely from either asyncio or worker threads."""
    global _local_dirty_since
    with _state_lock:
        _local_dirty_since = now_iso()
        main_loop = _main_loop

    try:
        running_loop = asyncio.get_running_loop()
    except RuntimeError:
        running_loop = None

    if running_loop is not None:
        _schedule_push_on_loop(delay)
        return

    if main_loop is not None and not main_loop.is_closed():
        try:
            main_loop.call_soon_threadsafe(_schedule_push_on_loop, delay)
        except RuntimeError:
            pass


async def background_sync_loop() -> None:
    """Loop in background con backoff su errori di rete e pausa su HTTP 401."""
    global _auth_paused_config
    await asyncio.sleep(10)  # attendi avvio completo
    while True:
        sleep_s = SYNC_INTERVAL
        try:
            url, token, enabled, fallback_remote, _ = _get_full_sync_config()
            if enabled and (url or fallback_remote):
                if url and _auth_paused_config == (url, token):
                    # In pausa su 401 finché l'utente non cambia URL/token o esegue sync manuale
                    sleep_s = SYNC_INTERVAL
                else:
                    if _auth_paused_config is not None:
                        _auth_paused_config = None
                    res = await sync_now(direction="both")
                    if not res["ok"]:
                        if res.get("auth_error"):
                            logger.warning(
                                "[sync-loop] Sync automatica in pausa per HTTP 401 Unauthorized; "
                                "aggiorna il token di sync nelle impostazioni."
                            )
                        else:
                            shift = min(max(0, _consecutive_sync_failures - 1), 3)
                            sleep_s = min(MAX_SYNC_BACKOFF, SYNC_INTERVAL * (2 ** shift))
        except Exception as exc:
            logger.warning(f"[sync-loop] {exc}")
        await asyncio.sleep(sleep_s)
