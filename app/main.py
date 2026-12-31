import hashlib
import json
import os
import re
import shutil
import time
import urllib.parse
import uuid
from contextlib import asynccontextmanager
from datetime import date
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, File, Form, HTTPException, Query, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

import asyncio

from . import (
    agy_client,
    auth,
    capture_routes,
    exam_routes,
    exam_service,
    google_sync_routes,
    google_sync_service,
    notation,
    obsidian,
    pdf_utils,
    planner_routes,
    planner_service,
    prompts,
    quota,
    sync_client,
    sync_fallback,
    sync_routes,
    theory_queue,
    usage,
    vault_maintenance,
    vault_routes,
    vision_pipeline,
    webdav,
)
from .config import (
    DEFAULT_FAST_MODEL,
    DEFAULT_THEORY_MODEL,
    DEFAULT_VISION_MODEL,
    MAX_UPLOAD_MB,
    STATIC_DIR,
    UPLOADS_DIR,
    ensure_dirs,
    get_webdav_path,
    is_webdav_enabled,
)
from .db import (
    get_all_settings,
    get_db,
    get_setting,
    init_db,
    is_syncable_setting,
    new_id,
    now_iso,
    record_deletion,
    record_deletion_cascade,
    set_setting,
)


@asynccontextmanager
async def lifespan(_: FastAPI):
    ensure_dirs()
    init_db()
    exam_service.recover_interrupted_sessions()
    _init_sync_settings()
    sync_client.set_event_loop(asyncio.get_running_loop())
    google_sync_service.set_event_loop(asyncio.get_running_loop())
    quota_task = asyncio.create_task(quota.background_loop())
    sync_task = asyncio.create_task(_startup_sync())
    sync_loop_task = asyncio.create_task(sync_client.background_sync_loop())
    google_sync_loop_task = asyncio.create_task(google_sync_service.background_google_sync_loop())
    vision_pipeline.capture_worker.start()
    yield
    await vision_pipeline.capture_worker.stop()
    sync_client.set_event_loop(None)
    google_sync_service.set_event_loop(None)
    tasks = [quota_task, sync_task, sync_loop_task, google_sync_loop_task]
    tasks.extend(t for t in exam_service._ACTIVE_GENERATION_TASKS.values() if not t.done())
    tasks.extend(t for t in exam_service._ACTIVE_SOLUTION_TASKS.values() if not t.done())
    tasks.extend(t for t in exam_service._ACTIVE_EXTRACTION_TASKS.values() if not t.done())
    if quota._pending_task and not quota._pending_task.done():
        tasks.append(quota._pending_task)
    if google_sync_service._pending_sync_task and not google_sync_service._pending_sync_task.done():
        tasks.append(google_sync_service._pending_sync_task)
    for t in tasks:
        t.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)


def _init_sync_settings() -> None:
    """Aggiunge le impostazioni di sync al DB se non esistono."""
    sync_defaults = {
        "sync_enabled": "false",
        "sync_server_url": "",
        "sync_token": "",
        "sync_last_at": "2000-01-01T00:00:00Z",
        "sync_fallback_rclone": "",
        "sync_device_id": new_id(),
    }
    with get_db() as conn:
        for key, value in sync_defaults.items():
            conn.execute(
                "INSERT OR IGNORE INTO settings (key, value) VALUES (?, ?)",
                (key, value),
            )


async def _startup_sync() -> None:
    """Esegue una pull dal server all'avvio (non bloccante)."""
    await asyncio.sleep(2)  # aspetta che la DB sia pronta
    result = await sync_client.sync_now(direction="pull")
    if result["ok"]:
        import logging
        logging.getLogger("teo").info(f"[avvio] Sync completata: {result['synced_at']}")


NO_CACHE_HEADERS = {
    "Cache-Control": "no-store, no-cache, must-revalidate, max-age=0",
    "Pragma": "no-cache",
    "Expires": "0",
}


class NoCacheStaticFiles(StaticFiles):
    async def get_response(self, path: str, scope):
        response = await super().get_response(path, scope)
        for k, v in NO_CACHE_HEADERS.items():
            response.headers[k] = v
        return response


_CODE_VERSION_CACHE: dict[str, Any] = {"ts": 0.0, "ver": ""}


def _compute_code_version(force: bool = False) -> str:
    """Calcola un'impronta veloce di app/*.py e static/* per rilevare aggiornamenti e fare cache-busting."""
    now = time.monotonic()
    if not force and _CODE_VERSION_CACHE["ver"] and (now - _CODE_VERSION_CACHE["ts"] < 5.0):
        return _CODE_VERSION_CACHE["ver"]
    h = hashlib.sha256()
    app_dir = Path(__file__).resolve().parent
    for base in (app_dir, STATIC_DIR):
        if not base.is_dir():
            continue
        for p in sorted(base.rglob("*")):
            if not p.is_file() or "__pycache__" in p.parts:
                continue
            try:
                st = p.stat()
                h.update(f"{p.relative_to(base.parent)}:{st.st_size}:{st.st_mtime_ns}\n".encode())
            except OSError:
                continue
    ver = h.hexdigest()[:12]
    _CODE_VERSION_CACHE["ts"] = now
    _CODE_VERSION_CACHE["ver"] = ver
    return ver


STARTUP_CODE_VERSION = _compute_code_version(force=True)

app = FastAPI(title="Teo", lifespan=lifespan)
ensure_dirs()
app.add_middleware(auth.AuthMiddleware)
app.add_middleware(
    CORSMiddleware,
    allow_origin_regex=(
        r"^https?://("
        r"localhost|127\.0\.0\.1|\[::1\]|"
        r"10\.\d{1,3}\.\d{1,3}\.\d{1,3}|"
        r"192\.168\.\d{1,3}\.\d{1,3}|"
        r"172\.(1[6-9]|2\d|3[01])\.\d{1,3}\.\d{1,3}|"
        r"100\.(6[4-9]|[7-9]\d|1[01]\d|12[0-7])\.\d{1,3}\.\d{1,3}|"
        r"[a-zA-Z0-9-]+(\.[a-zA-Z0-9-]+)*\.ts\.net"
        r")(:\d+)?$"
    ),
    allow_methods=["*"],
    allow_headers=["*"],
)
app.add_middleware(auth.SecurityHeadersMiddleware)

app.include_router(auth.router)
app.include_router(sync_routes.router)
app.include_router(capture_routes.router)
app.include_router(exam_routes.router)
app.include_router(planner_routes.router)
app.include_router(google_sync_routes.router)
app.include_router(vault_routes.router)
app.include_router(webdav.router)
app.mount("/static", NoCacheStaticFiles(directory=str(STATIC_DIR)), name="static")


# ---------------------------------------------------------------------------
# Pydantic request schemas
# ---------------------------------------------------------------------------


class SettingsUpdate(BaseModel):
    vault_path: str | None = None
    obsidian_vault_name: str | None = None
    ui_theme: str | None = None
    materials_path: str | None = None
    theory_model: str | None = None
    chat_model: str | None = None
    quiz_model: str | None = None
    quiz_ask_model: str | None = None
    exam_model: str | None = None
    planner_model: str | None = None
    fast_model: str | None = None
    vision_model: str | None = None
    theory_expansion: str | None = None
    theory_mode: str | None = None
    auto_save_obsidian: str | None = None
    auto_save_capture: str | None = None
    # Sync settings
    sync_enabled: str | None = None
    sync_server_url: str | None = None
    sync_token: str | None = None
    sync_fallback_rclone: str | None = None


class UsageSettingsUpdate(BaseModel):
    token_budget_daily: int | None = Field(default=None, ge=0)
    token_budget_weekly: int | None = Field(default=None, ge=0)
    token_reset_hour: int | None = Field(default=None, ge=0, le=23)
    token_week_reset_day: int | None = Field(default=None, ge=0, le=6)


class CourseCreate(BaseModel):
    name: str
    obsidian_folder: str = ""
    description: str = ""


class CourseNotationUpdate(BaseModel):
    notation_md: str
    save_to_obsidian: bool | None = None


class CourseNotationGenerateRequest(BaseModel):
    model: str = ""
    instructions: str = ""
    save_to_obsidian: bool | None = None
    lesson_ids: list[str] | None = None
    only_regenerated: bool = False


class ObsidianImportRequest(BaseModel):
    folder: str
    name: str = ""
    sync_content: bool = False


class LessonCreate(BaseModel):
    title: str
    number_prefix: str = ""
    position: int | None = None
    status: str = "da_fare"
    obsidian_rel_path: str = ""
    content_md: str = ""


class LessonUpdate(BaseModel):
    title: str | None = None
    number_prefix: str | None = None
    status: str | None = None
    content_md: str | None = None
    obsidian_rel_path: str | None = None


class ReorderRequest(BaseModel):
    lesson_ids: list[str]


class CourseRealignRequest(BaseModel):
    dry_run: bool = True
    remove_missing: bool = True
    rename_obsidian: bool = True


class SourceLinkRequest(BaseModel):
    source_type: str  # 'pdf_local' | 'obsidian_note'
    path: str
    label: str = ""
    page_start: int | None = None
    page_end: int | None = None


class PdfInfoRequest(BaseModel):
    path: str


class GenerateTheoryRequest(BaseModel):
    model: str = ""
    instructions: str = ""
    mode: str = "generate"  # 'generate' | 'improve'
    expansion_level: str = ""  # 'fedele' | 'bilanciato' | 'esteso'
    save_to_obsidian: bool | None = None


class RepairSvgsRequest(BaseModel):
    model: str = ""


class ChatSendRequest(BaseModel):
    message: str
    model: str = ""


class ChatFlagRequest(BaseModel):
    is_doubt: bool
    topic: str = ""


class DoubtCreateRequest(BaseModel):
    topic: str
    detail: str
    source: str = "manual"


class IntegrateDoubtsRequest(BaseModel):
    model: str = ""
    save_to_obsidian: bool = True


class ProposePatchRequest(BaseModel):
    message_id: str | None = None
    doubt_ids: list[str] | None = None
    instruction: str = ""
    model: str = ""
    scope: str = "auto"  # "auto" | "conversation" | "message" | "doubts"
    previous_patch_md: str = ""


class ApplyPatchRequest(BaseModel):
    base_mtime_ns: int | None = None
    target_heading: str = ""
    insert_mode: str = "end_of_section"
    anchor_text: str = ""
    patch_md: str
    doubt_ids: list[str] | None = None
    force: bool = False
    clear_chat: bool = False


class SymbolFixItem(BaseModel):
    old: str
    new: str
    reason: str = ""


class LessonSymbolFixesRequest(BaseModel):
    replacements: list[SymbolFixItem]
    scope: str = "lesson"
    include_notation: bool = True
    dry_run: bool = True


class QuizGenerateRequest(BaseModel):
    model: str = ""
    num_questions: int = Field(default=5, ge=2, le=15)
    include_prior: bool = False


class QuizAttemptRequest(BaseModel):
    answers: list[int]


class QuizAskRequest(BaseModel):
    question: str
    attempt_id: str | None = None
    question_index: int | None = None
    model: str = ""


class ProposeSyllabusRequest(BaseModel):
    source_type: str  # 'raw_text' | 'text_local' | 'pdf_local' | 'obsidian_note'
    path: str = ""
    raw_text: str = ""
    page_start: int | None = None
    page_end: int | None = None
    model: str = ""
    create_lessons: bool = False


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------


def _sse(payload: dict[str, Any]) -> str:
    return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"


def _sse_progress(ev: dict[str, Any]) -> str:
    payload: dict[str, Any] = {
        "type": "progress",
        "phase": ev.get("phase") or "thinking",
        "elapsed_seconds": float(ev.get("elapsed_seconds") or 0.0),
        "chars": int(ev.get("chars") or 0),
        "thinking_tokens": int(ev.get("thinking_tokens") or 0),
    }
    for opt_key in ("queue_position", "queue_total", "active_lesson_id", "active_lesson_label"):
        if opt_key in ev and ev[opt_key] is not None:
            payload[opt_key] = ev[opt_key]
    return _sse(payload)


def _sse_response(gen) -> StreamingResponse:
    return StreamingResponse(
        gen,
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )


def _vault_root(conn) -> Path:
    return Path(get_setting(conn, "vault_path")).expanduser()


def _materials_root(conn) -> Path | None:
    raw = get_setting(conn, "materials_path", "").strip()
    if not raw:
        return None
    return Path(raw).expanduser().resolve()


def _resolve_source_path(
    source_type: str,
    stored_path: str,
    materials_root: Path | None = None,
    uploads_dir: Path | None = None,
) -> Path:
    """Resolve stored source path (relative or legacy absolute) safely."""
    raw = (stored_path or "").strip()
    if not raw:
        raise ValueError("Percorso fonte vuoto")

    if source_type in ("pdf_upload", "image_upload"):
        u_root = (uploads_dir or UPLOADS_DIR).resolve()
        candidate = Path(raw).expanduser()
        if not candidate.is_absolute():
            resolved = (u_root / candidate).resolve()
            if not resolved.is_relative_to(u_root):
                raise ValueError("Percorso upload non valido")
            return resolved
        resolved_cand = candidate.resolve()
        if resolved_cand.is_relative_to(u_root):
            return resolved_cand
        fallback = (u_root / candidate.name).resolve()
        if fallback.is_relative_to(u_root) and fallback.is_file():
            return fallback
        raise ValueError("Percorso upload fuori dalla cartella consentita")

    if source_type == "pdf_local":
        candidate = Path(raw).expanduser()
        if not candidate.is_absolute():
            if materials_root is None:
                raise ValueError("Percorso relativo ma materials_path non configurato")
            m_root = materials_root.resolve()
            resolved = (m_root / candidate).resolve()
            if not resolved.is_relative_to(m_root):
                raise ValueError("Percorso materiali non valido")
            return resolved
        resolved_cand = candidate.resolve()
        if materials_root is not None:
            m_root = materials_root.resolve()
            if not resolved_cand.is_relative_to(m_root):
                raise ValueError("Percorso PDF locale fuori dalla cartella Materiali configurata")
        return resolved_cand

    return Path(raw).expanduser()


def _store_source_path(
    source_type: str,
    file_path: Path,
    materials_root: Path | None = None,
    uploads_dir: Path | None = None,
) -> str:
    """Store source path relative to UPLOADS_DIR or materials_root when possible."""
    resolved = file_path.expanduser().resolve()
    if source_type in ("pdf_upload", "image_upload"):
        u_root = (uploads_dir or UPLOADS_DIR).resolve()
        if resolved.is_relative_to(u_root):
            return resolved.relative_to(u_root).as_posix()
        return str(resolved)

    if source_type == "pdf_local" and materials_root is not None:
        m_root = materials_root.resolve()
        if resolved.is_relative_to(m_root):
            return resolved.relative_to(m_root).as_posix()
    return str(resolved)


def _get_course_or_404(conn, course_id: str) -> dict[str, Any]:
    row = conn.execute("SELECT * FROM courses WHERE id = ?", (course_id,)).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Corso non trovato")
    return dict(row)


def _get_lesson_or_404(conn, lesson_id: str) -> dict[str, Any]:
    row = conn.execute("SELECT * FROM lessons WHERE id = ?", (lesson_id,)).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Lezione non trovata")
    return dict(row)


def _resolve_obsidian_stem(
    lesson_row: dict[str, Any],
    root: Path | None,
    course_folder: str = "",
) -> str:
    rel = (lesson_row.get("obsidian_rel_path") or "").strip()
    stem = ""
    if rel:
        if root is not None:
            try:
                p = obsidian.safe_vault_path(root, rel)
                if p.is_file():
                    stem = p.stem
            except ValueError:
                pass
        else:
            stem = Path(rel).stem
    if not stem and root is not None and course_folder.strip():
        try:
            match = obsidian.find_existing_lesson_note(
                root,
                course_folder,
                "",
                lesson_row.get("number_prefix") or "",
                lesson_row.get("title") or "",
            )
            if match is not None:
                stem = match.stem
        except Exception:
            pass
    return stem


def _get_prior_lessons(
    conn,
    course_id: str,
    position: int,
    *,
    vault_root: Path | None = None,
    course_folder: str = "",
) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT id, position, number_prefix, title, status, obsidian_rel_path FROM lessons "
        "WHERE course_id = ? AND position < ? ORDER BY position ASC, created_at ASC, id ASC",
        (course_id, position),
    ).fetchall()
    root = vault_root.expanduser().resolve() if vault_root and vault_root.is_dir() else None
    result: list[dict[str, Any]] = []
    for r in rows:
        d = dict(r)
        d["obsidian_stem"] = _resolve_obsidian_stem(d, root, course_folder)
        result.append(d)
    return result


def _get_recent_prior_lessons_content(
    conn,
    course_id: str,
    position: int,
    *,
    vault_root: Path | None = None,
    course_folder: str = "",
    limit: int = 2,
) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT id, position, number_prefix, title, status, obsidian_rel_path, content_md FROM lessons "
        "WHERE course_id = ? AND position < ? AND TRIM(COALESCE(content_md, '')) != '' "
        "ORDER BY position DESC, created_at DESC, id DESC LIMIT ?",
        (course_id, position, max(1, int(limit))),
    ).fetchall()
    root = vault_root.expanduser().resolve() if vault_root and vault_root.is_dir() else None
    result: list[dict[str, Any]] = []
    for r in reversed(rows):
        d = dict(r)
        d["obsidian_stem"] = _resolve_obsidian_stem(d, root, course_folder)
        result.append(d)
    return result


def _get_upcoming_lessons(
    conn,
    course_id: str,
    position: int,
    *,
    limit: int = 3,
) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT id, position, number_prefix, title FROM lessons "
        "WHERE course_id = ? AND position > ? ORDER BY position ASC, created_at ASC, id ASC LIMIT ?",
        (course_id, position, max(1, int(limit))),
    ).fetchall()
    return [dict(r) for r in rows]


