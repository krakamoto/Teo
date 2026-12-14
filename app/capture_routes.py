from __future__ import annotations

import json
import mimetypes
import re
import shutil
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel

from . import auth, config, obsidian, vision_pipeline
from .db import get_db, get_setting, new_id, now_iso

router = APIRouter()

ALLOWED_UPLOAD_EXTENSIONS = vision_pipeline.IMAGE_EXTENSIONS | {".pdf"}
UPLOAD_CHUNK_BYTES = 1024 * 1024


class MarkdownUpdatePayload(BaseModel):
    markdown: str | None = None
    notes: list[dict[str, Any]] | None = None


class SaveToVaultPayload(BaseModel):
    course_id: str | None = None
    target_lesson_id: str | None = None


def _parse_tags(raw: str) -> list[str]:
    if not raw or not raw.strip():
        return []
    parts = [t.strip().lstrip("#") for t in re.split(r"[,;\n]+", raw)]
    return [p for p in dict.fromkeys(parts) if p]


def _format_job_row(row: dict[str, Any], include_detail: bool = False) -> dict[str, Any]:
    result_obj = json.loads(row["result_json"]) if row.get("result_json") else None
    warnings = json.loads(row.get("warnings_json") or "[]")
    vault_paths = json.loads(row.get("vault_paths_json") or "[]")
    saved_lesson_ids = json.loads(row.get("saved_lesson_ids_json") or "[]")
    original_names = json.loads(row.get("original_names_json") or "[]")
    user_tags = json.loads(row.get("user_tags_json") or "[]")

    notes = (result_obj or {}).get("notes") or []
    result_title = (result_obj or {}).get("title") or (notes[0].get("title") if notes else "") or ""

    out: dict[str, Any] = {
        "id": row["id"],
        "status": row["status"],
        "course_id": row.get("course_id") or "",
        "target_lesson_id": row.get("target_lesson_id") or "",
        "course_name": row.get("course_name") or "",
        "lesson_date": row.get("lesson_date") or "",
        "requested_title": row.get("requested_title") or "",
        "result_title": result_title,
        "title": result_title or row.get("requested_title") or row.get("course_name") or "",
        "user_notes": row.get("user_notes") or "",
        "model": row.get("model") or "",
        "user_tags": user_tags,
        "original_names": original_names,
        "note_count": len(notes) if notes else (1 if row.get("markdown") else 0),
        "confidence": row.get("confidence"),
        "error": row.get("error") or "",
        "warnings": warnings,
        "saved_lesson_ids": saved_lesson_ids,
        "vault_paths": vault_paths,
        "vaultPaths": vault_paths,
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "processed_at": row.get("processed_at"),
    }

    if include_detail:
        source_files = json.loads(row.get("source_files_json") or "[]")
        links = (result_obj or {}).get("links") or []
        figs = [f for n in notes for f in (n.get("figures") or [])]
        out.update(
            {
                "markdown": row.get("markdown") or "",
                "extracted_text": row.get("extracted_text") or "",
                "result_json": result_obj,
                "notes": notes,
                "links": links,
                "figures": figs,
                "figure_count": len(figs),
                "ai": (result_obj or {}).get("ai"),
                "files": [
                    {
                        "index": i,
                        "originalName": f.get("originalName", ""),
                        "mimeType": f.get("mimeType", ""),
                        "size": f.get("size", 0),
                    }
                    for i, f in enumerate(source_files)
                ],
            }
        )
    return out


