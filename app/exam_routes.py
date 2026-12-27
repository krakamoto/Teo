from __future__ import annotations

import asyncio
import json
import logging
import mimetypes
import re
import shutil
import tempfile
import uuid
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Response, UploadFile
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel, Field

from . import (
    agy_client,
    auth,
    config,
    exam_prompts,
    exam_service,
    image_optimizer,
    obsidian,
    sync_client,
    vision_pipeline,
)
from .db import (
    get_db,
    get_setting,
    new_id,
    now_iso,
    record_deletion,
    record_deletion_cascade,
)

router = APIRouter()
logger = logging.getLogger("teo.exam")

ALLOWED_EXAM_EXTENSIONS = vision_pipeline.IMAGE_EXTENSIONS | {".pdf"}
UPLOAD_CHUNK_BYTES = 1024 * 1024


class ExamTextMaterialCreate(BaseModel):
    title: str
    exam_type: str = "scritto"
    exam_date: str = ""
    duration_minutes: int | None = Field(default=None, ge=1, le=600)
    has_solution: bool = False
    source_type: str = "text"  # text | obsidian_note
    raw_text: str = ""
    obsidian_rel_path: str = ""
    auto_split: bool = True
    model: str = ""


class ExamObsidianBulkCreate(BaseModel):
    rel_paths: list[str] = Field(default_factory=list)
    exam_type: str = "scritto"
    duration_minutes: int | None = Field(default=None, ge=1, le=600)
    has_solution: bool = False
    auto_split: bool = True
    model: str = ""


class ExamMaterialUpdate(BaseModel):
    title: str | None = None
    exam_type: str | None = None
    exam_date: str | None = None
    duration_minutes: int | None = Field(default=None, ge=0, le=600)
    has_solution: bool | None = None


class ExamProfileSettingsUpdate(BaseModel):
    default_written_duration_minutes: int | None = Field(default=None, ge=0, le=600)
    default_strategy_prefs: list[str] = Field(default_factory=list)
    default_strategy_notes: str = ""


class ExamProfileAnalyzeRequest(BaseModel):
    model: str = ""


class ExamPlaybookGenerateRequest(BaseModel):
    scope_mode: str = "completed"
    range_end_position: int | None = None
    manual_lesson_ids: list[str] = Field(default_factory=list)
    duration_minutes: int | None = Field(default=None, ge=1, le=600)
    strategy_prefs: list[str] = Field(default_factory=list)
    custom_notes: str = ""
    model: str = ""


class ExamCheatsheetGenerateRequest(BaseModel):
    scope_mode: str = "completed"
    include_uncompleted: bool = False
    range_end_position: int | None = None
    manual_lesson_ids: list[str] = Field(default_factory=list)
    preserve_user_notes: bool = True
    duration_minutes: int | None = Field(default=None, ge=1, le=600)
    strategy_prefs: list[str] = Field(default_factory=list)
    custom_notes: str = ""
    model: str = ""


class ExamCheatsheetSuggestRequest(BaseModel):
    scope_mode: str = "completed"
    range_end_position: int | None = None
    manual_lesson_ids: list[str] = Field(default_factory=list)
    model: str = ""


class ExamCheatsheetNoteCreate(BaseModel):
    section_id: str = ""
    kind: str = "note"
    title: str = ""
    body_md: str = ""
    source: str = "manual"
    source_label: str = "Manuale"


class ExamCheatsheetNoteUpdate(BaseModel):
    section_id: str | None = None
    kind: str | None = None
    title: str | None = None
    body_md: str | None = None


class ExamItemStrategyRequest(BaseModel):
    scope_mode: str = "completed"
    range_end_position: int | None = None
    manual_lesson_ids: list[str] = Field(default_factory=list)
    target_minutes: int | None = Field(default=None, ge=1, le=300)
    strategy_prefs: list[str] = Field(default_factory=list)
    custom_notes: str = ""
    model: str = ""


class ExamExerciseStrategyRequest(BaseModel):
    target_minutes: int | None = Field(default=None, ge=1, le=300)
    strategy_prefs: list[str] = Field(default_factory=list)
    custom_notes: str = ""
    model: str = ""


class ExamBankItemCreate(BaseModel):
    material_id: str | None = None
    item_type: str = "scritto"
    title: str
    prompt_md: str
    solution_md: str = ""
    points: str = ""
    difficulty: str = "esame"
    topics: list[str] = Field(default_factory=list)
    lesson_ids: list[str] = Field(default_factory=list)


class ExamBankItemUpdate(BaseModel):
    item_type: str | None = None
    title: str | None = None
    prompt_md: str | None = None
    solution_md: str | None = None
    points: str | None = None
    difficulty: str | None = None
    topics: list[str] | None = None
    lesson_ids: list[str] | None = None


class ExamSessionGenerateRequest(BaseModel):
    mode: str = "written_single"  # written_single | written_mock | oral_interview | oral_cards
    title: str = ""
    scope_mode: str = "completed"
    range_end_position: int | None = None
    manual_lesson_ids: list[str] = Field(default_factory=list)
    source_item_ids: list[str] = Field(default_factory=list)
    use_verbatim: bool = False
    adapt_mixed: bool = True
    prioritize_weak: bool = True
    num_items: int = Field(default=2, ge=1, le=8)
    auto_num_items: bool = False
    difficulty: str = "esame"
    timer_minutes: int | None = Field(default=None, ge=1, le=300)
    strategy_prefs: list[str] = Field(default_factory=list)
    instructions: str = ""
    model: str = ""
    async_mode: bool = False
    fast_two_phase: bool = False


class ExamSessionRetryRequest(BaseModel):
    model: str = ""
    async_mode: bool = True
    fast_two_phase: bool | None = None


class ExamSolutionGenerateRequest(BaseModel):
    model: str = ""


class ExamExerciseDraftUpdate(BaseModel):
    user_answer_md: str | None = None
    self_rating: str | None = None
    status: str | None = None


class ExamAskRequest(BaseModel):
    question: str
    model: str = ""


class ExamOralEvaluateRequest(BaseModel):
    model: str = ""


class ExamSendDoubtRequest(BaseModel):
    lesson_id: str
    topic: str
    detail: str


def _sse(payload: dict[str, Any]) -> str:
    return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"


def _sse_response(gen) -> StreamingResponse:
    return StreamingResponse(
        gen,
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


def _get_course_or_404(conn, course_id: str) -> dict[str, Any]:
    row = conn.execute("SELECT * FROM courses WHERE id = ?", (course_id,)).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Corso non trovato")
    return dict(row)


def _load_course_lessons(conn, course_id: str) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT id, course_id, position, number_prefix, title, status, content_md, created_at, updated_at "
        "FROM lessons WHERE course_id = ? ORDER BY position ASC, created_at ASC, id ASC",
        (course_id,),
    ).fetchall()
    return [dict(r) for r in rows]


def _resolve_exam_model(conn, requested: str = "") -> str:
    return (
        (requested or "").strip()
        or get_setting(conn, "exam_model")
        or get_setting(conn, "theory_model", config.DEFAULT_THEORY_MODEL)
        or config.DEFAULT_THEORY_MODEL
    )


@router.get("/api/courses/{course_id}/exam/overview")
def api_exam_overview(
    course_id: str,
    scope_mode: str = Query(default="completed"),
    range_end: int | None = Query(default=None),
    lesson_ids: str = Query(default=""),
):
    manual_ids = [x.strip() for x in lesson_ids.split(",") if x.strip()] if lesson_ids else []
    with get_db() as conn:
        course = _get_course_or_404(conn, course_id)
        all_lessons = _load_course_lessons(conn, course_id)
        allowed, excluded, lesson_map = exam_service.resolve_course_scope(
            all_lessons,
            scope_mode=scope_mode,
            range_end_position=range_end,
            manual_lesson_ids=manual_ids,
        )
        allowed_ids = {str(l["id"]) for l in allowed}
        _, weak_summary = exam_service.collect_weak_signals(conn, course_id, allowed_ids, lesson_map)

        materials = [
            exam_service._material_row_to_dict(r)
            for r in conn.execute(
                "SELECT * FROM exam_materials WHERE course_id = ? ORDER BY created_at DESC, id DESC",
                (course_id,),
            ).fetchall()
        ]
        items = [
            exam_service._bank_item_row_to_dict(r, allowed_ids=allowed_ids, lesson_map=lesson_map)
            for r in conn.execute(
                "SELECT * FROM exam_bank_items WHERE course_id = ? ORDER BY created_at DESC, order_index ASC",
                (course_id,),
            ).fetchall()
        ]
        sessions_raw = conn.execute(
            "SELECT * FROM exam_sessions WHERE course_id = ? ORDER BY created_at DESC, id DESC",
            (course_id,),
        ).fetchall()
        sessions = []
        for s in sessions_raw:
            sd = exam_service.enrich_session_dict(exam_service._session_row_to_dict(s))
            sd["exercise_count"] = len(sd.get("exercises") or [])
            sessions.append(sd)

        exam_model = _resolve_exam_model(conn)
        exam_profile = exam_service.get_course_exam_profile(conn, course_id)
        next_exam = exam_service.get_next_course_exam(conn, course_id)
        struggles_count = len(
            exam_service.collect_recent_exam_struggles(conn, course_id, allowed_ids, lesson_map)
        )

    readiness_counts = {"pronto": 0, "parziale": 0, "futuro": 0, "da_mappare": 0}
    for it in items:
        r_key = it.get("readiness") or "da_mappare"
        readiness_counts[r_key] = readiness_counts.get(r_key, 0) + 1

    queue_stats = {"queued": 0, "extracting": 0, "ready": 0, "failed": 0}
    for m in materials:
        st = m.get("extraction_status") or "ready"
        if st == "uploaded":
            queue_stats["queued"] += 1
        elif st == "extracting":
            queue_stats["extracting"] += 1
        elif st == "failed":
            queue_stats["failed"] += 1
        else:
            queue_stats["ready"] += 1

    lessons_compact = [
        {
            "id": l["id"],
            "position": l["position"],
            "number_prefix": l.get("number_prefix") or "",
            "title": l["title"],
            "status": l.get("status") or "da_fare",
            "in_scope": str(l["id"]) in allowed_ids,
        }
        for l in all_lessons
    ]

    return {
        "course": course,
        "exam_model": exam_model,
        "exam_profile": exam_profile,
        "next_exam": next_exam,
        "struggles_count": struggles_count,
        "strategy_presets": [
            {"id": p["id"], "label": p["label"]} for p in exam_prompts.STRATEGY_PRESETS
        ],
        "queue_stats": queue_stats,
        "lessons": lessons_compact,
        "scope_stats": {
            "scope_mode": scope_mode if scope_mode in exam_service.VALID_SCOPE_MODES else "completed",
            "allowed_count": len(allowed),
            "excluded_count": len(excluded),
            "total_count": len(all_lessons),
            "readiness": readiness_counts,
        },
        "weak_summary": weak_summary,
        "materials": materials,
        "items": items,
        "sessions": sessions,
    }


def _parse_optional_duration(raw: str | int | None) -> int | None:
    if raw is None:
        return None
    s = str(raw).strip()
    if not s:
        return None
    try:
        val = int(s)
    except ValueError:
        return None
    if val <= 0:
        return None
    return min(val, 600)


_FILENAME_DATE_RE = re.compile(r"(?<!\d)(20\d{2})[-_](\d{2})[-_](\d{2})(?!\d)")


def _guess_date_from_filename(name: str) -> str:
    m = _FILENAME_DATE_RE.search(name or "")
    if not m:
        return ""
    return f"{m.group(1)}-{m.group(2)}-{m.group(3)}"