def _sync_course_notation_from_vault(
    conn,
    course: dict[str, Any],
    root: Path | None = None,
) -> dict[str, Any]:
    """Sync course notation from `<course_folder>/_notazione.md` when the vault note is newer or DB is empty."""
    folder = (course.get("obsidian_folder") or "").strip()
    if not folder:
        return course
    vault_root = root or _vault_root(conn)
    try:
        vault_note = obsidian.read_course_notation(vault_root, folder)
    except Exception:
        return course
    if not vault_note:
        return course
    vault_body = (vault_note.get("body") or "").strip()
    if not vault_body:
        return course

    db_md = (course.get("notation_md") or "").strip()
    db_ts = course.get("notation_updated_at") or ""
    vault_ts = vault_note.get("mtime_iso") or now_iso()

    if not db_md or (vault_ts > db_ts and vault_body != db_md):
        conn.execute(
            "UPDATE courses SET notation_md = ?, notation_updated_at = ? WHERE id = ?",
            (vault_note["body"], vault_ts, course["id"]),
        )
        updated = dict(course)
        updated["notation_md"] = vault_note["body"]
        updated["notation_updated_at"] = vault_ts
        return updated
    return course


def _get_filtered_notation_for_lesson(
    conn,
    course: dict[str, Any],
    lesson: dict[str, Any],
    prior: list[dict[str, Any]],
    root: Path | None = None,
    focus_text: str = "",
) -> str:
    """Return chronologically filtered notation for lesson N (only symbols <= N)."""
    synced_course = _sync_course_notation_from_vault(conn, course, root=root)
    notation_md = synced_course.get("notation_md") or ""
    if not notation_md.strip():
        return ""
    prior_prefixes: set[str] = set()
    for p in prior:
        pref = str(p.get("number_prefix") or "").strip()
        if pref:
            prior_prefixes.add(pref)
        elif p.get("position") is not None:
            prior_prefixes.add(f"{int(p['position']):03d}")
            prior_prefixes.add(str(p["position"]))
    return notation.filter_notation_for_lesson(
        notation_md=notation_md,
        lesson_prefix=lesson.get("number_prefix") or "",
        prior_prefixes=prior_prefixes,
        lesson_position=lesson.get("position"),
        focus_text=focus_text,
    )


