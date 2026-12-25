"""FastAPI routes for Google Calendar API v3 & Google Tasks API v1 OAuth & sync."""
from __future__ import annotations

import asyncio
import urllib.parse
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import RedirectResponse
from pydantic import BaseModel

from . import google_sync_service, sync_client
from .db import get_db, get_setting, set_setting

router = APIRouter()


def _build_callback_uri(request: Request) -> str:
    """Build the OAuth callback URL matching the host/port the user opened Teo with."""
    base = str(request.base_url).rstrip("/")
    parsed = urllib.parse.urlparse(base)
    host = (parsed.hostname or "").lower()
    # Google's Desktop OAuth policy prefers loopback IP (127.0.0.1) or localhost
    if host in ("0.0.0.0", ""):
        port = f":{parsed.port}" if parsed.port else ""
        base = f"{parsed.scheme or 'http'}://127.0.0.1{port}"
    return f"{base}/api/google/oauth/callback"


# ---------------------------------------------------------------------------
# Pydantic Schemas
# ---------------------------------------------------------------------------


class GoogleCredentialsUpdate(BaseModel):
    raw_json: str = ""
    client_id: str = ""
    client_secret: str = ""


class GoogleDisconnectRequest(BaseModel):
    clear_credentials: bool = False


class GoogleSettingsUpdate(BaseModel):
    gcal_calendar_id: str | None = None
    gcal_calendar_name: str | None = None
    gcal_tasklist_id: str | None = None
    gcal_tasklist_name: str | None = None
    gcal_sync_lessons: bool | None = None
    gcal_sync_exams: bool | None = None
    gcal_sync_goals_tasks: bool | None = None
    gcal_sync_goals_calendar: str | None = None  # timed | all | off
    gcal_bidir_tasks: bool | None = None
    gcal_import_new_tasks: bool | None = None
    gcal_bidir_exams: bool | None = None
    gcal_timezone: str | None = None
    google_local_auto_sync: bool | None = None


class GoogleSyncRequest(BaseModel):
    direction: str = "both"  # both | push | pull
    pull_teo_first: bool = True


# ---------------------------------------------------------------------------
# Status & Credentials
# ---------------------------------------------------------------------------


@router.get("/api/google/status")
def api_google_status(request: Request) -> dict[str, Any]:
    return google_sync_service.get_google_status(redirect_uri_hint=_build_callback_uri(request))


