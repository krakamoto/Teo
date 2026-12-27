"""Google Calendar API v3 & Google Tasks API v1 OAuth 2.0 and bidirectional sync service for Teo.

Design highlights:
- Zero external Python dependencies (pure stdlib `urllib.request`, `zoneinfo`, `hashlib`, `secrets`).
- OAuth credentials & tokens stored locally in `config.GOOGLE_OAUTH_PATH` (chmod 0600) — never placed
  in `study.db` or pushed to `teo-srv` / rclone dumps.
- Non-secret target IDs (`gcal_calendar_id`, `gcal_tasklist_id`, `gcal_*`) and item mappings
  (`google_sync_links`) ARE synced via Teo's SQLite sync so PC fisso + Portatile + Server share
  the exact same Google Calendar and Google Tasks list with zero duplicates.
- Semester lectures use native RFC 5545 `RRULE` + `EXDATE` recurring events per `schedule_rule`
  plus single events for `move`/`extra` exceptions (fast sync, no rate-limit bursts).
- Study goals sync bidirectionally with Google Tasks (checkboxes visible inside Google Calendar
  on web & mobile) and optionally as timed time-blocks on Google Calendar.
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import logging
import os
import re
import secrets
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from . import config, planner_service, sync_client
from .db import (
    get_all_settings,
    get_db,
    get_setting,
    new_id,
    now_iso,
    record_deletion,
    set_setting,
)

logger = logging.getLogger("teo.google_sync")

GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
GOOGLE_REVOKE_URL = "https://oauth2.googleapis.com/revoke"
GCAL_API_BASE = "https://www.googleapis.com/calendar/v3"
GTASKS_API_BASE = "https://tasks.googleapis.com/tasks/v1"

GOOGLE_SCOPES = (
    "https://www.googleapis.com/auth/calendar",
    "https://www.googleapis.com/auth/tasks",
)

DEFAULT_CALENDAR_SUMMARY = "Teo — Università"
DEFAULT_CALENDAR_DESCRIPTION = (
    "Calendario universitario gestito da Teo (lezioni, esami e blocchi di studio)."
)
DEFAULT_TASKLIST_TITLE = "Teo — Piano Studio"

GOOGLE_SYNC_INTERVAL = 300  # 5 minutes
GOOGLE_DEBOUNCE_SECONDS = 3.0
OAUTH_STATE_TTL_SECONDS = 600  # 10 minutes
HTTP_TIMEOUT_SECONDS = 20.0

_EXAM_COLOR_IDS = {
    "scritto": "11",       # Tomato
    "orale": "10",         # Basil
    "scritto_orale": "3",  # Grape
    "parziale": "5",       # Banana
    "progetto": "4",       # Flamingo
}
_COURSE_GOOGLE_COLORS = ("7", "9", "2", "6", "1", "8")
_GOAL_EVENT_COLOR_ID = "9"  # Blueberry

_TEO_GOAL_MARKER_RE = re.compile(r"\[teo-goal:([0-9a-fA-F-]+)\]")
_TEO_NOTES_DIVIDER = "\n---\n"

_oauth_lock = threading.Lock()
_pending_oauth_states: dict[str, dict[str, Any]] = {}

_sync_exec_lock = threading.Lock()
_loop_state_lock = threading.Lock()
_main_loop: asyncio.AbstractEventLoop | None = None
_pending_sync_task: asyncio.Task | None = None
_pending_sync_needs_rerun = False
_auth_error_paused = False
_sync_in_progress = False
_last_sync_result: dict[str, Any] = {
    "ok": None,
    "error": None,
    "auth_error": False,
    "at": None,
    "stats": None,
}


class GoogleAPIError(Exception):
    """Structured error returned by Google OAuth / Calendar / Tasks APIs."""

    def __init__(
        self,
        message: str,
        *,
        status: int = 0,
        code: str = "",
        is_auth_error: bool = False,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.status = status
        self.code = code
        self.is_auth_error = is_auth_error


# ---------------------------------------------------------------------------
# Event loop & debounced scheduling
# ---------------------------------------------------------------------------


def set_event_loop(loop: asyncio.AbstractEventLoop | None) -> None:
    """Register main FastAPI event loop so sync endpoints can schedule debounced Google syncs."""
    global _main_loop, _pending_sync_task, _pending_sync_needs_rerun
    with _loop_state_lock:
        _main_loop = loop
    if loop is None or (
        _pending_sync_task is not None and _pending_sync_task.get_loop() is not loop
    ):
        _pending_sync_task = None
        _pending_sync_needs_rerun = False


def reset_auth_pause() -> None:
    """Resume automatic Google sync after credentials/tokens are updated."""
    global _auth_error_paused
    with _loop_state_lock:
        _auth_error_paused = False


def schedule_google_sync(delay: float = GOOGLE_DEBOUNCE_SECONDS) -> None:
    """Schedule a debounced background Google sync after local planner/calendar mutations."""
    if not is_google_connected():
        return
    with _loop_state_lock:
        if _auth_error_paused:
            return
        loop = _main_loop
    if loop is None or loop.is_closed():
        return
    try:
        with get_db() as conn:
            if get_setting(conn, "google_local_auto_sync", "true").lower() != "true":
                return
    except Exception:
        return

    def _enqueue() -> None:
        global _pending_sync_task, _pending_sync_needs_rerun
        if _pending_sync_task is not None and not _pending_sync_task.done():
            _pending_sync_needs_rerun = True
            return
        _pending_sync_needs_rerun = False
        _pending_sync_task = loop.create_task(_debounced_google_sync(delay))

    try:
        loop.call_soon_threadsafe(_enqueue)
    except RuntimeError:
        pass


async def _debounced_google_sync(delay: float) -> None:
    global _pending_sync_needs_rerun
    try:
        while True:
            _pending_sync_needs_rerun = False
            await asyncio.sleep(max(0.5, float(delay)))
            if not is_google_connected():
                return
            await asyncio.to_thread(sync_with_google, "both", False)
            if not _pending_sync_needs_rerun:
                return
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        logger.debug(f"[google-sync] Debounced sync error: {exc}")


async def background_google_sync_loop() -> None:
    """Periodic background Google Calendar & Tasks sync loop (every 5 min when connected)."""
    await asyncio.sleep(12)  # let DB & startup Teo sync settle first
    while True:
        try:
            with _loop_state_lock:
                paused = _auth_error_paused
            if not paused and is_google_connected():
                auto_enabled = False
                with get_db() as conn:
                    auto_enabled = get_setting(conn, "google_local_auto_sync", "true").lower() == "true"
                if auto_enabled:
                    # Best-effort Teo pull first if multi-PC sync is enabled
                    try:
                        with get_db() as conn:
                            teo_sync_on = get_setting(conn, "sync_enabled", "false").lower() == "true"
                        if teo_sync_on:
                            await sync_client.sync_now(direction="pull")
                    except Exception:
                        pass
                    res = await asyncio.to_thread(sync_with_google, "both", False)
                    if not res.get("ok") and res.get("error"):
                        logger.warning(f"[google-sync] Sync periodica fallita: {res['error']}")
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.debug(f"[google-sync] Loop exception: {exc}")
        await asyncio.sleep(GOOGLE_SYNC_INTERVAL)


# ---------------------------------------------------------------------------
# Timezone & Date Helpers
# ---------------------------------------------------------------------------


def detect_local_timezone(preferred: str = "") -> str:
    """Return a valid IANA timezone name (preferring explicit setting, then system, then Europe/Rome)."""
    for cand in (preferred, os.environ.get("TZ", "")):
        c = (cand or "").strip()
        if c:
            try:
                ZoneInfo(c)
                return c
            except ZoneInfoNotFoundError:
                pass
    try:
        tz_file = Path("/etc/timezone")
        if tz_file.is_file():
            val = tz_file.read_text(encoding="utf-8", errors="ignore").strip()
            if val:
                ZoneInfo(val)
                return val
    except Exception:
        pass
    try:
        lt = Path("/etc/localtime")
        if lt.is_symlink():
            target = str(lt.resolve())
            marker = "/zoneinfo/"
            if marker in target:
                val = target.split(marker, 1)[1].strip()
                if val:
                    ZoneInfo(val)
                    return val
    except Exception:
        pass
    return "Europe/Rome"


def _safe_zoneinfo(tz_name: str) -> ZoneInfo:
    try:
        return ZoneInfo(tz_name)
    except ZoneInfoNotFoundError:
        return ZoneInfo("Europe/Rome")


def _to_rfc3339_local(date_iso: str, hhmm: str, tz_name: str) -> str:
    tz = _safe_zoneinfo(tz_name)
    d = planner_service.parse_iso_date(date_iso)
    h, m = map(int, hhmm.split(":"))
    return datetime(d.year, d.month, d.day, h, m, 0, tzinfo=tz).isoformat()


def _end_rfc3339_from_duration(date_iso: str, start_hhmm: str, minutes: int, tz_name: str) -> str:
    tz = _safe_zoneinfo(tz_name)
    d = planner_service.parse_iso_date(date_iso)
    h, m = map(int, start_hhmm.split(":"))
    start_dt = datetime(d.year, d.month, d.day, h, m, 0, tzinfo=tz)
    end_dt = start_dt + timedelta(minutes=max(5, int(minutes)))
    return end_dt.isoformat()


def _sunday_of_week(week_start_iso: str) -> str:
    d = planner_service.parse_iso_date(week_start_iso)
    return (d + timedelta(days=6)).isoformat()


def _normalize_iso_utc(raw: str) -> str:
    """Normalize Google RFC3339 timestamps to comparable UTC ISO-8601 `YYYY-MM-DDTHH:MM:SSZ`."""
    txt = (raw or "").strip()
    if not txt:
        return ""
    try:
        dt = datetime.fromisoformat(txt.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    except Exception:
        return txt


def _payload_hash(obj: Any) -> str:
    raw = json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:24]


def _course_google_color_id(course_id: str | None, fallback_label: str = "") -> str:
    seed = (course_id or fallback_label or "teo").encode("utf-8")
    return _COURSE_GOOGLE_COLORS[sum(seed) % len(_COURSE_GOOGLE_COLORS)]


# ---------------------------------------------------------------------------
# Local OAuth Credentials & Token Persistence (chmod 0600, never synced in DB)
# ---------------------------------------------------------------------------


def _oauth_file_path() -> Path:
    return Path(config.GOOGLE_OAUTH_PATH).expanduser()


def load_oauth_store() -> dict[str, Any]:
    path = _oauth_file_path()
    with _oauth_lock:
        if not path.is_file():
            return {}
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except Exception as exc:
            logger.warning(f"[google-sync] Errore lettura {path}: {exc}")
            return {}


def save_oauth_store(data: dict[str, Any]) -> None:
    path = _oauth_file_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_name(f".{path.name}.{secrets.token_hex(6)}.tmp")
    payload = json.dumps(data, ensure_ascii=False, indent=2)
    with _oauth_lock:
        fd = os.open(str(tmp_path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(payload)
            os.chmod(tmp_path, 0o600)
            os.replace(tmp_path, path)
            os.chmod(path, 0o600)
        except Exception:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass
            raise


def delete_oauth_store() -> None:
    path = _oauth_file_path()
    with _oauth_lock:
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass


def is_google_configured() -> bool:
    store = load_oauth_store()
    return bool((store.get("client_id") or "").strip() and (store.get("client_secret") or "").strip())


def is_google_connected() -> bool:
    store = load_oauth_store()
    return bool(
        (store.get("client_id") or "").strip()
        and (store.get("client_secret") or "").strip()
        and ((store.get("refresh_token") or "").strip() or (store.get("access_token") or "").strip())
    )


def _mask_client_id(cid: str) -> str:
    raw = (cid or "").strip()
    if not raw:
        return ""
    if len(raw) <= 16:
        return raw[:4] + "***"
    return f"{raw[:10]}…{raw[-12:]}"


def parse_google_client_credentials(
    *,
    raw_json: str = "",
    client_id: str = "",
    client_secret: str = "",
) -> dict[str, Any]:
    """Parse OAuth client credentials from Google Cloud Console JSON (`installed` or `web`) or manual fields."""
    cid = (client_id or "").strip()
    csec = (client_secret or "").strip()
    ctype = "manual"
    redirect_uris: list[str] = []

    if (raw_json or "").strip():
        try:
            parsed = json.loads(raw_json)
        except Exception as exc:
            raise ValueError(f"JSON credenziali Google non valido: {exc}") from exc
        if not isinstance(parsed, dict):
            raise ValueError("Il file credenziali Google deve essere un oggetto JSON")
        if isinstance(parsed.get("installed"), dict):
            node = parsed["installed"]
            ctype = "installed"
        elif isinstance(parsed.get("web"), dict):
            node = parsed["web"]
            ctype = "web"
        else:
            node = parsed
            ctype = str(node.get("client_type") or "manual")
        cid = str(node.get("client_id") or cid).strip()
        csec = str(node.get("client_secret") or csec).strip()
        raw_uris = node.get("redirect_uris")
        if isinstance(raw_uris, list):
            redirect_uris = [str(u).strip() for u in raw_uris if str(u).strip()]

    if not cid:
        raise ValueError("Client ID Google obbligatorio")
    if not csec:
        raise ValueError("Client Secret Google obbligatorio")

    return {
        "client_id": cid,
        "client_secret": csec,
        "client_type": ctype,
        "redirect_uris": redirect_uris,
    }


def save_client_credentials(
    *,
    raw_json: str = "",
    client_id: str = "",
    client_secret: str = "",
) -> dict[str, Any]:
    """Persist OAuth client credentials locally (clearing tokens only if client_id changed)."""
    existing = load_oauth_store()
    # Allow keeping existing client_secret when editing only client_id or re-saving without secret
    eff_secret = (client_secret or "").strip()
    if not raw_json.strip() and not eff_secret and existing.get("client_secret"):
        eff_secret = str(existing["client_secret"])
    parsed = parse_google_client_credentials(
        raw_json=raw_json,
        client_id=client_id,
        client_secret=eff_secret,
    )
    same_client = existing.get("client_id") == parsed["client_id"]
    new_store: dict[str, Any] = {
        "client_id": parsed["client_id"],
        "client_secret": parsed["client_secret"],
        "client_type": parsed["client_type"],
        "redirect_uris": parsed["redirect_uris"],
        "updated_at": now_iso(),
    }
    if same_client:
        for keep_key in ("access_token", "refresh_token", "expires_at", "account_email", "scopes"):
            if keep_key in existing:
                new_store[keep_key] = existing[keep_key]
    save_oauth_store(new_store)
    reset_auth_pause()
    return new_store


# ---------------------------------------------------------------------------
# Pure stdlib HTTP Transport (mockable in tests)
# ---------------------------------------------------------------------------


def _http_json_request(
    method: str,
    url: str,
    *,
    headers: dict[str, str] | None = None,
    json_body: dict[str, Any] | None = None,
    form_body: dict[str, str] | None = None,
    timeout: float = HTTP_TIMEOUT_SECONDS,
) -> tuple[int, dict[str, Any]]:
    """Perform an HTTP request returning (status_code, parsed_json_dict)."""
    req_headers = {"Accept": "application/json"}
    if headers:
        req_headers.update(headers)

    data_bytes: bytes | None = None
    if json_body is not None:
        data_bytes = json.dumps(json_body, ensure_ascii=False).encode("utf-8")
        req_headers.setdefault("Content-Type", "application/json; charset=utf-8")
    elif form_body is not None:
        data_bytes = urllib.parse.urlencode(form_body).encode("utf-8")
        req_headers.setdefault("Content-Type", "application/x-www-form-urlencoded")

    req = urllib.request.Request(url, data=data_bytes, headers=req_headers, method=method.upper())
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            status = int(getattr(resp, "status", 200))
            raw = resp.read()
            if not raw:
                return status, {}
            try:
                parsed = json.loads(raw.decode("utf-8"))
                return status, parsed if isinstance(parsed, dict) else {"data": parsed}
            except Exception:
                return status, {"raw": raw.decode("utf-8", errors="replace")}
    except urllib.error.HTTPError as exc:
        status = int(exc.code)
        raw = b""
        try:
            raw = exc.read()
        except Exception:
            pass
        parsed: dict[str, Any] = {}
        if raw:
            try:
                dec = json.loads(raw.decode("utf-8"))
                if isinstance(dec, dict):
                    parsed = dec
            except Exception:
                parsed = {"raw": raw.decode("utf-8", errors="replace")}
        return status, parsed
    except urllib.error.URLError as exc:
        raise GoogleAPIError(f"Errore di rete verso Google: {exc.reason}") from exc
    except TimeoutError as exc:
        raise GoogleAPIError("Timeout durante la comunicazione con Google") from exc


def _extract_google_error(status: int, body: dict[str, Any]) -> tuple[str, str, bool]:
    """Extract (code, human_message, is_auth_error) from a Google API/OAuth error body."""
    err_obj = body.get("error")
    code = ""
    msg = ""
    if isinstance(err_obj, dict):
        code = str(err_obj.get("status") or err_obj.get("code") or "")
        msg = str(err_obj.get("message") or "")
        errors_list = err_obj.get("errors")
        if isinstance(errors_list, list) and errors_list and isinstance(errors_list[0], dict):
            reason = str(errors_list[0].get("reason") or "")
            if reason:
                code = reason
    elif isinstance(err_obj, str):
        code = err_obj
        msg = str(body.get("error_description") or err_obj)

    low_code = code.lower()
    low_msg = msg.lower()
    is_auth = (
        status == 401
        or low_code in ("invalid_grant", "unauthorized_client", "invalid_client", "autherror")
        or "invalid credentials" in low_msg
        or "token has been expired or revoked" in low_msg
    )
    if low_code == "invalid_grant":
        return code, "Sessione Google scaduta o revocata: ricollega l'account Google.", True
    if low_code == "accessnotconfigured" or "has not been used in project" in low_msg or "it is disabled" in low_msg:
        return (
            code,
            "API Google non abilitata nel progetto Google Cloud: attiva sia 'Google Calendar API' sia 'Google Tasks API'.",
            False,
        )
    if status == 403 and ("insufficientpermissions" in low_code or "insufficient" in low_msg):
        return (
            code,
            "Permessi Google insufficienti: scollega e ricollega l'account autorizzando Calendario e Tasks.",
            True,
        )
    human = msg or f"Errore API Google (HTTP {status})"
    return code, human, is_auth


# ---------------------------------------------------------------------------
# OAuth 2.0 Authorization, Token Refresh & Revocation
# ---------------------------------------------------------------------------


def build_oauth_start_url(redirect_uri: str) -> dict[str, str]:
    """Generate Google OAuth 2.0 authorization URL with PKCE S256 and CSRF state."""
    store = load_oauth_store()
    client_id = (store.get("client_id") or "").strip()
    if not client_id or not (store.get("client_secret") or "").strip():
        raise ValueError("Configura prima le credenziali OAuth Google (Client ID e Client Secret).")

    state = secrets.token_urlsafe(24)
    code_verifier = secrets.token_urlsafe(48)
    digest = hashlib.sha256(code_verifier.encode("ascii")).digest()
    code_challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")

    now_ts = time.time()
    with _oauth_lock:
        # Prune expired states
        expired = [k for k, v in _pending_oauth_states.items() if v.get("expires_at", 0) <= now_ts]
        for k in expired:
            _pending_oauth_states.pop(k, None)
        if len(_pending_oauth_states) > 50:
            _pending_oauth_states.clear()
        _pending_oauth_states[state] = {
            "code_verifier": code_verifier,
            "redirect_uri": redirect_uri,
            "expires_at": now_ts + OAUTH_STATE_TTL_SECONDS,
        }

    params = {
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": " ".join(GOOGLE_SCOPES),
        "access_type": "offline",
        "prompt": "consent",
        "state": state,
        "code_challenge": code_challenge,
        "code_challenge_method": "S256",
    }
    auth_url = f"{GOOGLE_AUTH_URL}?{urllib.parse.urlencode(params)}"
    return {"auth_url": auth_url, "redirect_uri": redirect_uri, "state": state}


def _refresh_access_token(store: dict[str, Any]) -> dict[str, Any]:
    """Refresh OAuth access_token using stored refresh_token and persist updated store."""
    global _auth_error_paused
    refresh_token = (store.get("refresh_token") or "").strip()
    client_id = (store.get("client_id") or "").strip()
    client_secret = (store.get("client_secret") or "").strip()
    if not refresh_token or not client_id or not client_secret:
        _auth_error_paused = True
        raise GoogleAPIError(
            "Refresh token Google mancante: ricollega l'account Google.",
            status=401,
            code="missing_refresh_token",
            is_auth_error=True,
        )

    status, body = _http_json_request(
        "POST",
        GOOGLE_TOKEN_URL,
        form_body={
            "client_id": client_id,
            "client_secret": client_secret,
            "refresh_token": refresh_token,
            "grant_type": "refresh_token",
        },
    )
    if status >= 400 or not body.get("access_token"):
        code, human, is_auth = _extract_google_error(status, body)
        if is_auth:
            _auth_error_paused = True
        raise GoogleAPIError(human, status=status, code=code, is_auth_error=is_auth)

    expires_in = int(body.get("expires_in") or 3600)
    updated = dict(store)
    updated["access_token"] = str(body["access_token"])
    if body.get("refresh_token"):
        updated["refresh_token"] = str(body["refresh_token"])
    updated["expires_at"] = time.time() + max(60, expires_in)
    updated["updated_at"] = now_iso()
    save_oauth_store(updated)
    return updated


def _get_valid_access_token(force_refresh: bool = False) -> str:
    store = load_oauth_store()
    if not store.get("client_id") or not store.get("client_secret"):
        raise GoogleAPIError("Account Google non configurato.", status=401, is_auth_error=True)
    access_token = (store.get("access_token") or "").strip()
    expires_at = float(store.get("expires_at") or 0.0)
    if not force_refresh and access_token and (expires_at - 60.0) > time.time():
        return access_token
    if store.get("refresh_token"):
        refreshed = _refresh_access_token(store)
        return str(refreshed["access_token"])
    if access_token and not force_refresh:
        return access_token
    raise GoogleAPIError("Sessione Google scaduta: ricollega l'account Google.", status=401, is_auth_error=True)


def google_api_call(
    method: str,
    url: str,
    *,
    params: dict[str, Any] | None = None,
    json_body: dict[str, Any] | None = None,
    allow_404: bool = False,
) -> tuple[int, dict[str, Any]]:
    """Authenticated Google REST API call with automatic token refresh and transient backoff."""
    full_url = url
    if params:
        clean_params = {k: v for k, v in params.items() if v is not None and v != ""}
        if clean_params:
            sep = "&" if "?" in full_url else "?"
            full_url = f"{full_url}{sep}{urllib.parse.urlencode(clean_params, doseq=True)}"

    refreshed_once = False
    for attempt in range(3):
        token = _get_valid_access_token(force_refresh=refreshed_once)
        status, body = _http_json_request(
            method,
            full_url,
            headers={"Authorization": f"Bearer {token}"},
            json_body=json_body,
        )
        if status == 401 and not refreshed_once:
            refreshed_once = True
            continue
        if status in (429, 503) and attempt < 2:
            time.sleep(0.5 * (attempt + 1))
            continue
        if allow_404 and status in (404, 410):
            return status, body
        if status >= 400:
            code, human, is_auth = _extract_google_error(status, body)
            if is_auth:
                global _auth_error_paused
                _auth_error_paused = True
            raise GoogleAPIError(human, status=status, code=code, is_auth_error=is_auth)
        return status, body

    raise GoogleAPIError("Troppe richieste verso Google: riprova tra qualche istante.", status=429)


def complete_oauth_callback(code: str, state: str) -> dict[str, Any]:
    """Exchange OAuth authorization code for tokens, discover email/timezone, and ensure defaults."""
    now_ts = time.time()
    with _oauth_lock:
        pending = _pending_oauth_states.pop(state, None)
    if not pending or pending.get("expires_at", 0) <= now_ts:
        raise ValueError("Stato OAuth non valido o scaduto: riprova a cliccare 'Connetti con Google'.")

    store = load_oauth_store()
    client_id = (store.get("client_id") or "").strip()
    client_secret = (store.get("client_secret") or "").strip()
    if not client_id or not client_secret:
        raise ValueError("Credenziali OAuth Google mancanti.")

    status, body = _http_json_request(
        "POST",
        GOOGLE_TOKEN_URL,
        form_body={
            "code": code,
            "client_id": client_id,
            "client_secret": client_secret,
            "redirect_uri": pending["redirect_uri"],
            "grant_type": "authorization_code",
            "code_verifier": pending["code_verifier"],
        },
    )
    if status >= 400 or not body.get("access_token"):
        _, human, _ = _extract_google_error(status, body)
        raise ValueError(f"Scambio token Google fallito: {human}")

    granted_scopes = str(body.get("scope") or "").split()
    if granted_scopes:
        granted_set = set(granted_scopes)
        missing_labels: list[str] = []
        if "https://www.googleapis.com/auth/calendar" not in granted_set:
            missing_labels.append("Google Calendar")
        if "https://www.googleapis.com/auth/tasks" not in granted_set:
            missing_labels.append("Google Tasks")
        if missing_labels:
            missing_str = " e ".join(missing_labels)
            raise ValueError(
                f"Permessi mancanti nell'autorizzazione Google: {missing_str}. "
                "Riprova a collegare l'account assicurandoti di selezionare tutte le caselle dei permessi "
                "(Google Calendar e Google Tasks) nella schermata di consenso Google."
            )

    expires_in = int(body.get("expires_in") or 3600)
    updated = dict(store)
    updated["access_token"] = str(body["access_token"])
    if body.get("refresh_token"):
        updated["refresh_token"] = str(body["refresh_token"])
    updated["expires_at"] = time.time() + max(60, expires_in)
    updated["scopes"] = granted_scopes or list(GOOGLE_SCOPES)
    updated["connected_at"] = now_iso()
    updated["updated_at"] = now_iso()
    save_oauth_store(updated)
    reset_auth_pause()

    # Fetch primary calendar metadata to learn account email & timezone (only needs calendar scope)
    email = ""
    primary_tz = ""
    try:
        _, prim = google_api_call("GET", f"{GCAL_API_BASE}/calendars/primary")
        email = str(prim.get("id") or "")
        primary_tz = str(prim.get("timeZone") or "")
    except Exception as exc:
        logger.warning(f"[google-sync] Lettura calendario primario fallita: {exc}")

    if email:
        updated["account_email"] = email
        save_oauth_store(updated)

    settings_changed = False
    with get_db() as conn:
        if primary_tz and not get_setting(conn, "gcal_timezone", "").strip():
            set_setting(conn, "gcal_timezone", detect_local_timezone(primary_tz))
            settings_changed = True
        set_setting(conn, "google_local_last_error", "")

    # Ensure default calendar & tasklist exist (reusing IDs already synced from teo-srv if valid)
    try:
        ensure_target_calendar()
        ensure_target_tasklist()
        settings_changed = True
    except Exception as exc:
        logger.warning(f"[google-sync] Inizializzazione calendario/lista Google: {exc}")

    if settings_changed:
        sync_client.schedule_push()

    return {
        "connected": True,
        "account_email": email,
        "timezone": primary_tz,
    }


def disconnect_google(*, clear_credentials: bool = False) -> dict[str, Any]:
    """Revoke Google token (best-effort) and clear local OAuth tokens."""
    store = load_oauth_store()
    tok = (store.get("refresh_token") or store.get("access_token") or "").strip()
    if tok:
        try:
            _http_json_request("POST", GOOGLE_REVOKE_URL, form_body={"token": tok}, timeout=8.0)
        except Exception:
            pass

    if clear_credentials:
        delete_oauth_store()
    elif store:
        cleaned = {
            "client_id": store.get("client_id", ""),
            "client_secret": store.get("client_secret", ""),
            "client_type": store.get("client_type", "manual"),
            "redirect_uris": store.get("redirect_uris", []),
            "updated_at": now_iso(),
        }
        save_oauth_store(cleaned)

    with get_db() as conn:
        set_setting(conn, "google_local_last_error", "")
    reset_auth_pause()
    return {"disconnected": True, "credentials_cleared": clear_credentials}


# ---------------------------------------------------------------------------
# Google Calendars & Task Lists Management
# ---------------------------------------------------------------------------


def list_google_calendars() -> list[dict[str, Any]]:
    """Return writable Google Calendars for the connected account."""
    items: list[dict[str, Any]] = []
    page_token: str | None = None
    for _ in range(10):
        _, body = google_api_call(
            "GET",
            f"{GCAL_API_BASE}/users/me/calendarList",
            params={"minAccessRole": "writer", "pageToken": page_token},
        )
        for c in body.get("items") or []:
            items.append(
                {
                    "id": str(c.get("id") or ""),
                    "summary": str(c.get("summaryOverride") or c.get("summary") or c.get("id") or ""),
                    "primary": bool(c.get("primary")),
                    "timeZone": str(c.get("timeZone") or ""),
                    "backgroundColor": str(c.get("backgroundColor") or ""),
                }
            )
        page_token = body.get("nextPageToken")
        if not page_token:
            break
    items.sort(key=lambda x: (not x["primary"], x["summary"].lower()))
    return items


def list_google_tasklists() -> list[dict[str, Any]]:
    """Return all Google Task Lists for the connected account."""
    items: list[dict[str, Any]] = []
    page_token: str | None = None
    for _ in range(10):
        _, body = google_api_call(
            "GET",
            f"{GTASKS_API_BASE}/users/@me/lists",
            params={"maxResults": 100, "pageToken": page_token},
        )
        for tl in body.get("items") or []:
            items.append(
                {
                    "id": str(tl.get("id") or ""),
                    "title": str(tl.get("title") or "Attività"),
                    "updated": str(tl.get("updated") or ""),
                }
            )
        page_token = body.get("nextPageToken")
        if not page_token:
            break
    return items


def ensure_target_calendar(force_create: bool = False) -> tuple[str, str]:
    """Ensure Teo has a valid Google Calendar ID (reusing existing/synced one, else finding or creating dedicated)."""
    with get_db() as conn:
        cur_id = get_setting(conn, "gcal_calendar_id", "").strip()
        cur_name = get_setting(conn, "gcal_calendar_name", "").strip()
        tz = detect_local_timezone(get_setting(conn, "gcal_timezone", ""))

    if cur_id and not force_create:
        status, body = google_api_call(
            "GET",
            f"{GCAL_API_BASE}/calendars/{urllib.parse.quote(cur_id, safe='')}",
            allow_404=True,
        )
        if status < 400 and body.get("id"):
            name = str(body.get("summary") or cur_name or DEFAULT_CALENDAR_SUMMARY)
            if name != cur_name:
                with get_db() as conn:
                    set_setting(conn, "gcal_calendar_name", name)
            return str(body["id"]), name

    if not force_create:
        # Check if a dedicated Teo calendar already exists (avoids duplicates on fresh PC before Teo sync)
        for c in list_google_calendars():
            if c["summary"].strip().lower() == DEFAULT_CALENDAR_SUMMARY.lower():
                with get_db() as conn:
                    set_setting(conn, "gcal_calendar_id", c["id"])
                    set_setting(conn, "gcal_calendar_name", c["summary"])
                return c["id"], c["summary"]

    _, created = google_api_call(
        "POST",
        f"{GCAL_API_BASE}/calendars",
        json_body={
            "summary": DEFAULT_CALENDAR_SUMMARY,
            "description": DEFAULT_CALENDAR_DESCRIPTION,
            "timeZone": tz,
        },
    )
    cal_id = str(created["id"])
    cal_name = str(created.get("summary") or DEFAULT_CALENDAR_SUMMARY)
    with get_db() as conn:
        set_setting(conn, "gcal_calendar_id", cal_id)
        set_setting(conn, "gcal_calendar_name", cal_name)
    return cal_id, cal_name


def ensure_target_tasklist(force_create: bool = False) -> tuple[str, str]:
    """Ensure Teo has a valid Google Task List ID (reusing existing/synced one, else finding or creating dedicated)."""
    with get_db() as conn:
        cur_id = get_setting(conn, "gcal_tasklist_id", "").strip()
        cur_name = get_setting(conn, "gcal_tasklist_name", "").strip()

    if cur_id and not force_create:
        status, body = google_api_call(
            "GET",
            f"{GTASKS_API_BASE}/users/@me/lists/{urllib.parse.quote(cur_id, safe='')}",
            allow_404=True,
        )
        if status < 400 and body.get("id"):
            title = str(body.get("title") or cur_name or DEFAULT_TASKLIST_TITLE)
            if title != cur_name:
                with get_db() as conn:
                    set_setting(conn, "gcal_tasklist_name", title)
            return str(body["id"]), title

    if not force_create:
        for tl in list_google_tasklists():
            if tl["title"].strip().lower() == DEFAULT_TASKLIST_TITLE.lower():
                with get_db() as conn:
                    set_setting(conn, "gcal_tasklist_id", tl["id"])
                    set_setting(conn, "gcal_tasklist_name", tl["title"])
                return tl["id"], tl["title"]

    _, created = google_api_call(
        "POST",
        f"{GTASKS_API_BASE}/users/@me/lists",
        json_body={"title": DEFAULT_TASKLIST_TITLE},
    )
    tl_id = str(created["id"])
    tl_title = str(created.get("title") or DEFAULT_TASKLIST_TITLE)
    with get_db() as conn:
        set_setting(conn, "gcal_tasklist_id", tl_id)
        set_setting(conn, "gcal_tasklist_name", tl_title)
    return tl_id, tl_title


# ---------------------------------------------------------------------------
# Event & Task Payload Builders
# ---------------------------------------------------------------------------


def _build_rule_calendar_event(
    sem: dict[str, Any],
    rule: dict[str, Any],
    course_name: str,
    break_dates: set[str],
    skipped_dates: set[str],
    tz_name: str,
) -> dict[str, Any] | None:
    """Build a native recurring Google Calendar event (`RRULE` + `EXDATE`) for a semester schedule rule."""
    sem_start = planner_service.parse_iso_date(sem["start_date"])
    sem_end = planner_service.parse_iso_date(sem["end_date"])
    target_wd = int(rule["weekday"])
    offset = (target_wd - sem_start.weekday()) % 7
    first_cand = sem_start + timedelta(days=offset)

    valid_dates: list[date] = []
    cur = first_cand
    while cur <= sem_end:
        iso = cur.isoformat()
        if iso not in break_dates and iso not in skipped_dates:
            valid_dates.append(cur)
        cur += timedelta(days=7)

    if not valid_dates:
        return None

    first_d = valid_dates[0]
    last_d = valid_dates[-1]
    valid_set = set(valid_dates)

    excluded_between: list[date] = []
    cur = first_d
    while cur <= last_d:
        if cur not in valid_set:
            excluded_between.append(cur)
        cur += timedelta(days=7)

    lt = (rule.get("lesson_type") or "lezione").capitalize()
    summary = f"{course_name} ({lt})"
    desc_lines = [f"Semestre: {sem['name']}"]
    if rule.get("notes"):
        desc_lines.append(rule["notes"])

    link_id = f"schedule_rule:{rule['id']}:calendar_event"
    body: dict[str, Any] = {
        "summary": summary,
        "location": rule.get("location") or "",
        "description": "\n".join(desc_lines),
        "start": {
            "dateTime": _to_rfc3339_local(first_d.isoformat(), rule["start_time"], tz_name),
            "timeZone": tz_name,
        },
        "end": {
            "dateTime": _to_rfc3339_local(first_d.isoformat(), rule["end_time"], tz_name),
            "timeZone": tz_name,
        },
        "colorId": _course_google_color_id(rule.get("course_id"), course_name),
        "extendedProperties": {
            "private": {
                "teo_source": "teo",
                "teo_link_id": link_id,
                "teo_entity_type": "schedule_rule",
                "teo_entity_id": str(rule["id"]),
            }
        },
    }

    if len(valid_dates) > 1:
        span_weeks = ((last_d - first_d).days // 7) + 1
        recurrence = [f"RRULE:FREQ=WEEKLY;COUNT={span_weeks}"]
        if excluded_between:
            hhmm_compact = rule["start_time"].replace(":", "") + "00"
            ex_vals = ",".join(f"{d.strftime('%Y%m%d')}T{hhmm_compact}" for d in excluded_between)
            recurrence.append(f"EXDATE;TZID={tz_name}:{ex_vals}")
        body["recurrence"] = recurrence

    return body


def _build_exception_calendar_event(
    sem: dict[str, Any],
    exc: dict[str, Any],
    base_rule: dict[str, Any] | None,
    course_name: str,
    tz_name: str,
) -> dict[str, Any] | None:
    """Build a single Google Calendar event for a `move` or `extra` schedule exception."""
    action = exc.get("action") or "skip"
    if action == "move":
        ev_date = (exc.get("new_date") or "").strip()
        tag = "Spostata"
    elif action == "extra":
        ev_date = (exc.get("exception_date") or "").strip()
        tag = "Extra"
    else:
        return None
    if not ev_date:
        return None

    st = exc.get("start_time") or (base_rule["start_time"] if base_rule else "09:00")
    et = exc.get("end_time") or (base_rule["end_time"] if base_rule else "11:00")
    lt = (exc.get("lesson_type") or (base_rule.get("lesson_type") if base_rule else "lezione") or "lezione").capitalize()
    loc = exc.get("location") or (base_rule.get("location") if base_rule else "") or ""
    notes = exc.get("notes") or (f"Spostata dal {exc['exception_date']}" if action == "move" else "Recupero / Lezione extra")

    link_id = f"schedule_exc:{exc['id']}:calendar_event"
    eff_cid = exc.get("course_id") or (base_rule.get("course_id") if base_rule else None)
    return {
        "summary": f"{course_name} ({lt} · {tag})",
        "location": loc,
        "description": f"Semestre: {sem['name']}\n{notes}",
        "start": {"dateTime": _to_rfc3339_local(ev_date, st, tz_name), "timeZone": tz_name},
        "end": {"dateTime": _to_rfc3339_local(ev_date, et, tz_name), "timeZone": tz_name},
        "colorId": _course_google_color_id(eff_cid, course_name),
        "extendedProperties": {
            "private": {
                "teo_source": "teo",
                "teo_link_id": link_id,
                "teo_entity_type": "schedule_exc",
                "teo_entity_id": str(exc["id"]),
            }
        },
    }


def _build_exam_calendar_event(
    ex: dict[str, Any],
    tz_name: str,
) -> dict[str, Any]:
    """Build a Google Calendar event for a `calendar_exams` row."""
    tag = ex["exam_type_label"].upper()
    prefix = "✓ " if ex.get("status") == "superato" else ""
    summary = f"{prefix}[{tag}] {ex['course_name']} — {ex['title']}"

    if ex.get("start_time"):
        st = ex["start_time"]
        et = ex.get("end_time") or ""
        start_obj = {"dateTime": _to_rfc3339_local(ex["exam_date"], st, tz_name), "timeZone": tz_name}
        if et:
            end_obj = {"dateTime": _to_rfc3339_local(ex["exam_date"], et, tz_name), "timeZone": tz_name}
        else:
            end_obj = {
                "dateTime": _end_rfc3339_from_duration(ex["exam_date"], st, 120, tz_name),
                "timeZone": tz_name,
            }
    else:
        d_start = planner_service.parse_iso_date(ex["exam_date"])
        d_end = d_start + timedelta(days=1)
        start_obj = {"date": d_start.isoformat()}
        end_obj = {"date": d_end.isoformat()}

    desc_lines = [
        f"Prova: {ex['exam_type_label']}",
        f"Priorità: {ex.get('priority', 'alta')}",
        f"Stato: {ex.get('status', 'pianificato')}",
    ]
    if ex.get("notes"):
        desc_lines.append("")
        desc_lines.append(ex["notes"])

    link_id = f"exam:{ex['id']}:calendar_event"
    event: dict[str, Any] = {
        "summary": summary,
        "location": ex.get("location") or "",
        "description": "\n".join(desc_lines),
        "start": start_obj,
        "end": end_obj,
        "colorId": _EXAM_COLOR_IDS.get(ex.get("exam_type") or "scritto", "11"),
        "extendedProperties": {
            "private": {
                "teo_source": "teo",
                "teo_link_id": link_id,
                "teo_entity_type": "exam",
                "teo_entity_id": str(ex["id"]),
            }
        },
    }
    if ex.get("status") == "pianificato":
        event["reminders"] = {
            "useDefault": False,
            "overrides": [
                {"method": "popup", "minutes": 1440},
                {"method": "popup", "minutes": 120},
            ],
        }
    return event


def _render_goal_task_title(g: dict[str, Any]) -> str:
    parts: list[str] = []
    if g.get("granularity") == "weekly":
        parts.append("[Settimana]")
    if g.get("course_name"):
        parts.append(f"[{g['course_name']}]")
    prefix = (" ".join(parts) + " ") if parts else ""
    return f"{prefix}{g['title']}".strip()


def _strip_goal_title_prefixes(remote_title: str, g: dict[str, Any]) -> str:
    """Strip Teo-generated `[Settimana]` / `[Course]` prefixes when pulling edited titles from Google."""
    t = (remote_title or "").strip()
    if g.get("granularity") == "weekly" and t.startswith("[Settimana]"):
        t = t[len("[Settimana]"):].strip()
    cname = (g.get("course_name") or "").strip()
    if cname:
        cprefix = f"[{cname}]"
        if t.startswith(cprefix):
            t = t[len(cprefix):].strip()
    return t or (g.get("title") or "").strip()


def _render_goal_task_notes(g: dict[str, Any]) -> str:
    meta_parts: list[str] = []
    focus_lbl = planner_service.PREP_FOCUS_LABELS.get(g.get("prep_focus") or "generale", "Generale")
    meta_parts.append(f"Focus: {focus_lbl}")
    if g.get("course_name"):
        meta_parts.append(f"Corso: {g['course_name']}")
    if g.get("granularity") == "weekly" and g.get("week_start"):
        meta_parts.append(f"Settimana dal {g['week_start']}")
    if g.get("start_time"):
        dur_txt = f" ({g['estimated_minutes']} min)" if g.get("estimated_minutes") else ""
        meta_parts.append(f"Orario: {g['start_time']}{dur_txt}")
    elif g.get("estimated_minutes"):
        meta_parts.append(f"Durata stimata: {g['estimated_minutes']} min")
    if g.get("exam_summary"):
        ex = g["exam_summary"]
        meta_parts.append(f"Esame: {ex['title']} ({ex['exam_date']})")
    if g.get("status") == "skipped":
        meta_parts.append("Stato Teo: saltato")

    footer = " · ".join(meta_parts) + f"\n[teo-goal:{g['id']}]"
    desc = (g.get("description") or "").strip()
    if desc:
        return f"{desc}{_TEO_NOTES_DIVIDER}{footer}"
    return footer


def _extract_user_description_from_task_notes(notes: str) -> str:
    """Remove Teo metadata footer when pulling edited task notes back into `study_goals.description`."""
    raw = (notes or "").replace("\r\n", "\n")
    if _TEO_NOTES_DIVIDER in raw:
        return raw.split(_TEO_NOTES_DIVIDER, 1)[0].strip()
    cleaned = _TEO_GOAL_MARKER_RE.sub("", raw).strip()
    # If the entire note was only the generated footer line (starts with "Focus: "), treat description as empty
    if cleaned.startswith("Focus: ") and "\n" not in cleaned:
        return ""
    return cleaned


def _build_goal_google_task(g: dict[str, Any]) -> dict[str, Any]:
    """Build a Google Tasks v1 resource for a `study_goals` row (daily or weekly)."""
    due_date = ""
    if g.get("granularity") == "daily" and g.get("target_date"):
        due_date = g["target_date"]
    elif g.get("granularity") == "weekly" and g.get("week_start"):
        due_date = _sunday_of_week(g["week_start"])

    is_done = g.get("status") in ("done", "skipped")
    body: dict[str, Any] = {
        "title": _render_goal_task_title(g),
        "notes": _render_goal_task_notes(g),
        "status": "completed" if is_done else "needsAction",
    }
    if due_date:
        body["due"] = f"{due_date}T00:00:00.000Z"
    else:
        body["due"] = None
    if not is_done:
        body["completed"] = None
    return body


def _build_goal_calendar_event(g: dict[str, Any], tz_name: str) -> dict[str, Any] | None:
    """Build a Google Calendar time-block (or all-day) event for a daily `study_goals` row."""
    if g.get("granularity") != "daily" or not g.get("target_date") or g.get("status") == "skipped":
        return None
    focus_lbl = planner_service.PREP_FOCUS_LABELS.get(g.get("prep_focus") or "generale", "Studio").upper()
    done_prefix = "✓ " if g.get("status") == "done" else ""
    course_part = f"{g['course_name']}: " if g.get("course_name") else ""
    summary = f"{done_prefix}[{focus_lbl}] {course_part}{g['title']}"

    if g.get("start_time"):
        dur = int(g.get("estimated_minutes") or 60)
        start_obj = {"dateTime": _to_rfc3339_local(g["target_date"], g["start_time"], tz_name), "timeZone": tz_name}
        end_obj = {
            "dateTime": _end_rfc3339_from_duration(g["target_date"], g["start_time"], dur, tz_name),
            "timeZone": tz_name,
        }
    else:
        d_start = planner_service.parse_iso_date(g["target_date"])
        d_end = d_start + timedelta(days=1)
        start_obj = {"date": d_start.isoformat()}
        end_obj = {"date": d_end.isoformat()}

    link_id = f"goal:{g['id']}:calendar_event"
    return {
        "summary": summary,
        "description": (g.get("description") or "").strip(),
        "start": start_obj,
        "end": end_obj,
        "colorId": _GOAL_EVENT_COLOR_ID,
        "extendedProperties": {
            "private": {
                "teo_source": "teo",
                "teo_link_id": link_id,
                "teo_entity_type": "goal",
                "teo_entity_id": str(g["id"]),
            }
        },
    }


def _parse_google_event_schedule(ev: dict[str, Any], tz_name: str) -> tuple[str, str, str, int | None]:
    """Extract (date_iso, start_hhmm, end_hhmm, duration_minutes) from a Google Calendar event."""
    start = ev.get("start") or {}
    end = ev.get("end") or {}
    tz = _safe_zoneinfo(tz_name)
    if start.get("dateTime"):
        s_dt = datetime.fromisoformat(str(start["dateTime"]).replace("Z", "+00:00")).astimezone(tz)
        e_raw = end.get("dateTime")
        if e_raw:
            e_dt = datetime.fromisoformat(str(e_raw).replace("Z", "+00:00")).astimezone(tz)
            dur = max(5, int(round((e_dt - s_dt).total_seconds() / 60.0)))
            end_hhmm = e_dt.strftime("%H:%M") if e_dt.date() == s_dt.date() else ""
        else:
            dur = None
            end_hhmm = ""
        return s_dt.date().isoformat(), s_dt.strftime("%H:%M"), end_hhmm, dur
    if start.get("date"):
        return str(start["date"])[:10], "", "", None
    return "", "", "", None


# ---------------------------------------------------------------------------
# Remote Fetching Helpers (Paginated)
# ---------------------------------------------------------------------------


def _fetch_teo_calendar_events(calendar_id: str) -> tuple[dict[str, dict[str, Any]], dict[str, dict[str, Any]]]:
    """Fetch all Teo-managed events from `calendar_id` (including cancelled) indexed by event_id & teo_link_id."""
    by_id: dict[str, dict[str, Any]] = {}
    by_link: dict[str, dict[str, Any]] = {}
    cal_q = urllib.parse.quote(calendar_id, safe="")
    page_token: str | None = None
    for _ in range(30):
        _, body = google_api_call(
            "GET",
            f"{GCAL_API_BASE}/calendars/{cal_q}/events",
            params={
                "privateExtendedProperty": "teo_source=teo",
                "showDeleted": "true",
                "maxResults": 250,
                "pageToken": page_token,
            },
        )
        for ev in body.get("items") or []:
            eid = str(ev.get("id") or "")
            if not eid:
                continue
            by_id[eid] = ev
            priv = ((ev.get("extendedProperties") or {}).get("private") or {})
            lid = str(priv.get("teo_link_id") or "")
            if lid and ev.get("status") != "cancelled":
                by_link[lid] = ev
        page_token = body.get("nextPageToken")
        if not page_token:
            break
    return by_id, by_link


def _fetch_google_tasks(tasklist_id: str) -> tuple[dict[str, dict[str, Any]], dict[str, dict[str, Any]]]:
    """Fetch all tasks in `tasklist_id` (including completed, hidden, deleted) indexed by task_id & goal_id."""
    by_id: dict[str, dict[str, Any]] = {}
    by_goal_id: dict[str, dict[str, Any]] = {}
    tl_q = urllib.parse.quote(tasklist_id, safe="")
    page_token: str | None = None
    for _ in range(30):
        _, body = google_api_call(
            "GET",
            f"{GTASKS_API_BASE}/lists/{tl_q}/tasks",
            params={
                "showCompleted": "true",
                "showHidden": "true",
                "showDeleted": "true",
                "maxResults": 100,
                "pageToken": page_token,
            },
        )
        for t in body.get("items") or []:
            tid = str(t.get("id") or "")
            if not tid:
                continue
            by_id[tid] = t
            if not t.get("deleted"):
                m = _TEO_GOAL_MARKER_RE.search(str(t.get("notes") or ""))
                if m:
                    by_goal_id[m.group(1)] = t
        page_token = body.get("nextPageToken")
        if not page_token:
            break
    return by_id, by_goal_id


# ---------------------------------------------------------------------------
# Link Persistence Helpers
# ---------------------------------------------------------------------------


def _upsert_link(
    conn,
    *,
    link_id: str,
    entity_type: str,
    entity_id: str,
    target_kind: str,
    google_container_id: str,
    google_item_id: str,
    last_pushed_hash: str,
    last_remote_updated: str,
    status: str = "active",
    ts: str | None = None,
) -> None:
    stamp = ts or now_iso()
    conn.execute(
        """INSERT INTO google_sync_links
           (id, entity_type, entity_id, target_kind, google_container_id, google_item_id,
            last_pushed_hash, last_remote_updated, status, updated_at)
           VALUES (?,?,?,?,?,?,?,?,?,?)
           ON CONFLICT(id) DO UPDATE SET
               entity_type=excluded.entity_type,
               entity_id=excluded.entity_id,
               target_kind=excluded.target_kind,
               google_container_id=excluded.google_container_id,
               google_item_id=excluded.google_item_id,
               last_pushed_hash=excluded.last_pushed_hash,
               last_remote_updated=excluded.last_remote_updated,
               status=excluded.status,
               updated_at=excluded.updated_at""",
        (
            link_id,
            entity_type,
            entity_id,
            target_kind,
            google_container_id,
            google_item_id,
            last_pushed_hash,
            last_remote_updated,
            status,
            stamp,
        ),
    )


# ---------------------------------------------------------------------------
# Main Bidirectional Sync Engine
# ---------------------------------------------------------------------------


def sync_with_google(
    direction: str = "both",
    include_teo_pull: bool = False,
) -> dict[str, Any]:
    """Synchronize Teo calendar (lessons, exams, time-blocks) & tasks (study_goals) with Google.

    Phase 1 (Pull): apply bidirectional changes from Google Tasks (and optionally Calendar) into SQLite.
    Phase 2 (Push): upsert new/changed Teo entities to Google and delete remotely removed ones.
    """
    global _sync_in_progress, _last_sync_result

    if direction not in ("both", "push", "pull"):
        return {"ok": False, "error": "Direzione sync non valida (both | push | pull)"}

    if not is_google_connected():
        return {"ok": False, "error": "Account Google non collegato", "auth_error": True}

    if not _sync_exec_lock.acquire(blocking=False):
        return {"ok": False, "error": "Sincronizzazione Google già in corso", "busy": True}

    _sync_in_progress = True
    stats: dict[str, int] = {
        "events_created": 0,
        "events_updated": 0,
        "events_deleted": 0,
        "tasks_created": 0,
        "tasks_updated": 0,
        "tasks_deleted": 0,
        "pulled_tasks_updated": 0,
        "pulled_tasks_created": 0,
        "pulled_tasks_deleted": 0,
        "pulled_exams_updated": 0,
    }
    local_db_dirty = False

    try:
        with get_db() as conn:
            cfg = get_all_settings(conn)

        sync_lessons = cfg.get("gcal_sync_lessons", "true").lower() == "true"
        sync_exams = cfg.get("gcal_sync_exams", "true").lower() == "true"
        sync_goals_tasks = cfg.get("gcal_sync_goals_tasks", "true").lower() == "true"
        goals_cal_mode = (cfg.get("gcal_sync_goals_calendar", "timed") or "timed").strip().lower()
        if goals_cal_mode not in ("timed", "all", "off"):
            goals_cal_mode = "timed"
        bidir_tasks = cfg.get("gcal_bidir_tasks", "true").lower() == "true"
        import_new_tasks = cfg.get("gcal_import_new_tasks", "true").lower() == "true"
        bidir_exams = cfg.get("gcal_bidir_exams", "false").lower() == "true"
        tz_name = detect_local_timezone(cfg.get("gcal_timezone", ""))

        need_calendar = sync_lessons or sync_exams or goals_cal_mode != "off"
        calendar_id = (cfg.get("gcal_calendar_id") or "").strip()
        tasklist_id = (cfg.get("gcal_tasklist_id") or "").strip()

        if need_calendar or calendar_id:
            old_cal = calendar_id
            calendar_id, _ = ensure_target_calendar()
            if calendar_id != old_cal:
                local_db_dirty = True

        if sync_goals_tasks or tasklist_id:
            old_tl = tasklist_id
            tasklist_id, _ = ensure_target_tasklist()
            if tasklist_id != old_tl:
                local_db_dirty = True

        # Fetch current remote snapshots (only 2-3 paginated GETs)
        remote_events_by_id: dict[str, dict[str, Any]] = {}
        remote_events_by_link: dict[str, dict[str, Any]] = {}
        if calendar_id:
            remote_events_by_id, remote_events_by_link = _fetch_teo_calendar_events(calendar_id)

        remote_tasks_by_id: dict[str, dict[str, Any]] = {}
        remote_tasks_by_goal: dict[str, dict[str, Any]] = {}
        if tasklist_id:
            remote_tasks_by_id, remote_tasks_by_goal = _fetch_google_tasks(tasklist_id)

        # Load current local links and entities
        with get_db() as conn:
            links_by_id = {
                r["id"]: dict(r)
                for r in conn.execute("SELECT * FROM google_sync_links").fetchall()
            }
            courses_map = {r["id"]: r["name"] for r in conn.execute("SELECT id, name FROM courses").fetchall()}
            exams_rows = {
                r["id"]: planner_service.serialize_exam(r, courses_map)
                for r in conn.execute("SELECT * FROM calendar_exams").fetchall()
            }
            goals_rows = {
                r["id"]: planner_service.serialize_goal(r, courses_map, exams_rows)
                for r in conn.execute("SELECT * FROM study_goals").fetchall()
            }

        # -------------------------------------------------------------------
        # PHASE 1: PULL FROM GOOGLE -> TEO (Bidirectional Tasks & Exams)
        # -------------------------------------------------------------------
        if direction in ("pull", "both"):
            with get_db() as conn:
                # 1a. Pull Google Tasks updates into `study_goals` (daily goals only)
                if sync_goals_tasks and bidir_tasks and tasklist_id:
                    linked_remote_task_ids: set[str] = set()
                    for gid, goal in list(goals_rows.items()):
                        if goal.get("granularity") != "daily":
                            continue
                        link_id = f"goal:{gid}:task"
                        link = links_by_id.get(link_id)
                        remote_task = None
                        if link and link.get("status") == "active" and link.get("google_container_id") == tasklist_id:
                            remote_task = remote_tasks_by_id.get(link.get("google_item_id") or "")
                        if remote_task is None and gid in remote_tasks_by_goal:
                            remote_task = remote_tasks_by_goal[gid]
                            # Re-attach discovered link to prevent duplicate push
                            ts_now = now_iso()
                            _upsert_link(
                                conn,
                                link_id=link_id,
                                entity_type="goal",
                                entity_id=gid,
                                target_kind="task",
                                google_container_id=tasklist_id,
                                google_item_id=str(remote_task["id"]),
                                last_pushed_hash=link.get("last_pushed_hash", "") if link else "",
                                last_remote_updated=link.get("last_remote_updated", "") if link else "",
                                status="active",
                                ts=ts_now,
                            )
                            links_by_id[link_id] = dict(
                                conn.execute("SELECT * FROM google_sync_links WHERE id = ?", (link_id,)).fetchone()
                            )
                            link = links_by_id[link_id]
                            local_db_dirty = True

                        if not link or link.get("status") != "active" or link.get("google_container_id") != tasklist_id:
                            continue

                        if remote_task:
                            linked_remote_task_ids.add(str(remote_task["id"]))

                        local_task_payload = _build_goal_google_task(goal)
                        local_hash = _payload_hash(local_task_payload)
                        local_changed = bool(link.get("last_pushed_hash")) and (local_hash != link.get("last_pushed_hash"))

                        if remote_task and remote_task.get("deleted"):
                            if not local_changed:
                                ts_now = now_iso()
                                record_deletion(conn, "study_goals", gid, ts_now)
                                conn.execute("DELETE FROM study_goals WHERE id = ?", (gid,))
                                _upsert_link(
                                    conn,
                                    link_id=link_id,
                                    entity_type="goal",
                                    entity_id=gid,
                                    target_kind="task",
                                    google_container_id=tasklist_id,
                                    google_item_id="",
                                    last_pushed_hash="",
                                    last_remote_updated="",
                                    status="deleted",
                                    ts=ts_now,
                                )
                                goals_rows.pop(gid, None)
                                stats["pulled_tasks_deleted"] += 1
                                local_db_dirty = True
                            continue

                        if not remote_task:
                            continue

                        remote_updated = _normalize_iso_utc(str(remote_task.get("updated") or ""))
                        prev_remote_updated = _normalize_iso_utc(str(link.get("last_remote_updated") or ""))
                        if not remote_updated or remote_updated == prev_remote_updated:
                            continue

                        local_updated = _normalize_iso_utc(str(goal.get("updated_at") or ""))
                        if local_changed and local_updated and local_updated >= remote_updated:
                            # Local edit is newer -> let Phase 2 push local version
                            continue

                        # Remote changed and wins -> apply to local study_goal
                        new_status = goal["status"]
                        r_status = str(remote_task.get("status") or "needsAction")
                        if r_status == "completed":
                            if goal["status"] != "skipped":
                                new_status = "done"
                        elif r_status == "needsAction":
                            new_status = "todo"

                        new_title = goal["title"]
                        r_title = str(remote_task.get("title") or "").strip()
                        if r_title and r_title != local_task_payload["title"]:
                            new_title = _strip_goal_title_prefixes(r_title, goal)

                        new_desc = goal.get("description") or ""
                        r_notes = str(remote_task.get("notes") or "")
                        if r_notes != (local_task_payload.get("notes") or ""):
                            new_desc = _extract_user_description_from_task_notes(r_notes)

                        new_target_date = goal.get("target_date") or ""
                        new_week_start = goal.get("week_start") or ""
                        r_due = str(remote_task.get("due") or "")[:10]
                        if r_due and re.match(r"^\d{4}-\d{2}-\d{2}$", r_due):
                            if goal["granularity"] == "daily" and r_due != new_target_date:
                                new_target_date = r_due
                                new_week_start = planner_service.monday_of_week(
                                    planner_service.parse_iso_date(r_due)
                                )
                            elif goal["granularity"] == "weekly":
                                cand_ws = planner_service.monday_of_week(
                                    planner_service.parse_iso_date(r_due)
                                )
                                if cand_ws != new_week_start:
                                    new_week_start = cand_ws

                        changed_fields = (
                            new_status != goal["status"]
                            or new_title != goal["title"]
                            or new_desc != (goal.get("description") or "")
                            or new_target_date != (goal.get("target_date") or "")
                            or new_week_start != (goal.get("week_start") or "")
                        )
                        ts_now = now_iso()
                        if changed_fields:
                            conn.execute(
                                """UPDATE study_goals
                                   SET title=?, description=?, status=?, target_date=?, week_start=?, updated_at=?
                                   WHERE id=?""",
                                (new_title, new_desc, new_status, new_target_date, new_week_start, ts_now, gid),
                            )
                            goal["title"] = new_title
                            goal["description"] = new_desc
                            goal["status"] = new_status
                            goal["target_date"] = new_target_date
                            goal["week_start"] = new_week_start
                            goal["updated_at"] = ts_now
                            stats["pulled_tasks_updated"] += 1
                            local_db_dirty = True

                        # Refresh link hash/timestamp so Phase 2 doesn't redundantly re-push unchanged remote edits
                        refreshed_hash = _payload_hash(_build_goal_google_task(goal))
                        _upsert_link(
                            conn,
                            link_id=link_id,
                            entity_type="goal",
                            entity_id=gid,
                            target_kind="task",
                            google_container_id=tasklist_id,
                            google_item_id=str(remote_task["id"]),
                            last_pushed_hash=refreshed_hash,
                            last_remote_updated=remote_updated,
                            status="active",
                            ts=ts_now,
                        )
                        links_by_id[link_id] = dict(
                            conn.execute("SELECT * FROM google_sync_links WHERE id = ?", (link_id,)).fetchone()
                        )

                    # 1b. Import brand-new tasks created directly in Google Tasks (dedicated list)
                    if import_new_tasks:
                        # Collect all task IDs already referenced by any link (including deleted ones)
                        known_task_ids = {
                            str(l.get("google_item_id") or "")
                            for l in links_by_id.values()
                            if l.get("target_kind") == "task" and l.get("google_container_id") == tasklist_id
                        }
                        known_task_ids.update(linked_remote_task_ids)
                        today_d = date.today()
                        for rtid, rtask in remote_tasks_by_id.items():
                            if rtid in known_task_ids:
                                continue
                            if rtask.get("deleted") or rtask.get("hidden"):
                                continue
                            raw_notes = str(rtask.get("notes") or "")
                            if _TEO_GOAL_MARKER_RE.search(raw_notes):
                                # Belongs to a goal already deleted locally -> don't resurrect
                                continue
                            r_title = str(rtask.get("title") or "").strip()
                            if not r_title:
                                continue
                            r_due = str(rtask.get("due") or "")[:10]
                            if r_due and re.match(r"^\d{4}-\d{2}-\d{2}$", r_due):
                                td = planner_service.parse_iso_date(r_due)
                            else:
                                td = today_d
                            ws = planner_service.monday_of_week(td)
                            new_gid = new_id()
                            ts_now = now_iso()
                            st = "done" if rtask.get("status") == "completed" else "todo"
                            desc = raw_notes.strip()
                            conn.execute(
                                """INSERT INTO study_goals
                                   (id, granularity, target_date, week_start, start_time, estimated_minutes,
                                    course_id, exam_id, prep_focus, title, description, lesson_ids_json,
                                    status, source, plan_batch_id, sort_order, created_at, updated_at)
                                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                                (
                                    new_gid,
                                    "daily",
                                    td.isoformat(),
                                    ws,
                                    "",
                                    None,
                                    None,
                                    None,
                                    "generale",
                                    r_title[:240],
                                    desc[:1000],
                                    "[]",
                                    st,
                                    "google_tasks",
                                    "",
                                    0,
                                    ts_now,
                                    ts_now,
                                ),
                            )
                            row = conn.execute("SELECT * FROM study_goals WHERE id = ?", (new_gid,)).fetchone()
                            new_goal = planner_service.serialize_goal(row, courses_map, exams_rows)
                            goals_rows[new_gid] = new_goal
                            lid = f"goal:{new_gid}:task"
                            _upsert_link(
                                conn,
                                link_id=lid,
                                entity_type="goal",
                                entity_id=new_gid,
                                target_kind="task",
                                google_container_id=tasklist_id,
                                google_item_id=rtid,
                                # Keep empty hash so Phase 2 appends [teo-goal:<id>] cleanly
                                last_pushed_hash="",
                                last_remote_updated=_normalize_iso_utc(str(rtask.get("updated") or "")),
                                status="active",
                                ts=ts_now,
                            )
                            links_by_id[lid] = dict(
                                conn.execute("SELECT * FROM google_sync_links WHERE id = ?", (lid,)).fetchone()
                            )
                            stats["pulled_tasks_created"] += 1
                            local_db_dirty = True

                # 1c. Pull moved timed goal blocks from Google Calendar -> `study_goals`
                if goals_cal_mode != "off" and bidir_tasks and calendar_id:
                    for gid, goal in list(goals_rows.items()):
                        link_id = f"goal:{gid}:calendar_event"
                        link = links_by_id.get(link_id)
                        if not link or link.get("status") != "active" or link.get("google_container_id") != calendar_id:
                            continue
                        ev = remote_events_by_id.get(link.get("google_item_id") or "")
                        if not ev or ev.get("status") == "cancelled":
                            continue
                        remote_updated = _normalize_iso_utc(str(ev.get("updated") or ""))
                        prev_remote_updated = _normalize_iso_utc(str(link.get("last_remote_updated") or ""))
                        if not remote_updated or remote_updated == prev_remote_updated:
                            continue
                        local_ev = _build_goal_calendar_event(goal, tz_name)
                        if not local_ev:
                            continue
                        local_changed = bool(link.get("last_pushed_hash")) and (
                            _payload_hash(local_ev) != link.get("last_pushed_hash")
                        )
                        local_updated = _normalize_iso_utc(str(goal.get("updated_at") or ""))
                        if local_changed and local_updated and local_updated >= remote_updated:
                            continue
                        new_date, new_st, _, new_dur = _parse_google_event_schedule(ev, tz_name)
                        if not new_date:
                            continue
                        new_ws = planner_service.monday_of_week(planner_service.parse_iso_date(new_date))
                        eff_dur = new_dur if new_st else goal.get("estimated_minutes")
                        if (
                            new_date != goal.get("target_date")
                            or new_st != (goal.get("start_time") or "")
                            or eff_dur != goal.get("estimated_minutes")
                        ):
                            ts_now = now_iso()
                            conn.execute(
                                """UPDATE study_goals
                                   SET target_date=?, week_start=?, start_time=?, estimated_minutes=?, updated_at=?
                                   WHERE id=?""",
                                (new_date, new_ws, new_st, eff_dur, ts_now, gid),
                            )
                            goal["target_date"] = new_date
                            goal["week_start"] = new_ws
                            goal["start_time"] = new_st
                            goal["estimated_minutes"] = eff_dur
                            goal["updated_at"] = ts_now
                            stats["pulled_tasks_updated"] += 1
                            local_db_dirty = True
                            new_ev = _build_goal_calendar_event(goal, tz_name)
                            _upsert_link(
                                conn,
                                link_id=link_id,
                                entity_type="goal",
                                entity_id=gid,
                                target_kind="calendar_event",
                                google_container_id=calendar_id,
                                google_item_id=str(ev["id"]),
                                last_pushed_hash=_payload_hash(new_ev) if new_ev else "",
                                last_remote_updated=remote_updated,
                                status="active",
                                ts=ts_now,
                            )
                            links_by_id[link_id] = dict(
                                conn.execute("SELECT * FROM google_sync_links WHERE id = ?", (link_id,)).fetchone()
                            )

                # 1d. Pull moved exam dates/times/location from Google Calendar -> `calendar_exams` (if enabled)
                if sync_exams and bidir_exams and calendar_id:
                    for eid, ex in list(exams_rows.items()):
                        link_id = f"exam:{eid}:calendar_event"
                        link = links_by_id.get(link_id)
                        if not link or link.get("status") != "active" or link.get("google_container_id") != calendar_id:
                            continue
                        ev = remote_events_by_id.get(link.get("google_item_id") or "")
                        if not ev or ev.get("status") == "cancelled":
                            continue
                        remote_updated = _normalize_iso_utc(str(ev.get("updated") or ""))
                        prev_remote_updated = _normalize_iso_utc(str(link.get("last_remote_updated") or ""))
                        if not remote_updated or remote_updated == prev_remote_updated:
                            continue
                        local_ev = _build_exam_calendar_event(ex, tz_name)
                        local_changed = bool(link.get("last_pushed_hash")) and (
                            _payload_hash(local_ev) != link.get("last_pushed_hash")
                        )
                        local_updated = _normalize_iso_utc(str(ex.get("updated_at") or ""))
                        if local_changed and local_updated and local_updated >= remote_updated:
                            continue
                        new_date, new_st, new_et, _ = _parse_google_event_schedule(ev, tz_name)
                        new_loc = str(ev.get("location") or "").strip()
                        if not new_date:
                            continue
                        if (
                            new_date != ex.get("exam_date")
                            or new_st != (ex.get("start_time") or "")
                            or new_et != (ex.get("end_time") or "")
                            or new_loc != (ex.get("location") or "")
                        ):
                            ts_now = now_iso()
                            conn.execute(
                                """UPDATE calendar_exams
                                   SET exam_date=?, start_time=?, end_time=?, location=?, updated_at=?
                                   WHERE id=?""",
                                (new_date, new_st, new_et, new_loc, ts_now, eid),
                            )
                            ex["exam_date"] = new_date
                            ex["start_time"] = new_st
                            ex["end_time"] = new_et
                            ex["location"] = new_loc
                            ex["updated_at"] = ts_now
                            stats["pulled_exams_updated"] += 1
                            local_db_dirty = True
                            _upsert_link(
                                conn,
                                link_id=link_id,
                                entity_type="exam",
                                entity_id=eid,
                                target_kind="calendar_event",
                                google_container_id=calendar_id,
                                google_item_id=str(ev["id"]),
                                last_pushed_hash=_payload_hash(_build_exam_calendar_event(ex, tz_name)),
                                last_remote_updated=remote_updated,
                                status="active",
                                ts=ts_now,
                            )
                            links_by_id[link_id] = dict(
                                conn.execute("SELECT * FROM google_sync_links WHERE id = ?", (link_id,)).fetchone()
                            )

        # -------------------------------------------------------------------
        # PHASE 2: PUSH FROM TEO -> GOOGLE (Calendar Events & Google Tasks)
        # -------------------------------------------------------------------
        if direction in ("push", "both"):
            desired_events: dict[str, tuple[str, str, dict[str, Any]]] = {}
            desired_tasks: dict[str, tuple[str, str, dict[str, Any]]] = {}

            with get_db() as conn:
                courses_map = {r["id"]: r["name"] for r in conn.execute("SELECT id, name FROM courses").fetchall()}

                # 2a. Desired Semester Lessons (recurring rules + move/extra exceptions)
                if sync_lessons and calendar_id:
                    semesters = [
                        planner_service.serialize_semester(r)
                        for r in conn.execute("SELECT * FROM semesters ORDER BY start_date ASC").fetchall()
                    ]
                    for sem in semesters:
                        sid = sem["id"]
                        break_dates: set[str] = set()
                        for brk in sem["breaks"]:
                            cur_b = planner_service.parse_iso_date(brk["start_date"])
                            end_b = planner_service.parse_iso_date(brk["end_date"])
                            while cur_b <= end_b:
                                break_dates.add(cur_b.isoformat())
                                cur_b += timedelta(days=1)

                        rules = [
                            dict(r)
                            for r in conn.execute(
                                "SELECT * FROM schedule_rules WHERE semester_id = ? ORDER BY weekday ASC, start_time ASC",
                                (sid,),
                            ).fetchall()
                        ]
                        rules_by_id = {r["id"]: r for r in rules}
                        excs = [
                            dict(r)
                            for r in conn.execute(
                                "SELECT * FROM schedule_exceptions WHERE semester_id = ? ORDER BY exception_date ASC",
                                (sid,),
                            ).fetchall()
                        ]
                        skipped_by_rule: dict[str, set[str]] = {}
                        for exc in excs:
                            if exc.get("action") in ("skip", "move") and exc.get("rule_id"):
                                skipped_by_rule.setdefault(exc["rule_id"], set()).add(exc["exception_date"])

                        for rule in rules:
                            cname = (
                                courses_map.get(rule.get("course_id") or "", "")
                                or rule.get("course_label")
                                or "Lezione"
                            )
                            ev_body = _build_rule_calendar_event(
                                sem,
                                rule,
                                cname,
                                break_dates,
                                skipped_by_rule.get(rule["id"], set()),
                                tz_name,
                            )
                            if ev_body:
                                lid = f"schedule_rule:{rule['id']}:calendar_event"
                                desired_events[lid] = ("schedule_rule", str(rule["id"]), ev_body)

                        for exc in excs:
                            if exc.get("action") not in ("move", "extra"):
                                continue
                            base_rule = rules_by_id.get(exc.get("rule_id") or "")
                            eff_cid = exc.get("course_id") or (base_rule.get("course_id") if base_rule else None)
                            cname = (
                                courses_map.get(eff_cid or "", "")
                                or exc.get("course_label")
                                or (base_rule.get("course_label") if base_rule else "")
                                or "Lezione"
                            )
                            ev_body = _build_exception_calendar_event(sem, exc, base_rule, cname, tz_name)
                            if ev_body:
                                lid = f"schedule_exc:{exc['id']}:calendar_event"
                                desired_events[lid] = ("schedule_exc", str(exc["id"]), ev_body)

                # 2b. Desired Exams
                if sync_exams and calendar_id:
                    for eid, ex in exams_rows.items():
                        if ex.get("status") == "saltato":
                            continue
                        lid = f"exam:{eid}:calendar_event"
                        desired_events[lid] = ("exam", eid, _build_exam_calendar_event(ex, tz_name))

                # 2c. Desired Goals -> Google Calendar time-blocks & Google Tasks (daily goals only)
                for gid, goal in goals_rows.items():
                    if sync_goals_tasks and tasklist_id and goal.get("granularity") == "daily":
                        tlid = f"goal:{gid}:task"
                        desired_tasks[tlid] = ("goal", gid, _build_goal_google_task(goal))
                    if calendar_id and goals_cal_mode != "off":
                        should_cal = (
                            goals_cal_mode == "all"
                            or (goals_cal_mode == "timed" and bool(goal.get("start_time")))
                        )
                        if should_cal:
                            gev = _build_goal_calendar_event(goal, tz_name)
                            if gev:
                                clid = f"goal:{gid}:calendar_event"
                                desired_events[clid] = ("goal", gid, gev)

            # Execute Calendar Event pushes (create / update)
            if calendar_id:
                cal_q = urllib.parse.quote(calendar_id, safe="")
                for link_id, (etype, eid, ev_body) in desired_events.items():
                    phash = _payload_hash(ev_body)
                    link = links_by_id.get(link_id)
                    existing_item_id = ""
                    old_container = ""

                    if link and link.get("status") == "active":
                        old_container = link.get("google_container_id") or ""
                        if old_container == calendar_id:
                            cand_id = link.get("google_item_id") or ""
                            rem = remote_events_by_id.get(cand_id)
                            if rem and rem.get("status") != "cancelled":
                                existing_item_id = cand_id
                    if not existing_item_id and link_id in remote_events_by_link:
                        rem = remote_events_by_link[link_id]
                        if rem.get("status") != "cancelled":
                            existing_item_id = str(rem["id"])

                    if existing_item_id:
                        if link and link.get("status") == "active" and link.get("google_container_id") == calendar_id and link.get("last_pushed_hash") == phash:
                            continue
                        ev_q = urllib.parse.quote(existing_item_id, safe="")
                        _, resp = google_api_call(
                            "PUT",
                            f"{GCAL_API_BASE}/calendars/{cal_q}/events/{ev_q}",
                            json_body=ev_body,
                        )
                        with get_db() as conn:
                            _upsert_link(
                                conn,
                                link_id=link_id,
                                entity_type=etype,
                                entity_id=eid,
                                target_kind="calendar_event",
                                google_container_id=calendar_id,
                                google_item_id=str(resp.get("id") or existing_item_id),
                                last_pushed_hash=phash,
                                last_remote_updated=_normalize_iso_utc(str(resp.get("updated") or "")),
                                status="active",
                            )
                        stats["events_updated"] += 1
                        local_db_dirty = True
                    else:
                        # If moving from another calendar, remove old remote event best-effort
                        if link and link.get("status") == "active" and old_container and old_container != calendar_id and link.get("google_item_id"):
                            try:
                                google_api_call(
                                    "DELETE",
                                    f"{GCAL_API_BASE}/calendars/{urllib.parse.quote(old_container, safe='')}/events/{urllib.parse.quote(link['google_item_id'], safe='')}",
                                    allow_404=True,
                                )
                            except Exception:
                                pass
                        _, resp = google_api_call(
                            "POST",
                            f"{GCAL_API_BASE}/calendars/{cal_q}/events",
                            json_body=ev_body,
                        )
                        with get_db() as conn:
                            _upsert_link(
                                conn,
                                link_id=link_id,
                                entity_type=etype,
                                entity_id=eid,
                                target_kind="calendar_event",
                                google_container_id=calendar_id,
                                google_item_id=str(resp["id"]),
                                last_pushed_hash=phash,
                                last_remote_updated=_normalize_iso_utc(str(resp.get("updated") or "")),
                                status="active",
                            )
                        stats["events_created"] += 1
                        local_db_dirty = True

                # Delete stale Calendar Events
                for link_id, link in list(links_by_id.items()):
                    if link.get("target_kind") != "calendar_event" or link.get("status") != "active":
                        continue
                    if link_id in desired_events:
                        continue
                    rem_cal = link.get("google_container_id") or calendar_id
                    rem_id = link.get("google_item_id") or ""
                    if rem_cal and rem_id:
                        try:
                            google_api_call(
                                "DELETE",
                                f"{GCAL_API_BASE}/calendars/{urllib.parse.quote(rem_cal, safe='')}/events/{urllib.parse.quote(rem_id, safe='')}",
                                allow_404=True,
                            )
                        except GoogleAPIError as exc:
                            if exc.is_auth_error:
                                raise
                            logger.warning(f"[google-sync] Errore rimozione evento {rem_id}: {exc}")
                    with get_db() as conn:
                        _upsert_link(
                            conn,
                            link_id=link_id,
                            entity_type=link.get("entity_type", ""),
                            entity_id=link.get("entity_id", ""),
                            target_kind="calendar_event",
                            google_container_id=rem_cal,
                            google_item_id="",
                            last_pushed_hash="",
                            last_remote_updated="",
                            status="deleted",
                        )
                    stats["events_deleted"] += 1
                    local_db_dirty = True

            # Execute Google Tasks pushes (create / update)
            if tasklist_id:
                tl_q = urllib.parse.quote(tasklist_id, safe="")
                for link_id, (etype, gid, task_body) in desired_tasks.items():
                    phash = _payload_hash(task_body)
                    link = links_by_id.get(link_id)
                    existing_task_id = ""
                    old_container = ""

                    if link and link.get("status") == "active":
                        old_container = link.get("google_container_id") or ""
                        if old_container == tasklist_id:
                            cand_id = link.get("google_item_id") or ""
                            rem = remote_tasks_by_id.get(cand_id)
                            if rem and not rem.get("deleted"):
                                existing_task_id = cand_id
                    if not existing_task_id and gid in remote_tasks_by_goal:
                        rem = remote_tasks_by_goal[gid]
                        if not rem.get("deleted"):
                            existing_task_id = str(rem["id"])

                    if existing_task_id:
                        if link and link.get("status") == "active" and link.get("google_container_id") == tasklist_id and link.get("last_pushed_hash") == phash:
                            continue
                        t_q = urllib.parse.quote(existing_task_id, safe="")
                        _, resp = google_api_call(
                            "PATCH",
                            f"{GTASKS_API_BASE}/lists/{tl_q}/tasks/{t_q}",
                            json_body=task_body,
                        )
                        with get_db() as conn:
                            _upsert_link(
                                conn,
                                link_id=link_id,
                                entity_type=etype,
                                entity_id=gid,
                                target_kind="task",
                                google_container_id=tasklist_id,
                                google_item_id=str(resp.get("id") or existing_task_id),
                                last_pushed_hash=phash,
                                last_remote_updated=_normalize_iso_utc(str(resp.get("updated") or "")),
                                status="active",
                            )
                        stats["tasks_updated"] += 1
                        local_db_dirty = True
                    else:
                        if link and link.get("status") == "active" and old_container and old_container != tasklist_id and link.get("google_item_id"):
                            try:
                                google_api_call(
                                    "DELETE",
                                    f"{GTASKS_API_BASE}/lists/{urllib.parse.quote(old_container, safe='')}/tasks/{urllib.parse.quote(link['google_item_id'], safe='')}",
                                    allow_404=True,
                                )
                            except Exception:
                                pass
                        post_body = {k: v for k, v in task_body.items() if v is not None}
                        _, resp = google_api_call(
                            "POST",
                            f"{GTASKS_API_BASE}/lists/{tl_q}/tasks",
                            json_body=post_body,
                        )
                        with get_db() as conn:
                            _upsert_link(
                                conn,
                                link_id=link_id,
                                entity_type=etype,
                                entity_id=gid,
                                target_kind="task",
                                google_container_id=tasklist_id,
                                google_item_id=str(resp["id"]),
                                last_pushed_hash=phash,
                                last_remote_updated=_normalize_iso_utc(str(resp.get("updated") or "")),
                                status="active",
                            )
                        stats["tasks_created"] += 1
                        local_db_dirty = True

                # Delete stale Google Tasks
                for link_id, link in list(links_by_id.items()):
                    if link.get("target_kind") != "task" or link.get("status") != "active":
                        continue
                    if link_id in desired_tasks:
                        continue
                    rem_tl = link.get("google_container_id") or tasklist_id
                    rem_id = link.get("google_item_id") or ""
                    if rem_tl and rem_id:
                        try:
                            google_api_call(
                                "DELETE",
                                f"{GTASKS_API_BASE}/lists/{urllib.parse.quote(rem_tl, safe='')}/tasks/{urllib.parse.quote(rem_id, safe='')}",
                                allow_404=True,
                            )
                        except GoogleAPIError as exc:
                            if exc.is_auth_error:
                                raise
                            logger.warning(f"[google-sync] Errore rimozione task {rem_id}: {exc}")
                    with get_db() as conn:
                        _upsert_link(
                            conn,
                            link_id=link_id,
                            entity_type=link.get("entity_type", ""),
                            entity_id=link.get("entity_id", ""),
                            target_kind="task",
                            google_container_id=rem_tl,
                            google_item_id="",
                            last_pushed_hash="",
                            last_remote_updated="",
                            status="deleted",
                        )
                    stats["tasks_deleted"] += 1
                    local_db_dirty = True

        synced_at = now_iso()
        with get_db() as conn:
            set_setting(conn, "google_local_last_sync_at", synced_at)
            set_setting(conn, "google_local_last_error", "")

        if local_db_dirty:
            sync_client.schedule_push()

        result = {
            "ok": True,
            "error": None,
            "auth_error": False,
            "at": synced_at,
            "stats": stats,
            "local_db_changed": local_db_dirty,
        }
        return _record_last_result(result)

    except GoogleAPIError as exc:
        err_msg = exc.message
        with get_db() as conn:
            set_setting(conn, "google_local_last_error", err_msg[:500])
        result = {
            "ok": False,
            "error": err_msg,
            "auth_error": exc.is_auth_error,
            "at": now_iso(),
            "stats": stats,
        }
        return _record_last_result(result)
    except Exception as exc:
        err_msg = str(exc) or "Errore imprevisto durante la sincronizzazione Google"
        logger.exception("[google-sync] Errore imprevisto")
        with get_db() as conn:
            set_setting(conn, "google_local_last_error", err_msg[:500])
        result = {
            "ok": False,
            "error": err_msg,
            "auth_error": False,
            "at": now_iso(),
            "stats": stats,
        }
        return _record_last_result(result)
    finally:
        _sync_in_progress = False
        _sync_exec_lock.release()