def _collect_sources_text(conn, lesson_id: str, vault_root: Path, max_total_chars: int = 58000) -> str:
    rows = conn.execute(
        "SELECT * FROM lesson_sources WHERE lesson_id = ? ORDER BY created_at ASC, id ASC",
        (lesson_id,),
    ).fetchall()
    if not rows:
        return ""

    parts: list[str] = []
    remaining = max_total_chars
    per_source_cap = max(12000, max_total_chars // max(1, len(rows)))

    for src in rows:
        if remaining <= 500:
            break
        cap = min(remaining, per_source_cap)
        stype = src["source_type"]
        label = src["label"]
        extracted_md = (src["extracted_md"] if "extracted_md" in src.keys() else "") or ""
        try:
            if extracted_md.strip():
                block = f"--- FONTE ACQUISITA ({stype}): {label} ---\n{extracted_md[:cap]}"
            elif stype in ("pdf_upload", "pdf_local"):
                mat_root = _materials_root(conn)
                resolved_pdf = _resolve_source_path(stype, src["path"], mat_root)
                txt = pdf_utils.extract_pdf_text(
                    str(resolved_pdf),
                    page_start=src["page_start"],
                    page_end=src["page_end"],
                    max_chars=cap,
                )
                page_info = ""
                if src["page_start"] or src["page_end"]:
                    page_info = f" (pag. {src['page_start'] or 1}-{src['page_end'] or 'fine'})"
                block = f"--- FONTE PDF: {label}{page_info} ---\n{txt}"
            elif stype == "obsidian_note":
                note = obsidian.read_vault_note(vault_root, src["path"])
                body = note["body"][:cap]
                block = f"--- FONTE OBSIDIAN: {label} ({src['path']}) ---\n{body}"
            elif stype == "image_upload":
                block = f"--- FONTE IMMAGINE NON ANCORA ESTRATTA: {label} (esegui estrazione Vision) ---"
            else:
                continue
            parts.append(block)
            remaining -= len(block)
        except Exception as exc:
            parts.append(f"--- FONTE NON LEGGIBILE: {label} ({exc}) ---")

    return "\n\n".join(parts)


def _format_lesson_summary(conn, lesson_row: dict[str, Any]) -> dict[str, Any]:
    lid = lesson_row["id"]
    src_cnt = conn.execute(
        "SELECT COUNT(*) AS c FROM lesson_sources WHERE lesson_id = ?", (lid,)
    ).fetchone()["c"]
    doubt_cnt = conn.execute(
        "SELECT COUNT(*) AS c FROM lesson_doubts WHERE lesson_id = ? AND integrated = 0", (lid,)
    ).fetchone()["c"]
    total_doubts = conn.execute(
        "SELECT COUNT(*) AS c FROM lesson_doubts WHERE lesson_id = ?", (lid,)
    ).fetchone()["c"]
    best_attempt = conn.execute(
        "SELECT score, total, created_at FROM quiz_attempts WHERE lesson_id = ? "
        "ORDER BY CAST(score AS REAL) / CASE WHEN total > 0 THEN total ELSE 1 END DESC, created_at DESC, id DESC LIMIT 1",
        (lid,),
    ).fetchone()
    quiz_cnt = conn.execute(
        "SELECT COUNT(*) AS c FROM quizzes WHERE lesson_id = ?", (lid,)
    ).fetchone()["c"]

    out = dict(lesson_row)
    out["sources_count"] = src_cnt
    out["pending_doubts_count"] = doubt_cnt
    out["total_doubts_count"] = total_doubts
    out["quizzes_count"] = quiz_cnt
    out["best_quiz"] = dict(best_attempt) if best_attempt else None
    out["has_content"] = bool((lesson_row.get("content_md") or "").strip())
    return out


# ---------------------------------------------------------------------------
# Basic & settings routes
# ---------------------------------------------------------------------------


def _vault_name_override(conn) -> str:
    return (get_setting(conn, "obsidian_vault_name", "") or "").strip()


def _resolved_vault_name(raw_settings: dict[str, str]) -> str:
    override = (raw_settings.get("obsidian_vault_name") or "").strip()
    if override:
        return override
    vp = (raw_settings.get("vault_path") or "").strip()
    if not vp:
        return ""
    try:
        return Path(vp).expanduser().resolve().name
    except Exception:
        return Path(vp).name


_STATIC_ASSET_RE = re.compile(r'((?:href|src)="/static/([^"?]+))(?:\?[^"]*)?(")')


@app.get("/")
def serve_index():
    index_path = STATIC_DIR / "index.html"
    if not index_path.is_file():
        raise HTTPException(status_code=404, detail="Frontend non trovato")
    ver = _compute_code_version()
    html = index_path.read_text(encoding="utf-8")
    html = _STATIC_ASSET_RE.sub(lambda m: f'{m.group(1)}?v={ver}{m.group(3)}', html)
    return HTMLResponse(content=html, headers=NO_CACHE_HEADERS)


@app.get("/api/health")
def health():
    disk_ver = _compute_code_version()
    vision_model = DEFAULT_VISION_MODEL
    try:
        with get_db() as conn:
            vision_model = (
                get_setting(conn, "vision_model", DEFAULT_VISION_MODEL)
                or DEFAULT_VISION_MODEL
            )
    except Exception:
        pass
    return {
        "status": "ok",
        "ok": True,
        "pid": os.getpid(),
        "version": STARTUP_CODE_VERSION,
        "disk_version": disk_ver,
        "stale": STARTUP_CODE_VERSION != disk_ver,
        "vision_model": vision_model,
        "webdav_enabled": is_webdav_enabled(),
        "webdav_path": get_webdav_path(),
    }


def _public_settings(raw_settings: dict[str, str]) -> dict[str, Any]:
    """Return settings dictionary with sync_token masked so secrets never leak over /api/settings."""
    out: dict[str, Any] = dict(raw_settings)
    raw_token = out.get("sync_token") or ""
    out["sync_token_set"] = bool(raw_token)
    out["sync_token_hint"] = (raw_token[:4] + "***") if raw_token else ""
    out["sync_token"] = ""
    return out


@app.get("/api/settings")
def api_get_settings():
    with get_db() as conn:
        raw_settings = get_all_settings(conn)
    vault_ok = Path(raw_settings.get("vault_path", "")).expanduser().is_dir()
    mat_raw = (raw_settings.get("materials_path") or "").strip()
    mat_ok = bool(mat_raw) and Path(mat_raw).expanduser().is_dir()
    return {
        "settings": _public_settings(raw_settings),
        "vault_exists": vault_ok,
        "materials_exists": mat_ok,
        "resolved_vault_name": _resolved_vault_name(raw_settings),
    }


def _update_setting_if_changed(conn, key: str, new_value: str) -> bool:
    """Persist setting only if absent or changed, avoiding false LWW timestamp bumps."""
    row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    if row is not None and row["value"] == new_value:
        return False
    set_setting(conn, key, new_value)
    return True


@app.put("/api/settings")
async def api_update_settings(payload: SettingsUpdate):
    syncable_changed = False
    with get_db() as conn:
        updates: list[tuple[str, str]] = []
        if payload.vault_path is not None:
            updates.append(("vault_path", payload.vault_path.strip()))
        if payload.obsidian_vault_name is not None:
            updates.append(("obsidian_vault_name", payload.obsidian_vault_name.strip()))
        if payload.ui_theme is not None:
            theme_val = payload.ui_theme.strip().lower()
            if theme_val not in ("dark", "carta"):
                raise HTTPException(
                    status_code=400,
                    detail="Tema non valido (usa: dark, carta)",
                )
            updates.append(("ui_theme", theme_val))
        if payload.materials_path is not None:
            updates.append(("materials_path", payload.materials_path.strip()))
        if payload.theory_model is not None:
            updates.append(("theory_model", payload.theory_model.strip()))
        if payload.chat_model is not None:
            updates.append(("chat_model", payload.chat_model.strip()))
        if payload.quiz_model is not None:
            quiz_model_val = payload.quiz_model.strip()
            updates.append(("quiz_model", quiz_model_val))
            if payload.fast_model is None:
                updates.append(("fast_model", quiz_model_val))
        if payload.quiz_ask_model is not None:
            updates.append(("quiz_ask_model", payload.quiz_ask_model.strip()))
        if payload.exam_model is not None:
            updates.append(("exam_model", payload.exam_model.strip()))
        if payload.planner_model is not None:
            updates.append(("planner_model", payload.planner_model.strip()))
        if payload.fast_model is not None:
            updates.append(("fast_model", payload.fast_model.strip()))
        if payload.vision_model is not None:
            updates.append(("vision_model", payload.vision_model.strip()))
        if payload.theory_expansion is not None:
            exp_val = payload.theory_expansion.strip().lower()
            if exp_val not in prompts.THEORY_EXPANSION_LEVELS:
                raise HTTPException(
                    status_code=400,
                    detail="Livello di espansione non valido (usa: fedele, bilanciato, esteso)",
                )
            updates.append(("theory_expansion", exp_val))
        if payload.theory_mode is not None:
            mode_val = payload.theory_mode.strip().lower()
            if mode_val not in ("generate", "improve"):
                raise HTTPException(
                    status_code=400,
                    detail="Modalità teoria non valida (usa: generate, improve)",
                )
            updates.append(("theory_mode", mode_val))
        if payload.auto_save_obsidian is not None:
            updates.append(("auto_save_obsidian", payload.auto_save_obsidian.strip().lower()))
        if payload.auto_save_capture is not None:
            cap_val = payload.auto_save_capture.strip().lower()
            if cap_val not in ("true", "false"):
                raise HTTPException(
                    status_code=400,
                    detail="Valore non valido per auto_save_capture (usa: true, false)",
                )
            updates.append(("auto_save_capture", cap_val))
        if payload.sync_enabled is not None:
            updates.append(("sync_enabled", payload.sync_enabled.strip().lower()))
        sync_creds_changed = False
        if payload.sync_server_url is not None:
            clean_url = payload.sync_server_url.strip().rstrip("/")
            if clean_url:
                parsed = urllib.parse.urlparse(clean_url)
                if parsed.scheme.lower() not in ("http", "https") or not parsed.netloc:
                    raise HTTPException(
                        status_code=400,
                        detail="URL server sync non valido (usa http:// o https://)",
                    )
            updates.append(("sync_server_url", clean_url))
            sync_creds_changed = True
        if payload.sync_fallback_rclone is not None:
            updates.append(("sync_fallback_rclone", payload.sync_fallback_rclone.strip().rstrip("/")))
        if payload.sync_token is not None:
            tok_val = payload.sync_token.strip()
            if tok_val and "***" not in tok_val:
                updates.append(("sync_token", tok_val))
                sync_creds_changed = True

        for key, value in updates:
            if _update_setting_if_changed(conn, key, value) and is_syncable_setting(key):
                syncable_changed = True

        raw_settings = get_all_settings(conn)

    if sync_creds_changed:
        sync_client.reset_auth_pause()
    if syncable_changed:
        sync_client.schedule_push()

    vault_ok = Path(raw_settings.get("vault_path", "")).expanduser().is_dir()
    mat_raw = (raw_settings.get("materials_path") or "").strip()
    mat_ok = bool(mat_raw) and Path(mat_raw).expanduser().is_dir()
    return {
        "settings": _public_settings(raw_settings),
        "vault_exists": vault_ok,
        "materials_exists": mat_ok,
        "resolved_vault_name": _resolved_vault_name(raw_settings),
    }


@app.get("/api/usage")
def api_usage_stats():
    return usage.get_usage_stats()


@app.get("/api/quota")
def api_quota():
    with get_db() as conn:
        theory_model = get_setting(conn, "theory_model", DEFAULT_THEORY_MODEL)
        chat_model = get_setting(conn, "chat_model") or theory_model
        quiz_model = get_setting(conn, "quiz_model") or get_setting(conn, "fast_model", DEFAULT_FAST_MODEL)
        quiz_ask_model = get_setting(conn, "quiz_ask_model") or chat_model
        exam_model = get_setting(conn, "exam_model") or theory_model
        planner_model = get_setting(conn, "planner_model") or chat_model
        vision_model = get_setting(conn, "vision_model", DEFAULT_VISION_MODEL) or DEFAULT_VISION_MODEL
    report = quota.build_quota_report()
    report["teo_pools"] = {
        "theory": quota.model_pool(theory_model),
        "chat": quota.model_pool(chat_model),
        "quiz": quota.model_pool(quiz_model),
        "quiz_ask": quota.model_pool(quiz_ask_model),
        "exam": quota.model_pool(exam_model),
        "planner": quota.model_pool(planner_model),
        "vision": quota.model_pool(vision_model),
    }
    return report


@app.post("/api/quota/refresh")
async def api_quota_refresh():
    await quota.refresh_quota(force=True)
    return api_quota()


@app.put("/api/usage/settings")
async def api_update_usage_settings(payload: UsageSettingsUpdate):
    syncable_changed = False
    with get_db() as conn:
        for key, val in payload.model_dump(exclude_none=True).items():
            if _update_setting_if_changed(conn, key, str(int(val))) and is_syncable_setting(key):
                syncable_changed = True
    if syncable_changed:
        sync_client.schedule_push()
    return usage.get_usage_stats()


@app.get("/api/models")
async def api_list_models(refresh: bool = False):
    models = await agy_client.list_models(force=refresh)
    return {"models": models}


# ---------------------------------------------------------------------------
# Obsidian Vault browser & asset serving
# ---------------------------------------------------------------------------


@app.get("/api/vault/folders")
def api_vault_folders():
    with get_db() as conn:
        root = _vault_root(conn)
    try:
        folders = obsidian.list_vault_folders(root)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    return {"vault_path": str(root), "folders": folders}


@app.get("/api/vault/notes")
def api_vault_notes(folder: str = "", recursive: bool = False):
    with get_db() as conn:
        root = _vault_root(conn)
    try:
        notes = obsidian.list_vault_notes(root, folder=folder, recursive=recursive)
    except (FileNotFoundError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return {"notes": notes}


@app.get("/api/vault/note")
def api_vault_read_note(rel_path: str = Query(...)):
    with get_db() as conn:
        root = _vault_root(conn)
    try:
        note = obsidian.read_vault_note(root, rel_path)
    except (FileNotFoundError, ValueError) as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    return note


@app.get("/api/vault/asset")
def api_vault_asset(filename: str = Query(...), course_folder: str = ""):
    with get_db() as conn:
        root = _vault_root(conn)
    resolved = obsidian.resolve_attachment(root, course_folder, filename)
    if not resolved:
        raise HTTPException(status_code=404, detail="Allegato non trovato")
    return FileResponse(resolved, headers={"Cache-Control": "no-store"})


# ---------------------------------------------------------------------------
# Courses & Obsidian Import
# ---------------------------------------------------------------------------


@app.get("/api/courses")
def api_list_courses():
    with get_db() as conn:
        rows = conn.execute(
            """
            SELECT c.*,
                   COALESCE(ls.total_lessons, 0) AS total_lessons,
                   COALESCE(ls.completed_lessons, 0) AS completed_lessons,
                   COALESCE(ls.in_progress_lessons, 0) AS in_progress_lessons,
                   COALESCE(ls.last_lesson_updated_at, '') AS last_lesson_updated_at,
                   COALESCE(db.pending_doubts, 0) AS pending_doubts,
                   COALESCE(eb.exam_items_count, 0) AS exam_items_count
            FROM courses c
            LEFT JOIN (
                SELECT course_id,
                       COUNT(*) AS total_lessons,
                       SUM(CASE WHEN status = 'completata' THEN 1 ELSE 0 END) AS completed_lessons,
                       SUM(CASE WHEN status = 'in_corso' THEN 1 ELSE 0 END) AS in_progress_lessons,
                       MAX(updated_at) AS last_lesson_updated_at
                FROM lessons
                GROUP BY course_id
            ) ls ON ls.course_id = c.id
            LEFT JOIN (
                SELECT l.course_id, COUNT(*) AS pending_doubts
                FROM lesson_doubts d
                JOIN lessons l ON l.id = d.lesson_id
                WHERE d.integrated = 0
                GROUP BY l.course_id
            ) db ON db.course_id = c.id
            LEFT JOIN (
                SELECT course_id, COUNT(*) AS exam_items_count
                FROM exam_bank_items
                GROUP BY course_id
            ) eb ON eb.course_id = c.id
            ORDER BY c.created_at DESC, c.id DESC
            """
        ).fetchall()
    return {"courses": [dict(r) for r in rows]}


@app.get("/api/dashboard/today")
def api_dashboard_today():
    today = date.today()
    today_iso = today.isoformat()
    with get_db() as conn:
        raw_settings = get_all_settings(conn)
        root = _vault_root(conn)
        vault_exists = root.is_dir()
        vault_override = (raw_settings.get("obsidian_vault_name") or "").strip()
        vault_name = _resolved_vault_name(raw_settings)

        course_rows = conn.execute(
            """
            SELECT c.*,
                   COALESCE(ls.total_lessons, 0) AS total_lessons,
                   COALESCE(ls.completed_lessons, 0) AS completed_lessons,
                   COALESCE(ls.in_progress_lessons, 0) AS in_progress_lessons,
                   COALESCE(ls.last_lesson_updated_at, '') AS last_lesson_updated_at,
                   COALESCE(db.pending_doubts, 0) AS pending_doubts,
                   COALESCE(eb.exam_items_count, 0) AS exam_items_count
            FROM courses c
            LEFT JOIN (
                SELECT course_id,
                       COUNT(*) AS total_lessons,
                       SUM(CASE WHEN status = 'completata' THEN 1 ELSE 0 END) AS completed_lessons,
                       SUM(CASE WHEN status = 'in_corso' THEN 1 ELSE 0 END) AS in_progress_lessons,
                       MAX(updated_at) AS last_lesson_updated_at
                FROM lessons
                GROUP BY course_id
            ) ls ON ls.course_id = c.id
            LEFT JOIN (
                SELECT l.course_id, COUNT(*) AS pending_doubts
                FROM lesson_doubts d
                JOIN lessons l ON l.id = d.lesson_id
                WHERE d.integrated = 0
                GROUP BY l.course_id
            ) db ON db.course_id = c.id
            LEFT JOIN (
                SELECT course_id, COUNT(*) AS exam_items_count
                FROM exam_bank_items
                GROUP BY course_id
            ) eb ON eb.course_id = c.id
            ORDER BY ls.last_lesson_updated_at DESC, c.created_at DESC
            """
        ).fetchall()

        courses_map = {r["id"]: r["name"] for r in course_rows}
        courses: list[dict[str, Any]] = []
        resume_candidates: list[dict[str, Any]] = []
        for cr in course_rows:
            cdict = dict(cr)
            last_row = conn.execute(
                """
                SELECT id, course_id, position, number_prefix, title, status,
                       obsidian_rel_path, updated_at
                FROM lessons
                WHERE course_id = ?
                ORDER BY CASE WHEN status = 'in_corso' THEN 0 ELSE 1 END ASC,
                         updated_at DESC, position ASC
                LIMIT 1
                """,
                (cr["id"],),
            ).fetchone()
            last_lesson = None
            if last_row:
                ld = dict(last_row)
                ld["course_name"] = cr["name"]
                missing = _is_obsidian_note_missing(root, vault_exists, ld.get("obsidian_rel_path"))
                ld["obsidian_missing"] = missing
                ld["obsidian_uri"] = (
                    obsidian.build_obsidian_uri(root, ld.get("obsidian_rel_path") or "", vault_override)
                    if ld.get("obsidian_rel_path") and not missing
                    else ""
                )
                last_lesson = ld
                resume_candidates.append(ld)
            cdict["last_lesson"] = last_lesson
            courses.append(cdict)

        resume_lesson = None
        if resume_candidates:
            wip = [x for x in resume_candidates if x.get("status") == "in_corso"]
            pool = wip if wip else resume_candidates
            pool.sort(key=lambda x: x.get("updated_at") or "", reverse=True)
            resume_lesson = pool[0]

        exam_rows = conn.execute(
            """
            SELECT * FROM calendar_exams
            WHERE status = 'pianificato' AND exam_date >= ?
            ORDER BY exam_date ASC, start_time ASC
            LIMIT 5
            """,
            (today_iso,),
        ).fetchall()
        upcoming_exams = []
        for er in exam_rows:
            ex = planner_service.serialize_exam(er, courses_map)
            ex["days_left"] = (planner_service.parse_iso_date(ex["exam_date"]) - today).days
            upcoming_exams.append(ex)
        exams_map = {e["id"]: e for e in upcoming_exams}

        goal_rows = conn.execute(
            """
            SELECT * FROM study_goals
            WHERE granularity = 'daily' AND target_date = ?
            ORDER BY CASE WHEN status = 'todo' THEN 0 ELSE 1 END ASC,
                     sort_order ASC, created_at ASC
            """,
            (today_iso,),
        ).fetchall()
        today_goals = [
            planner_service.serialize_goal(gr, courses_map, exams_map)
            for gr in goal_rows
        ]

        pending_doubts_total = conn.execute(
            "SELECT COUNT(*) FROM lesson_doubts WHERE integrated = 0"
        ).fetchone()[0]
        capture_jobs_total = conn.execute("SELECT COUNT(*) FROM capture_jobs").fetchone()[0]
        capture_jobs_pending = conn.execute(
            "SELECT COUNT(*) FROM capture_jobs WHERE status IN ('uploaded', 'queued', 'processing', 'pending', 'running')"
        ).fetchone()[0]

    return {
        "today": today_iso,
        "courses": courses,
        "resume_lesson": resume_lesson,
        "upcoming_exams": upcoming_exams,
        "today_goals": today_goals,
        "activity": {
            "pending_doubts_total": pending_doubts_total,
            "capture_jobs_pending": capture_jobs_pending,
            "capture_jobs_total": capture_jobs_total,
        },
        "vault": {
            "exists": vault_exists,
            "path": raw_settings.get("vault_path", ""),
            "vault_name": vault_name,
        },
    }


@app.post("/api/courses")
def api_create_course(payload: CourseCreate):
    if not payload.name.strip():
        raise HTTPException(status_code=400, detail="Il nome del corso è obbligatorio")
    with get_db() as conn:
        cid = new_id()
        conn.execute(
            "INSERT INTO courses (id, name, obsidian_folder, description, created_at) VALUES (?, ?, ?, ?, ?)",
            (cid, payload.name.strip(), payload.obsidian_folder.strip(), payload.description.strip(), now_iso()),
        )
        course = _get_course_or_404(conn, cid)
    sync_client.schedule_push()
    return {"course": course}


@app.delete("/api/courses/{course_id}")
def api_delete_course(course_id: str):
    upload_paths_to_unlink: list[Path] = []
    u_root = UPLOADS_DIR.resolve()
    with get_db() as conn:
        _get_course_or_404(conn, course_id)
        src_rows = conn.execute(
            "SELECT s.source_type, s.path FROM lesson_sources s "
            "JOIN lessons l ON l.id = s.lesson_id "
            "WHERE l.course_id = ? AND s.source_type IN ('pdf_upload', 'image_upload')",
            (course_id,),
        ).fetchall()
        for sr in src_rows:
            try:
                p = _resolve_source_path(sr["source_type"], sr["path"])
                if p.resolve().is_relative_to(u_root):
                    upload_paths_to_unlink.append(p)
            except ValueError:
                pass
        record_deletion_cascade(conn, "courses", course_id)
        conn.execute("DELETE FROM courses WHERE id = ?", (course_id,))
    for p in upload_paths_to_unlink:
        p.unlink(missing_ok=True)
    exams_dir = (u_root / "exams" / course_id).resolve()
    if exams_dir.is_relative_to(u_root) and exams_dir.is_dir():
        shutil.rmtree(exams_dir, ignore_errors=True)
    sync_client.schedule_push()
    return {"deleted": True}


@app.post("/api/courses/import-obsidian")
def api_import_obsidian_course(payload: ObsidianImportRequest):
    folder = payload.folder.strip().strip("/")
    with get_db() as conn:
        root = _vault_root(conn)
        try:
            notes = obsidian.list_vault_notes(root, folder=folder, recursive=False)
        except (FileNotFoundError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=str(exc))

        course_name = payload.name.strip() or (Path(folder).name if folder else "Corso Obsidian")
        existing_course = conn.execute(
            "SELECT * FROM courses WHERE obsidian_folder = ?", (folder,)
        ).fetchone()
        if existing_course:
            course_id = existing_course["id"]
        else:
            course_id = new_id()
            conn.execute(
                "INSERT INTO courses (id, name, obsidian_folder, description, created_at) VALUES (?, ?, ?, ?, ?)",
                (course_id, course_name, folder, f"Sincronizzato da Obsidian: {folder}", now_iso()),
            )

        max_pos_row = conn.execute(
            "SELECT COALESCE(MAX(position), 0) AS m FROM lessons WHERE course_id = ?", (course_id,)
        ).fetchone()
        next_pos = int(max_pos_row["m"]) + 1

        imported_count = 0
        updated_count = 0

        for n in notes:
            note_data = obsidian.read_vault_note(root, n["rel_path"])
            clean_title = obsidian.sanitize_obsidian_title(note_data["title"])
            clean_prefix = obsidian.sanitize_filename(n["number_prefix"], fallback="") if n["number_prefix"] else ""
            raw_status = str(note_data["meta"].get("status") or "").strip().lower()
            if raw_status in ("completata", "done", "fatto"):
                mapped_status = "completata"
            elif raw_status in ("bozza", "in_corso", "draft"):
                mapped_status = "in_corso"
            else:
                mapped_status = "da_fare"

            existing_lesson = conn.execute(
                "SELECT * FROM lessons WHERE course_id = ? AND obsidian_rel_path = ?",
                (course_id, n["rel_path"]),
            ).fetchone()

            if existing_lesson:
                if payload.sync_content or not (existing_lesson["content_md"] or "").strip():
                    conn.execute(
                        "UPDATE lessons SET title = ?, number_prefix = ?, content_md = ?, updated_at = ? WHERE id = ?",
                        (clean_title, clean_prefix, note_data["body"], now_iso(), existing_lesson["id"]),
                    )
                updated_count += 1
            else:
                ts = now_iso()
                conn.execute(
                    "INSERT INTO lessons (id, course_id, position, number_prefix, title, status, obsidian_rel_path, content_md, created_at, updated_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        new_id(),
                        course_id,
                        next_pos,
                        clean_prefix,
                        clean_title,
                        mapped_status,
                        n["rel_path"],
                        note_data["body"],
                        ts,
                        ts,
                    ),
                )
                next_pos += 1
                imported_count += 1

        course = _get_course_or_404(conn, course_id)
    if imported_count > 0 or updated_count > 0:
        sync_client.schedule_push()
    return {
        "course": course,
        "imported_count": imported_count,
        "updated_count": updated_count,
        "total_notes": len(notes),
    }


# ---------------------------------------------------------------------------
# Lessons CRUD
# ---------------------------------------------------------------------------


def _is_obsidian_note_missing(root: Path, vault_exists: bool, rel_path: str | None) -> bool:
    """Return True when a linked Obsidian relative path cannot be resolved to an existing file."""
    rel = (rel_path or "").strip()
    if not vault_exists or not rel:
        return False
    try:
        return not obsidian.safe_vault_path(root, rel).is_file()
    except ValueError:
        return True


@app.get("/api/courses/{course_id}/lessons")
def api_list_lessons(course_id: str):
    with get_db() as conn:
        course = _sync_course_notation_from_vault(conn, _get_course_or_404(conn, course_id))
        root = _vault_root(conn)
        vault_override = _vault_name_override(conn)
        vault_exists = root.is_dir()
        rows = conn.execute(
            """
            SELECT l.id, l.course_id, l.position, l.number_prefix, l.title, l.status,
                   l.obsidian_rel_path, l.created_at, l.updated_at,
                   LENGTH(COALESCE(l.content_md, '')) AS content_length,
                   CASE WHEN LENGTH(TRIM(COALESCE(l.content_md, ''))) > 0 THEN 1 ELSE 0 END AS has_content,
                   COALESCE(src.c, 0) AS sources_count,
                   COALESCE(dbt.pending_c, 0) AS pending_doubts_count,
                   COALESCE(dbt.total_c, 0) AS total_doubts_count,
                   COALESCE(qz.c, 0) AS quizzes_count
            FROM lessons l
            LEFT JOIN (
                SELECT lesson_id, COUNT(*) AS c FROM lesson_sources GROUP BY lesson_id
            ) src ON src.lesson_id = l.id
            LEFT JOIN (
                SELECT lesson_id,
                       SUM(CASE WHEN integrated = 0 THEN 1 ELSE 0 END) AS pending_c,
                       COUNT(*) AS total_c
                FROM lesson_doubts
                GROUP BY lesson_id
            ) dbt ON dbt.lesson_id = l.id
            LEFT JOIN (
                SELECT lesson_id, COUNT(*) AS c FROM quizzes GROUP BY lesson_id
            ) qz ON qz.lesson_id = l.id
            WHERE l.course_id = ?
            ORDER BY l.position ASC, l.created_at ASC, l.id ASC
            """,
            (course_id,),
        ).fetchall()
        attempt_rows = conn.execute(
            """
            SELECT qa.lesson_id, qa.score, qa.total, qa.created_at, qa.id
            FROM quiz_attempts qa
            JOIN lessons l ON l.id = qa.lesson_id
            WHERE l.course_id = ?
            ORDER BY qa.lesson_id ASC,
                     CAST(qa.score AS REAL) / CASE WHEN qa.total > 0 THEN qa.total ELSE 1 END DESC,
                     qa.created_at DESC,
                     qa.id DESC
            """,
            (course_id,),
        ).fetchall()
        best_by_lesson: dict[str, dict[str, Any]] = {}
        for ar in attempt_rows:
            lid = ar["lesson_id"]
            if lid not in best_by_lesson:
                best_by_lesson[lid] = {
                    "score": ar["score"],
                    "total": ar["total"],
                    "created_at": ar["created_at"],
                }

        lessons: list[dict[str, Any]] = []
        missing_count = 0
        misaligned_count = 0
        for idx, r in enumerate(rows, start=1):
            summary = dict(r)
            summary["has_content"] = bool(summary.get("has_content"))
            summary["best_quiz"] = best_by_lesson.get(summary["id"])
            missing = _is_obsidian_note_missing(root, vault_exists, summary.get("obsidian_rel_path"))
            summary["obsidian_missing"] = missing
            summary["obsidian_uri"] = (
                obsidian.build_obsidian_uri(root, summary.get("obsidian_rel_path") or "", vault_override)
                if summary.get("obsidian_rel_path") and not missing
                else ""
            )
            if missing:
                missing_count += 1
            if summary.get("position") != idx or (summary.get("number_prefix") or "").strip() != f"{idx:03d}":
                misaligned_count += 1
            lessons.append(summary)
    return {
        "course": course,
        "lessons": lessons,
        "alignment": {
            "missing_count": missing_count,
            "misaligned_count": misaligned_count,
            "needs_realign": bool(missing_count > 0 or misaligned_count > 0),
            "vault_available": vault_exists,
        },
    }


@app.get("/api/courses/{course_id}/notation")
def api_get_course_notation(course_id: str):
    with get_db() as conn:
        root = _vault_root(conn)
        course = _sync_course_notation_from_vault(conn, _get_course_or_404(conn, course_id), root=root)
        obs_rel_path = ""
        if (course.get("obsidian_folder") or "").strip():
            try:
                note = obsidian.read_course_notation(root, course["obsidian_folder"])
                if note:
                    obs_rel_path = note["rel_path"]
            except Exception:
                pass
        lesson_rows = conn.execute(
            "SELECT id, position, number_prefix, title, status, content_md, created_at, updated_at "
            "FROM lessons WHERE course_id = ? ORDER BY position ASC, created_at ASC, id ASC",
            (course_id,),
        ).fetchall()
        lessons_info = []
        for lr in lesson_rows:
            has_content = bool((lr["content_md"] or "").strip())
            is_regenerated = has_content and ((lr["updated_at"] or "") > (lr["created_at"] or ""))
            lessons_info.append(
                {
                    "id": lr["id"],
                    "position": lr["position"],
                    "number_prefix": lr["number_prefix"] or "",
                    "title": lr["title"],
                    "status": lr["status"],
                    "has_content": has_content,
                    "is_regenerated": is_regenerated,
                }
            )
    return {
        "course_id": course["id"],
        "course_name": course["name"],
        "obsidian_folder": course.get("obsidian_folder") or "",
        "notation_md": course.get("notation_md") or "",
        "notation_updated_at": course.get("notation_updated_at") or "",
        "obsidian_rel_path": obs_rel_path,
        "lessons": lessons_info,
    }


@app.put("/api/courses/{course_id}/notation")
def api_update_course_notation(course_id: str, payload: CourseNotationUpdate):
    with get_db() as conn:
        course = _get_course_or_404(conn, course_id)
        root = _vault_root(conn)
        ts = now_iso()
        _, body_clean = obsidian.parse_frontmatter(payload.notation_md or "")
        conn.execute(
            "UPDATE courses SET notation_md = ?, notation_updated_at = ? WHERE id = ?",
            (body_clean, ts, course_id),
        )
        auto_save = (
            payload.save_to_obsidian
            if payload.save_to_obsidian is not None
            else (
                get_setting(conn, "auto_save_obsidian", "true") == "true"
                and bool((course.get("obsidian_folder") or "").strip())
            )
        )
        obs_res = None
        if auto_save:
            try:
                obs_res = obsidian.save_course_notation(
                    vault_root=root,
                    course_name=course["name"],
                    course_folder=course.get("obsidian_folder") or "",
                    content_md=body_clean,
                )
            except Exception as exc:
                obs_res = {"error": str(exc)}
    sync_client.schedule_push()
    return {
        "course_id": course_id,
        "notation_md": body_clean,
        "notation_updated_at": ts,
        "obsidian": obs_res,
    }


def _strip_outer_markdown_fence(text: str) -> str:
    stripped = (text or "").strip()
    if stripped.startswith("```"):
        lines = stripped.splitlines()
        if len(lines) >= 2 and lines[0].lstrip().startswith("```") and lines[-1].strip() == "```":
            return "\n".join(lines[1:-1]).strip() + "\n"
    return stripped + ("\n" if stripped else "")


@app.post("/api/courses/{course_id}/notation/generate")
async def api_generate_course_notation(course_id: str, payload: CourseNotationGenerateRequest):
    def _prepare():
        with get_db() as conn:
            root = _vault_root(conn)
            course = _sync_course_notation_from_vault(conn, _get_course_or_404(conn, course_id), root=root)
            selected_ids = [str(lid).strip() for lid in (payload.lesson_ids or []) if str(lid).strip()]
            if selected_ids:
                placeholders = ",".join("?" for _ in selected_ids)
                lessons_rows = [
                    dict(r)
                    for r in conn.execute(
                        f"SELECT id, position, number_prefix, title, content_md FROM lessons "
                        f"WHERE course_id = ? AND id IN ({placeholders}) "
                        f"AND TRIM(COALESCE(content_md, '')) != '' "
                        f"ORDER BY position ASC, created_at ASC, id ASC",
                        (course_id, *selected_ids),
                    ).fetchall()
                ]
                if not lessons_rows:
                    raise HTTPException(
                        status_code=400,
                        detail="Le lezioni selezionate non hanno ancora contenuto testuale.",
                    )
            elif payload.only_regenerated:
                lessons_rows = [
                    dict(r)
                    for r in conn.execute(
                        "SELECT id, position, number_prefix, title, content_md FROM lessons "
                        "WHERE course_id = ? AND TRIM(COALESCE(content_md, '')) != '' "
                        "AND updated_at > created_at "
                        "ORDER BY position ASC, created_at ASC, id ASC",
                        (course_id,),
                    ).fetchall()
                ]
                if not lessons_rows:
                    raise HTTPException(
                        status_code=400,
                        detail="Nessuna lezione rigenerata trovata per questo corso. Seleziona manualmente le lezioni desiderate.",
                    )
            else:
                lessons_rows = [
                    dict(r)
                    for r in conn.execute(
                        "SELECT id, position, number_prefix, title, content_md FROM lessons "
                        "WHERE course_id = ? AND TRIM(COALESCE(content_md, '')) != '' "
                        "ORDER BY position ASC, created_at ASC, id ASC",
                        (course_id,),
                    ).fetchall()
                ]
            model = (
                payload.model.strip()
                or get_setting(conn, "quiz_model")
                or get_setting(conn, "fast_model", DEFAULT_FAST_MODEL)
            )
            auto_save = (
                payload.save_to_obsidian
                if payload.save_to_obsidian is not None
                else (
                    get_setting(conn, "auto_save_obsidian", "true") == "true"
                    and bool((course.get("obsidian_folder") or "").strip())
                )
            )
        return course, root, lessons_rows, model, auto_save

    course, root, lessons_rows, model, auto_save = await asyncio.to_thread(_prepare)

    prompt = prompts.build_notation_generate_prompt(
        course_name=course["name"],
        course_description=course.get("description") or "",
        existing_notation=course.get("notation_md") or "",
        lessons_data=lessons_rows,
        user_instructions=payload.instructions,
    )

    final_text = ""
    usage_data: dict[str, Any] = {}
    async for ev in agy_client.stream_prompt(prompt, model=model, purpose="notazione"):
        if ev["type"] == "error":
            raise HTTPException(status_code=500, detail=ev["message"])
        elif ev["type"] == "done":
            final_text = ev.get("response") or ""
            usage_data = ev.get("usage") or {}

    _, clean_body = obsidian.parse_frontmatter(_strip_outer_markdown_fence(final_text))
    if not clean_body.strip():
        raise HTTPException(status_code=500, detail="Il modello ha restituito una notazione vuota.")

    def _save_generated():
        with get_db() as conn:
            ts = now_iso()
            conn.execute(
                "UPDATE courses SET notation_md = ?, notation_updated_at = ? WHERE id = ?",
                (clean_body, ts, course_id),
            )
            obs_res = None
            if auto_save:
                try:
                    obs_res = obsidian.save_course_notation(
                        vault_root=root,
                        course_name=course["name"],
                        course_folder=course.get("obsidian_folder") or "",
                        content_md=clean_body,
                    )
                except Exception as exc:
                    obs_res = {"error": str(exc)}
        return ts, obs_res

    ts, obs_res = await asyncio.to_thread(_save_generated)
    sync_client.schedule_push()
    return {
        "course_id": course_id,
        "notation_md": clean_body,
        "notation_updated_at": ts,
        "obsidian": obs_res,
        "usage": usage_data,
        "model": model,
        "analyzed_lessons_count": len(lessons_rows),
    }


@app.post("/api/courses/{course_id}/lessons")
def api_create_lesson(course_id: str, payload: LessonCreate):
    clean_title = obsidian.sanitize_obsidian_title(payload.title, fallback="")
    if not clean_title:
        raise HTTPException(
            status_code=400,
            detail="Il titolo della lezione è obbligatorio e non può contenere solo caratteri non validi per Obsidian",
        )
    with get_db() as conn:
        course = _get_course_or_404(conn, course_id)
        if payload.position is None:
            m = conn.execute(
                "SELECT COALESCE(MAX(position), 0) AS m FROM lessons WHERE course_id = ?",
                (course_id,),
            ).fetchone()["m"]
            pos = int(m) + 1
        else:
            pos = payload.position

        prefix = obsidian.sanitize_filename(payload.number_prefix, fallback="") if payload.number_prefix.strip() else ""
        if not prefix:
            prefix = f"{pos:03d}"

        # Check if a matching Obsidian note already exists in the course folder so we link instead of duplicating
        rel_path = payload.obsidian_rel_path.strip()
        content_md = payload.content_md
        if not rel_path and course.get("obsidian_folder"):
            try:
                root = _vault_root(conn)
                match = obsidian.find_existing_lesson_note(
                    root, course["obsidian_folder"], "", prefix, clean_title
                )
                if match:
                    rel_path = str(match.relative_to(root.expanduser().resolve()))
                    if not content_md.strip():
                        content_md = obsidian.read_vault_note(root, rel_path)["body"]
            except Exception:
                pass

        ts = now_iso()
        lid = new_id()
        conn.execute(
            "INSERT INTO lessons (id, course_id, position, number_prefix, title, status, obsidian_rel_path, content_md, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (lid, course_id, pos, prefix, clean_title, payload.status, rel_path, content_md, ts, ts),
        )
        lesson = _format_lesson_summary(conn, _get_lesson_or_404(conn, lid))
    sync_client.schedule_push()
    return {"lesson": lesson}


@app.get("/api/lessons/{lesson_id}")
def api_get_lesson_detail(lesson_id: str):
    with get_db() as conn:
        lesson = _get_lesson_or_404(conn, lesson_id)
        course = _get_course_or_404(conn, lesson["course_id"])
        sources = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM lesson_sources WHERE lesson_id = ? ORDER BY created_at ASC, id ASC", (lesson_id,)
            ).fetchall()
        ]
        doubts = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM lesson_doubts WHERE lesson_id = ? ORDER BY integrated ASC, created_at DESC, id DESC",
                (lesson_id,),
            ).fetchall()
        ]
        course_lessons = [
            dict(r)
            for r in conn.execute(
                "SELECT id, position, number_prefix, title, obsidian_rel_path, content_md "
                "FROM lessons WHERE course_id = ? ORDER BY position ASC, created_at ASC, id ASC",
                (lesson["course_id"],),
            ).fetchall()
        ]
        root = _vault_root(conn)
        vault_override = _vault_name_override(conn)
        prior = _get_prior_lessons(
            conn,
            lesson["course_id"],
            lesson["position"],
            vault_root=root,
            course_folder=course.get("obsidian_folder") or "",
        )
        summary = _format_lesson_summary(conn, lesson)
        missing = _is_obsidian_note_missing(
            root, root.is_dir(), summary.get("obsidian_rel_path")
        )
        summary["obsidian_missing"] = missing
        summary["content_length"] = len(lesson.get("content_md") or "")
        summary["obsidian_uri"] = (
            obsidian.build_obsidian_uri(root, summary.get("obsidian_rel_path") or "", vault_override)
            if summary.get("obsidian_rel_path") and not missing
            else ""
        )
        obsidian_links = obsidian.extract_lesson_links(
            lesson.get("content_md") or "",
            lesson_id,
            course_lessons,
            root,
            course.get("obsidian_folder") or "",
            vault_override,
        )
        obsidian_file_state = obsidian.get_vault_file_state(
            root, summary.get("obsidian_rel_path") or ""
        )
        missing_attachments = obsidian.find_missing_attachments(
            root, course.get("obsidian_folder") or "", lesson.get("content_md") or ""
        )
    return {
        "lesson": summary,
        "course": course,
        "sources": sources,
        "doubts": doubts,
        "prior_lessons": prior,
        "obsidian_links": obsidian_links,
        "obsidian_file_state": obsidian_file_state,
        "missing_attachments": missing_attachments,
    }