@router.post("/api/courses/{course_id}/exam/materials/upload", dependencies=[Depends(auth.require_upload_rate_limit)])
async def api_upload_exam_material(
    course_id: str,
    files: list[UploadFile] = File(...),
    title: str = Form(default=""),
    exam_type: str = Form(default="scritto"),
    exam_date: str = Form(default=""),
    duration_minutes: str = Form(default=""),
    upload_mode: str = Form(default="separate"),  # separate | single
    has_solution: str = Form(default="false"),
    model: str = Form(default=""),
):
    if not files:
        raise HTTPException(status_code=400, detail="Carica almeno un PDF o un'immagine.")
    if len(files) > config.MAX_FILES_PER_UPLOAD:
        raise HTTPException(
            status_code=400,
            detail=f"Troppi file in un solo caricamento (massimo {config.MAX_FILES_PER_UPLOAD}).",
        )

    eff_type = exam_type.strip().lower()
    if eff_type not in exam_service.VALID_EXAM_TYPES:
        eff_type = "scritto"
    has_sol = 1 if has_solution.strip().lower() in ("1", "true", "yes", "si", "sì") else 0
    eff_dur = _parse_optional_duration(duration_minutes)
    eff_mode = "single" if upload_mode.strip().lower() == "single" else "separate"

    def _check_course():
        with get_db() as conn:
            _get_course_or_404(conn, course_id)
            return get_setting(conn, "vision_model", config.DEFAULT_VISION_MODEL) or config.DEFAULT_VISION_MODEL

    default_vision = await asyncio.to_thread(_check_course)
    eff_model = model.strip() or default_vision

    limit_mb = int(config.MAX_UPLOAD_MB)
    max_total_bytes = limit_mb * 1024 * 1024 if limit_mb > 0 else None
    running_total = 0

    # Group files: 1 group if "single" or only 1 file; 1 group per file if "separate"
    file_groups: list[list[UploadFile]] = (
        [list(files)] if (eff_mode == "single" or len(files) == 1) else [[f] for f in files]
    )

    created_mats: list[dict[str, Any]] = []
    created_dirs: list[Path] = []
    try:
        for grp_idx, grp in enumerate(file_groups):
            mid = new_id()
            mat_dir = exam_service.exam_uploads_dir(course_id, mid)
            orig_dir = mat_dir / "originals"
            await asyncio.to_thread(orig_dir.mkdir, parents=True, exist_ok=True)
            created_dirs.append(mat_dir)

            source_files: list[dict[str, Any]] = []
            for idx, up in enumerate(grp):
                orig_name = Path(up.filename or f"esame_{grp_idx}_{idx}").name
                ext = Path(orig_name).suffix.lower()
                if ext not in ALLOWED_EXAM_EXTENSIONS:
                    raise HTTPException(
                        status_code=400,
                        detail=f"Formato file non supportato: {orig_name} (usa PDF o immagini JPG/PNG/WebP).",
                    )
                safe_stem = obsidian.sanitize_filename(Path(orig_name).stem, fallback="esame")[:60]
                dest = orig_dir / f"{idx:03d}_{safe_stem}{ext}"
                file_bytes = 0
                out_fh = await asyncio.to_thread(dest.open, "wb")
                try:
                    while True:
                        chunk = await up.read(UPLOAD_CHUNK_BYTES)
                        if not chunk:
                            break
                        file_bytes += len(chunk)
                        running_total += len(chunk)
                        if max_total_bytes is not None and running_total > max_total_bytes:
                            raise HTTPException(
                                status_code=413,
                                detail=f"Caricamento troppo grande (limite totale {limit_mb} MB).",
                            )
                        await asyncio.to_thread(out_fh.write, chunk)
                finally:
                    await asyncio.to_thread(out_fh.close)
                    close_fn = getattr(up, "close", None)
                    if callable(close_fn):
                        await close_fn()

                if file_bytes == 0:
                    raise HTTPException(status_code=400, detail=f"File vuoto: {orig_name}")

                guessed_mime = mimetypes.guess_type(orig_name)[0] or "application/octet-stream"
                source_files.append(
                    {
                        "index": idx,
                        "originalName": orig_name,
                        "path": str(dest),
                        "mimeType": guessed_mime,
                        "size": file_bytes,
                    }
                )

            first_name = source_files[0]["originalName"] if source_files else "esame"
            first_stem = Path(first_name).stem
            if len(file_groups) > 1:
                eff_title = f"{title.strip()} — {first_stem}" if title.strip() else first_stem
            else:
                eff_title = title.strip() or first_stem
            eff_date = exam_date.strip() or _guess_date_from_filename(first_name)

            def _insert_one(
                _mid=mid,
                _title=eff_title,
                _date=eff_date,
                _sfiles=source_files,
            ):
                ts = now_iso()
                with get_db() as conn:
                    conn.execute(
                        """INSERT INTO exam_materials
                           (id, course_id, title, exam_type, exam_date, duration_minutes, has_solution, source_type,
                            source_files_json, raw_text, extraction_status, extraction_error, model, created_at, updated_at)
                           VALUES (?,?,?,?,?,?,?,?,?,?,'uploaded','',?,?,?)""",
                        (
                            _mid,
                            course_id,
                            _title,
                            eff_type,
                            _date,
                            eff_dur,
                            has_sol,
                            "files",
                            json.dumps(_sfiles, ensure_ascii=False),
                            "",
                            eff_model,
                            ts,
                            ts,
                        ),
                    )
                    row = conn.execute("SELECT * FROM exam_materials WHERE id = ?", (_mid,)).fetchone()
                    return exam_service._material_row_to_dict(row)

            created_mats.append(await asyncio.to_thread(_insert_one))
    except Exception:
        for d in created_dirs:
            await asyncio.to_thread(shutil.rmtree, d, True)
        # Roll back any DB rows created before the failure
        if created_mats:
            def _rollback_rows():
                with get_db() as conn:
                    for cm in created_mats:
                        conn.execute("DELETE FROM exam_materials WHERE id = ?", (cm["id"],))
            await asyncio.to_thread(_rollback_rows)
        raise

    sync_client.schedule_push()
    for cm in created_mats:
        exam_service.start_material_extraction(cm["id"])
    return {
        "ok": True,
        "material": created_mats[0],
        "materials": created_mats,
        "count": len(created_mats),
    }


@router.post("/api/courses/{course_id}/exam/materials/text")
async def api_create_exam_text_material(course_id: str, payload: ExamTextMaterialCreate):
    title = payload.title.strip()
    if not title:
        raise HTTPException(status_code=400, detail="Il titolo del materiale è obbligatorio.")
    eff_type = payload.exam_type.strip().lower()
    if eff_type not in exam_service.VALID_EXAM_TYPES:
        eff_type = "scritto"

    def _prepare():
        with get_db() as conn:
            _get_course_or_404(conn, course_id)
            raw_text = (payload.raw_text or "").strip()
            src_type = "obsidian_note" if payload.source_type == "obsidian_note" else "text"
            if src_type == "obsidian_note":
                if not payload.obsidian_rel_path.strip():
                    raise HTTPException(status_code=400, detail="Specifica il percorso della nota Obsidian.")
                raw_vault = get_setting(conn, "vault_path", config.DEFAULT_VAULT_PATH)
                vault_root = Path(raw_vault).expanduser().resolve()
                try:
                    note = obsidian.read_vault_note(vault_root, payload.obsidian_rel_path.strip())
                except (FileNotFoundError, ValueError) as exc:
                    raise HTTPException(status_code=404, detail=str(exc))
                raw_text = note["body"].strip()
            if not raw_text:
                raise HTTPException(status_code=400, detail="Il testo del materiale d'esame è vuoto.")

            eff_model = _resolve_exam_model(conn, payload.model)
            mid = new_id()
            ts = now_iso()
            status = "uploaded" if payload.auto_split else "ready"
            conn.execute(
                """INSERT INTO exam_materials
                   (id, course_id, title, exam_type, exam_date, duration_minutes, has_solution, source_type,
                    source_files_json, raw_text, extraction_status, extraction_error, model, created_at, updated_at)
                   VALUES (?,?,?,?,?,?,?,?,'[]',?,?,'',?,?,?)""",
                (
                    mid,
                    course_id,
                    title,
                    eff_type,
                    payload.exam_date.strip(),
                    payload.duration_minutes,
                    1 if payload.has_solution else 0,
                    src_type,
                    raw_text,
                    status,
                    eff_model,
                    ts,
                    ts,
                ),
            )
            if not payload.auto_split:
                conn.execute(
                    """INSERT INTO exam_bank_items
                       (id, course_id, material_id, item_type, order_index, title, prompt_md, solution_md,
                        figures_json, topics_json, lesson_ids_json, points, difficulty, created_at, updated_at)
                       VALUES (?,?,?,?,1,?,?,'','[]','[]','[]','','esame',?,?)""",
                    (
                        new_id(),
                        course_id,
                        mid,
                        "orale" if eff_type == "orale" else "scritto",
                        title,
                        raw_text,
                        ts,
                        ts,
                    ),
                )
            row = conn.execute("SELECT * FROM exam_materials WHERE id = ?", (mid,)).fetchone()
            return exam_service._material_row_to_dict(row)

    mat = await asyncio.to_thread(_prepare)
    sync_client.schedule_push()
    if payload.auto_split:
        exam_service.start_material_extraction(mat["id"])
    return {"ok": True, "material": mat}


@router.post("/api/courses/{course_id}/exam/materials/obsidian-bulk")
async def api_bulk_import_obsidian_exam_materials(course_id: str, payload: ExamObsidianBulkCreate):
    rel_paths = [str(p or "").strip() for p in payload.rel_paths if str(p or "").strip()]
    if not rel_paths:
        raise HTTPException(status_code=400, detail="Seleziona almeno una nota Obsidian da importare.")
    if len(rel_paths) > config.MAX_FILES_PER_UPLOAD:
        raise HTTPException(
            status_code=400,
            detail=f"Troppe note selezionate (massimo {config.MAX_FILES_PER_UPLOAD}).",
        )
    eff_type = payload.exam_type.strip().lower()
    if eff_type not in exam_service.VALID_EXAM_TYPES:
        eff_type = "scritto"

    def _create_all():
        created: list[dict[str, Any]] = []
        with get_db() as conn:
            _get_course_or_404(conn, course_id)
            raw_vault = get_setting(conn, "vault_path", config.DEFAULT_VAULT_PATH)
            vault_root = Path(raw_vault).expanduser().resolve()
            eff_model = _resolve_exam_model(conn, payload.model)
            ts = now_iso()
            status = "uploaded" if payload.auto_split else "ready"
            for rel in rel_paths:
                try:
                    note = obsidian.read_vault_note(vault_root, rel)
                except (FileNotFoundError, ValueError) as exc:
                    raise HTTPException(status_code=404, detail=f"{rel}: {exc}")
                body = (note.get("body") or "").strip()
                if not body:
                    continue
                note_title = str(note.get("title") or Path(rel).stem).strip()
                note_date = _guess_date_from_filename(Path(rel).name)
                mid = new_id()
                conn.execute(
                    """INSERT INTO exam_materials
                       (id, course_id, title, exam_type, exam_date, duration_minutes, has_solution, source_type,
                        source_files_json, raw_text, extraction_status, extraction_error, model, created_at, updated_at)
                       VALUES (?,?,?,?,?,?,?, 'obsidian_note', '[]', ?, ?, '', ?, ?, ?)""",
                    (
                        mid,
                        course_id,
                        note_title,
                        eff_type,
                        note_date,
                        payload.duration_minutes,
                        1 if payload.has_solution else 0,
                        body,
                        status,
                        eff_model,
                        ts,
                        ts,
                    ),
                )
                if not payload.auto_split:
                    conn.execute(
                        """INSERT INTO exam_bank_items
                           (id, course_id, material_id, item_type, order_index, title, prompt_md, solution_md,
                            figures_json, topics_json, lesson_ids_json, points, difficulty, created_at, updated_at)
                           VALUES (?,?,?,?,1,?,?,'','[]','[]','[]','','esame',?,?)""",
                        (
                            new_id(),
                            course_id,
                            mid,
                            "orale" if eff_type == "orale" else "scritto",
                            note_title,
                            body,
                            ts,
                            ts,
                        ),
                    )
                row = conn.execute("SELECT * FROM exam_materials WHERE id = ?", (mid,)).fetchone()
                created.append(exam_service._material_row_to_dict(row))
        if not created:
            raise HTTPException(status_code=400, detail="Tutte le note selezionate sono vuote.")
        return created

    created_mats = await asyncio.to_thread(_create_all)
    sync_client.schedule_push()
    if payload.auto_split:
        for cm in created_mats:
            exam_service.start_material_extraction(cm["id"])
    return {"ok": True, "materials": created_mats, "count": len(created_mats)}