@router.post("/api/uploads", dependencies=[Depends(auth.require_upload_rate_limit)])
async def api_upload_capture(
    files: list[UploadFile] = File(...),
    course_id: str = Form(default=""),
    course: str = Form(default=""),
    lesson_id: str = Form(default=""),
    lesson_date: str = Form(default=""),
    title: str = Form(default=""),
    tags: str = Form(default=""),
    user_notes: str = Form(default=""),
    model: str = Form(default=""),
):
    """Receive photos/PDFs from Web UI or Android app and enqueue a Vision capture job."""
    if not files:
        raise HTTPException(status_code=400, detail="Seleziona almeno un file (foto o PDF).")
    if len(files) > config.MAX_FILES_PER_UPLOAD:
        raise HTTPException(
            status_code=400,
            detail=f"Troppi file in un solo caricamento (massimo {config.MAX_FILES_PER_UPLOAD}).",
        )

    limit_mb = int(config.CAPTURE_MAX_UPLOAD_MB)
    max_bytes = limit_mb * 1024 * 1024 if limit_mb > 0 else None
    job_id = new_id()
    orig_dir = config.CAPTURE_DIR / job_id / "originals"
    orig_dir.mkdir(parents=True, exist_ok=True)

    source_files: list[dict[str, Any]] = []
    original_names: list[str] = []

    try:
        for idx, up in enumerate(files):
            orig_name = Path(up.filename or f"file_{idx}").name
            ext = Path(orig_name).suffix.lower()
            if ext not in ALLOWED_UPLOAD_EXTENSIONS:
                raise HTTPException(
                    status_code=400,
                    detail=f"Formato file non supportato: {orig_name}",
                )

            safe_stem = obsidian.sanitize_filename(Path(orig_name).stem)
            dest = orig_dir / f"{idx:03d}_{safe_stem}{ext}"
            total_bytes = 0
            try:
                with dest.open("wb") as out_fh:
                    while True:
                        chunk = await up.read(UPLOAD_CHUNK_BYTES)
                        if not chunk:
                            break
                        total_bytes += len(chunk)
                        if max_bytes is not None and total_bytes > max_bytes:
                            raise HTTPException(
                                status_code=413,
                                detail=f"Il file '{orig_name}' supera il limite di {limit_mb} MB.",
                            )
                        out_fh.write(chunk)
            finally:
                close_fn = getattr(up, "close", None)
                if callable(close_fn):
                    await close_fn()

            if total_bytes == 0:
                raise HTTPException(status_code=400, detail=f"File vuoto: {orig_name}")

            mime = (
                getattr(up, "content_type", None)
                or mimetypes.guess_type(orig_name)[0]
                or "application/octet-stream"
            )
            source_files.append(
                {
                    "index": idx,
                    "originalName": orig_name,
                    "path": str(dest),
                    "mimeType": mime,
                    "size": total_bytes,
                }
            )
            original_names.append(orig_name)
    except Exception:
        shutil.rmtree(config.CAPTURE_DIR / job_id, ignore_errors=True)
        raise

    eff_course_id = course_id.strip() or None
    eff_lesson_id = lesson_id.strip() or None
    eff_course_name = course.strip()
    clean_requested_title = obsidian.sanitize_obsidian_title(title, fallback="") if title.strip() else ""

    with get_db() as conn:
        if eff_course_id and not eff_course_name:
            crow = conn.execute("SELECT name FROM courses WHERE id = ?", (eff_course_id,)).fetchone()
            if crow:
                eff_course_name = crow["name"]
        if eff_lesson_id and not eff_course_id:
            lrow = conn.execute("SELECT course_id FROM lessons WHERE id = ?", (eff_lesson_id,)).fetchone()
            if lrow:
                eff_course_id = lrow["course_id"]
                if not eff_course_name:
                    crow = conn.execute("SELECT name FROM courses WHERE id = ?", (eff_course_id,)).fetchone()
                    if crow:
                        eff_course_name = crow["name"]

        now_str = now_iso()
        conn.execute(
            "INSERT INTO capture_jobs ("
            "id, status, course_id, target_lesson_id, course_name, lesson_date, requested_title, "
            "user_notes, model, user_tags_json, original_names_json, source_files_json, created_at, updated_at"
            ") VALUES (?, 'uploaded', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                job_id,
                eff_course_id,
                eff_lesson_id,
                eff_course_name,
                lesson_date.strip(),
                clean_requested_title,
                user_notes.strip(),
                model.strip(),
                json.dumps(_parse_tags(tags), ensure_ascii=False),
                json.dumps(original_names, ensure_ascii=False),
                json.dumps(source_files, ensure_ascii=False),
                now_str,
                now_str,
            ),
        )
        row = dict(conn.execute("SELECT * FROM capture_jobs WHERE id = ?", (job_id,)).fetchone())

    vision_pipeline.capture_worker.wake()
    return {"ok": True, "job": _format_job_row(row, include_detail=True)}