@app.get("/api/lessons/{lesson_id}/obsidian-state")
def api_get_lesson_obsidian_state(lesson_id: str):
    with get_db() as conn:
        lesson = _get_lesson_or_404(conn, lesson_id)
        root = _vault_root(conn)
        vault_override = _vault_name_override(conn)
        rel = (lesson.get("obsidian_rel_path") or "").strip()
        file_state = obsidian.get_vault_file_state(root, rel)
        uri = (
            obsidian.build_obsidian_uri(root, rel, vault_override)
            if rel and file_state.get("exists")
            else ""
        )
    return {
        "lesson_id": lesson_id,
        "obsidian_rel_path": rel,
        "obsidian_uri": uri,
        "file_state": file_state,
        "lesson_updated_at": lesson.get("updated_at") or "",
    }


@app.patch("/api/lessons/{lesson_id}")
def api_update_lesson(lesson_id: str, payload: LessonUpdate):
    with get_db() as conn:
        lesson = _get_lesson_or_404(conn, lesson_id)
        if payload.title is not None:
            title = obsidian.sanitize_obsidian_title(payload.title, fallback="")
            if not title:
                raise HTTPException(
                    status_code=400,
                    detail="Il titolo della lezione non può essere vuoto o contenere solo caratteri non validi per Obsidian",
                )
        else:
            title = lesson["title"]
        if payload.number_prefix is not None:
            raw_prefix = payload.number_prefix.strip()
            prefix = obsidian.sanitize_filename(raw_prefix, fallback="") if raw_prefix else ""
        else:
            prefix = lesson["number_prefix"]
        status = payload.status if payload.status is not None else lesson["status"]
        content_md = payload.content_md if payload.content_md is not None else lesson["content_md"]
        rel_path = payload.obsidian_rel_path.strip() if payload.obsidian_rel_path is not None else lesson["obsidian_rel_path"]
        if payload.content_md is not None and "<teo-file" in content_md.lower():
            course = _get_course_or_404(conn, lesson["course_id"])
            root = _vault_root(conn)
            content_md, _ = obsidian.extract_and_save_vault_attachments(
                vault_root=root,
                course_folder=course.get("obsidian_folder") or "",
                course_name=course["name"],
                markdown_text=content_md,
            )

        conn.execute(
            "UPDATE lessons SET title = ?, number_prefix = ?, status = ?, content_md = ?, obsidian_rel_path = ?, updated_at = ? WHERE id = ?",
            (title, prefix, status, content_md, rel_path, now_iso(), lesson_id),
        )
        updated = _format_lesson_summary(conn, _get_lesson_or_404(conn, lesson_id))
    sync_client.schedule_push()
    return {"lesson": updated}


@app.delete("/api/lessons/{lesson_id}")
def api_delete_lesson(
    lesson_id: str,
    delete_obsidian_file: bool = False,
    renumber: bool = False,
):
    upload_paths_to_unlink: list[Path] = []
    u_root = UPLOADS_DIR.resolve()
    with get_db() as conn:
        lesson = _get_lesson_or_404(conn, lesson_id)
        course = _get_course_or_404(conn, lesson["course_id"])
        root = _vault_root(conn)
        vault_exists = root.is_dir()
        rel = (lesson.get("obsidian_rel_path") or "").strip()
        had_existing_file = bool(
            vault_exists and rel and not _is_obsidian_note_missing(root, vault_exists, rel)
        )
        trash_res = None
        if delete_obsidian_file and had_existing_file:
            trash_res = obsidian.trash_vault_file(root, rel)

        src_rows = conn.execute(
            "SELECT source_type, path FROM lesson_sources WHERE lesson_id = ? AND source_type IN ('pdf_upload', 'image_upload')",
            (lesson_id,),
        ).fetchall()
        for sr in src_rows:
            try:
                p = _resolve_source_path(sr["source_type"], sr["path"])
                if p.resolve().is_relative_to(u_root):
                    upload_paths_to_unlink.append(p)
            except ValueError:
                pass

        record_deletion_cascade(conn, "lessons", lesson_id)
        conn.execute("DELETE FROM lessons WHERE id = ?", (lesson_id,))

        realign_res = None
        if renumber:
            can_rename_obsidian = bool(delete_obsidian_file or not had_existing_file)
            realign_res = vault_maintenance.realign_course_lessons(
                conn,
                vault_root=root,
                course=course,
                dry_run=False,
                remove_missing=False,
                rename_obsidian=can_rename_obsidian,
            )
    for p in upload_paths_to_unlink:
        p.unlink(missing_ok=True)
    sync_client.schedule_push()
    return {
        "deleted": True,
        "obsidian_trashed": bool(trash_res and trash_res.get("trashed")),
        "trash_rel_path": (trash_res or {}).get("trash_rel_path", ""),
        "realign": realign_res,
    }


@app.post("/api/courses/{course_id}/realign")
def api_realign_course_lessons(course_id: str, payload: CourseRealignRequest):
    with get_db() as conn:
        course = _get_course_or_404(conn, course_id)
        root = _vault_root(conn)
        res = vault_maintenance.realign_course_lessons(
            conn,
            vault_root=root,
            course=course,
            dry_run=payload.dry_run,
            remove_missing=payload.remove_missing,
            rename_obsidian=payload.rename_obsidian,
        )
    if not payload.dry_run and (res["removed_missing_count"] > 0 or res["renumbered_count"] > 0):
        sync_client.schedule_push()
    return res


@app.post("/api/courses/{course_id}/reorder")
def api_reorder_lessons(course_id: str, payload: ReorderRequest):
    with get_db() as conn:
        _get_course_or_404(conn, course_id)
        ts = now_iso()
        for idx, lid in enumerate(payload.lesson_ids, start=1):
            conn.execute(
                "UPDATE lessons SET position = ?, updated_at = ? WHERE id = ? AND course_id = ?",
                (idx, ts, lid, course_id),
            )
    sync_client.schedule_push()
    return {"reordered": True}


# ---------------------------------------------------------------------------
# Lesson sources (PDF upload / local PDF / Obsidian note)
# ---------------------------------------------------------------------------


@app.post("/api/pdf/info")
def api_pdf_info(payload: PdfInfoRequest):
    p = Path(payload.path).expanduser()
    if p.suffix.lower() != ".pdf":
        raise HTTPException(status_code=400, detail="Specifica un file con estensione .pdf")
    with get_db() as conn:
        mat_root = _materials_root(conn)
    if mat_root is not None:
        resolved = p.resolve()
        u_root = UPLOADS_DIR.resolve()
        if not resolved.is_relative_to(mat_root) and not resolved.is_relative_to(u_root):
            raise HTTPException(status_code=400, detail="Percorso PDF fuori dalla cartella Materiali configurata")
    if not p.is_file():
        return {"exists": False, "pages": None, "name": p.name}
    pages = pdf_utils.get_pdf_page_count(str(p))
    return {"exists": True, "pages": pages, "name": p.name, "resolved_path": str(p.resolve())}