@router.put("/api/google/credentials")
def api_google_save_credentials(request: Request, payload: GoogleCredentialsUpdate) -> dict[str, Any]:
    try:
        google_sync_service.save_client_credentials(
            raw_json=payload.raw_json,
            client_id=payload.client_id,
            client_secret=payload.client_secret,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return google_sync_service.get_google_status(redirect_uri_hint=_build_callback_uri(request))


@router.delete("/api/google/credentials")
def api_google_delete_credentials(request: Request) -> dict[str, Any]:
    google_sync_service.disconnect_google(clear_credentials=True)
    return google_sync_service.get_google_status(redirect_uri_hint=_build_callback_uri(request))


# ---------------------------------------------------------------------------
# OAuth 2.0 Start, Callback & Disconnect
# ---------------------------------------------------------------------------


@router.get("/api/google/oauth/start")
def api_google_oauth_start(request: Request) -> dict[str, str]:
    redirect_uri = _build_callback_uri(request)
    try:
        res = google_sync_service.build_oauth_start_url(redirect_uri)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return {"auth_url": res["auth_url"], "redirect_uri": res["redirect_uri"]}


@router.get("/api/google/oauth/callback")
async def api_google_oauth_callback(
    code: str = Query(default=""),
    state: str = Query(default=""),
    error: str = Query(default=""),
):
    if error:
        qs = urllib.parse.urlencode({"google_auth": "error", "google_error": error})
        return RedirectResponse(url=f"/?{qs}#planner/calendar", status_code=302)
    if not code or not state:
        qs = urllib.parse.urlencode(
            {"google_auth": "error", "google_error": "Parametri OAuth mancanti (code/state)."}
        )
        return RedirectResponse(url=f"/?{qs}#planner/calendar", status_code=302)

    try:
        # Pull latest teo-srv state first so shared gcal_calendar_id/gcal_tasklist_id are reused!
        try:
            with get_db() as conn:
                sync_on = get_setting(conn, "sync_enabled", "false").lower() == "true"
            if sync_on:
                await sync_client.sync_now(direction="pull")
        except Exception:
            pass
        await asyncio.to_thread(google_sync_service.complete_oauth_callback, code, state)
    except Exception as exc:
        qs = urllib.parse.urlencode({"google_auth": "error", "google_error": str(exc)[:300]})
        return RedirectResponse(url=f"/?{qs}#planner/calendar", status_code=302)

    return RedirectResponse(url="/?google_auth=ok#planner/calendar", status_code=302)


@router.post("/api/google/disconnect")
async def api_google_disconnect(
    request: Request,
    payload: GoogleDisconnectRequest = GoogleDisconnectRequest(),
) -> dict[str, Any]:
    await asyncio.to_thread(
        google_sync_service.disconnect_google,
        clear_credentials=payload.clear_credentials,
    )
    return google_sync_service.get_google_status(redirect_uri_hint=_build_callback_uri(request))


# ---------------------------------------------------------------------------
# Calendars, Task Lists & Preferences
# ---------------------------------------------------------------------------


@router.get("/api/google/resources")
async def api_google_list_resources() -> dict[str, Any]:
    if not google_sync_service.is_google_connected():
        raise HTTPException(status_code=400, detail="Account Google non collegato")
    try:
        calendars, tasklists = await asyncio.gather(
            asyncio.to_thread(google_sync_service.list_google_calendars),
            asyncio.to_thread(google_sync_service.list_google_tasklists),
        )
    except google_sync_service.GoogleAPIError as exc:
        raise HTTPException(status_code=502 if not exc.is_auth_error else 401, detail=exc.message)
    return {"calendars": calendars, "tasklists": tasklists}


@router.post("/api/google/resources/ensure-defaults")
async def api_google_ensure_defaults(request: Request) -> dict[str, Any]:
    if not google_sync_service.is_google_connected():
        raise HTTPException(status_code=400, detail="Account Google non collegato")
    try:
        cal_id, cal_name = await asyncio.to_thread(google_sync_service.ensure_target_calendar, False)
        tl_id, tl_name = await asyncio.to_thread(google_sync_service.ensure_target_tasklist, False)
    except google_sync_service.GoogleAPIError as exc:
        raise HTTPException(status_code=502 if not exc.is_auth_error else 401, detail=exc.message)
    sync_client.schedule_push()
    return {
        "calendar": {"id": cal_id, "summary": cal_name},
        "tasklist": {"id": tl_id, "title": tl_name},
        "status": google_sync_service.get_google_status(redirect_uri_hint=_build_callback_uri(request)),
    }


@router.put("/api/google/settings")
def api_google_update_settings(request: Request, payload: GoogleSettingsUpdate) -> dict[str, Any]:
    syncable_changed = False
    with get_db() as conn:
        updates: list[tuple[str, str]] = []
        if payload.gcal_calendar_id is not None:
            updates.append(("gcal_calendar_id", payload.gcal_calendar_id.strip()))
        if payload.gcal_calendar_name is not None:
            updates.append(("gcal_calendar_name", payload.gcal_calendar_name.strip()))
        if payload.gcal_tasklist_id is not None:
            updates.append(("gcal_tasklist_id", payload.gcal_tasklist_id.strip()))
        if payload.gcal_tasklist_name is not None:
            updates.append(("gcal_tasklist_name", payload.gcal_tasklist_name.strip()))
        if payload.gcal_sync_lessons is not None:
            updates.append(("gcal_sync_lessons", "true" if payload.gcal_sync_lessons else "false"))
        if payload.gcal_sync_exams is not None:
            updates.append(("gcal_sync_exams", "true" if payload.gcal_sync_exams else "false"))
        if payload.gcal_sync_goals_tasks is not None:
            updates.append(("gcal_sync_goals_tasks", "true" if payload.gcal_sync_goals_tasks else "false"))
        if payload.gcal_sync_goals_calendar is not None:
            mode = payload.gcal_sync_goals_calendar.strip().lower()
            if mode not in ("timed", "all", "off"):
                raise HTTPException(
                    status_code=400,
                    detail="Modalità blocchi calendario non valida (usa: timed, all, off)",
                )
            updates.append(("gcal_sync_goals_calendar", mode))
        if payload.gcal_bidir_tasks is not None:
            updates.append(("gcal_bidir_tasks", "true" if payload.gcal_bidir_tasks else "false"))
        if payload.gcal_import_new_tasks is not None:
            updates.append(("gcal_import_new_tasks", "true" if payload.gcal_import_new_tasks else "false"))
        if payload.gcal_bidir_exams is not None:
            updates.append(("gcal_bidir_exams", "true" if payload.gcal_bidir_exams else "false"))
        if payload.gcal_timezone is not None:
            tz_val = google_sync_service.detect_local_timezone(payload.gcal_timezone.strip())
            updates.append(("gcal_timezone", tz_val))
        if payload.google_local_auto_sync is not None:
            updates.append(
                ("google_local_auto_sync", "true" if payload.google_local_auto_sync else "false")
            )

        for key, val in updates:
            row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
            if row is None or row["value"] != val:
                set_setting(conn, key, val)
                if not key.startswith("google_local_"):
                    syncable_changed = True

    if syncable_changed:
        sync_client.schedule_push()
    return google_sync_service.get_google_status(redirect_uri_hint=_build_callback_uri(request))


# ---------------------------------------------------------------------------
# Manual Sync Trigger
# ---------------------------------------------------------------------------


@router.post("/api/google/sync")
async def api_google_sync_now(
    request: Request,
    payload: GoogleSyncRequest = GoogleSyncRequest(),
) -> dict[str, Any]:
    if payload.direction not in ("both", "push", "pull"):
        raise HTTPException(status_code=400, detail="Direzione non valida (both | push | pull)")
    if payload.pull_teo_first:
        try:
            with get_db() as conn:
                sync_on = get_setting(conn, "sync_enabled", "false").lower() == "true"
            if sync_on:
                await sync_client.sync_now(direction="pull")
        except Exception:
            pass
    res = await asyncio.to_thread(google_sync_service.sync_with_google, payload.direction, False)
    response_body = dict(res)
    response_body["status"] = google_sync_service.get_google_status(
        redirect_uri_hint=_build_callback_uri(request)
    )
    return response_body