@router.patch("/api/exam/materials/{material_id}")
def api_update_exam_material(material_id: str, payload: ExamMaterialUpdate):
    with get_db() as conn:
        row = conn.execute("SELECT * FROM exam_materials WHERE id = ?", (material_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Materiale non trovato")
        updates: dict[str, Any] = {}
        if payload.title is not None:
            t = payload.title.strip()
            if not t:
                raise HTTPException(status_code=400, detail="Il titolo non può essere vuoto.")
            updates["title"] = t
        if payload.exam_type is not None:
            et = payload.exam_type.strip().lower()
            updates["exam_type"] = et if et in exam_service.VALID_EXAM_TYPES else row["exam_type"]
        if payload.exam_date is not None:
            updates["exam_date"] = payload.exam_date.strip()
        if payload.duration_minutes is not None:
            updates["duration_minutes"] = int(payload.duration_minutes) if payload.duration_minutes > 0 else None
        if payload.has_solution is not None:
            updates["has_solution"] = 1 if payload.has_solution else 0
        if updates:
            set_sql = ", ".join(f"{k} = ?" for k in updates) + ", updated_at = ?"
            conn.execute(
                f"UPDATE exam_materials SET {set_sql} WHERE id = ?",
                (*updates.values(), now_iso(), material_id),
            )
        updated = exam_service._material_row_to_dict(
            conn.execute("SELECT * FROM exam_materials WHERE id = ?", (material_id,)).fetchone()
        )
    sync_client.schedule_push()
    return {"ok": True, "material": updated}


@router.get("/api/exam/materials/{material_id}")
def api_get_exam_material(material_id: str):
    with get_db() as conn:
        row = conn.execute("SELECT * FROM exam_materials WHERE id = ?", (material_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Materiale non trovato")
        mat = exam_service._material_row_to_dict(row)
        items = [
            exam_service._bank_item_row_to_dict(r)
            for r in conn.execute(
                "SELECT * FROM exam_bank_items WHERE material_id = ? ORDER BY order_index ASC, created_at ASC",
                (material_id,),
            ).fetchall()
        ]
    return {"material": mat, "items": items}


@router.post("/api/exam/materials/{material_id}/reextract")
async def api_reextract_exam_material(material_id: str):
    with get_db() as conn:
        row = conn.execute("SELECT * FROM exam_materials WHERE id = ?", (material_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Materiale non trovato")
        conn.execute(
            "UPDATE exam_materials SET extraction_status = 'uploaded', extraction_error = '', updated_at = ? WHERE id = ?",
            (now_iso(), material_id),
        )
    exam_service.start_material_extraction(material_id)
    return {"ok": True, "material_id": material_id}


@router.delete("/api/exam/materials/{material_id}")
def api_delete_exam_material(material_id: str):
    with get_db() as conn:
        row = conn.execute("SELECT id, course_id FROM exam_materials WHERE id = ?", (material_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Materiale non trovato")
        course_id = row["course_id"]
        record_deletion_cascade(conn, "exam_materials", material_id)
        conn.execute("DELETE FROM exam_materials WHERE id = ?", (material_id,))
    mat_dir = exam_service.exam_uploads_dir(course_id, material_id).resolve()
    u_root = config.UPLOADS_DIR.resolve()
    if mat_dir.is_relative_to(u_root) and mat_dir.is_dir():
        shutil.rmtree(mat_dir, ignore_errors=True)
    sync_client.schedule_push()
    return {"deleted": True}


async def _serve_small_or_file(target: Path, ctype: str):
    size = target.stat().st_size
    headers = {"X-Content-Type-Options": "nosniff"}
    if size <= 10 * 1024 * 1024:
        data = await asyncio.to_thread(target.read_bytes)
        return Response(content=data, media_type=ctype, headers=headers)
    return FileResponse(str(target), media_type=ctype, headers=headers)


@router.get("/api/exams/assets/{course_id}/{material_id}/{filename}")
async def api_get_exam_asset(course_id: str, material_id: str, filename: str):
    clean_name = Path(filename).name
    if not clean_name or clean_name != filename:
        raise HTTPException(status_code=400, detail="Nome file non valido")
    fig_dir = (exam_service.exam_uploads_dir(course_id, material_id) / "figures").resolve()
    target = (fig_dir / clean_name).resolve()
    if not target.is_relative_to(fig_dir) or not target.is_file():
        raise HTTPException(status_code=404, detail="Allegato esame non trovato")
    ctype = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
    return await _serve_small_or_file(target, ctype)


@router.get("/api/exams/session-assets/{course_id}/{session_id}/{filename}")
async def api_get_exam_session_asset(course_id: str, session_id: str, filename: str):
    clean_name = Path(filename).name
    if not clean_name or clean_name != filename:
        raise HTTPException(status_code=400, detail="Nome file non valido")
    s_dir = exam_service.exam_session_uploads_dir(course_id, session_id).resolve()
    target = (s_dir / clean_name).resolve()
    if not target.is_relative_to(s_dir) or not target.is_file():
        raise HTTPException(status_code=404, detail="Allegato sessione non trovato")
    ctype = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
    return await _serve_small_or_file(target, ctype)


@router.post("/api/courses/{course_id}/exam/items")
def api_create_exam_item(course_id: str, payload: ExamBankItemCreate):
    if not payload.title.strip() or not payload.prompt_md.strip():
        raise HTTPException(status_code=400, detail="Titolo e traccia sono obbligatori")
    itype = "orale" if payload.item_type == "orale" else "scritto"
    diff = payload.difficulty if payload.difficulty in exam_service.VALID_DIFFICULTIES else "esame"
    with get_db() as conn:
        _get_course_or_404(conn, course_id)
        valid_lids = {r["id"] for r in conn.execute("SELECT id FROM lessons WHERE course_id = ?", (course_id,)).fetchall()}
        lids = [str(x) for x in payload.lesson_ids if str(x) in valid_lids]
        iid = new_id()
        ts = now_iso()
        conn.execute(
            """INSERT INTO exam_bank_items
               (id, course_id, material_id, item_type, order_index, title, prompt_md, solution_md,
                figures_json, topics_json, lesson_ids_json, points, difficulty, created_at, updated_at)
               VALUES (?,?,?,?,0,?,?,?,'[]',?,?,?,?,?,?)""",
            (
                iid,
                course_id,
                payload.material_id,
                itype,
                payload.title.strip(),
                payload.prompt_md.strip(),
                payload.solution_md.strip(),
                json.dumps([t.strip() for t in payload.topics if t.strip()], ensure_ascii=False),
                json.dumps(lids, ensure_ascii=False),
                payload.points.strip(),
                diff,
                ts,
                ts,
            ),
        )
        row = conn.execute("SELECT * FROM exam_bank_items WHERE id = ?", (iid,)).fetchone()
        item = exam_service._bank_item_row_to_dict(row)
    sync_client.schedule_push()
    return {"item": item}


@router.patch("/api/exam/items/{item_id}")
def api_update_exam_item(item_id: str, payload: ExamBankItemUpdate):
    with get_db() as conn:
        row = conn.execute("SELECT * FROM exam_bank_items WHERE id = ?", (item_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Esercizio non trovato")
        cur = dict(row)
        itype = cur["item_type"]
        if payload.item_type is not None:
            itype = "orale" if payload.item_type == "orale" else "scritto"
        title = payload.title.strip() if payload.title is not None and payload.title.strip() else cur["title"]
        prompt_md = payload.prompt_md.strip() if payload.prompt_md is not None and payload.prompt_md.strip() else cur["prompt_md"]
        solution_md = payload.solution_md.strip() if payload.solution_md is not None else cur["solution_md"]
        points = payload.points.strip() if payload.points is not None else cur["points"]
        diff = payload.difficulty if payload.difficulty in exam_service.VALID_DIFFICULTIES else cur["difficulty"]
        topics_json = (
            json.dumps([t.strip() for t in payload.topics if t.strip()], ensure_ascii=False)
            if payload.topics is not None
            else cur["topics_json"]
        )
        if payload.lesson_ids is not None:
            valid_lids = {
                r["id"]
                for r in conn.execute("SELECT id FROM lessons WHERE course_id = ?", (cur["course_id"],)).fetchall()
            }
            lids = [str(x) for x in payload.lesson_ids if str(x) in valid_lids]
            lesson_ids_json = json.dumps(lids, ensure_ascii=False)
        else:
            lesson_ids_json = cur["lesson_ids_json"]

        conn.execute(
            """UPDATE exam_bank_items SET
               item_type=?, title=?, prompt_md=?, solution_md=?, points=?, difficulty=?,
               topics_json=?, lesson_ids_json=?, updated_at=?
               WHERE id=?""",
            (itype, title, prompt_md, solution_md, points, diff, topics_json, lesson_ids_json, now_iso(), item_id),
        )
        updated = exam_service._bank_item_row_to_dict(
            conn.execute("SELECT * FROM exam_bank_items WHERE id = ?", (item_id,)).fetchone()
        )
    sync_client.schedule_push()
    return {"item": updated}


@router.delete("/api/exam/items/{item_id}")
def api_delete_exam_item(item_id: str):
    with get_db() as conn:
        row = conn.execute("SELECT id FROM exam_bank_items WHERE id = ?", (item_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Esercizio non trovato")
        record_deletion(conn, "exam_bank_items", item_id)
        conn.execute("DELETE FROM exam_bank_items WHERE id = ?", (item_id,))
    sync_client.schedule_push()
    return {"deleted": True}


def _prepare_session_generation_sync(
    course_id: str,
    payload: ExamSessionGenerateRequest,
    *,
    exclude_session_id: str | None = None,
) -> dict[str, Any]:
    with get_db() as conn:
        course = _get_course_or_404(conn, course_id)
        all_lessons = _load_course_lessons(conn, course_id)
        allowed, excluded, lesson_map = exam_service.resolve_course_scope(
            all_lessons,
            scope_mode=payload.scope_mode,
            range_end_position=payload.range_end_position,
            manual_lesson_ids=payload.manual_lesson_ids,
        )
        if not allowed:
            raise HTTPException(
                status_code=400,
                detail="Nessuna lezione rientra nel perimetro selezionato. Seleziona 'Completate + In corso' o un altro perimetro.",
            )

        allowed_ids = {str(l["id"]) for l in allowed}
        exam_prof = exam_service.get_course_exam_profile(conn, course_id)
        profile_digest = exam_service.format_exam_profile_digest(exam_prof.get("profile"))

        src_ids = [str(x).strip() for x in payload.source_item_ids if str(x).strip()]
        if src_ids:
            placeholders = ",".join("?" for _ in src_ids)
            raw_items = conn.execute(
                f"SELECT * FROM exam_bank_items WHERE course_id = ? AND id IN ({placeholders})",
                (course_id, *src_ids),
            ).fetchall()
        else:
            want_type = "orale" if payload.mode in ("oral_interview", "oral_cards") else "scritto"
            raw_items = conn.execute(
                "SELECT * FROM exam_bank_items WHERE course_id = ? AND item_type = ? ORDER BY created_at DESC",
                (course_id, want_type),
            ).fetchall()
            if not raw_items:
                raw_items = conn.execute(
                    "SELECT * FROM exam_bank_items WHERE course_id = ? ORDER BY created_at DESC",
                    (course_id,),
                ).fetchall()

        all_bank = [
            exam_service._bank_item_row_to_dict(r, allowed_ids=allowed_ids, lesson_map=lesson_map)
            for r in raw_items
        ]
        ref_items = exam_service.select_reference_items(
            all_bank,
            has_explicit_ids=bool(src_ids),
            adapt_mixed=payload.adapt_mixed,
        )
        if src_ids:
            effective_ref_items = ref_items
        elif profile_digest.strip():
            effective_ref_items = ref_items[:4]
        else:
            effective_ref_items = ref_items[:8]

        instr_lids, prof_lids = exam_service.match_lessons_to_focus_text(
            allowed,
            instructions=payload.instructions,
            exam_profile=exam_prof.get("profile"),
        )
        priority_lids: list[str] = []
        seen_prio: set[str] = set()
        for lid in instr_lids:
            if lid in allowed_ids and lid not in seen_prio:
                seen_prio.add(lid)
                priority_lids.append(lid)
        for it in effective_ref_items:
            for lid in it.get("lesson_ids") or []:
                sl = str(lid)
                if sl in allowed_ids and sl not in seen_prio:
                    seen_prio.add(sl)
                    priority_lids.append(sl)
        for lid in prof_lids:
            if lid in allowed_ids and lid not in seen_prio:
                seen_prio.add(lid)
                priority_lids.append(lid)

        ctx_bundle = exam_service.build_course_context_bundle(
            conn,
            course,
            allowed,
            priority_lesson_ids=priority_lids,
            prioritize_weak=payload.prioritize_weak,
        )
        recent_sessions_text = exam_service.collect_recent_sessions_summary(
            conn,
            course_id,
            mode=payload.mode,
            exclude_session_id=exclude_session_id,
        )
        model = _resolve_exam_model(conn, payload.model)

    eff_strategy_prefs = exam_prompts.normalize_strategy_prefs(payload.strategy_prefs)
    eff_duration = payload.timer_minutes
    if eff_duration is None and payload.mode == "written_mock":
        eff_duration = exam_prof.get("default_written_duration_minutes")
    difficulty = payload.difficulty if payload.difficulty in exam_service.VALID_DIFFICULTIES else "esame"
    has_explicit_ids = bool(src_ids)

    gen_params_snapshot = {
        "mode": payload.mode,
        "title": payload.title,
        "scope_mode": payload.scope_mode,
        "range_end_position": payload.range_end_position,
        "manual_lesson_ids": list(payload.manual_lesson_ids),
        "source_item_ids": src_ids,
        "has_explicit_ids": has_explicit_ids,
        "use_verbatim": bool(payload.use_verbatim),
        "adapt_mixed": bool(payload.adapt_mixed),
        "prioritize_weak": bool(payload.prioritize_weak),
        "num_items": int(payload.num_items),
        "auto_num_items": bool(payload.auto_num_items),
        "difficulty": difficulty,
        "timer_minutes": eff_duration,
        "strategy_prefs": eff_strategy_prefs,
        "instructions": payload.instructions,
        "model": model,
        "fast_two_phase": bool(payload.fast_two_phase),
    }

    return {
        "course": course,
        "allowed": allowed,
        "excluded": excluded,
        "allowed_ids": allowed_ids,
        "allowed_id_list": [str(l["id"]) for l in allowed],
        "ref_items": effective_ref_items,
        "src_id_list": [it["id"] for it in effective_ref_items],
        "has_explicit_ids": has_explicit_ids,
        "ctx_bundle": ctx_bundle,
        "exam_prof": exam_prof,
        "profile_digest": profile_digest,
        "recent_sessions_text": recent_sessions_text,
        "model": model,
        "difficulty": difficulty,
        "eff_strategy_prefs": eff_strategy_prefs,
        "eff_duration": eff_duration,
        "gen_params_snapshot": gen_params_snapshot,
    }


@router.post("/api/courses/{course_id}/exam/sessions/generate")
async def api_generate_exam_session(course_id: str, payload: ExamSessionGenerateRequest):
    if payload.mode not in exam_service.VALID_SESSION_MODES:
        raise HTTPException(status_code=400, detail="Modalità sessione non valida.")

    prep = await asyncio.to_thread(_prepare_session_generation_sync, course_id, payload)
    course = prep["course"]
    excluded = prep["excluded"]
    allowed_ids = prep["allowed_ids"]
    allowed_id_list = prep["allowed_id_list"]
    ref_items = prep["ref_items"]
    src_id_list = prep["src_id_list"]
    has_explicit_ids = prep["has_explicit_ids"]
    ctx_bundle = prep["ctx_bundle"]
    profile_digest = prep["profile_digest"]
    recent_sessions_text = prep["recent_sessions_text"]
    model = prep["model"]
    difficulty = prep["difficulty"]
    eff_strategy_prefs = prep["eff_strategy_prefs"]
    eff_duration = prep["eff_duration"]
    gen_params_snapshot = prep["gen_params_snapshot"]

    sid = new_id()
    ts = now_iso()

    # Option 1: Verbatim mode (0 tokens) for written selected items
    if payload.use_verbatim and payload.source_item_ids and payload.mode in ("written_single", "written_mock"):
        exercises = []
        for it in ref_items:
            exercises.append(
                {
                    "title": it["title"],
                    "statement_md": it["prompt_md"],
                    "points": it.get("points") or "",
                    "estimated_minutes": None,
                    "difficulty": it.get("difficulty") or difficulty,
                    "lesson_ids": it.get("lesson_ids") or [],
                    "topics": it.get("topics") or [],
                    "hints": [],
                    "solution_md": it.get("solution_md") or "",
                    "solution_status": "ready" if (it.get("solution_md") or "").strip() else "pending",
                    "solution_error": "",
                    "strategy": it.get("strategy"),
                    "user_answer_md": "",
                    "answer_attachments": [],
                    "grading": None,
                    "self_rating": "",
                }
            )
        sess_title = payload.title.strip() or f"Tracce originali ({len(exercises)})"
        def _save_verbatim():
            with get_db() as conn:
                conn.execute(
                    """INSERT INTO exam_sessions
                       (id, course_id, mode, title, status, scope_mode, scope_lesson_ids_json,
                        source_item_ids_json, difficulty, adapt_mixed, prioritize_weak, timer_minutes,
                        strategy_prefs_json, exercises_json, evaluation_json, generation_error, generation_params_json, model, obsidian_rel_path, created_at, updated_at)
                       VALUES (?,?,?,?, 'in_corso', ?,?,?,?,?,?,?,?,?, NULL, '', ?, '', '', ?,?)""",
                    (
                        sid,
                        course_id,
                        payload.mode,
                        sess_title,
                        payload.scope_mode,
                        json.dumps(allowed_id_list),
                        json.dumps(src_id_list),
                        difficulty,
                        1 if payload.adapt_mixed else 0,
                        1 if payload.prioritize_weak else 0,
                        eff_duration,
                        json.dumps(eff_strategy_prefs),
                        json.dumps(exercises, ensure_ascii=False),
                        json.dumps(gen_params_snapshot, ensure_ascii=False),
                        ts,
                        ts,
                    ),
                )
                return exam_service.enrich_session_dict(
                    exam_service._session_row_to_dict(
                        conn.execute("SELECT * FROM exam_sessions WHERE id = ?", (sid,)).fetchone()
                    )
                )

        sess = await asyncio.to_thread(_save_verbatim)
        sync_client.schedule_push()
        return {"session": sess, "messages": [], "usage": {}}

    gen_kwargs: dict[str, Any] = {
        "sid": sid,
        "ts": ts,
        "course": course,
        "mode": payload.mode,
        "requested_title": payload.title,
        "scope_mode": payload.scope_mode,
        "allowed_id_list": allowed_id_list,
        "allowed_ids": allowed_ids,
        "excluded": excluded,
        "src_id_list": src_id_list,
        "has_explicit_ids": has_explicit_ids,
        "ref_items": ref_items,
        "ctx_bundle": ctx_bundle,
        "profile_digest": profile_digest,
        "model": model,
        "difficulty": difficulty,
        "adapt_mixed": payload.adapt_mixed,
        "prioritize_weak": payload.prioritize_weak,
        "eff_duration": eff_duration,
        "eff_strategy_prefs": eff_strategy_prefs,
        "num_items": payload.num_items,
        "auto_num_items": payload.auto_num_items,
        "instructions": payload.instructions,
        "recent_sessions_text": recent_sessions_text,
        "fast_two_phase": bool(payload.fast_two_phase),
        "gen_params_snapshot": gen_params_snapshot,
    }

    if payload.async_mode:
        pending_title = payload.title.strip() or exam_service.default_session_title(payload.mode, difficulty)

        def _insert_placeholder() -> dict[str, Any]:
            with get_db() as conn:
                conn.execute(
                    """INSERT INTO exam_sessions
                       (id, course_id, mode, title, status, scope_mode, scope_lesson_ids_json,
                        source_item_ids_json, difficulty, adapt_mixed, prioritize_weak, timer_minutes,
                        strategy_prefs_json, exercises_json, evaluation_json, generation_error, generation_params_json, model, obsidian_rel_path, created_at, updated_at)
                       VALUES (?,?,?,?, 'generating', ?,?,?,?,?,?,?,?,?, NULL, '', ?, ?, '', ?,?)""",
                    (
                        sid,
                        course_id,
                        payload.mode,
                        pending_title,
                        payload.scope_mode,
                        json.dumps(allowed_id_list),
                        json.dumps(src_id_list),
                        difficulty,
                        1 if payload.adapt_mixed else 0,
                        1 if payload.prioritize_weak else 0,
                        eff_duration if payload.mode != "oral_interview" else None,
                        json.dumps(eff_strategy_prefs),
                        "[]",
                        json.dumps(gen_params_snapshot, ensure_ascii=False),
                        model,
                        ts,
                        ts,
                    ),
                )
                return exam_service._session_row_to_dict(
                    conn.execute("SELECT * FROM exam_sessions WHERE id = ?", (sid,)).fetchone()
                )

        placeholder = await asyncio.to_thread(_insert_placeholder)
        exam_service.start_session_generation_task(**gen_kwargs)
        return {
            "session": exam_service.enrich_session_dict(placeholder),
            "messages": [],
            "usage": {},
            "async": True,
        }

    err_prefixes = {
        "written_single": "Errore generazione prova scritta",
        "written_mock": "Errore generazione prova scritta",
        "oral_cards": "Errore generazione schede orali",
        "oral_interview": "Errore avvio colloquio orale",
    }
    try:
        return await exam_service.execute_session_generation(persist_placeholder=False, **gen_kwargs)
    except Exception as exc:
        logger.exception("Errore generazione sessione esame (sync) %s", payload.mode)
        prefix = err_prefixes.get(payload.mode, "Errore generazione sessione")
        raise HTTPException(status_code=500, detail=f"{prefix}: {exc or type(exc).__name__}")


@router.post("/api/exam/sessions/{session_id}/retry")
async def api_retry_exam_session(session_id: str, payload: ExamSessionRetryRequest | None = None):
    body = payload or ExamSessionRetryRequest()

    def _load_failed() -> tuple[dict[str, Any], ExamSessionGenerateRequest]:
        with get_db() as conn:
            row = conn.execute("SELECT * FROM exam_sessions WHERE id = ?", (session_id,)).fetchone()
            if not row:
                raise HTTPException(status_code=404, detail="Sessione non trovata")
            sess = exam_service._session_row_to_dict(row)
            if sess.get("status") != "failed":
                raise HTTPException(status_code=400, detail="Puoi riprovare solo una sessione fallita.")
            saved = sess.get("generation_params") or {}
            scope_mode = saved.get("scope_mode") or sess.get("scope_mode") or "completed"
            manual_lids = list(saved.get("manual_lesson_ids") or [])
            if scope_mode == "manual" and not manual_lids:
                manual_lids = list(sess.get("scope_lesson_ids") or [])
            src_ids = list(saved.get("source_item_ids") or [])
            if not src_ids and saved.get("has_explicit_ids"):
                src_ids = list(sess.get("source_item_ids") or [])
            raw_num = saved.get("num_items")
            num_items = max(1, min(8, int(raw_num))) if raw_num is not None else 2
            req = ExamSessionGenerateRequest(
                mode=saved.get("mode") or sess.get("mode") or "written_single",
                title=saved.get("title") or "",
                scope_mode=scope_mode,
                range_end_position=saved.get("range_end_position"),
                manual_lesson_ids=manual_lids,
                source_item_ids=src_ids,
                use_verbatim=False,
                adapt_mixed=bool(saved.get("adapt_mixed", sess.get("adapt_mixed", True))),
                prioritize_weak=bool(saved.get("prioritize_weak", sess.get("prioritize_weak", True))),
                num_items=num_items,
                auto_num_items=bool(saved.get("auto_num_items", False)),
                difficulty=saved.get("difficulty") or sess.get("difficulty") or "esame",
                timer_minutes=saved.get("timer_minutes", sess.get("timer_minutes")),
                strategy_prefs=list(saved.get("strategy_prefs") or sess.get("strategy_prefs") or []),
                instructions=saved.get("instructions") or "",
                model=(body.model or "").strip() or saved.get("model") or sess.get("model") or "",
                async_mode=bool(body.async_mode),
                fast_two_phase=bool(saved.get("fast_two_phase", False))
                if body.fast_two_phase is None
                else bool(body.fast_two_phase),
            )
            return sess, req

    sess, req = await asyncio.to_thread(_load_failed)
    prep = await asyncio.to_thread(
        _prepare_session_generation_sync,
        sess["course_id"],
        req,
        exclude_session_id=session_id,
    )
    ts = now_iso()
    pending_title = req.title.strip() or exam_service.default_session_title(req.mode, prep["difficulty"])

    def _reset_placeholder() -> dict[str, Any]:
        with get_db() as conn:
            conn.execute(
                """UPDATE exam_sessions
                   SET title = ?, status = 'generating', generation_error = '', exercises_json = '[]',
                       model = ?, generation_params_json = ?, updated_at = ?
                   WHERE id = ?""",
                (
                    pending_title,
                    prep["model"],
                    json.dumps(prep["gen_params_snapshot"], ensure_ascii=False),
                    ts,
                    session_id,
                ),
            )
            return exam_service._session_row_to_dict(
                conn.execute("SELECT * FROM exam_sessions WHERE id = ?", (session_id,)).fetchone()
            )

    placeholder = await asyncio.to_thread(_reset_placeholder)
    gen_kwargs: dict[str, Any] = {
        "sid": session_id,
        "ts": ts,
        "course": prep["course"],
        "mode": req.mode,
        "requested_title": req.title,
        "scope_mode": req.scope_mode,
        "allowed_id_list": prep["allowed_id_list"],
        "allowed_ids": prep["allowed_ids"],
        "excluded": prep["excluded"],
        "src_id_list": prep["src_id_list"],
        "has_explicit_ids": prep["has_explicit_ids"],
        "ref_items": prep["ref_items"],
        "ctx_bundle": prep["ctx_bundle"],
        "profile_digest": prep["profile_digest"],
        "model": prep["model"],
        "difficulty": prep["difficulty"],
        "adapt_mixed": req.adapt_mixed,
        "prioritize_weak": req.prioritize_weak,
        "eff_duration": prep["eff_duration"],
        "eff_strategy_prefs": prep["eff_strategy_prefs"],
        "num_items": req.num_items,
        "auto_num_items": req.auto_num_items,
        "instructions": req.instructions,
        "recent_sessions_text": prep["recent_sessions_text"],
        "fast_two_phase": bool(req.fast_two_phase),
        "gen_params_snapshot": prep["gen_params_snapshot"],
    }

    if req.async_mode:
        exam_service.start_session_generation_task(**gen_kwargs)
        return {
            "session": exam_service.enrich_session_dict(placeholder),
            "messages": [],
            "usage": {},
            "async": True,
        }

    try:
        return await exam_service.execute_session_generation(persist_placeholder=True, **gen_kwargs)
    except Exception as exc:
        logger.exception("Errore retry sessione esame %s", session_id)
        raise HTTPException(status_code=500, detail=f"Errore retry generazione: {exc or type(exc).__name__}")


@router.post("/api/exam/sessions/{session_id}/exercises/{ex_idx}/solution")
async def api_generate_exam_exercise_solution(
    session_id: str,
    ex_idx: int,
    payload: ExamSolutionGenerateRequest | None = None,
):
    body = payload or ExamSolutionGenerateRequest()

    def _validate() -> tuple[dict[str, Any], str]:
        with get_db() as conn:
            row = conn.execute("SELECT * FROM exam_sessions WHERE id = ?", (session_id,)).fetchone()
            if not row:
                raise HTTPException(status_code=404, detail="Sessione non trovata")
            sess = exam_service._session_row_to_dict(row)
            if sess.get("status") in ("generating", "failed"):
                raise HTTPException(status_code=400, detail="Sessione non ancora pronta o fallita.")
            if sess.get("mode") not in ("written_single", "written_mock"):
                raise HTTPException(status_code=400, detail="Soluzione passo-passo disponibile solo per prove scritte.")
            exercises = sess.get("exercises") or []
            if ex_idx < 0 or ex_idx >= len(exercises):
                raise HTTPException(status_code=404, detail="Esercizio non trovato")
            eff_model = _resolve_exam_model(conn, body.model or sess.get("model") or "")
            return sess, eff_model

    sess, eff_model = await asyncio.to_thread(_validate)
    try:
        res = await exam_service.generate_session_solutions_bg(
            session_id,
            course_id=sess["course_id"],
            model=eff_model,
            strategy_prefs=sess.get("strategy_prefs"),
            target_indices=[ex_idx],
            priority=0,
        )
    except Exception as exc:
        logger.exception("Errore generazione soluzione sessione %s ex %s", session_id, ex_idx)
        raise HTTPException(status_code=500, detail=f"Errore generazione soluzione: {exc or type(exc).__name__}")

    latest_exs = res.get("exercises") or []
    updated_ex = latest_exs[ex_idx] if 0 <= ex_idx < len(latest_exs) else None
    return {"exercise": updated_ex, "usage": res.get("usage") or {}}


@router.post("/api/exam/sessions/{session_id}/cancel")
async def api_cancel_exam_session(session_id: str):
    return await exam_service.cancel_session_generation(session_id)


@router.get("/api/courses/{course_id}/exam/sessions")
def api_list_exam_sessions(course_id: str):
    with get_db() as conn:
        _get_course_or_404(conn, course_id)
        rows = conn.execute(
            "SELECT * FROM exam_sessions WHERE course_id = ? ORDER BY created_at DESC, id DESC",
            (course_id,),
        ).fetchall()
        sessions = []
        for r in rows:
            sd = exam_service.enrich_session_dict(exam_service._session_row_to_dict(r))
            sd["exercise_count"] = len(sd.get("exercises") or [])
            sessions.append(sd)
    return {"sessions": sessions}


@router.get("/api/exam/sessions/{session_id}")
def api_get_exam_session(session_id: str):
    with get_db() as conn:
        row = conn.execute("SELECT * FROM exam_sessions WHERE id = ?", (session_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Sessione d'esame non trovata")
        sess = exam_service.enrich_session_dict(exam_service._session_row_to_dict(row))
        msgs = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM exam_session_messages WHERE session_id = ? ORDER BY created_at ASC, id ASC",
                (session_id,),
            ).fetchall()
        ]
        for m in msgs:
            m["attachments"] = json.loads(m.pop("attachments_json", "[]") or "[]")
    return {"session": sess, "messages": msgs}


@router.delete("/api/exam/sessions/{session_id}")
async def api_delete_exam_session(session_id: str):
    await exam_service.cancel_session_solutions_task(session_id)
    task = exam_service._ACTIVE_GENERATION_TASKS.get(session_id)
    if task and not task.done():
        task.cancel()
        try:
            await asyncio.wait_for(asyncio.gather(task, return_exceptions=True), timeout=5.0)
        except asyncio.TimeoutError:
            pass

    def _delete():
        with get_db() as conn:
            row = conn.execute("SELECT id, course_id FROM exam_sessions WHERE id = ?", (session_id,)).fetchone()
            if not row:
                raise HTTPException(status_code=404, detail="Sessione non trovata")
            course_id = row["course_id"]
            record_deletion_cascade(conn, "exam_sessions", session_id)
            conn.execute("DELETE FROM exam_sessions WHERE id = ?", (session_id,))
        s_dir = exam_service.exam_session_uploads_dir(course_id, session_id).resolve()
        u_root = config.UPLOADS_DIR.resolve()
        if s_dir.is_relative_to(u_root) and s_dir.is_dir():
            shutil.rmtree(s_dir, ignore_errors=True)

    await asyncio.to_thread(_delete)
    sync_client.schedule_push()
    return {"deleted": True}


@router.patch("/api/exam/sessions/{session_id}/exercises/{ex_idx}")
def api_update_exam_exercise(session_id: str, ex_idx: int, payload: ExamExerciseDraftUpdate):
    with get_db() as conn:
        row = conn.execute("SELECT * FROM exam_sessions WHERE id = ?", (session_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Sessione non trovata")
        sess = exam_service._session_row_to_dict(row)
        if sess.get("status") in ("generating", "failed"):
            raise HTTPException(status_code=400, detail="Sessione non ancora pronta o fallita.")
        exercises = list(sess.get("exercises") or [])
        if ex_idx < 0 or ex_idx >= len(exercises):
            raise HTTPException(status_code=404, detail="Esercizio non trovato nella sessione")
        ex = dict(exercises[ex_idx])
        if payload.user_answer_md is not None:
            ex["user_answer_md"] = payload.user_answer_md
        if payload.self_rating is not None:
            ex["self_rating"] = payload.self_rating.strip()
        exercises[ex_idx] = ex
        new_status = sess["status"]
        if payload.status in ("in_corso", "completata"):
            new_status = payload.status
        conn.execute(
            "UPDATE exam_sessions SET exercises_json = ?, status = ?, updated_at = ? WHERE id = ?",
            (json.dumps(exercises, ensure_ascii=False), new_status, now_iso(), session_id),
        )
        updated = exam_service._session_row_to_dict(
            conn.execute("SELECT * FROM exam_sessions WHERE id = ?", (session_id,)).fetchone()
        )
    sync_client.schedule_push()
    return {"session": updated, "exercise": ex}


@router.post("/api/exam/sessions/{session_id}/exercises/{ex_idx}/grade", dependencies=[Depends(auth.require_upload_rate_limit)])
async def api_grade_exam_exercise(
    session_id: str,
    ex_idx: int,
    answer_text: str = Form(default=""),
    model: str = Form(default=""),
    files: list[UploadFile] = File(default=[]),
):
    def _load():
        with get_db() as conn:
            row = conn.execute("SELECT * FROM exam_sessions WHERE id = ?", (session_id,)).fetchone()
            if not row:
                raise HTTPException(status_code=404, detail="Sessione non trovata")
            sess = exam_service._session_row_to_dict(row)
            if sess.get("status") in ("generating", "failed"):
                raise HTTPException(status_code=400, detail="Sessione non ancora pronta o fallita.")
            exercises = list(sess.get("exercises") or [])
            if ex_idx < 0 or ex_idx >= len(exercises):
                raise HTTPException(status_code=404, detail="Esercizio non trovato")
            course = _get_course_or_404(conn, sess["course_id"])
            all_lessons = _load_course_lessons(conn, course["id"])
            scope_ids = set(sess.get("scope_lesson_ids") or [])
            allowed = [l for l in all_lessons if not scope_ids or str(l["id"]) in scope_ids]
            ctx = exam_service.build_course_context_bundle(conn, course, allowed, prioritize_weak=False)
            eff_model = _resolve_exam_model(conn, model)
            if files:
                # Prefer vision model if handwritten photos are uploaded and caller didn't override
                if not model.strip():
                    eff_model = get_setting(conn, "vision_model", eff_model) or eff_model
        return sess, exercises[ex_idx], course, ctx, eff_model

    sess, ex, course, ctx, eff_model = await asyncio.to_thread(_load)
    if not answer_text.strip() and not files:
        raise HTTPException(status_code=400, detail="Scrivi il tuo svolgimento o allega almeno una foto del foglio.")

    s_dir = exam_service.exam_session_uploads_dir(course["id"], session_id)
    saved_att_urls: list[str] = []
    prep_paths: list[dict[str, Any]] = []

    with tempfile.TemporaryDirectory(prefix="teo_grade_") as tmp_dir:
        prep_dir = Path(tmp_dir)
        for idx, up in enumerate(files[:10]):
            orig_name = Path(up.filename or f"svolgimento_{idx}.jpg").name
            ext = Path(orig_name).suffix.lower()
            if ext not in vision_pipeline.IMAGE_EXTENSIONS:
                raise HTTPException(status_code=400, detail=f"Allega immagini valide per la correzione: {orig_name}")
            await asyncio.to_thread(s_dir.mkdir, parents=True, exist_ok=True)
            fname = f"ans_{ex_idx}_{uuid.uuid4().hex[:8]}{ext}"
            raw_dest = s_dir / fname
            out_fh = await asyncio.to_thread(raw_dest.open, "wb")
            total = 0
            try:
                while True:
                    chunk = await up.read(UPLOAD_CHUNK_BYTES)
                    if not chunk:
                        break
                    total += len(chunk)
                    if total > 25 * 1024 * 1024:
                        raise HTTPException(status_code=413, detail="Immagine troppo grande (max 25 MB).")
                    await asyncio.to_thread(out_fh.write, chunk)
            finally:
                await asyncio.to_thread(out_fh.close)
                close_fn = getattr(up, "close", None)
                if callable(close_fn):
                    await close_fn()
            if total == 0:
                raw_dest.unlink(missing_ok=True)
                continue
            opt_path = prep_dir / f"ans_{idx:02d}.jpg"
            await asyncio.to_thread(image_optimizer.prepare_image_for_vision, raw_dest, opt_path)
            saved_att_urls.append(f"/api/exams/session-assets/{course['id']}/{session_id}/{fname}")
            prep_paths.append({"imageIndex": idx, "sourceName": orig_name, "path": str(opt_path)})

        prompt = exam_prompts.build_written_grading_prompt(
            course_name=course["name"],
            exercise=ex,
            answer_text=answer_text,
            image_entries=prep_paths,
            allowed_lessons_catalog=ctx["catalog"],
            course_notation=ctx["filtered_notation"],
        )
        try:
            grading, usage = await exam_service.call_structured_json(
                prompt=prompt,
                schema=exam_prompts.WRITTEN_GRADING_SCHEMA,
                model=eff_model,
                cwd=str(prep_dir) if prep_paths else None,
                add_dirs=[prep_dir] if prep_paths else None,
                purpose="esame_correzione",
                timeout=360.0,
                stall_timeout=180.0,
            )
        except Exception as exc:
            logger.exception("Errore correzione AI sessione %s ex %s", session_id, ex_idx)
            raise HTTPException(status_code=500, detail=f"Errore correzione AI: {exc or type(exc).__name__}")

    def _save_grading():
        with get_db() as conn:
            row = conn.execute("SELECT exercises_json FROM exam_sessions WHERE id = ?", (session_id,)).fetchone()
            exercises = json.loads(row["exercises_json"] or "[]")
            cur_ex = dict(exercises[ex_idx])
            cur_ex["user_answer_md"] = answer_text
            if saved_att_urls:
                cur_ex["answer_attachments"] = list(cur_ex.get("answer_attachments") or []) + saved_att_urls
            cur_ex["grading"] = grading
            exercises[ex_idx] = cur_ex
            conn.execute(
                "UPDATE exam_sessions SET exercises_json = ?, updated_at = ? WHERE id = ?",
                (json.dumps(exercises, ensure_ascii=False), now_iso(), session_id),
            )
            return cur_ex

    updated_ex = await asyncio.to_thread(_save_grading)
    sync_client.schedule_push()
    return {"grading": grading, "exercise": updated_ex, "usage": usage}


@router.post("/api/exam/sessions/{session_id}/exercises/{ex_idx}/ask")
async def api_ask_exam_exercise(session_id: str, ex_idx: int, payload: ExamAskRequest):
    q = payload.question.strip()
    if not q:
        raise HTTPException(status_code=400, detail="Scrivi una domanda sull'esercizio")

    def _prepare():
        with get_db() as conn:
            row = conn.execute("SELECT * FROM exam_sessions WHERE id = ?", (session_id,)).fetchone()
            if not row:
                raise HTTPException(status_code=404, detail="Sessione non trovata")
            sess = exam_service._session_row_to_dict(row)
            if sess.get("status") in ("generating", "failed"):
                raise HTTPException(status_code=400, detail="Sessione non ancora pronta o fallita.")
            exercises = sess.get("exercises") or []
            if ex_idx < 0 or ex_idx >= len(exercises):
                raise HTTPException(status_code=404, detail="Esercizio non trovato")
            course = _get_course_or_404(conn, sess["course_id"])
            all_lessons = _load_course_lessons(conn, course["id"])
            scope_ids = set(sess.get("scope_lesson_ids") or [])
            allowed = [l for l in all_lessons if not scope_ids or str(l["id"]) in scope_ids]
            ctx = exam_service.build_course_context_bundle(conn, course, allowed, prioritize_weak=False)
            history = [
                dict(r)
                for r in conn.execute(
                    "SELECT role, content FROM exam_session_messages WHERE session_id = ? AND exercise_index = ? ORDER BY created_at ASC, id ASC",
                    (session_id, ex_idx),
                ).fetchall()
            ]
            model = _resolve_exam_model(conn, payload.model)
            uid = new_id()
            conn.execute(
                "INSERT INTO exam_session_messages (id, session_id, exercise_index, role, content, attachments_json, model, tokens, created_at) "
                "VALUES (?, ?, ?, 'user', ?, '[]', ?, 0, ?)",
                (uid, session_id, ex_idx, q, model, now_iso()),
            )
        return sess, exercises[ex_idx], course, ctx, history, model, uid

    sess, ex, course, ctx, history, model, uid = await asyncio.to_thread(_prepare)
    prompt = exam_prompts.build_written_qa_prompt(
        course_name=course["name"],
        exercise=ex,
        allowed_lessons_context=ctx["allowed_context"],
        course_notation=ctx["filtered_notation"],
        qa_history=history,
        user_question=q,
    )

    def _save_reply(reply: str, tokens: int) -> str:
        with get_db() as conn:
            aid = new_id()
            conn.execute(
                "INSERT INTO exam_session_messages (id, session_id, exercise_index, role, content, attachments_json, model, tokens, created_at) "
                "VALUES (?, ?, ?, 'assistant', ?, '[]', ?, ?, ?)",
                (aid, session_id, ex_idx, reply, model, tokens, now_iso()),
            )
            return aid

    async def event_stream():
        yield _sse({"type": "user_saved", "user_message_id": uid})
        try:
            async for ev in agy_client.stream_prompt(prompt, model=model, purpose="esame_scritto_qa"):
                if ev["type"] in ("progress", "heartbeat"):
                    yield _sse(ev)
                elif ev["type"] == "delta":
                    yield _sse({"type": "delta", "text": ev["text"]})
                elif ev["type"] == "error":
                    yield _sse({"type": "error", "message": ev["message"]})
                    return
                elif ev["type"] == "done":
                    reply = (ev.get("response") or "").strip()
                    usage = ev.get("usage") or {}
                    tok = int(usage.get("total_tokens") or 0)
                    aid = await asyncio.to_thread(_save_reply, reply, tok)
                    sync_client.schedule_push()
                    yield _sse({"type": "done", "assistant_message_id": aid, "content": reply, "usage": usage})
        except Exception as exc:
            yield _sse({"type": "error", "message": str(exc)})

    return _sse_response(event_stream())


@router.post("/api/exam/sessions/{session_id}/oral/turn", dependencies=[Depends(auth.require_upload_rate_limit)])
async def api_oral_interview_turn(
    session_id: str,
    message: str = Form(default=""),
    model: str = Form(default=""),
    files: list[UploadFile] = File(default=[]),
):
    user_msg = message.strip()
    if not user_msg and not files:
        raise HTTPException(status_code=400, detail="Scrivi una risposta o allega una foto dello schema/dimostrazione.")

    def _prepare():
        with get_db() as conn:
            row = conn.execute("SELECT * FROM exam_sessions WHERE id = ?", (session_id,)).fetchone()
            if not row:
                raise HTTPException(status_code=404, detail="Sessione non trovata")
            sess = exam_service._session_row_to_dict(row)
            if sess.get("status") in ("generating", "failed"):
                raise HTTPException(status_code=400, detail="Sessione non ancora pronta o fallita.")
            course = _get_course_or_404(conn, sess["course_id"])
            all_lessons = _load_course_lessons(conn, course["id"])
            scope_ids = set(sess.get("scope_lesson_ids") or [])
            allowed, excluded, lesson_map = exam_service.resolve_course_scope(
                all_lessons,
                scope_mode="manual" if scope_ids else sess.get("scope_mode", "completed"),
                manual_lesson_ids=list(scope_ids),
            )
            src_ids = sess.get("source_item_ids") or []
            user_selected_items = bool((sess.get("generation_params") or {}).get("has_explicit_ids", False))
            ref_items = []
            if src_ids:
                placeholders = ",".join("?" for _ in src_ids)
                ref_items = [
                    exam_service._bank_item_row_to_dict(r, allowed_ids=set(scope_ids) if scope_ids else None, lesson_map=lesson_map)
                    for r in conn.execute(
                        f"SELECT * FROM exam_bank_items WHERE id IN ({placeholders})",
                        tuple(src_ids),
                    ).fetchall()
                ]
                if not user_selected_items:
                    ref_items = ref_items[:4]
            exam_prof = exam_service.get_course_exam_profile(conn, course["id"])
            profile_digest = exam_service.format_exam_profile_digest(exam_prof.get("profile"))
            ctx = exam_service.build_course_context_bundle(
                conn, course, allowed, prioritize_weak=bool(sess.get("prioritize_weak", True))
            )
            history = [
                dict(r)
                for r in conn.execute(
                    "SELECT role, content FROM exam_session_messages WHERE session_id = ? ORDER BY created_at ASC, id ASC",
                    (session_id,),
                ).fetchall()
            ]
            eff_model = _resolve_exam_model(conn, model or sess.get("model") or "")
            if files and not model.strip():
                eff_model = get_setting(conn, "vision_model", eff_model) or eff_model
        return sess, course, excluded, ref_items, ctx, history, eff_model, profile_digest, user_selected_items

    sess, course, excluded, ref_items, ctx, history, eff_model, profile_digest, user_selected_items = await asyncio.to_thread(_prepare)

    s_dir = exam_service.exam_session_uploads_dir(course["id"], session_id)
    att_urls: list[str] = []
    prep_dir_obj = tempfile.TemporaryDirectory(prefix="teo_oral_") if files else None
    prep_paths: list[dict[str, Any]] = []

    try:
        if files and prep_dir_obj is not None:
            prep_dir = Path(prep_dir_obj.name)
            for idx, up in enumerate(files[:8]):
                orig_name = Path(up.filename or f"orale_{idx}.jpg").name
                ext = Path(orig_name).suffix.lower()
                if ext not in vision_pipeline.IMAGE_EXTENSIONS:
                    raise HTTPException(status_code=400, detail=f"Allega immagini valide: {orig_name}")
                await asyncio.to_thread(s_dir.mkdir, parents=True, exist_ok=True)
                fname = f"oral_{uuid.uuid4().hex[:8]}{ext}"
                raw_dest = s_dir / fname
                out_fh = await asyncio.to_thread(raw_dest.open, "wb")
                total = 0
                try:
                    while True:
                        chunk = await up.read(UPLOAD_CHUNK_BYTES)
                        if not chunk:
                            break
                        total += len(chunk)
                        if total > 25 * 1024 * 1024:
                            raise HTTPException(status_code=413, detail="Immagine troppo grande (max 25 MB).")
                        await asyncio.to_thread(out_fh.write, chunk)
                finally:
                    await asyncio.to_thread(out_fh.close)
                    close_fn = getattr(up, "close", None)
                    if callable(close_fn):
                        await close_fn()
                if total == 0:
                    raw_dest.unlink(missing_ok=True)
                    continue
                opt_path = prep_dir / f"oral_{idx:02d}.jpg"
                await asyncio.to_thread(image_optimizer.prepare_image_for_vision, raw_dest, opt_path)
                att_urls.append(f"/api/exams/session-assets/{course['id']}/{session_id}/{fname}")
                prep_paths.append({"imageIndex": idx, "sourceName": orig_name, "path": str(opt_path)})

        saved_user_content = user_msg or "(Svolgimento allegato come immagine)"
        def _save_user():
            with get_db() as conn:
                uid = new_id()
                ts = now_iso()
                conn.execute(
                    "INSERT INTO exam_session_messages (id, session_id, exercise_index, role, content, attachments_json, model, tokens, created_at) "
                    "VALUES (?, ?, NULL, 'user', ?, ?, ?, 0, ?)",
                    (uid, session_id, saved_user_content, json.dumps(att_urls), eff_model, ts),
                )
                conn.execute("UPDATE exam_sessions SET updated_at = ? WHERE id = ?", (ts, session_id))
                return uid

        uid = await asyncio.to_thread(_save_user)
        prompt = exam_prompts.build_oral_interview_turn_prompt(
            course_name=course["name"],
            difficulty=sess.get("difficulty") or "esame",
            allowed_lessons_context=ctx["allowed_context"],
            excluded_lessons=excluded,
            course_notation=ctx["filtered_notation"],
            weak_signals_text=ctx["weak_text"],
            reference_items=ref_items,
            adapt_mixed=bool(sess.get("adapt_mixed", True)),
            history=history,
            current_user_message=saved_user_content,
            image_entries=prep_paths,
            exam_profile_text=profile_digest,
            user_selected_items=user_selected_items,
        )
    except Exception:
        if prep_dir_obj is not None:
            prep_dir_obj.cleanup()
        raise

    def _save_assistant(reply: str, tok: int) -> str:
        with get_db() as conn:
            aid = new_id()
            ts = now_iso()
            conn.execute(
                "INSERT INTO exam_session_messages (id, session_id, exercise_index, role, content, attachments_json, model, tokens, created_at) "
                "VALUES (?, ?, NULL, 'assistant', ?, '[]', ?, ?, ?)",
                (aid, session_id, reply, eff_model, tok, ts),
            )
            conn.execute("UPDATE exam_sessions SET updated_at = ? WHERE id = ?", (ts, session_id))
            return aid

    async def event_stream():
        try:
            yield _sse({"type": "user_saved", "user_message_id": uid, "attachments": att_urls})
            add_dirs = [Path(prep_dir_obj.name)] if (prep_dir_obj and prep_paths) else None
            cwd = prep_dir_obj.name if (prep_dir_obj and prep_paths) else None
            async for ev in agy_client.stream_prompt(
                prompt, model=eff_model, cwd=cwd, add_dirs=add_dirs, purpose="esame_orale_colloquio"
            ):
                if ev["type"] in ("progress", "heartbeat"):
                    yield _sse(ev)
                elif ev["type"] == "delta":
                    yield _sse({"type": "delta", "text": ev["text"]})
                elif ev["type"] == "error":
                    yield _sse({"type": "error", "message": ev["message"]})
                    return
                elif ev["type"] == "done":
                    reply = (ev.get("response") or "").strip()
                    usage = ev.get("usage") or {}
                    tok = int(usage.get("total_tokens") or 0)
                    aid = await asyncio.to_thread(_save_assistant, reply, tok)
                    sync_client.schedule_push()
                    yield _sse({"type": "done", "assistant_message_id": aid, "content": reply, "usage": usage})
        except Exception as exc:
            yield _sse({"type": "error", "message": str(exc)})
        finally:
            if prep_dir_obj is not None:
                prep_dir_obj.cleanup()

    return _sse_response(event_stream())


@router.post("/api/exam/sessions/{session_id}/oral/evaluate")
async def api_evaluate_oral_interview(session_id: str, payload: ExamOralEvaluateRequest | None = None):
    body = payload or ExamOralEvaluateRequest()

    def _prepare():
        with get_db() as conn:
            row = conn.execute("SELECT * FROM exam_sessions WHERE id = ?", (session_id,)).fetchone()
            if not row:
                raise HTTPException(status_code=404, detail="Sessione non trovata")
            sess = exam_service._session_row_to_dict(row)
            if sess.get("status") in ("generating", "failed"):
                raise HTTPException(status_code=400, detail="Sessione non ancora pronta o fallita.")
            course = _get_course_or_404(conn, sess["course_id"])
            all_lessons = _load_course_lessons(conn, course["id"])
            scope_ids = set(sess.get("scope_lesson_ids") or [])
            allowed = [l for l in all_lessons if not scope_ids or str(l["id"]) in scope_ids]
            ctx = exam_service.build_course_context_bundle(conn, course, allowed, prioritize_weak=False)
            history = [
                dict(r)
                for r in conn.execute(
                    "SELECT role, content FROM exam_session_messages WHERE session_id = ? ORDER BY created_at ASC, id ASC",
                    (session_id,),
                ).fetchall()
            ]
            if not history:
                raise HTTPException(status_code=400, detail="Il colloquio è vuoto.")
            model = _resolve_exam_model(conn, body.model or sess.get("model") or "")
        return sess, course, ctx, history, model

    sess, course, ctx, history, model = await asyncio.to_thread(_prepare)
    prompt = exam_prompts.build_oral_evaluation_prompt(
        course_name=course["name"],
        allowed_lessons_catalog=ctx["catalog"],
        history=history,
        course_notation=ctx["filtered_notation"],
    )
    try:
        evaluation, usage = await exam_service.call_structured_json(
            prompt=prompt,
            schema=exam_prompts.ORAL_EVALUATION_SCHEMA,
            model=model,
            purpose="esame_orale_valuta",
            timeout=360.0,
            stall_timeout=180.0,
        )
    except Exception as exc:
        logger.exception("Errore valutazione orale sessione %s", session_id)
        raise HTTPException(status_code=500, detail=f"Errore valutazione orale: {exc or type(exc).__name__}")

    def _save():
        with get_db() as conn:
            conn.execute(
                "UPDATE exam_sessions SET evaluation_json = ?, status = 'completata', updated_at = ? WHERE id = ?",
                (json.dumps(evaluation, ensure_ascii=False), now_iso(), session_id),
            )
            return exam_service._session_row_to_dict(
                conn.execute("SELECT * FROM exam_sessions WHERE id = ?", (session_id,)).fetchone()
            )

    updated = await asyncio.to_thread(_save)
    sync_client.schedule_push()
    return {"evaluation": evaluation, "session": updated, "usage": usage}


@router.post("/api/exam/sessions/{session_id}/send-doubt")
def api_exam_send_doubt(session_id: str, payload: ExamSendDoubtRequest):
    if not payload.topic.strip() or not payload.detail.strip():
        raise HTTPException(status_code=400, detail="Argomento e dettaglio sono obbligatori.")
    with get_db() as conn:
        srow = conn.execute("SELECT course_id FROM exam_sessions WHERE id = ?", (session_id,)).fetchone()
        if not srow:
            raise HTTPException(status_code=404, detail="Sessione non trovata")
        lrow = conn.execute(
            "SELECT id, course_id FROM lessons WHERE id = ? AND course_id = ?",
            (payload.lesson_id, srow["course_id"]),
        ).fetchone()
        if not lrow:
            raise HTTPException(status_code=404, detail="Lezione non trovata in questo corso")
        did = new_id()
        ts = now_iso()
        conn.execute(
            "INSERT INTO lesson_doubts (id, lesson_id, topic, detail, source, integrated, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, 'exam', 0, ?, ?)",
            (did, payload.lesson_id, payload.topic.strip()[:160], payload.detail.strip()[:2000], ts, ts),
        )
        doubt = dict(conn.execute("SELECT * FROM lesson_doubts WHERE id = ?", (did,)).fetchone())
    sync_client.schedule_push()
    return {"ok": True, "doubt": doubt}


@router.post("/api/exam/sessions/{session_id}/export-obsidian")
def api_export_exam_session_obsidian(session_id: str):
    with get_db() as conn:
        try:
            res = exam_service.export_session_to_obsidian(conn, session_id)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc))
        except (FileNotFoundError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=str(exc))
    sync_client.schedule_push()
    return res


@router.put("/api/courses/{course_id}/exam/profile/settings")
def api_update_exam_profile_settings(course_id: str, payload: ExamProfileSettingsUpdate):
    clean_prefs = exam_prompts.normalize_strategy_prefs(payload.default_strategy_prefs)
    dur = (
        int(payload.default_written_duration_minutes)
        if payload.default_written_duration_minutes and payload.default_written_duration_minutes > 0
        else None
    )
    with get_db() as conn:
        _get_course_or_404(conn, course_id)
        ep = exam_service.upsert_course_exam_profile(
            conn,
            course_id,
            default_written_duration_minutes=dur,
            default_strategy_prefs_json=json.dumps(clean_prefs),
            default_strategy_notes=(payload.default_strategy_notes or "").strip()[:1500],
        )
    sync_client.schedule_push()
    return {"ok": True, "exam_profile": ep}


@router.post("/api/courses/{course_id}/exam/profile/analyze")
async def api_analyze_exam_profile(course_id: str, payload: ExamProfileAnalyzeRequest | None = None):
    body = payload or ExamProfileAnalyzeRequest()

    def _prepare():
        with get_db() as conn:
            course = _get_course_or_404(conn, course_id)
            all_lessons = _load_course_lessons(conn, course_id)
            lesson_map = {str(l["id"]): l for l in all_lessons}
            lessons_catalog = [
                {
                    "id": l["id"],
                    "position": l.get("position"),
                    "number_prefix": l.get("number_prefix") or "",
                    "title": l.get("title") or "",
                    "status": l.get("status") or "da_fare",
                    "outline": "",
                }
                for l in all_lessons
            ]
            materials = [
                exam_service._material_row_to_dict(r)
                for r in conn.execute(
                    "SELECT * FROM exam_materials WHERE course_id = ? AND extraction_status = 'ready' ORDER BY created_at ASC",
                    (course_id,),
                ).fetchall()
            ]
            items = [
                exam_service._bank_item_row_to_dict(r)
                for r in conn.execute(
                    "SELECT * FROM exam_bank_items WHERE course_id = ? ORDER BY created_at ASC, order_index ASC",
                    (course_id,),
                ).fetchall()
            ]
            if not items:
                raise HTTPException(
                    status_code=400,
                    detail="Carica ed estrai almeno un esame o esercizio nell'Archivio prima di analizzare il profilo.",
                )
            known_durs = [
                int(m["duration_minutes"])
                for m in materials
                if m.get("duration_minutes") and int(m["duration_minutes"]) > 0
            ]
            digest = exam_service.build_all_exams_digest_for_profile(materials, items, lesson_map)
            model = _resolve_exam_model(conn, body.model)
            cur_ep = exam_service.get_course_exam_profile(conn, course_id)
        return course, lesson_map, lessons_catalog, materials, items, known_durs, digest, model, cur_ep

    course, lesson_map, lessons_catalog, materials, items, known_durs, digest, model, cur_ep = await asyncio.to_thread(_prepare)

    prompt = exam_prompts.build_exam_profile_prompt(
        course_name=course["name"],
        materials_count=len(materials),
        items_count=len(items),
        all_exams_digest=digest,
        lessons_catalog=lessons_catalog,
        course_notation=course.get("notation_md") or "",
        known_durations=known_durs,
    )
    try:
        profile_obj, usage = await exam_service.call_structured_json(
            prompt=prompt,
            schema=exam_prompts.EXAM_PROFILE_SCHEMA,
            model=model,
            purpose="esame_profilo",
            timeout=480.0,
            stall_timeout=240.0,
        )
    except Exception as exc:
        logger.exception("Errore analisi profilo esame corso %s", course_id)
        raise HTTPException(status_code=500, detail=f"Errore analisi profilo esame: {exc or type(exc).__name__}")

    if not isinstance(profile_obj, dict):
        raise HTTPException(status_code=500, detail="Risposta profilo esame non valida.")

    # Filter lesson_ids against real course lessons
    for arch in profile_obj.get("recurring_archetypes") or []:
        if isinstance(arch, dict):
            arch["lesson_ids"] = [str(x) for x in (arch.get("lesson_ids") or []) if str(x) in lesson_map]
    for tw in profile_obj.get("topic_weights") or []:
        if isinstance(tw, dict):
            tw["lesson_ids"] = [str(x) for x in (tw.get("lesson_ids") or []) if str(x) in lesson_map]

    def _save():
        ts = now_iso()
        fields: dict[str, Any] = {
            "profile_json": json.dumps(profile_obj, ensure_ascii=False),
            "profile_updated_at": ts,
            "analyzed_material_count": len(materials),
            "analyzed_item_count": len(items),
        }
        typ_dur = int(profile_obj.get("typical_duration_minutes") or 0)
        if cur_ep.get("default_written_duration_minutes") is None and typ_dur > 0:
            fields["default_written_duration_minutes"] = min(typ_dur, 600)
        with get_db() as conn:
            return exam_service.upsert_course_exam_profile(conn, course_id, **fields)

    updated = await asyncio.to_thread(_save)
    sync_client.schedule_push()
    return {"ok": True, "exam_profile": updated, "usage": usage}


@router.post("/api/courses/{course_id}/exam/playbook/generate")
async def api_generate_exam_playbook(course_id: str, payload: ExamPlaybookGenerateRequest):
    def _prepare():
        with get_db() as conn:
            course = _get_course_or_404(conn, course_id)
            all_lessons = _load_course_lessons(conn, course_id)
            allowed, excluded, lesson_map = exam_service.resolve_course_scope(
                all_lessons,
                scope_mode=payload.scope_mode,
                range_end_position=payload.range_end_position,
                manual_lesson_ids=payload.manual_lesson_ids,
            )
            if not allowed:
                raise HTTPException(
                    status_code=400,
                    detail="Nessuna lezione rientra nel perimetro selezionato.",
                )
            allowed_ids = {str(l["id"]) for l in allowed}
            ep = exam_service.get_course_exam_profile(conn, course_id)
            # Prioritize lessons referenced by the exam profile and past exam items
            lid_freq: dict[str, int] = {}
            prof_obj = ep.get("profile") if isinstance(ep.get("profile"), dict) else {}
            for arch in prof_obj.get("recurring_archetypes") or []:
                if isinstance(arch, dict):
                    for lid in arch.get("lesson_ids") or []:
                        sid_l = str(lid)
                        if sid_l in allowed_ids:
                            lid_freq[sid_l] = lid_freq.get(sid_l, 0) + 3
            for tw in prof_obj.get("topic_weights") or []:
                if isinstance(tw, dict):
                    for lid in tw.get("lesson_ids") or []:
                        sid_l = str(lid)
                        if sid_l in allowed_ids:
                            lid_freq[sid_l] = lid_freq.get(sid_l, 0) + 2
            for row_it in conn.execute(
                "SELECT lesson_ids_json FROM exam_bank_items WHERE course_id = ?", (course_id,)
            ).fetchall():
                for lid in json.loads(row_it["lesson_ids_json"] or "[]"):
                    sid_l = str(lid)
                    if sid_l in allowed_ids:
                        lid_freq[sid_l] = lid_freq.get(sid_l, 0) + 1
            priority_lids = [
                lid for lid, _ in sorted(lid_freq.items(), key=lambda kv: (-kv[1], kv[0]))
            ]
            ctx = exam_service.build_course_context_bundle(
                conn,
                course,
                allowed,
                priority_lesson_ids=priority_lids,
                prioritize_weak=True,
            )
            model = _resolve_exam_model(conn, payload.model)
        return course, allowed_ids, excluded, ctx, ep, model

    course, allowed_ids, excluded, ctx, ep, model = await asyncio.to_thread(_prepare)
    eff_dur = payload.duration_minutes or ep.get("default_written_duration_minutes") or ep.get("suggested_duration_minutes")
    eff_prefs = exam_prompts.normalize_strategy_prefs(
        payload.strategy_prefs if payload.strategy_prefs else ep.get("default_strategy_prefs")
    )
    eff_notes = payload.custom_notes.strip() or (ep.get("default_strategy_notes") or "").strip()

    prompt = exam_prompts.build_exam_playbook_prompt(
        course_name=course["name"],
        allowed_lessons_context=ctx["allowed_context"],
        excluded_lessons=excluded,
        course_notation=ctx["filtered_notation"],
        exam_profile_text=exam_service.format_exam_profile_digest(ep.get("profile")),
        weak_signals_text=ctx["weak_text"],
        target_duration_minutes=eff_dur,
        strategy_prefs=eff_prefs,
        custom_notes=eff_notes,
    )
    try:
        playbook, usage = await exam_service.call_structured_json(
            prompt=prompt,
            schema=exam_prompts.EXAM_PLAYBOOK_SCHEMA,
            model=model,
            purpose="esame_strategia_corso",
            timeout=480.0,
            stall_timeout=240.0,
        )
    except Exception as exc:
        logger.exception("Errore generazione Playbook corso %s", course_id)
        raise HTTPException(status_code=500, detail=f"Errore generazione Playbook: {exc or type(exc).__name__}")

    if not isinstance(playbook, dict):
        raise HTTPException(status_code=500, detail="Playbook generato non valido.")

    for st in playbook.get("archetype_strategies") or []:
        if isinstance(st, dict):
            st["lesson_ids"] = [str(x) for x in (st.get("lesson_ids") or []) if str(x) in allowed_ids]
    playbook["meta"] = {
        "scope_mode": payload.scope_mode,
        "duration_minutes": eff_dur,
        "strategy_prefs": eff_prefs,
        "custom_notes": eff_notes,
    }

    def _save():
        ts = now_iso()
        with get_db() as conn:
            prev_container = exam_service._load_playbook_container(conn, course_id)
            if isinstance(prev_container, dict) and prev_container.get("cheatsheet"):
                playbook["cheatsheet"] = prev_container["cheatsheet"]
            return exam_service.upsert_course_exam_profile(
                conn,
                course_id,
                playbook_json=json.dumps(playbook, ensure_ascii=False),
                playbook_updated_at=ts,
            )

    updated = await asyncio.to_thread(_save)
    sync_client.schedule_push()
    return {"ok": True, "playbook": playbook, "exam_profile": updated, "usage": usage}


@router.post("/api/courses/{course_id}/exam/playbook/export-obsidian")
def api_export_exam_playbook_obsidian(course_id: str):
    with get_db() as conn:
        try:
            res = exam_service.export_profile_playbook_to_obsidian(conn, course_id)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc))
        except (FileNotFoundError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=str(exc))
    sync_client.schedule_push()
    return res


@router.post("/api/courses/{course_id}/exam/cheatsheet/generate")
async def api_generate_exam_cheatsheet(course_id: str, payload: ExamCheatsheetGenerateRequest):
    eff_scope_mode = "all" if (payload.include_uncompleted or payload.scope_mode == "all") else payload.scope_mode
    full_course = eff_scope_mode == "all"

    def _prepare():
        with get_db() as conn:
            course = _get_course_or_404(conn, course_id)
            all_lessons = _load_course_lessons(conn, course_id)
            allowed, excluded, _ = exam_service.resolve_course_scope(
                all_lessons,
                scope_mode=eff_scope_mode,
                range_end_position=payload.range_end_position,
                manual_lesson_ids=payload.manual_lesson_ids,
            )
            if not allowed:
                raise HTTPException(status_code=400, detail="Nessuna lezione nel perimetro selezionato.")
            allowed_ids = {str(l["id"]) for l in allowed}
            ep = exam_service.get_course_exam_profile(conn, course_id)
            ctx = exam_service.build_cheatsheet_context_digest(
                conn, course, allowed, full_course=full_course
            )
            excluded_titles = [
                f"{(l.get('number_prefix') or '').strip()} {l['title']}".strip()
                for l in excluded
            ]
            model = _resolve_exam_model(conn, payload.model)
            return course, allowed_ids, len(all_lessons), excluded_titles, ctx, ep, model

    course, allowed_ids, total_count, excluded_titles, ctx, ep, model = await asyncio.to_thread(_prepare)
    eff_dur = payload.duration_minutes or ep.get("default_written_duration_minutes") or ep.get("suggested_duration_minutes")
    eff_prefs = exam_prompts.normalize_strategy_prefs(
        payload.strategy_prefs if payload.strategy_prefs else ep.get("default_strategy_prefs")
    )
    eff_notes = payload.custom_notes.strip() or (ep.get("default_strategy_notes") or "").strip()

    prompt = exam_prompts.build_exam_cheatsheet_prompt(
        course_name=course["name"],
        lessons_digest=ctx["digest"],
        allowed_lesson_catalog=ctx["catalog"],
        excluded_lesson_titles=excluded_titles,
        course_notation=ctx["filtered_notation"],
        exam_profile_text=exam_service.format_exam_profile_digest(ep.get("profile")),
        duration_minutes=eff_dur,
        strategy_prefs=eff_prefs,
        custom_notes=eff_notes,
        full_course=full_course,
    )
    gen_timeout = 540.0 if (full_course or len(allowed_ids) > 40) else 420.0
    gen_stall = 240.0 if (full_course or len(allowed_ids) > 40) else 210.0
    try:
        raw_cs, usage = await exam_service.call_structured_json(
            prompt=prompt,
            schema=exam_prompts.EXAM_CHEATSHEET_SCHEMA,
            model=model,
            purpose="esame_cheatsheet",
            timeout=gen_timeout,
            stall_timeout=gen_stall,
        )
    except Exception as exc:
        logger.exception("Errore generazione Cheatsheet corso %s", course_id)
        raise HTTPException(status_code=500, detail=f"Errore generazione Cheatsheet: {exc or type(exc).__name__}")

    clean_cs = exam_service.sanitize_cheatsheet_obj(raw_cs, valid_lesson_ids=allowed_ids)
    if not clean_cs or not clean_cs["sections"]:
        raise HTTPException(status_code=500, detail="Cheatsheet generata vuota o non valida.")

    def _save():
        with get_db() as conn:
            container = exam_service._load_playbook_container(conn, course_id)
            prev = exam_service.sanitize_cheatsheet_obj(container.get("cheatsheet"))
            if prev:
                if prev.get("obsidian_rel_path"):
                    clean_cs["obsidian_rel_path"] = prev["obsidian_rel_path"]
                if prev.get("pending_suggestions"):
                    clean_cs["pending_suggestions"] = prev["pending_suggestions"]
                if payload.preserve_user_notes:
                    preserved = [
                        n
                        for n in (prev.get("margin_notes") or [])
                        if n.get("source") in ("manual", "error", "doubt")
                    ]
                    existing_ids = {n["id"] for n in preserved}
                    new_barebones = [
                        n for n in (clean_cs.get("margin_notes") or []) if n["id"] not in existing_ids
                    ]
                    clean_cs["margin_notes"] = new_barebones + preserved
            clean_cs["meta"] = {
                "scope_mode": eff_scope_mode,
                "full_course": full_course,
                "allowed_count": len(allowed_ids),
                "total_count": total_count,
                "duration_minutes": eff_dur,
                "strategy_prefs": eff_prefs,
                "custom_notes": eff_notes,
            }
            ep_updated = exam_service.save_course_cheatsheet(conn, course_id, clean_cs)
            saved_rel = exam_service.maybe_autosave_cheatsheet_to_obsidian(conn, course_id)
            if saved_rel:
                ep_updated = exam_service.get_course_exam_profile(conn, course_id)
            return ep_updated

    updated = await asyncio.to_thread(_save)
    sync_client.schedule_push()
    return {"ok": True, "cheatsheet": updated.get("cheatsheet"), "exam_profile": updated, "usage": usage}


@router.post("/api/courses/{course_id}/exam/cheatsheet/suggest")
async def api_suggest_exam_cheatsheet_notes(course_id: str, payload: ExamCheatsheetSuggestRequest):
    def _prepare():
        with get_db() as conn:
            course = _get_course_or_404(conn, course_id)
            all_lessons = _load_course_lessons(conn, course_id)
            allowed, _, lesson_map = exam_service.resolve_course_scope(
                all_lessons,
                scope_mode=payload.scope_mode,
                range_end_position=payload.range_end_position,
                manual_lesson_ids=payload.manual_lesson_ids,
            )
            allowed_ids = {str(l["id"]) for l in allowed}
            ep = exam_service.get_course_exam_profile(conn, course_id)
            cs = ep.get("cheatsheet")
            if not cs or not cs.get("sections"):
                raise HTTPException(
                    status_code=400,
                    detail="Genera prima una Cheatsheet Barebones per analizzare gli errori.",
                )
            struggles = exam_service.collect_recent_exam_struggles(conn, course_id, allowed_ids, lesson_map)
            model = _resolve_exam_model(conn, payload.model)
            return course, cs, struggles, model

    course, cs, struggles, model = await asyncio.to_thread(_prepare)
    if not struggles:
        return {
            "ok": True,
            "suggestions": [],
            "message": "Nessun errore d'esame, quiz errato o dubbio aperto nel perimetro attuale.",
            "cheatsheet": cs,
        }

    struggles_lines = [
        f"- [{s['source_label']}] **{s['topic']}** ({s['lesson_label']}): {s['detail']}"
        for s in struggles
    ]
    compact_cs = {
        "title": cs.get("title"),
        "sections": [{"id": s["id"], "title": s["title"], "rule_md": s.get("rule_md", "")} for s in cs.get("sections") or []],
        "margin_notes": [{"title": n.get("title", ""), "body_md": n.get("body_md", "")} for n in cs.get("margin_notes") or []],
    }
    prompt = exam_prompts.build_exam_cheatsheet_suggestions_prompt(
        course_name=course["name"],
        cheatsheet_json_str=json.dumps(compact_cs, ensure_ascii=False),
        struggles_digest="\n".join(struggles_lines),
    )
    try:
        res_obj, usage = await exam_service.call_structured_json(
            prompt=prompt,
            schema=exam_prompts.EXAM_CHEATSHEET_SUGGESTIONS_SCHEMA,
            model=model,
            purpose="esame_cheatsheet_suggerimenti",
            timeout=240.0,
            stall_timeout=120.0,
        )
    except Exception as exc:
        logger.exception("Errore suggerimenti cheatsheet corso %s", course_id)
        raise HTTPException(status_code=500, detail=f"Errore suggerimenti: {exc or type(exc).__name__}")

    raw_sugs = res_obj.get("suggestions") if isinstance(res_obj, dict) else []
    norm_obj = exam_service.sanitize_cheatsheet_obj({"sections": [], "pending_suggestions": raw_sugs})
    new_sugs = norm_obj["pending_suggestions"] if norm_obj else []

    def _save():
        with get_db() as conn:
            container = exam_service._load_playbook_container(conn, course_id)
            cur = exam_service.sanitize_cheatsheet_obj(container.get("cheatsheet"))
            if not cur:
                raise HTTPException(status_code=404, detail="Cheatsheet non trovata.")
            cur["pending_suggestions"] = new_sugs
            return exam_service.save_course_cheatsheet(conn, course_id, cur)

    updated = await asyncio.to_thread(_save)
    sync_client.schedule_push()
    return {
        "ok": True,
        "suggestions": new_sugs,
        "cheatsheet": updated.get("cheatsheet"),
        "exam_profile": updated,
        "usage": usage,
    }


@router.post("/api/courses/{course_id}/exam/cheatsheet/notes")
def api_add_exam_cheatsheet_note(course_id: str, payload: ExamCheatsheetNoteCreate):
    title = (payload.title or "").strip()
    body_md = (payload.body_md or "").strip()
    if not title and not body_md:
        raise HTTPException(status_code=400, detail="Inserisci almeno un titolo o un testo per la nota.")
    kind = payload.kind.strip().lower()
    if kind not in ("note", "warning", "unit", "sign"):
        kind = "note"
    source = payload.source.strip().lower()
    if source not in ("barebones", "manual", "error", "doubt"):
        source = "manual"
    with get_db() as conn:
        course = _get_course_or_404(conn, course_id)
        container = exam_service._load_playbook_container(conn, course_id)
        cs = exam_service.sanitize_cheatsheet_obj(container.get("cheatsheet")) or {
            "title": f"Formulario Operativo — {course['name']}",
            "sections": [],
            "margin_notes": [],
            "pending_suggestions": [],
            "obsidian_rel_path": "",
            "updated_at": "",
            "meta": {},
        }
        note = {
            "id": f"mn-{new_id()[-8:]}",
            "section_id": (payload.section_id or "").strip(),
            "kind": kind,
            "title": title,
            "body_md": body_md,
            "source": source,
            "source_label": (payload.source_label or "Manuale").strip(),
        }
        cs["margin_notes"].append(note)
        ep = exam_service.save_course_cheatsheet(conn, course_id, cs)
        saved_rel = exam_service.maybe_autosave_cheatsheet_to_obsidian(conn, course_id)
        if saved_rel:
            ep = exam_service.get_course_exam_profile(conn, course_id)
    sync_client.schedule_push()
    return {"ok": True, "note": note, "cheatsheet": ep.get("cheatsheet"), "exam_profile": ep}


@router.patch("/api/courses/{course_id}/exam/cheatsheet/notes/{note_id}")
def api_update_exam_cheatsheet_note(course_id: str, note_id: str, payload: ExamCheatsheetNoteUpdate):
    with get_db() as conn:
        _get_course_or_404(conn, course_id)
        container = exam_service._load_playbook_container(conn, course_id)
        cs = exam_service.sanitize_cheatsheet_obj(container.get("cheatsheet"))
        if not cs:
            raise HTTPException(status_code=404, detail="Cheatsheet non trovata.")
        target = next((n for n in cs["margin_notes"] if n["id"] == note_id), None)
        if not target:
            raise HTTPException(status_code=404, detail="Nota non trovata.")
        if payload.section_id is not None:
            target["section_id"] = payload.section_id.strip()
        if payload.kind is not None:
            k = payload.kind.strip().lower()
            if k in ("note", "warning", "unit", "sign"):
                target["kind"] = k
        if payload.title is not None:
            target["title"] = payload.title.strip()
        if payload.body_md is not None:
            target["body_md"] = payload.body_md.strip()
        if not target["title"] and not target["body_md"]:
            raise HTTPException(status_code=400, detail="La nota non può essere vuota.")
        ep = exam_service.save_course_cheatsheet(conn, course_id, cs)
        saved_rel = exam_service.maybe_autosave_cheatsheet_to_obsidian(conn, course_id)
        if saved_rel:
            ep = exam_service.get_course_exam_profile(conn, course_id)
    sync_client.schedule_push()
    return {"ok": True, "note": target, "cheatsheet": ep.get("cheatsheet"), "exam_profile": ep}


@router.delete("/api/courses/{course_id}/exam/cheatsheet/notes/{note_id}")
def api_delete_exam_cheatsheet_note(course_id: str, note_id: str):
    with get_db() as conn:
        _get_course_or_404(conn, course_id)
        container = exam_service._load_playbook_container(conn, course_id)
        cs = exam_service.sanitize_cheatsheet_obj(container.get("cheatsheet"))
        if not cs:
            raise HTTPException(status_code=404, detail="Cheatsheet non trovata.")
        before = len(cs["margin_notes"])
        cs["margin_notes"] = [n for n in cs["margin_notes"] if n["id"] != note_id]
        if len(cs["margin_notes"]) == before:
            raise HTTPException(status_code=404, detail="Nota non trovata.")
        ep = exam_service.save_course_cheatsheet(conn, course_id, cs)
        saved_rel = exam_service.maybe_autosave_cheatsheet_to_obsidian(conn, course_id)
        if saved_rel:
            ep = exam_service.get_course_exam_profile(conn, course_id)
    sync_client.schedule_push()
    return {"ok": True, "cheatsheet": ep.get("cheatsheet"), "exam_profile": ep}


@router.post("/api/courses/{course_id}/exam/cheatsheet/suggestions/{sug_id}/apply")
def api_apply_exam_cheatsheet_suggestion(course_id: str, sug_id: str):
    with get_db() as conn:
        _get_course_or_404(conn, course_id)
        container = exam_service._load_playbook_container(conn, course_id)
        cs = exam_service.sanitize_cheatsheet_obj(container.get("cheatsheet"))
        if not cs:
            raise HTTPException(status_code=404, detail="Cheatsheet non trovata.")
        sug = next((s for s in cs["pending_suggestions"] if s["id"] == sug_id), None)
        if not sug:
            raise HTTPException(status_code=404, detail="Suggerimento non trovato.")
        cs["pending_suggestions"] = [s for s in cs["pending_suggestions"] if s["id"] != sug_id]
        note = {
            "id": f"mn-{new_id()[-8:]}",
            "section_id": sug.get("section_id") or "",
            "kind": sug.get("kind") or "warning",
            "title": sug.get("title") or "",
            "body_md": sug.get("body_md") or "",
            "source": sug.get("source") or "error",
            "source_label": sug.get("source_label") or "Da errore",
        }
        cs["margin_notes"].append(note)
        ep = exam_service.save_course_cheatsheet(conn, course_id, cs)
        saved_rel = exam_service.maybe_autosave_cheatsheet_to_obsidian(conn, course_id)
        if saved_rel:
            ep = exam_service.get_course_exam_profile(conn, course_id)
    sync_client.schedule_push()
    return {"ok": True, "note": note, "cheatsheet": ep.get("cheatsheet"), "exam_profile": ep}


@router.delete("/api/courses/{course_id}/exam/cheatsheet/suggestions/{sug_id}")
def api_dismiss_exam_cheatsheet_suggestion(course_id: str, sug_id: str):
    with get_db() as conn:
        _get_course_or_404(conn, course_id)
        container = exam_service._load_playbook_container(conn, course_id)
        cs = exam_service.sanitize_cheatsheet_obj(container.get("cheatsheet"))
        if not cs:
            raise HTTPException(status_code=404, detail="Cheatsheet non trovata.")
        cs["pending_suggestions"] = [s for s in cs["pending_suggestions"] if s["id"] != sug_id]
        ep = exam_service.save_course_cheatsheet(conn, course_id, cs)
    sync_client.schedule_push()
    return {"ok": True, "cheatsheet": ep.get("cheatsheet"), "exam_profile": ep}


@router.post("/api/courses/{course_id}/exam/cheatsheet/export-obsidian")
def api_export_exam_cheatsheet_obsidian(course_id: str):
    with get_db() as conn:
        try:
            res = exam_service.export_cheatsheet_to_obsidian(conn, course_id)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc))
        except (FileNotFoundError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=str(exc))
    sync_client.schedule_push()
    return res


@router.post("/api/exam/items/{item_id}/strategy")
async def api_generate_bank_item_strategy(item_id: str, payload: ExamItemStrategyRequest):
    def _prepare():
        with get_db() as conn:
            row = conn.execute("SELECT * FROM exam_bank_items WHERE id = ?", (item_id,)).fetchone()
            if not row:
                raise HTTPException(status_code=404, detail="Esercizio non trovato")
            item = exam_service._bank_item_row_to_dict(row)
            course = _get_course_or_404(conn, item["course_id"])
            all_lessons = _load_course_lessons(conn, course["id"])
            allowed, excluded, lesson_map = exam_service.resolve_course_scope(
                all_lessons,
                scope_mode=payload.scope_mode,
                range_end_position=payload.range_end_position,
                manual_lesson_ids=payload.manual_lesson_ids,
            )
            if not allowed:
                raise HTTPException(status_code=400, detail="Nessuna lezione nel perimetro selezionato.")
            allowed_ids = {str(l["id"]) for l in allowed}
            priority_lids = [lid for lid in item.get("lesson_ids") or [] if lid in allowed_ids]
            ctx = exam_service.build_course_context_bundle(
                conn, course, allowed, priority_lesson_ids=priority_lids, prioritize_weak=True
            )
            ep = exam_service.get_course_exam_profile(conn, course["id"])
            model = _resolve_exam_model(conn, payload.model)
        return item, course, allowed_ids, lesson_map, excluded, ctx, ep, model

    item, course, allowed_ids, lesson_map, excluded, ctx, ep, model = await asyncio.to_thread(_prepare)
    eff_prefs = exam_prompts.normalize_strategy_prefs(
        payload.strategy_prefs if payload.strategy_prefs else ep.get("default_strategy_prefs")
    )
    eff_notes = payload.custom_notes.strip() or (ep.get("default_strategy_notes") or "").strip()

    prompt = exam_prompts.build_exercise_strategy_prompt(
        course_name=course["name"],
        exercise_title=item["title"],
        exercise_statement_md=item["prompt_md"],
        exercise_points=item.get("points") or "",
        exercise_solution_md=item.get("solution_md") or "",
        allowed_lessons_context=ctx["allowed_context"],
        excluded_lessons=excluded,
        course_notation=ctx["filtered_notation"],
        exam_profile_text=exam_service.format_exam_profile_digest(ep.get("profile")),
        target_minutes=payload.target_minutes,
        strategy_prefs=eff_prefs,
        custom_notes=eff_notes,
    )
    try:
        strategy, usage = await exam_service.call_structured_json(
            prompt=prompt,
            schema=exam_prompts.EXERCISE_STRATEGY_SCHEMA,
            model=model,
            purpose="esame_strategia_esercizio",
            timeout=360.0,
            stall_timeout=180.0,
        )
    except Exception as exc:
        logger.exception("Errore strategia esercizio banca %s", item_id)
        raise HTTPException(status_code=500, detail=f"Errore strategia esercizio: {exc or type(exc).__name__}")

    if not isinstance(strategy, dict):
        raise HTTPException(status_code=500, detail="Strategia restituita non valida.")

    strategy["meta"] = {
        "scope_mode": payload.scope_mode,
        "target_minutes": payload.target_minutes,
        "strategy_prefs": eff_prefs,
        "custom_notes": eff_notes,
        "updated_at": now_iso(),
    }

    def _save():
        with get_db() as conn:
            conn.execute(
                "UPDATE exam_bank_items SET strategy_json = ?, updated_at = ? WHERE id = ?",
                (json.dumps(strategy, ensure_ascii=False), now_iso(), item_id),
            )
            return exam_service._bank_item_row_to_dict(
                conn.execute("SELECT * FROM exam_bank_items WHERE id = ?", (item_id,)).fetchone(),
                allowed_ids=allowed_ids,
                lesson_map=lesson_map,
            )

    updated_item = await asyncio.to_thread(_save)
    sync_client.schedule_push()
    return {"ok": True, "strategy": strategy, "item": updated_item, "usage": usage}


@router.post("/api/exam/sessions/{session_id}/exercises/{ex_idx}/strategy")
async def api_generate_session_exercise_strategy(
    session_id: str,
    ex_idx: int,
    payload: ExamExerciseStrategyRequest,
):
    def _prepare():
        with get_db() as conn:
            row = conn.execute("SELECT * FROM exam_sessions WHERE id = ?", (session_id,)).fetchone()
            if not row:
                raise HTTPException(status_code=404, detail="Sessione non trovata")
            sess = exam_service._session_row_to_dict(row)
            if sess.get("status") in ("generating", "failed"):
                raise HTTPException(status_code=400, detail="Sessione non ancora pronta o fallita.")
            exercises = sess.get("exercises") or []
            if ex_idx < 0 or ex_idx >= len(exercises):
                raise HTTPException(status_code=404, detail="Esercizio non trovato")
            ex = exercises[ex_idx]
            course = _get_course_or_404(conn, sess["course_id"])
            all_lessons = _load_course_lessons(conn, course["id"])
            scope_ids = set(sess.get("scope_lesson_ids") or [])
            if scope_ids:
                allowed = [l for l in all_lessons if str(l["id"]) in scope_ids]
                excluded = [l for l in all_lessons if str(l["id"]) not in scope_ids]
            else:
                allowed, excluded, _ = exam_service.resolve_course_scope(
                    all_lessons, scope_mode=sess.get("scope_mode") or "completed"
                )
            allowed_ids = {str(l["id"]) for l in allowed}
            priority_lids = [lid for lid in ex.get("lesson_ids") or [] if lid in allowed_ids]
            ctx = exam_service.build_course_context_bundle(
                conn, course, allowed, priority_lesson_ids=priority_lids, prioritize_weak=True
            )
            ep = exam_service.get_course_exam_profile(conn, course["id"])
            model = _resolve_exam_model(conn, payload.model or sess.get("model") or "")
        return sess, ex, course, excluded, ctx, ep, model

    sess, ex, course, excluded, ctx, ep, model = await asyncio.to_thread(_prepare)
    eff_prefs = exam_prompts.normalize_strategy_prefs(
        payload.strategy_prefs if payload.strategy_prefs else (sess.get("strategy_prefs") or ep.get("default_strategy_prefs"))
    )
    eff_notes = payload.custom_notes.strip() or (ep.get("default_strategy_notes") or "").strip()
    eff_target_min = payload.target_minutes or ex.get("estimated_minutes")

    prompt = exam_prompts.build_exercise_strategy_prompt(
        course_name=course["name"],
        exercise_title=ex.get("title") or f"Esercizio {ex_idx + 1}",
        exercise_statement_md=ex.get("statement_md") or "",
        exercise_points=ex.get("points") or "",
        exercise_solution_md=ex.get("solution_md") or "",
        allowed_lessons_context=ctx["allowed_context"],
        excluded_lessons=excluded,
        course_notation=ctx["filtered_notation"],
        exam_profile_text=exam_service.format_exam_profile_digest(ep.get("profile")),
        target_minutes=eff_target_min,
        strategy_prefs=eff_prefs,
        custom_notes=eff_notes,
    )
    try:
        strategy, usage = await exam_service.call_structured_json(
            prompt=prompt,
            schema=exam_prompts.EXERCISE_STRATEGY_SCHEMA,
            model=model,
            purpose="esame_strategia_esercizio",
            timeout=360.0,
            stall_timeout=180.0,
        )
    except Exception as exc:
        logger.exception("Errore strategia esercizio sessione %s ex %s", session_id, ex_idx)
        raise HTTPException(status_code=500, detail=f"Errore strategia esercizio: {exc or type(exc).__name__}")

    if not isinstance(strategy, dict):
        raise HTTPException(status_code=500, detail="Strategia restituita non valida.")

    strategy["meta"] = {
        "scope_mode": sess.get("scope_mode") or "completed",
        "target_minutes": eff_target_min,
        "strategy_prefs": eff_prefs,
        "custom_notes": eff_notes,
        "updated_at": now_iso(),
    }

    def _save():
        with get_db() as conn:
            row = conn.execute("SELECT exercises_json FROM exam_sessions WHERE id = ?", (session_id,)).fetchone()
            exercises = json.loads(row["exercises_json"] or "[]")
            cur_ex = dict(exercises[ex_idx])
            cur_ex["strategy"] = strategy
            exercises[ex_idx] = cur_ex
            conn.execute(
                "UPDATE exam_sessions SET exercises_json = ?, updated_at = ? WHERE id = ?",
                (json.dumps(exercises, ensure_ascii=False), now_iso(), session_id),
            )
            full_sess = exam_service._session_row_to_dict(
                conn.execute("SELECT * FROM exam_sessions WHERE id = ?", (session_id,)).fetchone()
            )
            return cur_ex, full_sess

    updated_ex, updated_sess = await asyncio.to_thread(_save)
    sync_client.schedule_push()
    return {"ok": True, "strategy": strategy, "exercise": updated_ex, "session": updated_sess, "usage": usage}