@app.post("/api/lessons/{lesson_id}/sources/upload", dependencies=[Depends(auth.require_upload_rate_limit)])
async def api_upload_source_pdf(
    lesson_id: str,
    file: UploadFile = File(...),
    page_start: int | None = Form(default=None),
    page_end: int | None = Form(default=None),
):
    if not file.filename:
        raise HTTPException(status_code=400, detail="Carica un file PDF o un'immagine valida")
    ext = Path(file.filename).suffix.lower()
    is_pdf = ext == ".pdf"
    is_image = ext in vision_pipeline.IMAGE_EXTENSIONS
    if not is_pdf and not is_image:
        raise HTTPException(status_code=400, detail="Formato non supportato: carica un PDF o un'immagine")
    def _check_lesson_sync():
        with get_db() as conn:
            _get_lesson_or_404(conn, lesson_id)
        ensure_dirs()

    await asyncio.to_thread(_check_lesson_sync)

    safe_name = obsidian.sanitize_filename(Path(file.filename).stem)[:80] + ext
    dest = UPLOADS_DIR / f"lesson_{lesson_id[:8]}_{uuid.uuid4().hex[:8]}_{safe_name}"
    limit_mb = int(MAX_UPLOAD_MB)
    max_bytes = limit_mb * 1024 * 1024 if limit_mb > 0 else None
    total = 0
    try:
        out_fh = await asyncio.to_thread(dest.open, "wb")
        try:
            while True:
                chunk = await file.read(1024 * 1024)
                if not chunk:
                    break
                total += len(chunk)
                if max_bytes is not None and total > max_bytes:
                    raise HTTPException(
                        status_code=413,
                        detail=f"Il file supera il limite di {limit_mb} MB.",
                    )
                await asyncio.to_thread(out_fh.write, chunk)
        finally:
            await asyncio.to_thread(out_fh.close)
        if total == 0:
            raise HTTPException(status_code=400, detail="Il file caricato è vuoto")
    except Exception:
        dest.unlink(missing_ok=True)
        raise
    finally:
        close_fn = getattr(file, "close", None)
        if callable(close_fn):
            await close_fn()

    source_type = "pdf_upload" if is_pdf else "image_upload"
    stored_path = _store_source_path(source_type, dest)

    def _save_source_db():
        with get_db() as conn:
            sid = new_id()
            ts = now_iso()
            conn.execute(
                "INSERT INTO lesson_sources (id, lesson_id, source_type, label, path, page_start, page_end, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (sid, lesson_id, source_type, file.filename, stored_path, page_start if is_pdf else None, page_end if is_pdf else None, ts, ts),
            )
            src_row = dict(conn.execute("SELECT * FROM lesson_sources WHERE id = ?", (sid,)).fetchone())
        pg_count = pdf_utils.get_pdf_page_count(str(dest)) if is_pdf else None
        return src_row, pg_count

    src, pages = await asyncio.to_thread(_save_source_db)
    sync_client.schedule_push()
    return {"source": src, "pages": pages}


@app.post("/api/lessons/{lesson_id}/sources/{source_id}/extract")
async def api_extract_lesson_source(lesson_id: str, source_id: str):
    """Run Vision extraction via agy on an image or scanned PDF source and store extracted_md."""
    with get_db() as conn:
        lesson = _get_lesson_or_404(conn, lesson_id)
        course = _get_course_or_404(conn, lesson["course_id"])
        row = conn.execute(
            "SELECT * FROM lesson_sources WHERE id = ? AND lesson_id = ?",
            (source_id, lesson_id),
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Fonte non trovata")
        src = dict(row)
        vision_model = (
            get_setting(conn, "vision_model", DEFAULT_VISION_MODEL) or DEFAULT_VISION_MODEL
        )
        vault_root = _vault_root(conn)
        folder_rel = course.get("obsidian_folder") or ""
        att_dir = None
        if vault_root.is_dir() and folder_rel:
            try:
                att_dir = obsidian.safe_vault_path(vault_root, folder_rel) / "Allegati"
            except ValueError:
                att_dir = None
        notation_md = course.get("notation_md") or ""
        mat_root = _materials_root(conn)

    if src["source_type"] not in ("image_upload", "pdf_upload", "pdf_local"):
        raise HTTPException(status_code=400, detail="Estrazione Vision disponibile solo per immagini o PDF")

    try:
        src_path = _resolve_source_path(src["source_type"], src["path"], mat_root)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    if not src_path.is_file():
        raise HTTPException(status_code=404, detail=f"File fonte non trovato: {src_path}")

    extracted_md, saved_figs = await vision_pipeline.extract_source_vision_markdown(
        src_path,
        src["source_type"],
        model=vision_model,
        page_start=src.get("page_start"),
        page_end=src.get("page_end"),
        course_name=course["name"],
        notation_md=notation_md,
        attachments_dir=att_dir,
        source_id=source_id,
    )

    with get_db() as conn:
        conn.execute(
            "UPDATE lesson_sources SET extracted_md = ?, updated_at = ? WHERE id = ?",
            (extracted_md, now_iso(), source_id),
        )
        updated = dict(conn.execute("SELECT * FROM lesson_sources WHERE id = ?", (source_id,)).fetchone())
    sync_client.schedule_push()
    return {"ok": True, "source": updated, "figures": saved_figs}


@app.post("/api/lessons/{lesson_id}/sources/link")
def api_link_source(lesson_id: str, payload: SourceLinkRequest):
    with get_db() as conn:
        _get_lesson_or_404(conn, lesson_id)
        root = _vault_root(conn)
        stype = payload.source_type
        if stype == "pdf_local":
            mat_root = _materials_root(conn)
            try:
                p = _resolve_source_path("pdf_local", payload.path, mat_root)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc))
            if not p.is_file():
                raise HTTPException(status_code=404, detail=f"PDF non trovato: {p}")
            label = payload.label.strip() or p.name
            stored_path = _store_source_path("pdf_local", p, mat_root)
        elif stype == "obsidian_note":
            try:
                note = obsidian.read_vault_note(root, payload.path)
            except (FileNotFoundError, ValueError) as exc:
                raise HTTPException(status_code=404, detail=str(exc))
            label = payload.label.strip() or note["title"]
            stored_path = payload.path
        else:
            raise HTTPException(status_code=400, detail="Tipo di fonte non valido")

        sid = new_id()
        conn.execute(
            "INSERT INTO lesson_sources (id, lesson_id, source_type, label, path, page_start, page_end, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (sid, lesson_id, stype, label, stored_path, payload.page_start, payload.page_end, now_iso()),
        )
        src = dict(conn.execute("SELECT * FROM lesson_sources WHERE id = ?", (sid,)).fetchone())
    sync_client.schedule_push()
    return {"source": src}