@router.get("/api/jobs")
def api_list_jobs(
    limit: int = Query(default=30, ge=1, le=200),
    status: str = Query(default=""),
    course_id: str = Query(default=""),
):
    clauses: list[str] = []
    params: list[Any] = []
    if status.strip():
        clauses.append("status = ?")
        params.append(status.strip())
    if course_id.strip():
        clauses.append("course_id = ?")
        params.append(course_id.strip())
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    params.append(limit)

    with get_db() as conn:
        rows = [
            _format_job_row(dict(r), include_detail=False)
            for r in conn.execute(
                f"SELECT * FROM capture_jobs {where} ORDER BY created_at DESC LIMIT ?",
                params,
            ).fetchall()
        ]
    return {"jobs": rows}


@router.get("/api/jobs/{job_id}")
def api_get_job(job_id: str):
    with get_db() as conn:
        row = conn.execute("SELECT * FROM capture_jobs WHERE id = ?", (job_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Job non trovato.")
        job = _format_job_row(dict(row), include_detail=True)
    return {"job": job}


@router.get("/api/jobs/{job_id}/files/{index}")
def api_get_job_file(job_id: str, index: int):
    with get_db() as conn:
        row = conn.execute("SELECT source_files_json FROM capture_jobs WHERE id = ?", (job_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Job non trovato.")
        source_files = json.loads(row["source_files_json"] or "[]")

    if index < 0 or index >= len(source_files):
        raise HTTPException(status_code=404, detail="File non trovato.")

    entry = source_files[index]
    job_root = (config.CAPTURE_DIR / job_id).resolve()
    fpath = Path(entry["path"]).resolve()
    if not fpath.is_relative_to(job_root) or not fpath.is_file():
        raise HTTPException(status_code=404, detail="File originale non più disponibile.")

    return FileResponse(
        path=str(fpath),
        media_type=entry.get("mimeType") or "application/octet-stream",
        filename=entry.get("originalName") or fpath.name,
    )


@router.get("/api/jobs/{job_id}/markdown")
def api_get_job_markdown(job_id: str):
    with get_db() as conn:
        row = conn.execute("SELECT markdown, result_json FROM capture_jobs WHERE id = ?", (job_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Job non trovato.")
        result_obj = json.loads(row["result_json"]) if row["result_json"] else {}
        return {
            "markdown": row["markdown"] or "",
            "notes": result_obj.get("notes") or [],
        }


@router.put("/api/jobs/{job_id}/markdown")
def api_update_job_markdown(job_id: str, payload: MarkdownUpdatePayload):
    with get_db() as conn:
        row = conn.execute("SELECT * FROM capture_jobs WHERE id = ?", (job_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Job non trovato.")
        job = dict(row)
        vault_root = Path(get_setting(conn, "vault_path", config.DEFAULT_VAULT_PATH)).expanduser().resolve()
        result_obj = json.loads(job["result_json"]) if job.get("result_json") else {"notes": []}
        notes = list(result_obj.get("notes") or [])

        if payload.notes is not None and len(payload.notes) > 0:
            updated_notes: list[dict[str, Any]] = []
            for idx, item in enumerate(payload.notes[:6]):
                base = dict(notes[idx]) if idx < len(notes) else {}
                raw_t = str(item.get("title") or base.get("title") or f"Nota {idx + 1}").strip()
                base["title"] = obsidian.sanitize_obsidian_title(raw_t, fallback=f"Nota {idx + 1}")
                base["markdown"] = str(item.get("markdown") or "")
                updated_notes.append(base)
            notes = updated_notes
            combined_md = "\n\n---\n\n".join(
                f"# {n['title']}\n\n{n['markdown']}" if len(notes) > 1 else n["markdown"]
                for n in notes
            ).strip()
        elif payload.markdown is not None:
            if len(notes) > 1:
                raise HTTPException(
                    status_code=400,
                    detail="Job multi-nota: invia il campo 'notes' per evitare di perdere le note successive.",
                )
            combined_md = payload.markdown
            if notes:
                notes[0]["markdown"] = payload.markdown
            else:
                fallback_title = obsidian.sanitize_obsidian_title(
                    job.get("requested_title") or "Appunti", fallback="Appunti"
                )
                notes = [{"title": fallback_title, "markdown": payload.markdown}]
        else:
            raise HTTPException(status_code=400, detail="Specifica 'markdown' o 'notes'.")

        all_links: list[dict[str, Any]] = []
        seen: set[str] = set()
        for n in notes:
            _, n_links = vision_pipeline.verify_wikilinks(n.get("markdown") or "", vault_root)
            for lk in n_links:
                if lk["target"] not in seen:
                    seen.add(lk["target"])
                    all_links.append(lk)

        result_obj["notes"] = notes
        result_obj["links"] = all_links

        conn.execute(
            "UPDATE capture_jobs SET markdown = ?, result_json = ?, updated_at = ? WHERE id = ?",
            (combined_md, json.dumps(result_obj, ensure_ascii=False), now_iso(), job_id),
        )
        updated_row = dict(conn.execute("SELECT * FROM capture_jobs WHERE id = ?", (job_id,)).fetchone())
    return {"ok": True, "job": _format_job_row(updated_row, include_detail=True)}


@router.post("/api/jobs/{job_id}/retry")
def api_retry_job(job_id: str):
    with get_db() as conn:
        row = conn.execute("SELECT * FROM capture_jobs WHERE id = ?", (job_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Job non trovato.")
        source_files = json.loads(row["source_files_json"] or "[]")
        if not source_files or not any(Path(f["path"]).is_file() for f in source_files):
            raise HTTPException(
                status_code=400,
                detail="I file originali non sono più disponibili per il retry.",
            )
        conn.execute(
            "UPDATE capture_jobs SET status = 'uploaded', error = NULL, updated_at = ? WHERE id = ?",
            (now_iso(), job_id),
        )
        updated = dict(conn.execute("SELECT * FROM capture_jobs WHERE id = ?", (job_id,)).fetchone())
    vision_pipeline.capture_worker.wake()
    return {"ok": True, "job": _format_job_row(updated, include_detail=True)}


@router.post("/api/jobs/{job_id}/cancel")
def api_cancel_job(job_id: str):
    with get_db() as conn:
        row = conn.execute("SELECT id FROM capture_jobs WHERE id = ?", (job_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Job non trovato.")
        conn.execute(
            "UPDATE capture_jobs SET status = 'cancelled', updated_at = ? WHERE id = ?",
            (now_iso(), job_id),
        )
    return {"ok": True, "cancelled": True}


@router.delete("/api/jobs/{job_id}")
def api_delete_job(job_id: str):
    with get_db() as conn:
        row = conn.execute("SELECT id FROM capture_jobs WHERE id = ?", (job_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Job non trovato.")
        conn.execute("DELETE FROM capture_jobs WHERE id = ?", (job_id,))
    shutil.rmtree(config.CAPTURE_DIR / job_id, ignore_errors=True)
    return {"ok": True, "deleted": True}


@router.post("/api/jobs/{job_id}/save-to-vault")
def api_save_job_to_vault(job_id: str, payload: SaveToVaultPayload | None = None):
    body = payload or SaveToVaultPayload()
    try:
        return vision_pipeline.save_capture_job_to_vault(
            job_id,
            course_id=body.course_id,
            target_lesson_id=body.target_lesson_id,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (ValueError, FileNotFoundError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