# ---------------------------------------------------------------------------
# Status Summary for UI
# ---------------------------------------------------------------------------


def _snapshot_last_result(res: dict[str, Any]) -> dict[str, Any]:
    """Return a JSON-safe shallow copy of a sync result without any nested status/cycles."""
    out = {k: v for k, v in res.items() if k != "status"}
    if isinstance(out.get("stats"), dict):
        out["stats"] = dict(out["stats"])
    return out


def _record_last_result(res: dict[str, Any]) -> dict[str, Any]:
    global _last_sync_result
    _last_sync_result = _snapshot_last_result(res)
    return _snapshot_last_result(res)


def _last_sync_result_copy() -> dict[str, Any]:
    return _snapshot_last_result(_last_sync_result)


def get_google_status(redirect_uri_hint: str = "") -> dict[str, Any]:
    """Return non-sensitive Google integration status, settings, and link metrics for the frontend."""
    store = load_oauth_store()
    cid = (store.get("client_id") or "").strip()
    has_secret = bool((store.get("client_secret") or "").strip())
    configured = bool(cid and has_secret)
    connected = bool(
        configured
        and ((store.get("refresh_token") or "").strip() or (store.get("access_token") or "").strip())
    )
    client_type = str(store.get("client_type") or "manual")
    redirect_uris = list(store.get("redirect_uris") or [])

    redirect_warning = ""
    if client_type == "web" and redirect_uri_hint and redirect_uris and redirect_uri_hint not in redirect_uris:
        redirect_warning = (
            f"Il Client OAuth è di tipo Web e non elenca {redirect_uri_hint} tra gli URI di reindirizzamento autorizzati. "
            "Aggiungilo su Google Cloud Console oppure crea un client di tipo 'Applicazione desktop'."
        )

    with get_db() as conn:
        cfg = get_all_settings(conn)
        rows = conn.execute(
            "SELECT target_kind, COUNT(*) AS cnt FROM google_sync_links WHERE status = 'active' GROUP BY target_kind"
        ).fetchall()
        counts = {r["target_kind"]: int(r["cnt"]) for r in rows}

    tz_effective = detect_local_timezone(cfg.get("gcal_timezone", ""))
    return {
        "configured": configured,
        "connected": connected,
        "account_email": str(store.get("account_email") or ""),
        "client_id_hint": _mask_client_id(cid),
        "client_type": client_type,
        "has_client_secret": has_secret,
        "has_refresh_token": bool((store.get("refresh_token") or "").strip()),
        "redirect_uri_hint": redirect_uri_hint,
        "redirect_uri_warning": redirect_warning,
        "sync_in_progress": _sync_in_progress,
        "auth_error_paused": _auth_error_paused,
        "last_sync_at": cfg.get("google_local_last_sync_at", ""),
        "last_error": cfg.get("google_local_last_error", ""),
        "last_result": _last_sync_result_copy(),
        "linked_events_count": counts.get("calendar_event", 0),
        "linked_tasks_count": counts.get("task", 0),
        "settings": {
            "gcal_calendar_id": cfg.get("gcal_calendar_id", ""),
            "gcal_calendar_name": cfg.get("gcal_calendar_name", ""),
            "gcal_tasklist_id": cfg.get("gcal_tasklist_id", ""),
            "gcal_tasklist_name": cfg.get("gcal_tasklist_name", ""),
            "gcal_sync_lessons": cfg.get("gcal_sync_lessons", "true") == "true",
            "gcal_sync_exams": cfg.get("gcal_sync_exams", "true") == "true",
            "gcal_sync_goals_tasks": cfg.get("gcal_sync_goals_tasks", "true") == "true",
            "gcal_sync_goals_calendar": cfg.get("gcal_sync_goals_calendar", "timed") or "timed",
            "gcal_bidir_tasks": cfg.get("gcal_bidir_tasks", "true") == "true",
            "gcal_import_new_tasks": cfg.get("gcal_import_new_tasks", "true") == "true",
            "gcal_bidir_exams": cfg.get("gcal_bidir_exams", "false") == "true",
            "gcal_timezone": cfg.get("gcal_timezone", "") or tz_effective,
            "google_local_auto_sync": cfg.get("google_local_auto_sync", "true") == "true",
        },
    }