@app.delete("/api/sources/{source_id}")
def api_delete_source(source_id: str):
    with get_db() as conn:
        row = conn.execute("SELECT * FROM lesson_sources WHERE id = ?", (source_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Fonte non trovata")
        if row["source_type"] in ("pdf_upload", "image_upload"):
            try:
                p = _resolve_source_path(row["source_type"], row["path"])
                if p.is_file() and p.resolve().is_relative_to(UPLOADS_DIR.resolve()):
                    p.unlink(missing_ok=True)
            except ValueError:
                pass
        record_deletion(conn, "lesson_sources", source_id)
        conn.execute("DELETE FROM lesson_sources WHERE id = ?", (source_id,))
    sync_client.schedule_push()
    return {"deleted": True}


# ---------------------------------------------------------------------------
# Obsidian save / reload
# ---------------------------------------------------------------------------


def _save_lesson_obsidian_sync(conn, lesson_id: str) -> dict[str, Any]:
    lesson = _get_lesson_or_404(conn, lesson_id)
    course = _get_course_or_404(conn, lesson["course_id"])
    root = _vault_root(conn)
    content_md = lesson.get("content_md") or f"# {lesson['title']}\n"
    if "<teo-file" in content_md.lower():
        content_md, _ = obsidian.extract_and_save_vault_attachments(
            vault_root=root,
            course_folder=course.get("obsidian_folder") or "",
            course_name=course["name"],
            markdown_text=content_md,
        )
        if content_md != (lesson.get("content_md") or ""):
            conn.execute(
                "UPDATE lessons SET content_md = ?, updated_at = ? WHERE id = ?",
                (content_md, now_iso(), lesson_id),
            )
    clean_title = obsidian.sanitize_obsidian_title(lesson["title"])
    res = obsidian.save_lesson_to_vault(
        vault_root=root,
        course_name=course["name"],
        course_folder=course.get("obsidian_folder") or "",
        obsidian_rel_path=lesson.get("obsidian_rel_path") or "",
        number_prefix=lesson.get("number_prefix") or "",
        title=clean_title,
        status=lesson["status"],
        content_md=content_md,
    )
    conn.execute(
        "UPDATE lessons SET title = ?, obsidian_rel_path = ?, updated_at = ? WHERE id = ?",
        (clean_title, res["rel_path"], now_iso(), lesson_id),
    )
    return res


@app.post("/api/lessons/{lesson_id}/save-obsidian")
def api_save_lesson_obsidian(lesson_id: str):
    with get_db() as conn:
        try:
            res = _save_lesson_obsidian_sync(conn, lesson_id)
        except (FileNotFoundError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=str(exc))
    sync_client.schedule_push()
    return res


@app.post("/api/lessons/{lesson_id}/reload-obsidian")
def api_reload_lesson_obsidian(lesson_id: str):
    with get_db() as conn:
        lesson = _get_lesson_or_404(conn, lesson_id)
        course = _get_course_or_404(conn, lesson["course_id"])
        root = _vault_root(conn)
        match = obsidian.find_existing_lesson_note(
            root,
            course.get("obsidian_folder") or "",
            lesson.get("obsidian_rel_path") or "",
            lesson.get("number_prefix") or "",
            lesson["title"],
        )
        if not match:
            raise HTTPException(status_code=404, detail="Nessuna nota Obsidian collegata o corrispondente trovata")
        rel_path = str(match.relative_to(root.expanduser().resolve()))
        note = obsidian.read_vault_note(root, rel_path)
        clean_title = obsidian.sanitize_obsidian_title(note["title"])
        conn.execute(
            "UPDATE lessons SET content_md = ?, obsidian_rel_path = ?, title = ?, updated_at = ? WHERE id = ?",
            (note["body"], rel_path, clean_title, now_iso(), lesson_id),
        )
        updated = _format_lesson_summary(conn, _get_lesson_or_404(conn, lesson_id))
    sync_client.schedule_push()
    return {"lesson": updated}


# ---------------------------------------------------------------------------
# Theory generation (SSE streaming)
# ---------------------------------------------------------------------------


async def _repair_missing_svgs(
    root: Path,
    course: dict[str, Any],
    lesson_title: str,
    body_md: str,
    model: str,
    course_notation: str = "",
    missing_svgs: list[str] | None = None,
) -> tuple[list[str], list[str], dict[str, Any]]:
    """Ask the LLM to materialize missing SVG embeds referenced in `body_md` and save them to `Allegati/`."""
    course_folder = course.get("obsidian_folder") or ""
    if missing_svgs is None:
        missing_svgs = await asyncio.to_thread(
            obsidian.find_missing_attachments,
            root,
            course_folder,
            body_md,
            only_exts={".svg"},
        )
    if not missing_svgs:
        return [], [], {}

    prompt = prompts.build_missing_svgs_prompt(
        course_name=course["name"],
        lesson_title=lesson_title,
        lesson_md=body_md,
        missing_svgs=missing_svgs,
        course_notation=course_notation,
    )
    chunks: list[str] = []
    response_text = ""
    usage: dict[str, Any] = {}
    try:
        async for ev in agy_client.stream_prompt(prompt, model=model, purpose="teoria"):
            if ev["type"] == "delta":
                chunks.append(ev.get("text") or "")
            elif ev["type"] == "done":
                response_text = ev.get("response") or "".join(chunks)
                usage = ev.get("usage") or {}
            elif ev["type"] == "error":
                return [], list(missing_svgs), usage
    except Exception:
        return [], list(missing_svgs), {}

    if not response_text.strip():
        return [], list(missing_svgs), usage

    _, newly_saved = await asyncio.to_thread(
        obsidian.extract_and_save_vault_attachments,
        vault_root=root,
        course_folder=course_folder,
        course_name=course["name"],
        markdown_text=response_text,
    )
    still_missing = await asyncio.to_thread(
        obsidian.find_missing_attachments,
        root,
        course_folder,
        body_md,
        only_exts={".svg"},
    )
    return newly_saved, still_missing, usage


@app.post("/api/lessons/{lesson_id}/repair-svgs")
async def api_repair_lesson_svgs(lesson_id: str, payload: RepairSvgsRequest):
    def _prepare():
        with get_db() as conn:
            lesson = _get_lesson_or_404(conn, lesson_id)
            course = _get_course_or_404(conn, lesson["course_id"])
            root = _vault_root(conn)
            prior = _get_prior_lessons(
                conn,
                lesson["course_id"],
                lesson["position"],
                vault_root=root,
                course_folder=course.get("obsidian_folder") or "",
            )
            course_notation = _get_filtered_notation_for_lesson(conn, course, lesson, prior, root=root)
            model = payload.model.strip() or get_setting(conn, "theory_model", DEFAULT_THEORY_MODEL)
            content_md = lesson.get("content_md") or ""
            course_folder = course.get("obsidian_folder") or ""
            missing_svgs = obsidian.find_missing_attachments(
                root, course_folder, content_md, only_exts={".svg"}
            )
            all_missing = obsidian.find_missing_attachments(root, course_folder, content_md)
        return lesson, course, root, course_notation, model, missing_svgs, all_missing

    lesson, course, root, course_notation, model, missing_svgs, all_missing = await asyncio.to_thread(_prepare)
    if not missing_svgs:
        return {"saved": [], "missing_attachments": all_missing, "usage": {}}

    saved, _, usage = await _repair_missing_svgs(
        root=root,
        course=course,
        lesson_title=lesson["title"],
        body_md=lesson.get("content_md") or "",
        model=model,
        course_notation=course_notation,
        missing_svgs=missing_svgs,
    )
    remaining_all = await asyncio.to_thread(
        obsidian.find_missing_attachments,
        root,
        course.get("obsidian_folder") or "",
        lesson.get("content_md") or "",
    )
    return {"saved": saved, "missing_attachments": remaining_all, "usage": usage}


@app.post("/api/lessons/{lesson_id}/generate")
async def api_generate_lesson_theory(lesson_id: str, payload: GenerateTheoryRequest):
    def _lookup_lesson_meta() -> dict[str, Any]:
        with get_db() as conn:
            lesson = _get_lesson_or_404(conn, lesson_id)
            _get_course_or_404(conn, lesson["course_id"])
            pref = (lesson.get("number_prefix") or "").strip()
            if not pref and lesson.get("position") is not None:
                pref = f"{int(lesson['position']):03d}"
            label = f"{pref} {lesson['title']}".strip()
            return {
                "id": lesson["id"],
                "course_id": lesson["course_id"],
                "position": lesson["position"],
                "number_prefix": lesson.get("number_prefix") or "",
                "title": lesson["title"],
                "created_at": lesson.get("created_at") or "",
                "label": label,
            }

    lesson_meta = await asyncio.to_thread(_lookup_lesson_meta)

    def _prepare():
        with get_db() as conn:
            lesson = _get_lesson_or_404(conn, lesson_id)
            course = _get_course_or_404(conn, lesson["course_id"])
            root = _vault_root(conn)
            course_folder = course.get("obsidian_folder") or ""
            prior = _get_prior_lessons(
                conn,
                lesson["course_id"],
                lesson["position"],
                vault_root=root,
                course_folder=course_folder,
            )
            recent_prior = _get_recent_prior_lessons_content(
                conn,
                lesson["course_id"],
                lesson["position"],
                vault_root=root,
                course_folder=course_folder,
                limit=2,
            )
            upcoming = _get_upcoming_lessons(
                conn,
                lesson["course_id"],
                lesson["position"],
                limit=3,
            )
            sources_text = _collect_sources_text(conn, lesson_id, root)
            clean_existing_md, _ = vault_maintenance.normalize_wikilinks_text(
                lesson.get("content_md") or "",
                root,
                course_folder=course_folder,
            )
            course_notation = _get_filtered_notation_for_lesson(
                conn,
                course,
                lesson,
                prior,
                root=root,
                focus_text=f"{sources_text}\n{clean_existing_md}",
            )
            model = payload.model.strip() or get_setting(conn, "theory_model", DEFAULT_THEORY_MODEL)
            raw_exp = payload.expansion_level.strip().lower() or get_setting(
                conn, "theory_expansion", prompts.DEFAULT_THEORY_EXPANSION
            )
            expansion_level = prompts.normalize_expansion_level(raw_exp)
            auto_save = (
                payload.save_to_obsidian
                if payload.save_to_obsidian is not None
                else get_setting(conn, "auto_save_obsidian", "true") == "true"
            )
            existing_missing_svgs = obsidian.find_missing_attachments(
                root, course_folder, clean_existing_md, only_exts={".svg"}
            )
        return (
            lesson,
            course,
            prior,
            recent_prior,
            upcoming,
            sources_text,
            course_notation,
            model,
            expansion_level,
            auto_save,
            root,
            existing_missing_svgs,
            clean_existing_md,
        )

    def _save_result(new_md: str, course: dict[str, Any], root: Path, auto_save: bool):
        _, body_clean = obsidian.parse_frontmatter(new_md)
        body_clean, delta_text = notation.extract_notation_delta(body_clean)
        body_clean, saved_attachments = obsidian.extract_and_save_vault_attachments(
            vault_root=root,
            course_folder=course.get("obsidian_folder") or "",
            course_name=course["name"],
            markdown_text=body_clean,
        )
        body_clean, _ = vault_maintenance.normalize_wikilinks_text(
            body_clean,
            root,
            course_folder=course.get("obsidian_folder") or "",
        )
        body_clean = obsidian.sanitize_markdown_table_pipes(body_clean)
        obs_res = None
        notation_update: dict[str, Any] = {
            "updated": False,
            "added_symbols": 0,
            "added_conventions": 0,
        }
        with get_db() as conn:
            cur_lesson = _get_lesson_or_404(conn, lesson_id)
            new_status = "in_corso" if cur_lesson["status"] == "da_fare" else cur_lesson["status"]
            conn.execute(
                "UPDATE lessons SET content_md = ?, status = ?, updated_at = ? WHERE id = ?",
                (body_clean, new_status, now_iso(), lesson_id),
            )
            if delta_text:
                cur_course = _sync_course_notation_from_vault(
                    conn, _get_course_or_404(conn, cur_lesson["course_id"]), root=root
                )
                lesson_tag = (cur_lesson.get("number_prefix") or "").strip() or (
                    f"{int(cur_lesson['position']):03d}" if cur_lesson.get("position") is not None else "globale"
                )
                merged_md, added_sym, added_conv = notation.merge_notation_delta(
                    existing_md=cur_course.get("notation_md") or "",
                    delta_text=delta_text,
                    lesson_tag=lesson_tag,
                    course_name=cur_course["name"],
                )
                if added_sym > 0 or added_conv > 0:
                    ts_not = now_iso()
                    conn.execute(
                        "UPDATE courses SET notation_md = ?, notation_updated_at = ? WHERE id = ?",
                        (merged_md, ts_not, cur_course["id"]),
                    )
                    if auto_save:
                        try:
                            obsidian.save_course_notation(
                                vault_root=root,
                                course_name=cur_course["name"],
                                course_folder=cur_course.get("obsidian_folder") or "",
                                content_md=merged_md,
                            )
                        except Exception:
                            pass
                    notation_update = {
                        "updated": True,
                        "added_symbols": added_sym,
                        "added_conventions": added_conv,
                        "notation_md": merged_md,
                        "notation_updated_at": ts_not,
                    }
            if auto_save:
                try:
                    obs_res = _save_lesson_obsidian_sync(conn, lesson_id)
                except Exception as exc:
                    obs_res = {"error": str(exc)}
            updated = _format_lesson_summary(conn, _get_lesson_or_404(conn, lesson_id))
        return body_clean, obs_res, updated, saved_attachments, notation_update

    async def event_stream():
        queue = theory_queue.get_course_theory_queue()
        course_id = lesson_meta["course_id"]
        token: int | None = None
        try:
            token = queue.try_acquire_now(course_id, lesson_meta)
            if token is None:
                seq_id, slot_fut = queue.enqueue(course_id, lesson_meta)
                queued_at = time.monotonic()
                try:
                    while not slot_fut.done():
                        st = queue.waiter_status(course_id, seq_id)
                        active_l = st.get("active_lesson") or {}
                        yield _sse_progress(
                            {
                                "phase": "course_queued",
                                "elapsed_seconds": round(max(0.0, time.monotonic() - queued_at), 1),
                                "chars": 0,
                                "thinking_tokens": 0,
                                "queue_position": st["queue_position"],
                                "queue_total": st["queue_total"],
                                "active_lesson_id": active_l.get("id") or "",
                                "active_lesson_label": active_l.get("label") or "",
                            }
                        )
                        await asyncio.wait({slot_fut}, timeout=2.0)
                    if slot_fut.cancelled():
                        raise asyncio.CancelledError()
                    token = slot_fut.result()
                except BaseException:
                    if token is None:
                        queue.cancel_waiter(course_id, slot_fut)
                    raise

            (
                lesson,
                course,
                prior,
                recent_prior,
                upcoming,
                sources_text,
                course_notation,
                model,
                expansion_level,
                auto_save,
                root,
                existing_missing_svgs,
                clean_existing_md,
            ) = await asyncio.to_thread(_prepare)

            prompt = prompts.build_theory_prompt(
                course_name=course["name"],
                lesson_title=lesson["title"],
                lesson_number=lesson.get("number_prefix") or "",
                prior_lessons=prior,
                sources_text=sources_text,
                existing_md=clean_existing_md,
                user_instructions=payload.instructions,
                mode=payload.mode,
                course_notation=course_notation,
                expansion_level=expansion_level,
                missing_svgs=existing_missing_svgs,
                recent_prior_outlines=recent_prior,
                upcoming_lessons=upcoming,
            )

            exp_label = prompts.THEORY_EXPANSION_LEVELS[expansion_level]["label"]
            yield _sse({"type": "status", "message": f"Generazione con {model} (espansione: {exp_label})..."})
            async for ev in agy_client.stream_prompt(prompt, model=model, purpose="teoria"):
                if ev["type"] in ("progress", "heartbeat"):
                    yield _sse_progress(ev)
                elif ev["type"] == "delta":
                    yield _sse({"type": "delta", "text": ev["text"]})
                elif ev["type"] == "error":
                    yield _sse({"type": "error", "message": ev["message"]})
                    return
                elif ev["type"] == "done":
                    raw_resp = (ev.get("response") or "").strip()
                    if not raw_resp:
                        yield _sse({"type": "error", "message": "Risposta vuota dal modello; la nota non è stata modificata."})
                        return
                    body_clean, obs_res, updated, saved_attachments, notation_update = await asyncio.to_thread(
                        _save_result, raw_resp, course, root, auto_save
                    )
                    sync_client.schedule_push()
                    missing_svgs = await asyncio.to_thread(
                        obsidian.find_missing_attachments,
                        root,
                        course.get("obsidian_folder") or "",
                        body_clean,
                        only_exts={".svg"},
                    )
                    if missing_svgs:
                        yield _sse(
                            {
                                "type": "status",
                                "message": f"Generazione automatica di {len(missing_svgs)} SVG mancanti ({', '.join(missing_svgs)})...",
                            }
                        )
                        repaired_svgs, _, _ = await _repair_missing_svgs(
                            root=root,
                            course=course,
                            lesson_title=lesson["title"],
                            body_md=body_clean,
                            model=model,
                            course_notation=course_notation,
                            missing_svgs=missing_svgs,
                        )
                        saved_attachments.extend(repaired_svgs)
                    remaining_missing = await asyncio.to_thread(
                        obsidian.find_missing_attachments,
                        root,
                        course.get("obsidian_folder") or "",
                        body_clean,
                    )
                    yield _sse(
                        {
                            "type": "done",
                            "content_md": body_clean,
                            "lesson": updated,
                            "obsidian": obs_res,
                            "attachments": saved_attachments,
                            "missing_attachments": remaining_missing,
                            "notation_update": notation_update,
                            "usage": ev.get("usage") or {},
                            "duration_seconds": ev.get("duration_seconds") or 0,
                        }
                    )
        except Exception as exc:
            yield _sse({"type": "error", "message": str(exc)})
        finally:
            if token is not None:
                queue.release(course_id, token)

    return _sse_response(event_stream())


# ---------------------------------------------------------------------------
# Chat, doubts tracking & integration into note
# ---------------------------------------------------------------------------


@app.get("/api/lessons/{lesson_id}/chat")
def api_get_chat(lesson_id: str):
    with get_db() as conn:
        _get_lesson_or_404(conn, lesson_id)
        rows = conn.execute(
            "SELECT * FROM chat_messages WHERE lesson_id = ? ORDER BY created_at ASC, id ASC", (lesson_id,)
        ).fetchall()
    return {"messages": [dict(r) for r in rows]}


@app.delete("/api/lessons/{lesson_id}/chat")
def api_clear_chat(lesson_id: str):
    with get_db() as conn:
        _get_lesson_or_404(conn, lesson_id)
        ts = now_iso()
        for r in conn.execute("SELECT id FROM chat_messages WHERE lesson_id = ?", (lesson_id,)).fetchall():
            record_deletion(conn, "chat_messages", r["id"], ts)
        conn.execute("DELETE FROM chat_messages WHERE lesson_id = ?", (lesson_id,))
    sync_client.schedule_push()
    return {"cleared": True}


@app.post("/api/lessons/{lesson_id}/chat")
async def api_send_chat(lesson_id: str, payload: ChatSendRequest):
    user_msg = payload.message.strip()
    if not user_msg:
        raise HTTPException(status_code=400, detail="Messaggio vuoto")

    def _prepare():
        with get_db() as conn:
            lesson = _get_lesson_or_404(conn, lesson_id)
            course = _get_course_or_404(conn, lesson["course_id"])
            root = _vault_root(conn)
            prior = _get_prior_lessons(
                conn,
                lesson["course_id"],
                lesson["position"],
                vault_root=root,
                course_folder=course.get("obsidian_folder") or "",
            )
            sources_text = _collect_sources_text(conn, lesson_id, root, max_total_chars=28000)
            course_notation = _get_filtered_notation_for_lesson(conn, course, lesson, prior, root=root)
            history = [
                dict(r)
                for r in conn.execute(
                    "SELECT role, content FROM chat_messages WHERE lesson_id = ? ORDER BY created_at ASC, id ASC",
                    (lesson_id,),
                ).fetchall()
            ]
            notation_audit = prompts.is_notation_audit_request(user_msg, history)
            fresh_lesson_md = lesson.get("content_md") or ""
            rel = (lesson.get("obsidian_rel_path") or "").strip()
            if rel and root.is_dir():
                try:
                    fpath = obsidian.safe_vault_path(root, rel)
                    if fpath.is_file():
                        _, fbody = obsidian.parse_frontmatter(fpath.read_text(encoding="utf-8", errors="replace"))
                        if fbody.strip():
                            fresh_lesson_md = fbody
                except Exception:
                    pass
            recent_prior: list[dict[str, Any]] = []
            if notation_audit:
                recent_prior = _get_recent_prior_lessons_content(
                    conn,
                    lesson["course_id"],
                    lesson["position"],
                    vault_root=root,
                    course_folder=course.get("obsidian_folder") or "",
                    limit=3,
                )
            model = (
                payload.model.strip()
                or get_setting(conn, "chat_model")
                or get_setting(conn, "theory_model", DEFAULT_THEORY_MODEL)
            )
            user_msg_id = new_id()
            conn.execute(
                "INSERT INTO chat_messages (id, lesson_id, role, content, is_doubt, model, created_at) "
                "VALUES (?, ?, 'user', ?, 0, ?, ?)",
                (user_msg_id, lesson_id, user_msg, model, now_iso()),
            )
        return (
            lesson,
            course,
            prior,
            sources_text,
            course_notation,
            history,
            model,
            user_msg_id,
            fresh_lesson_md,
            recent_prior,
            notation_audit,
        )

    (
        lesson,
        course,
        prior,
        sources_text,
        course_notation,
        history,
        model,
        user_msg_id,
        fresh_lesson_md,
        recent_prior,
        notation_audit,
    ) = await asyncio.to_thread(_prepare)

    prompt = prompts.build_chat_prompt(
        course_name=course["name"],
        lesson_title=lesson["title"],
        prior_lessons=prior,
        lesson_md=fresh_lesson_md,
        sources_text=sources_text,
        chat_history=history,
        user_message=user_msg,
        course_notation=course_notation,
        recent_prior_lessons=recent_prior,
        notation_audit_mode=notation_audit,
    )

    def _save_reply(reply: str, total_tokens: int) -> str:
        with get_db() as conn:
            assistant_id = new_id()
            conn.execute(
                "INSERT INTO chat_messages (id, lesson_id, role, content, is_doubt, model, tokens, created_at) "
                "VALUES (?, ?, 'assistant', ?, 0, ?, ?, ?)",
                (assistant_id, lesson_id, reply, model, total_tokens, now_iso()),
            )
            return assistant_id

    async def event_stream():
        yield _sse({"type": "user_saved", "user_message_id": user_msg_id})
        try:
            async for ev in agy_client.stream_prompt(prompt, model=model, purpose="chat"):
                if ev["type"] in ("progress", "heartbeat"):
                    yield _sse_progress(ev)
                elif ev["type"] == "delta":
                    yield _sse({"type": "delta", "text": ev["text"]})
                elif ev["type"] == "error":
                    yield _sse({"type": "error", "message": ev["message"]})
                    return
                elif ev["type"] == "done":
                    reply = ev["response"].strip()
                    usage = ev.get("usage") or {}
                    total_tokens = int(usage.get("total_tokens") or 0)
                    assistant_id = await asyncio.to_thread(_save_reply, reply, total_tokens)
                    sync_client.schedule_push()
                    yield _sse(
                        {
                            "type": "done",
                            "assistant_message_id": assistant_id,
                            "content": reply,
                            "usage": usage,
                        }
                    )
        except Exception as exc:
            yield _sse({"type": "error", "message": str(exc)})

    return _sse_response(event_stream())


@app.patch("/api/chat/{msg_id}/flag")
def api_flag_chat_message(msg_id: str, payload: ChatFlagRequest):
    with get_db() as conn:
        row = conn.execute("SELECT * FROM chat_messages WHERE id = ?", (msg_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Messaggio non trovato")
        ts = now_iso()
        conn.execute(
            "UPDATE chat_messages SET is_doubt = ?, updated_at = ? WHERE id = ?",
            (1 if payload.is_doubt else 0, ts, msg_id),
        )
        created_doubt = None
        if payload.is_doubt:
            topic = payload.topic.strip() or (row["content"][:80].replace("\n", " ") + "...")
            did = new_id()
            conn.execute(
                "INSERT INTO lesson_doubts (id, lesson_id, topic, detail, source, integrated, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, 'chat', 0, ?, ?)",
                (did, row["lesson_id"], topic, row["content"][:2000], ts, ts),
            )
            created_doubt = dict(conn.execute("SELECT * FROM lesson_doubts WHERE id = ?", (did,)).fetchone())
    sync_client.schedule_push()
    return {"is_doubt": payload.is_doubt, "doubt": created_doubt}


@app.get("/api/lessons/{lesson_id}/doubts")
def api_list_doubts(lesson_id: str):
    with get_db() as conn:
        _get_lesson_or_404(conn, lesson_id)
        rows = conn.execute(
            "SELECT * FROM lesson_doubts WHERE lesson_id = ? ORDER BY integrated ASC, created_at DESC, id DESC",
            (lesson_id,),
        ).fetchall()
    return {"doubts": [dict(r) for r in rows]}


@app.post("/api/lessons/{lesson_id}/doubts")
def api_create_doubt(lesson_id: str, payload: DoubtCreateRequest):
    if not payload.topic.strip() or not payload.detail.strip():
        raise HTTPException(status_code=400, detail="Argomento e dettaglio obbligatori")
    with get_db() as conn:
        _get_lesson_or_404(conn, lesson_id)
        did = new_id()
        conn.execute(
            "INSERT INTO lesson_doubts (id, lesson_id, topic, detail, source, integrated, created_at) "
            "VALUES (?, ?, ?, ?, ?, 0, ?)",
            (did, lesson_id, payload.topic.strip(), payload.detail.strip(), payload.source, now_iso()),
        )
        doubt = dict(conn.execute("SELECT * FROM lesson_doubts WHERE id = ?", (did,)).fetchone())
    sync_client.schedule_push()
    return {"doubt": doubt}


@app.delete("/api/doubts/{doubt_id}")
def api_delete_doubt(doubt_id: str):
    with get_db() as conn:
        row = conn.execute("SELECT * FROM lesson_doubts WHERE id = ?", (doubt_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Dubbio non trovato")
        record_deletion(conn, "lesson_doubts", doubt_id)
        conn.execute("DELETE FROM lesson_doubts WHERE id = ?", (doubt_id,))
    sync_client.schedule_push()
    return {"deleted": True}


@app.post("/api/lessons/{lesson_id}/integrate-doubts")
async def api_integrate_doubts(lesson_id: str, payload: IntegrateDoubtsRequest):
    def _prepare():
        with get_db() as conn:
            lesson = _get_lesson_or_404(conn, lesson_id)
            course = _get_course_or_404(conn, lesson["course_id"])
            doubts = [
                dict(r)
                for r in conn.execute(
                    "SELECT * FROM lesson_doubts WHERE lesson_id = ? AND integrated = 0 ORDER BY created_at ASC, id ASC",
                    (lesson_id,),
                ).fetchall()
            ]
            chat_history = [
                dict(r)
                for r in conn.execute(
                    "SELECT role, content, is_doubt FROM chat_messages WHERE lesson_id = ? ORDER BY created_at ASC, id ASC",
                    (lesson_id,),
                ).fetchall()
            ]
            if not doubts and not chat_history:
                raise HTTPException(
                    status_code=400,
                    detail="Non ci sono messaggi chat o dubbi registrati da integrare nella nota.",
                )
            model = payload.model.strip() or get_setting(conn, "theory_model", DEFAULT_THEORY_MODEL)
            root = _vault_root(conn)
            prior = _get_prior_lessons(
                conn,
                lesson["course_id"],
                lesson["position"],
                vault_root=root,
                course_folder=course.get("obsidian_folder") or "",
            )
            course_notation = _get_filtered_notation_for_lesson(conn, course, lesson, prior, root=root)
            clean_lesson_md, _ = vault_maintenance.normalize_wikilinks_text(
                lesson.get("content_md") or "",
                root,
                course_folder=course.get("obsidian_folder") or "",
            )
        return lesson, course, doubts, chat_history, course_notation, model, root, clean_lesson_md

    lesson, course, doubts, chat_history, course_notation, model, root, clean_lesson_md = await asyncio.to_thread(_prepare)

    prompt = prompts.build_integrate_doubts_prompt(
        course_name=course["name"],
        lesson_title=lesson["title"],
        lesson_md=clean_lesson_md,
        doubts=doubts,
        chat_history=chat_history,
        course_notation=course_notation,
    )

    selected_doubt_ids = [d["id"] for d in doubts]

    def _save_integrated(new_md: str):
        _, body_clean = obsidian.parse_frontmatter(new_md)
        body_clean, saved_attachments = obsidian.extract_and_save_vault_attachments(
            vault_root=root,
            course_folder=course.get("obsidian_folder") or "",
            course_name=course["name"],
            markdown_text=body_clean,
        )
        body_clean, _ = vault_maintenance.normalize_wikilinks_text(
            body_clean,
            root,
            course_folder=course.get("obsidian_folder") or "",
        )
        body_clean = obsidian.sanitize_markdown_table_pipes(body_clean)
        obs_res = None
        ts = now_iso()
        with get_db() as conn:
            conn.execute(
                "UPDATE lessons SET content_md = ?, updated_at = ? WHERE id = ?",
                (body_clean, ts, lesson_id),
            )
            if selected_doubt_ids:
                placeholders = ",".join("?" for _ in selected_doubt_ids)
                conn.execute(
                    f"UPDATE lesson_doubts SET integrated = 1, updated_at = ? WHERE id IN ({placeholders})",
                    (ts, *selected_doubt_ids),
                )
            if payload.save_to_obsidian:
                try:
                    obs_res = _save_lesson_obsidian_sync(conn, lesson_id)
                except Exception as exc:
                    obs_res = {"error": str(exc)}
            updated = _format_lesson_summary(conn, _get_lesson_or_404(conn, lesson_id))
        return body_clean, obs_res, updated, saved_attachments

    async def event_stream():
        yield _sse({"type": "status", "message": f"Integrazione punti critici con {model}..."})
        try:
            async for ev in agy_client.stream_prompt(prompt, model=model, purpose="chiarimenti"):
                if ev["type"] in ("progress", "heartbeat"):
                    yield _sse_progress(ev)
                elif ev["type"] == "delta":
                    yield _sse({"type": "delta", "text": ev["text"]})
                elif ev["type"] == "error":
                    yield _sse({"type": "error", "message": ev["message"]})
                    return
                elif ev["type"] == "done":
                    raw_resp = (ev.get("response") or "").strip()
                    if not raw_resp:
                        yield _sse({"type": "error", "message": "Risposta vuota dal modello; la nota non è stata modificata."})
                        return
                    body_clean, obs_res, updated, saved_attachments = await asyncio.to_thread(
                        _save_integrated, raw_resp
                    )
                    sync_client.schedule_push()
                    missing_svgs = await asyncio.to_thread(
                        obsidian.find_missing_attachments,
                        root,
                        course.get("obsidian_folder") or "",
                        body_clean,
                        only_exts={".svg"},
                    )
                    if missing_svgs:
                        yield _sse(
                            {
                                "type": "status",
                                "message": f"Generazione automatica di {len(missing_svgs)} SVG mancanti ({', '.join(missing_svgs)})...",
                            }
                        )
                        repaired_svgs, _, _ = await _repair_missing_svgs(
                            root=root,
                            course=course,
                            lesson_title=lesson["title"],
                            body_md=body_clean,
                            model=model,
                            course_notation=course_notation,
                            missing_svgs=missing_svgs,
                        )
                        saved_attachments.extend(repaired_svgs)
                    remaining_missing = await asyncio.to_thread(
                        obsidian.find_missing_attachments,
                        root,
                        course.get("obsidian_folder") or "",
                        body_clean,
                    )
                    yield _sse(
                        {
                            "type": "done",
                            "content_md": body_clean,
                            "lesson": updated,
                            "obsidian": obs_res,
                            "attachments": saved_attachments,
                            "missing_attachments": remaining_missing,
                            "usage": ev.get("usage") or {},
                        }
                    )
        except Exception as exc:
            yield _sse({"type": "error", "message": str(exc)})

    return _sse_response(event_stream())


# ---------------------------------------------------------------------------
# Surgical Obsidian Patching (propose + conflict-safe apply)
# ---------------------------------------------------------------------------


@app.post("/api/lessons/{lesson_id}/propose-patch")
async def api_propose_lesson_patch(lesson_id: str, payload: ProposePatchRequest):
    def _prepare():
        with get_db() as conn:
            lesson = _get_lesson_or_404(conn, lesson_id)
            course = _get_course_or_404(conn, lesson["course_id"])
            root = _vault_root(conn)
            rel = (lesson.get("obsidian_rel_path") or "").strip()
            file_state = obsidian.get_vault_file_state(root, rel)
            raw_md = lesson.get("content_md") or ""
            body_md = raw_md
            if file_state.get("exists") and rel:
                try:
                    note = obsidian.read_vault_note(root, rel)
                    raw_md = note["raw"]
                    body_md = note["body"]
                except Exception:
                    pass

            req_scope = (payload.scope or "auto").strip().lower()
            if req_scope not in ("auto", "conversation", "message", "doubts"):
                req_scope = "auto"
            previous_patch_md = (payload.previous_patch_md or "").strip()

            doubts_rows = []
            if payload.doubt_ids:
                placeholders = ",".join("?" for _ in payload.doubt_ids)
                doubts_rows = [
                    dict(r)
                    for r in conn.execute(
                        f"SELECT * FROM lesson_doubts WHERE lesson_id = ? AND id IN ({placeholders}) ORDER BY created_at ASC",
                        (lesson_id, *payload.doubt_ids),
                    ).fetchall()
                ]
            elif req_scope in ("auto", "doubts") and not payload.message_id:
                doubts_rows = [
                    dict(r)
                    for r in conn.execute(
                        "SELECT * FROM lesson_doubts WHERE lesson_id = ? AND integrated = 0 ORDER BY created_at ASC",
                        (lesson_id,),
                    ).fetchall()
                ]

            focus_text = (payload.instruction or "").strip()
            chat_excerpt = ""
            is_full_conversation = False
            resolved_scope = "doubts" if doubts_rows else "conversation"

            if req_scope == "conversation":
                all_chat = [
                    dict(r)
                    for r in conn.execute(
                        "SELECT role, content FROM chat_messages WHERE lesson_id = ? ORDER BY created_at ASC, id ASC",
                        (lesson_id,),
                    ).fetchall()
                ]
                if all_chat:
                    chat_excerpt = prompts.format_conversation_for_patch(all_chat)
                    is_full_conversation = True
                resolved_scope = "conversation"
            elif payload.message_id:
                msg_row = conn.execute(
                    "SELECT * FROM chat_messages WHERE id = ? AND lesson_id = ?",
                    (payload.message_id, lesson_id),
                ).fetchone()
                if msg_row:
                    msg_dict = dict(msg_row)
                    focus_parts = []
                    if msg_dict.get("role") == "assistant":
                        prev_user = conn.execute(
                            "SELECT content FROM chat_messages "
                            "WHERE lesson_id = ? AND role = 'user' AND created_at <= ? AND id != ? "
                            "ORDER BY created_at DESC LIMIT 1",
                            (lesson_id, msg_dict["created_at"], msg_dict["id"]),
                        ).fetchone()
                        if prev_user and prev_user["content"]:
                            focus_parts.append(f"Domanda studente: {prev_user['content']}")
                        focus_parts.append(f"Risposta tutor:\n{msg_dict['content']}")
                    else:
                        focus_parts.append(f"Messaggio studente:\n{msg_dict['content']}")
                    if focus_text:
                        focus_parts.append(f"Istruzione aggiuntiva: {focus_text}")
                    focus_text = "\n\n".join(focus_parts)
                resolved_scope = "message"
            elif not doubts_rows:
                all_chat = [
                    dict(r)
                    for r in conn.execute(
                        "SELECT role, content FROM chat_messages WHERE lesson_id = ? ORDER BY created_at ASC, id ASC",
                        (lesson_id,),
                    ).fetchall()
                ]
                if all_chat:
                    chat_excerpt = prompts.format_conversation_for_patch(all_chat)
                    is_full_conversation = True
                resolved_scope = "conversation"

            if not doubts_rows and not focus_text and not chat_excerpt and not previous_patch_md:
                raise HTTPException(
                    status_code=400,
                    detail="Avvia una conversazione in chat, seleziona un dubbio o inserisci un'istruzione per proporre la patch.",
                )

            model = (
                (payload.model or "").strip()
                or get_setting(conn, "chat_model", "")
                or get_setting(conn, "theory_model", DEFAULT_THEORY_MODEL)
            )
            prior = _get_prior_lessons(
                conn,
                lesson["course_id"],
                lesson["position"],
                vault_root=root,
                course_folder=course.get("obsidian_folder") or "",
            )
            course_notation = _get_filtered_notation_for_lesson(
                conn, course, lesson, prior, root=root
            )
        return (
            lesson,
            course,
            root,
            rel,
            file_state,
            raw_md,
            body_md,
            doubts_rows,
            focus_text,
            chat_excerpt,
            is_full_conversation,
            resolved_scope,
            previous_patch_md,
            prior,
            course_notation,
            model,
        )

    (
        lesson,
        course,
        root,
        rel,
        file_state,
        raw_md,
        body_md,
        doubts_rows,
        focus_text,
        chat_excerpt,
        is_full_conversation,
        resolved_scope,
        previous_patch_md,
        prior,
        course_notation,
        model,
    ) = await asyncio.to_thread(_prepare)

    prompt = prompts.build_propose_patch_prompt(
        course_name=course["name"],
        lesson_title=lesson["title"],
        lesson_md=body_md,
        focus_text=focus_text,
        doubts=doubts_rows,
        chat_excerpt=chat_excerpt,
        prior_lessons=prior,
        course_notation=course_notation,
        is_full_conversation=is_full_conversation,
        previous_patch_md=previous_patch_md,
    )

    data, usage_data = await agy_client.run_prompt_json(
        prompt,
        schema=prompts.PATCH_JSON_SCHEMA,
        model=model,
        purpose="chiarimenti",
    )
    if not isinstance(data, dict):
        raise HTTPException(status_code=502, detail="Risposta non valida dal modello per la proposta patch")

    patch_md = str(data.get("patch_md") or "").strip()
    if not patch_md:
        raise HTTPException(status_code=502, detail="Il modello non ha prodotto testo per la patch")

    patch_md, _ = vault_maintenance.normalize_wikilinks_text(
        patch_md,
        root,
        course_folder=course.get("obsidian_folder") or "",
    )
    patch_md = obsidian.sanitize_markdown_table_pipes(patch_md)
    target_heading = str(data.get("target_heading") or "").strip()
    insert_mode = str(data.get("insert_mode") or "end_of_section").strip().lower()
    if insert_mode not in ("end_of_section", "after_anchor", "end_of_note"):
        insert_mode = "end_of_section"
    anchor_text = str(data.get("anchor_text") or "").strip()
    summary = str(data.get("summary") or "Aggiunta chiarimento alla nota").strip()

    preview = obsidian.apply_markdown_patch(
        raw_md,
        target_heading=target_heading,
        insert_mode=insert_mode,
        anchor_text=anchor_text,
        patch_md=patch_md,
    )

    return {
        "base_mtime_ns": file_state.get("mtime_ns"),
        "obsidian_rel_path": rel,
        "target_heading": target_heading,
        "insert_mode": insert_mode,
        "anchor_text": anchor_text,
        "patch_md": patch_md,
        "summary": summary,
        "applied_location": preview["applied_location"],
        "added_lines": preview["added_lines"],
        "diff_hunks": preview["diff_hunks"],
        "doubt_ids": [d["id"] for d in doubts_rows],
        "source_scope": resolved_scope,
        "usage": usage_data or {},
    }


@app.post("/api/lessons/{lesson_id}/symbol-fixes")
def api_lesson_symbol_fixes(lesson_id: str, payload: LessonSymbolFixesRequest):
    with get_db() as conn:
        lesson = _get_lesson_or_404(conn, lesson_id)
        course = _get_course_or_404(conn, lesson["course_id"])
        root = _vault_root(conn)
        folder = (course.get("obsidian_folder") or "").strip()
        rel = (lesson.get("obsidian_rel_path") or "").strip()
        if not folder and rel:
            folder = str(Path(rel).parent)
        try:
            res = vault_maintenance.apply_symbol_fixes_batch(
                root,
                folder=folder,
                replacements=[item.model_dump() for item in payload.replacements],
                scope=payload.scope,
                lesson_rel_path=rel,
                include_notation=payload.include_notation,
                dry_run=payload.dry_run,
                conn=conn,
            )
        except (FileNotFoundError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not payload.dry_run and (res.get("updated_db_lessons", 0) > 0 or res.get("updated_db_notation")):
        sync_client.schedule_push()
    return res


@app.post("/api/lessons/{lesson_id}/apply-patch")
def api_apply_lesson_patch(lesson_id: str, payload: ApplyPatchRequest):
    if not (payload.patch_md or "").strip():
        raise HTTPException(status_code=400, detail="Il testo della patch non può essere vuoto")

    with get_db() as conn:
        lesson = _get_lesson_or_404(conn, lesson_id)
        course = _get_course_or_404(conn, lesson["course_id"])
        root = _vault_root(conn)
        vault_override = _vault_name_override(conn)
        rel = (lesson.get("obsidian_rel_path") or "").strip()
        file_state = obsidian.get_vault_file_state(root, rel)

        if (
            file_state.get("exists")
            and payload.base_mtime_ns is not None
            and not payload.force
            and file_state.get("mtime_ns") != payload.base_mtime_ns
        ):
            raise HTTPException(
                status_code=409,
                detail=(
                    "Il file è stato modificato su Obsidian dopo la generazione della patch. "
                    "Ricarica la nota o scegli 'Applica comunque'."
                ),
            )

        raw_md = lesson.get("content_md") or ""
        if file_state.get("exists") and rel:
            try:
                note = obsidian.read_vault_note(root, rel)
                raw_md = note["raw"]
            except Exception:
                pass

        patch_clean, _ = vault_maintenance.normalize_wikilinks_text(
            payload.patch_md,
            root,
            course_folder=course.get("obsidian_folder") or "",
        )
        patch_clean = obsidian.sanitize_markdown_table_pipes(patch_clean)
        try:
            res_patch = obsidian.apply_markdown_patch(
                raw_md,
                target_heading=payload.target_heading,
                insert_mode=payload.insert_mode,
                anchor_text=payload.anchor_text,
                patch_md=patch_clean,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

        obs_res = None
        new_rel = rel
        body_to_store = res_patch["patched_body"]
        clean_title = obsidian.sanitize_obsidian_title(lesson["title"])
        if root.is_dir() and (rel or (course.get("obsidian_folder") or "").strip()):
            try:
                obs_res = obsidian.save_lesson_to_vault(
                    vault_root=root,
                    course_name=course["name"],
                    course_folder=course.get("obsidian_folder") or "",
                    obsidian_rel_path=rel,
                    number_prefix=lesson.get("number_prefix") or "",
                    title=clean_title,
                    status=lesson["status"],
                    content_md=body_to_store,
                )
                new_rel = obs_res.get("rel_path") or rel
            except (FileNotFoundError, ValueError) as exc:
                obs_res = {"error": str(exc)}

        ts = now_iso()
        conn.execute(
            "UPDATE lessons SET content_md = ?, obsidian_rel_path = ?, updated_at = ? WHERE id = ?",
            (body_to_store, new_rel, ts, lesson_id),
        )
        if payload.doubt_ids:
            placeholders = ",".join("?" for _ in payload.doubt_ids)
            conn.execute(
                f"UPDATE lesson_doubts SET integrated = 1, updated_at = ? WHERE lesson_id = ? AND id IN ({placeholders})",
                (ts, lesson_id, *payload.doubt_ids),
            )
        chat_cleared = False
        if payload.clear_chat:
            chat_rows = conn.execute(
                "SELECT id FROM chat_messages WHERE lesson_id = ?", (lesson_id,)
            ).fetchall()
            if chat_rows:
                for r in chat_rows:
                    record_deletion(conn, "chat_messages", r["id"], ts)
                conn.execute("DELETE FROM chat_messages WHERE lesson_id = ?", (lesson_id,))
                chat_cleared = True
        updated = _format_lesson_summary(conn, _get_lesson_or_404(conn, lesson_id))
        updated["content_length"] = len(body_to_store)
        new_file_state = obsidian.get_vault_file_state(root, new_rel)
        obs_uri = (
            obsidian.build_obsidian_uri(root, new_rel, vault_override)
            if new_rel and new_file_state.get("exists")
            else ""
        )
        updated["obsidian_uri"] = obs_uri
        updated["obsidian_missing"] = bool(new_rel and not new_file_state.get("exists"))

    sync_client.schedule_push()
    return {
        "lesson": updated,
        "obsidian": obs_res,
        "obsidian_uri": obs_uri,
        "file_state": new_file_state,
        "applied_location": res_patch["applied_location"],
        "added_lines": res_patch["added_lines"],
        "chat_cleared": chat_cleared,
    }


# ---------------------------------------------------------------------------
# Quizzes & Syllabus proposal
# ---------------------------------------------------------------------------


@app.get("/api/lessons/{lesson_id}/quizzes")
def api_list_quizzes(lesson_id: str):
    with get_db() as conn:
        _get_lesson_or_404(conn, lesson_id)
        qrows = conn.execute(
            "SELECT * FROM quizzes WHERE lesson_id = ? ORDER BY created_at DESC, id DESC", (lesson_id,)
        ).fetchall()
        arows = conn.execute(
            "SELECT id, quiz_id, score, total, answers_json, created_at FROM quiz_attempts "
            "WHERE lesson_id = ? ORDER BY created_at DESC, id DESC",
            (lesson_id,),
        ).fetchall()
        attempts_by_quiz: dict[str, list[dict[str, Any]]] = {}
        for a in arows:
            att = {
                "id": a["id"],
                "score": a["score"],
                "total": a["total"],
                "created_at": a["created_at"],
                "answers": json.loads(a["answers_json"]),
            }
            attempts_by_quiz.setdefault(a["quiz_id"], []).append(att)

        quizzes = []
        for q in qrows:
            item = dict(q)
            item["questions"] = json.loads(item.pop("questions_json"))
            item["attempts"] = attempts_by_quiz.get(q["id"], [])
            quizzes.append(item)
    return {"quizzes": quizzes}


@app.post("/api/lessons/{lesson_id}/quizzes/generate")
async def api_generate_quiz(lesson_id: str, payload: QuizGenerateRequest):
    def _prepare():
        with get_db() as conn:
            lesson = _get_lesson_or_404(conn, lesson_id)
            course = _get_course_or_404(conn, lesson["course_id"])
            root = _vault_root(conn)
            prior = _get_prior_lessons(
                conn,
                lesson["course_id"],
                lesson["position"],
                vault_root=root,
                course_folder=course.get("obsidian_folder") or "",
            )
            sources_text = _collect_sources_text(conn, lesson_id, root, max_total_chars=26000)
            course_notation = _get_filtered_notation_for_lesson(conn, course, lesson, prior, root=root)
            model = (
                payload.model.strip()
                or get_setting(conn, "quiz_model")
                or get_setting(conn, "fast_model", DEFAULT_FAST_MODEL)
            )
        return lesson, course, prior, sources_text, course_notation, model

    lesson, course, prior, sources_text, course_notation, model = await asyncio.to_thread(_prepare)

    if not (lesson.get("content_md") or "").strip() and not sources_text.strip():
        raise HTTPException(
            status_code=400,
            detail="Genera prima la teoria o allega almeno una fonte per creare un quiz.",
        )

    prompt = prompts.build_quiz_prompt(
        course_name=course["name"],
        lesson_title=lesson["title"],
        prior_lessons=prior,
        lesson_md=lesson.get("content_md") or "",
        sources_text=sources_text,
        num_questions=payload.num_questions,
        include_prior=payload.include_prior,
        course_notation=course_notation,
    )

    try:
        quiz_data, usage = await agy_client.run_prompt_json(
            prompt=prompt,
            schema=prompts.QUIZ_JSON_SCHEMA,
            model=model,
            purpose="quiz",
        )
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Errore generazione quiz: {exc or type(exc).__name__}")

    questions = quiz_data.get("questions") if isinstance(quiz_data, dict) else None
    if not isinstance(questions, list) or not questions:
        raise HTTPException(status_code=500, detail="Il modello non ha restituito domande valide.")

    title = str(quiz_data.get("title") or f"Quiz: {lesson['title']}").strip()

    def _save_quiz():
        with get_db() as conn:
            qid = new_id()
            conn.execute(
                "INSERT INTO quizzes (id, lesson_id, title, questions_json, model, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                (qid, lesson_id, title, json.dumps(questions, ensure_ascii=False), model, now_iso()),
            )
            row = dict(conn.execute("SELECT * FROM quizzes WHERE id = ?", (qid,)).fetchone())
            row["questions"] = json.loads(row.pop("questions_json"))
            row["attempts"] = []
        return row

    row = await asyncio.to_thread(_save_quiz)
    sync_client.schedule_push()
    return {"quiz": row, "usage": usage}


@app.post("/api/quizzes/{quiz_id}/attempt")
def api_submit_quiz_attempt(quiz_id: str, payload: QuizAttemptRequest):
    with get_db() as conn:
        qrow = conn.execute("SELECT * FROM quizzes WHERE id = ?", (quiz_id,)).fetchone()
        if not qrow:
            raise HTTPException(status_code=404, detail="Quiz non trovato")
        questions = json.loads(qrow["questions_json"])
        if len(payload.answers) != len(questions):
            raise HTTPException(status_code=400, detail="Numero di risposte non corrispondente alle domande")

        score = 0
        details = []
        for idx, q in enumerate(questions):
            chosen = payload.answers[idx]
            correct = int(q["correct_index"])
            is_ok = chosen == correct
            if is_ok:
                score += 1
            details.append(
                {
                    "index": idx,
                    "chosen": chosen,
                    "correct_index": correct,
                    "is_correct": is_ok,
                    "explanation": q.get("explanation", ""),
                    "topic": q.get("topic", ""),
                    "question": q.get("question", ""),
                }
            )

        attempt_id = new_id()
        conn.execute(
            "INSERT INTO quiz_attempts (id, quiz_id, lesson_id, score, total, answers_json, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (attempt_id, quiz_id, qrow["lesson_id"], score, len(questions), json.dumps(payload.answers), now_iso()),
        )

    sync_client.schedule_push()
    return {
        "attempt_id": attempt_id,
        "score": score,
        "total": len(questions),
        "details": details,
    }


@app.post("/api/quizzes/{quiz_id}/ask")
async def api_ask_quiz_followup(quiz_id: str, payload: QuizAskRequest):
    user_q = payload.question.strip()
    if not user_q:
        raise HTTPException(status_code=400, detail="Scrivi una domanda sul quiz")

    def _prepare():
        with get_db() as conn:
            qrow = conn.execute("SELECT * FROM quizzes WHERE id = ?", (quiz_id,)).fetchone()
            if not qrow:
                raise HTTPException(status_code=404, detail="Quiz non trovato")
            qrow = dict(qrow)
            lesson = _get_lesson_or_404(conn, qrow["lesson_id"])
            course = _get_course_or_404(conn, lesson["course_id"])
            root = _vault_root(conn)
            prior = _get_prior_lessons(
                conn,
                lesson["course_id"],
                lesson["position"],
                vault_root=root,
                course_folder=course.get("obsidian_folder") or "",
            )

            if payload.attempt_id is not None:
                att_row = conn.execute(
                    "SELECT * FROM quiz_attempts WHERE id = ? AND quiz_id = ?",
                    (payload.attempt_id, quiz_id),
                ).fetchone()
            else:
                att_row = conn.execute(
                    "SELECT * FROM quiz_attempts WHERE quiz_id = ? ORDER BY created_at DESC, id DESC LIMIT 1",
                    (quiz_id,),
                ).fetchone()

            if not att_row:
                raise HTTPException(
                    status_code=400,
                    detail="Completa prima il quiz per chiedere chiarimenti sulle risposte.",
                )

            questions = json.loads(qrow["questions_json"])
            user_answers = json.loads(att_row["answers_json"])
            model = (
                payload.model.strip()
                or get_setting(conn, "quiz_ask_model")
                or get_setting(conn, "chat_model")
                or get_setting(conn, "theory_model", DEFAULT_THEORY_MODEL)
            )

            user_msg_id = new_id()
            conn.execute(
                "INSERT INTO chat_messages (id, lesson_id, role, content, is_doubt, model, created_at) "
                "VALUES (?, ?, 'user', ?, 0, ?, ?)",
                (user_msg_id, lesson["id"], f"[Quiz: {qrow['title']}] {user_q}", model, now_iso()),
            )
            course_notation = _get_filtered_notation_for_lesson(conn, course, lesson, prior, root=root)
        return qrow, lesson, course, prior, questions, user_answers, course_notation, model, user_msg_id

    qrow, lesson, course, prior, questions, user_answers, course_notation, model, user_msg_id = await asyncio.to_thread(_prepare)

    prompt = prompts.build_quiz_followup_prompt(
        course_name=course["name"],
        lesson_title=lesson["title"],
        prior_lessons=prior,
        lesson_md=lesson.get("content_md") or "",
        quiz_title=qrow["title"],
        questions=questions,
        user_answers=user_answers,
        user_question=user_q,
        focus_index=payload.question_index,
        course_notation=course_notation,
    )

    def _save_reply(reply: str, total_tokens: int) -> str:
        with get_db() as conn:
            assistant_id = new_id()
            conn.execute(
                "INSERT INTO chat_messages (id, lesson_id, role, content, is_doubt, model, tokens, created_at) "
                "VALUES (?, ?, 'assistant', ?, 0, ?, ?, ?)",
                (assistant_id, lesson["id"], reply, model, total_tokens, now_iso()),
            )
            return assistant_id

    async def event_stream():
        yield _sse({"type": "user_saved", "user_message_id": user_msg_id})
        try:
            async for ev in agy_client.stream_prompt(prompt, model=model, purpose="quiz_domande"):
                if ev["type"] in ("progress", "heartbeat"):
                    yield _sse_progress(ev)
                elif ev["type"] == "delta":
                    yield _sse({"type": "delta", "text": ev["text"]})
                elif ev["type"] == "error":
                    yield _sse({"type": "error", "message": ev["message"]})
                    return
                elif ev["type"] == "done":
                    reply = ev["response"].strip()
                    usage = ev.get("usage") or {}
                    total_tokens = int(usage.get("total_tokens") or 0)
                    assistant_id = await asyncio.to_thread(_save_reply, reply, total_tokens)
                    sync_client.schedule_push()
                    yield _sse(
                        {
                            "type": "done",
                            "assistant_message_id": assistant_id,
                            "content": reply,
                            "usage": usage,
                        }
                    )
        except Exception as exc:
            yield _sse({"type": "error", "message": str(exc)})

    return _sse_response(event_stream())


@app.post("/api/courses/{course_id}/propose-syllabus")
async def api_propose_syllabus(course_id: str, payload: ProposeSyllabusRequest):
    def _prepare():
        with get_db() as conn:
            course = _get_course_or_404(conn, course_id)
            root = _vault_root(conn)
            model = payload.model.strip() or get_setting(conn, "theory_model", "gemini-4-neon-medium")
        if payload.source_type == "raw_text":
            src_text = (payload.raw_text or "").strip()[:65000]
            if not src_text:
                raise HTTPException(status_code=400, detail="Inserisci il testo del registro lezioni o carica un file .txt")
        elif payload.source_type == "text_local":
            txt_path = Path(payload.path).expanduser()
            if txt_path.suffix.lower() not in (".txt", ".md", ".csv", ".log"):
                raise HTTPException(status_code=400, detail="Formato file di testo non supportato (usa .txt, .md, .csv)")
            with get_db() as conn_m:
                mat_root = _materials_root(conn_m)
            if mat_root is not None:
                resolved_txt = txt_path.resolve()
                vault_resolved = root.expanduser().resolve()
                if not resolved_txt.is_relative_to(mat_root) and not resolved_txt.is_relative_to(vault_resolved):
                    raise HTTPException(status_code=400, detail="Percorso file fuori dalle cartelle Materiali o Vault")
            if not txt_path.is_file():
                raise HTTPException(status_code=404, detail=f"File di testo non trovato: {payload.path}")
            src_text = txt_path.read_text(encoding="utf-8", errors="replace").strip()[:65000]
            if not src_text:
                raise HTTPException(status_code=400, detail="Il file di testo è vuoto")
        elif payload.source_type == "pdf_local":
            with get_db() as conn_m:
                mat_root = _materials_root(conn_m)
            try:
                resolved_pdf = _resolve_source_path("pdf_local", payload.path, mat_root)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc))
            try:
                src_text = pdf_utils.extract_pdf_text(
                    str(resolved_pdf),
                    page_start=payload.page_start,
                    page_end=payload.page_end,
                    max_chars=65000,
                )
            except (FileNotFoundError, RuntimeError) as exc:
                raise HTTPException(status_code=400, detail=str(exc))
        elif payload.source_type == "obsidian_note":
            try:
                src_text = obsidian.read_vault_note(root, payload.path)["body"][:65000]
            except (FileNotFoundError, ValueError) as exc:
                raise HTTPException(status_code=404, detail=str(exc))
        else:
            raise HTTPException(status_code=400, detail="Tipo di fonte non supportato")
        return course, root, model, src_text

    course, root, model, src_text = await asyncio.to_thread(_prepare)

    prompt = prompts.build_syllabus_prompt(course["name"], src_text)
    try:
        data, usage = await agy_client.run_prompt_json(
            prompt=prompt,
            schema=prompts.SYLLABUS_JSON_SCHEMA,
            model=model,
            purpose="scaletta",
        )
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Errore generazione scaletta: {exc or type(exc).__name__}")

    proposed = data.get("lessons") if isinstance(data, dict) else []
    if isinstance(proposed, list):
        for item in proposed:
            if not isinstance(item, dict):
                continue
            raw_title = str(item.get("title") or "").strip()
            if raw_title:
                item["title"] = obsidian.sanitize_obsidian_title(raw_title, fallback="Lezione")
            raw_prefix = str(item.get("number_prefix") or "").strip()
            if raw_prefix:
                item["number_prefix"] = obsidian.sanitize_filename(raw_prefix, fallback="")

    def _create_lessons():
        created = []
        if payload.create_lessons and isinstance(proposed, list):
            with get_db() as conn:
                max_pos = conn.execute(
                    "SELECT COALESCE(MAX(position), 0) AS m FROM lessons WHERE course_id = ?", (course_id,)
                ).fetchone()["m"]
                pos = int(max_pos) + 1
                for item in proposed:
                    if not isinstance(item, dict):
                        continue
                    title = obsidian.sanitize_obsidian_title(str(item.get("title") or ""), fallback="")
                    raw_prefix = str(item.get("number_prefix") or "").strip()
                    prefix = (
                        obsidian.sanitize_filename(raw_prefix, fallback="") if raw_prefix else f"{pos:03d}"
                    ) or f"{pos:03d}"
                    if not title:
                        continue
                    existing = None
                    if course.get("obsidian_folder"):
                        existing = obsidian.find_existing_lesson_note(
                            root, course["obsidian_folder"], "", prefix, title
                        )
                    rel_path = str(existing.relative_to(root.expanduser().resolve())) if existing else ""
                    body = obsidian.read_vault_note(root, rel_path)["body"] if rel_path else ""
                    ts = now_iso()
                    lid = new_id()
                    conn.execute(
                        "INSERT INTO lessons (id, course_id, position, number_prefix, title, status, obsidian_rel_path, content_md, created_at, updated_at) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        (
                            lid,
                            course_id,
                            pos,
                            prefix,
                            title,
                            "in_corso" if body.strip() else "da_fare",
                            rel_path,
                            body,
                            ts,
                            ts,
                        ),
                    )
                    created.append(lid)
                    pos += 1
        return created

    created_lessons = await asyncio.to_thread(_create_lessons)
    if created_lessons:
        sync_client.schedule_push()
    return {"lessons": proposed, "created_count": len(created_lessons), "usage": usage}


# ---------------------------------------------------------------------------
# Sync API
# ---------------------------------------------------------------------------


class SyncSettingsUpdate(BaseModel):
    sync_enabled: str
    sync_server_url: str = ""
    sync_token: str = ""


@app.get("/api/sync/status")
def api_sync_status(probe: bool = False):
    """Ritorna lo stato attuale della sync e la config."""
    with get_db() as conn:
        enabled = get_setting(conn, "sync_enabled", "false").lower() == "true"
        url = get_setting(conn, "sync_server_url", "").strip().rstrip("/")
        last_at = get_setting(conn, "sync_last_at", "")
        fallback_rclone = get_setting(conn, "sync_fallback_rclone", "").strip().rstrip("/")
        device_id = get_setting(conn, "sync_device_id", "")
        # Non esporre mai il token per intero
        raw_token = get_setting(conn, "sync_token", "")
        token_set = bool(raw_token)
        token_hint = (raw_token[:4] + "***") if raw_token else ""
        configured = enabled and bool(url or fallback_rclone)
        pending_changes = (
            sync_client.count_pending_local_changes(conn, last_at or "2000-01-01T00:00:00Z")
            if configured
            else 0
        )

    rt = sync_client.get_sync_runtime_state()

    if probe and enabled and url and raw_token:
        reachable: bool | None = sync_client.check_server_reachable(url, raw_token, timeout=3.0)
    elif rt["last_ok"] is True and rt["last_via"] == "server":
        reachable = True
    elif rt["last_ok"] is False:
        reachable = False
    else:
        reachable = None

    if not configured:
        state = "disabled"
    elif rt["sync_in_progress"]:
        state = "syncing"
    elif rt["last_ok"] is False or (probe and url and reachable is False and not fallback_rclone):
        state = "error"
    elif pending_changes > 0 or not (last_at and last_at > "2001"):
        state = "pending"
    elif rt["last_via"] == "rclone_fallback" and rt["last_ok"] is True:
        state = "fallback"
    else:
        state = "synced"

    return {
        "sync_enabled": enabled,
        "sync_server_url": url,
        "sync_fallback_rclone": fallback_rclone,
        "sync_device_id": device_id,
        "rclone_available": sync_fallback.is_rclone_available(),
        "sync_token_set": token_set,
        "sync_token_hint": token_hint,
        "sync_last_at": last_at,
        "server_reachable": reachable,
        "state": state,
        "pending_changes": pending_changes,
        "sync_in_progress": rt["sync_in_progress"],
        "last_ok": rt["last_ok"],
        "last_error": rt["last_error"],
        "auth_error": rt["auth_error"],
        "last_via": rt["last_via"],
        "last_attempt_at": rt["last_attempt_at"],
        "has_server_url": bool(url),
        "has_fallback": bool(fallback_rclone),
    }


@app.post("/api/sync/now")
async def api_sync_now(direction: str = "both"):
    """Avvia una sync manuale. direction: pull | push | both"""
    if direction not in ("pull", "push", "both"):
        raise HTTPException(status_code=400, detail="direction deve essere pull, push o both")
    result = await sync_client.sync_now(direction=direction)
    if not result["ok"] and result["error"]:
        raise HTTPException(status_code=503, detail=result["error"])
    return result


@app.post("/api/sync/check")
def api_sync_check():
    """Verifica se il server di sync è raggiungibile."""
    with get_db() as conn:
        url = get_setting(conn, "sync_server_url", "").rstrip("/")
        token = get_setting(conn, "sync_token", "")
    if not url:
        raise HTTPException(status_code=400, detail="sync_server_url non configurato")
    reachable, err = sync_client.check_server_status(url, token, timeout=5.0)
    return {"reachable": reachable, "url": url, "error": err}
