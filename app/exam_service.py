from __future__ import annotations

import asyncio
import json
import logging
import math
import re
import shutil
import statistics
import tempfile
import weakref
from pathlib import Path
from typing import Any

from . import (
    agy_client,
    config,
    exam_prompts,
    figures,
    image_optimizer,
    notation,
    obsidian,
    pdf_utils,
    prompts,
    sync_client,
)
from .db import get_db, get_setting, new_id, now_iso, record_deletion, record_deletion_cascade

logger = logging.getLogger("teo.exam")

_ACTIVE_EXTRACTION_TASKS: dict[str, asyncio.Task] = {}
_EXTRACTION_SEMAPHORES: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Semaphore] = (
    weakref.WeakKeyDictionary()
)


def _get_extraction_semaphore() -> asyncio.Semaphore:
    loop = asyncio.get_running_loop()
    sem = _EXTRACTION_SEMAPHORES.get(loop)
    if sem is None:
        sem = asyncio.Semaphore(2)
        _EXTRACTION_SEMAPHORES[loop] = sem
    return sem

VALID_SCOPE_MODES = frozenset({"completed", "completed_and_in_progress", "range", "manual", "all"})
VALID_EXAM_TYPES = frozenset({"scritto", "orale", "misto"})
VALID_DIFFICULTIES = frozenset({"base", "esame", "lode"})
VALID_SESSION_MODES = frozenset({"written_single", "written_mock", "oral_interview", "oral_cards"})

_TEO_FILE_RE = re.compile(
    r"(?:```[a-zA-Z0-9_-]*[ \t]*\r?\n)?[ \t]*<teo-file\s+([^>]*?)>(.*?)</teo-file>[ \t]*(?:\r?\n```)?",
    re.IGNORECASE | re.DOTALL,
)
_ATTR_RE = re.compile(r"""([a-zA-Z_][a-zA-Z0-9_-]*)\s*=\s*(?:"([^"]*)"|'([^']*)')""")


def exam_uploads_dir(course_id: str, material_id: str) -> Path:
    return config.UPLOADS_DIR / "exams" / course_id / material_id


def exam_session_uploads_dir(course_id: str, session_id: str) -> Path:
    return config.UPLOADS_DIR / "exams" / course_id / "sessions" / session_id


def resolve_course_scope(
    lessons: list[dict[str, Any]],
    *,
    scope_mode: str = "completed",
    range_end_position: int | None = None,
    manual_lesson_ids: list[str] | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, dict[str, Any]]]:
    """Partition ordered course lessons into (allowed_lessons, excluded_lessons, lesson_map)."""
    mode = scope_mode if scope_mode in VALID_SCOPE_MODES else "completed"
    ordered = sorted(lessons, key=lambda l: (int(l.get("position") or 0), l.get("created_at") or ""))
    lesson_map = {str(l["id"]): l for l in ordered}
    manual_set = {str(x).strip() for x in (manual_lesson_ids or []) if str(x).strip()}

    allowed: list[dict[str, Any]] = []
    excluded: list[dict[str, Any]] = []

    for l in ordered:
        st = (l.get("status") or "da_fare").strip().lower()
        pos = int(l.get("position") or 0)
        lid = str(l["id"])
        if mode == "all":
            is_in = True
        elif mode == "completed":
            is_in = st == "completata"
        elif mode == "completed_and_in_progress":
            is_in = st in ("completata", "in_corso")
        elif mode == "range":
            cap = int(range_end_position) if range_end_position is not None else pos
            is_in = pos <= cap
        elif mode == "manual":
            is_in = lid in manual_set
        else:
            is_in = st == "completata"

        if is_in:
            allowed.append(l)
        else:
            excluded.append(l)

    return allowed, excluded, lesson_map


def compute_item_readiness(
    item: dict[str, Any],
    allowed_ids: set[str],
    lesson_map: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    """Classify an exam_bank_item as pronto | parziale | futuro | da_mappare wrt allowed_ids."""
    raw_ids = item.get("lesson_ids")
    if raw_ids is None:
        raw_ids = json.loads(item.get("lesson_ids_json") or "[]")
    mapped = [str(lid) for lid in raw_ids if str(lid) in lesson_map]
    if not mapped:
        return {
            "readiness": "da_mappare",
            "covered_count": 0,
            "total_mapped": 0,
            "missing_lessons": [],
        }

    covered = [lid for lid in mapped if lid in allowed_ids]
    missing = [
        {
            "id": lid,
            "number_prefix": lesson_map[lid].get("number_prefix") or "",
            "title": lesson_map[lid].get("title") or "",
        }
        for lid in mapped
        if lid not in allowed_ids
    ]

    if len(covered) == len(mapped):
        status = "pronto"
    elif len(covered) > 0:
        status = "parziale"
    else:
        status = "futuro"

    return {
        "readiness": status,
        "covered_count": len(covered),
        "total_mapped": len(mapped),
        "missing_lessons": missing,
    }


def collect_weak_signals(
    conn,
    course_id: str,
    allowed_ids: set[str],
    lesson_map: dict[str, dict[str, Any]],
    *,
    max_chars: int = 8000,
) -> tuple[str, dict[str, Any]]:
    """Collect open doubts and missed quiz questions restricted strictly to allowed_ids."""
    if not allowed_ids:
        return "(Nessuna lezione nel perimetro.)", {"open_doubts": 0, "missed_quiz_questions": 0, "weak_lesson_ids": []}

    doubts_rows = conn.execute(
        "SELECT d.lesson_id, d.topic, d.detail, d.source, d.integrated "
        "FROM lesson_doubts d "
        "JOIN lessons l ON l.id = d.lesson_id "
        "WHERE l.course_id = ? AND d.integrated = 0 "
        "ORDER BY d.created_at DESC",
        (course_id,),
    ).fetchall()

    attempt_rows = conn.execute(
        "SELECT qa.lesson_id, qa.answers_json, q.questions_json, q.title AS quiz_title "
        "FROM quiz_attempts qa "
        "JOIN quizzes q ON q.id = qa.quiz_id "
        "JOIN lessons l ON l.id = qa.lesson_id "
        "WHERE l.course_id = ? "
        "ORDER BY qa.created_at DESC",
        (course_id,),
    ).fetchall()

    weak_lesson_ids: list[str] = []
    seen_weak_lids: set[str] = set()
    lines: list[str] = []

    open_doubts = 0
    for dr in doubts_rows:
        lid = str(dr["lesson_id"])
        if lid not in allowed_ids:
            continue
        open_doubts += 1
        if lid not in seen_weak_lids:
            seen_weak_lids.add(lid)
            weak_lesson_ids.append(lid)
        linfo = lesson_map.get(lid) or {}
        pref = linfo.get("number_prefix") or ""
        lines.append(
            f"- [Dubbio {pref} {linfo.get('title', '')}] **{dr['topic']}**: {(dr['detail'] or '')[:280]}"
        )

    missed_count = 0
    seen_missed_q: set[tuple[str, str]] = set()
    for ar in attempt_rows:
        lid = str(ar["lesson_id"])
        if lid not in allowed_ids:
            continue
        try:
            answers = json.loads(ar["answers_json"] or "[]")
            questions = json.loads(ar["questions_json"] or "[]")
        except Exception:
            continue
        linfo = lesson_map.get(lid) or {}
        pref = linfo.get("number_prefix") or ""
        for idx, q in enumerate(questions):
            chosen = answers[idx] if idx < len(answers) else -1
            correct = int(q.get("correct_index", -1))
            if chosen != correct:
                q_txt = (q.get("question") or "").strip()
                key = (lid, q_txt[:120])
                if key in seen_missed_q:
                    continue
                seen_missed_q.add(key)
                missed_count += 1
                if lid not in seen_weak_lids:
                    seen_weak_lids.add(lid)
                    weak_lesson_ids.append(lid)
                lines.append(
                    f"- [Quiz errato {pref} {linfo.get('title', '')} — {q.get('topic', '')}] {q_txt[:260]}"
                )
                if missed_count >= 15:
                    break
        if missed_count >= 15:
            break

    text = "\n".join(lines) if lines else "(Nessun dubbio aperto o errore quiz recente nel perimetro selezionato.)"
    if len(text) > max_chars:
        text = text[:max_chars].rstrip() + "\n[...]"
    summary = {
        "open_doubts": open_doubts,
        "missed_quiz_questions": missed_count,
        "weak_lesson_ids": weak_lesson_ids,
    }
    return text, summary


def build_course_context_bundle(
    conn,
    course: dict[str, Any],
    allowed_lessons: list[dict[str, Any]],
    *,
    priority_lesson_ids: list[str] | None = None,
    prioritize_weak: bool = True,
) -> dict[str, Any]:
    """Build a bounded context bundle (outlines + prioritized full excerpts + filtered notation + weak signals)."""
    lesson_map = {str(l["id"]): l for l in allowed_lessons}
    allowed_ids = set(lesson_map.keys())

    weak_text, weak_summary = collect_weak_signals(conn, course["id"], allowed_ids, lesson_map)

    # 1. Compact catalog + deterministic outlines for ALL allowed lessons (never drop any lesson!)
    outline_total_budget = 22000
    priority_hint_set = {
        str(x) for x in (priority_lesson_ids or []) if str(x) in allowed_ids
    }
    if prioritize_weak:
        priority_hint_set.update(
            str(x) for x in weak_summary["weak_lesson_ids"] if str(x) in allowed_ids
        )

    headers: list[str] = []
    for l in allowed_lessons:
        pref = l.get("number_prefix") or f"{int(l.get('position') or 0):03d}"
        headers.append(
            f"- id=`{l['id']}` | [{pref}] **{l.get('title', '')}** (stato: {l.get('status', 'da_fare')})"
        )
    headers_chars = sum(len(h) + 1 for h in headers)
    rem_outline_budget = max(0, outline_total_budget - headers_chars)

    if allowed_lessons and rem_outline_budget >= len(allowed_lessons) * 65:
        per_outline_cap = min(260, rem_outline_budget // len(allowed_lessons))
        outline_target_ids = allowed_ids
    elif priority_hint_set and rem_outline_budget >= 200:
        per_outline_cap = min(220, max(70, rem_outline_budget // len(priority_hint_set)))
        outline_target_ids = priority_hint_set
    else:
        per_outline_cap = 0
        outline_target_ids = set()

    catalog_for_prompt: list[dict[str, Any]] = []
    outline_blocks: list[str] = []
    used_outline_extra = 0
    for l, header in zip(allowed_lessons, headers):
        lid = str(l["id"])
        outline = ""
        if per_outline_cap > 0 and lid in outline_target_ids and used_outline_extra < rem_outline_budget:
            budget_left = rem_outline_budget - used_outline_extra
            eff_cap = min(per_outline_cap, budget_left)
            if eff_cap >= 55:
                outline = prompts.extract_lesson_outline(l.get("content_md") or "", max_chars=eff_cap)
        catalog_for_prompt.append(
            {
                "id": l["id"],
                "position": l.get("position"),
                "number_prefix": l.get("number_prefix") or "",
                "title": l.get("title") or "",
                "status": l.get("status") or "da_fare",
                "outline": outline,
            }
        )
        entry = header
        if outline:
            compact = " | ".join(ln.strip() for ln in outline.splitlines()[:4] if ln.strip())[:per_outline_cap]
            if compact:
                extra_txt = f"\n  {compact}"
                if used_outline_extra + len(extra_txt) <= rem_outline_budget:
                    entry += extra_txt
                    used_outline_extra += len(extra_txt)
        outline_blocks.append(entry)

    # 2. Full Markdown excerpts for priority lessons (budget ~34k chars, balanced across exam & weak lessons)
    priority_order: list[str] = []
    seen_p: set[str] = set()
    for lid in priority_lesson_ids or []:
        if lid in allowed_ids and lid not in seen_p:
            seen_p.add(lid)
            priority_order.append(lid)
    if prioritize_weak:
        for lid in weak_summary["weak_lesson_ids"]:
            if lid in allowed_ids and lid not in seen_p:
                seen_p.add(lid)
                priority_order.append(lid)
    for l in reversed(allowed_lessons):
        lid = str(l["id"])
        if lid not in seen_p:
            seen_p.add(lid)
            priority_order.append(lid)

    excerpt_budget = 34000
    target_slots = max(1, min(len(priority_order), 12))
    per_excerpt_cap = min(3400, max(1600, excerpt_budget // target_slots))
    excerpt_blocks: list[str] = []
    used_excerpts = 0
    for lid in priority_order:
        if used_excerpts >= excerpt_budget:
            break
        l = lesson_map[lid]
        body = (l.get("content_md") or "").strip()
        if not body:
            continue
        pref = l.get("number_prefix") or f"{int(l.get('position') or 0):03d}"
        cap = min(per_excerpt_cap, excerpt_budget - used_excerpts)
        if cap < 300:
            break
        snippet = body[:cap]
        block = f"#### [{pref}] {l.get('title', '')}\n{snippet}"
        excerpt_blocks.append(block)
        used_excerpts += len(block)

    allowed_context = "#### ELENCO LEZIONI AUTORIZZATE\n" + "\n".join(outline_blocks)
    if excerpt_blocks:
        allowed_context += "\n\n#### ESTRATTI DI TEORIA DELLE LEZIONI PRIORITARIE\n" + "\n\n".join(excerpt_blocks)

    # 3. Filtered course notation restricted to allowed_lessons
    allowed_prefixes: set[str] = set()
    for l in allowed_lessons:
        pref = (l.get("number_prefix") or "").strip()
        if pref:
            allowed_prefixes.add(pref)
        if l.get("position") is not None:
            pos_int = int(l["position"])
            allowed_prefixes.add(f"{pos_int:03d}")
            allowed_prefixes.add(str(pos_int))
    raw_notation = course.get("notation_md") or ""
    filtered_notation = notation.filter_notation_for_lesson(
        raw_notation,
        lesson_prefix="",
        prior_prefixes=allowed_prefixes,
        max_chars=7000,
        focus_text=allowed_context[:12000],
    )

    return {
        "allowed_context": allowed_context,
        "catalog": catalog_for_prompt,
        "filtered_notation": filtered_notation,
        "weak_text": weak_text if prioritize_weak else "(Priorità ai punti critici disattivata dallo studente.)",
        "weak_summary": weak_summary,
    }


def _material_row_to_dict(row: Any) -> dict[str, Any]:
    d = dict(row)
    d["has_solution"] = bool(d.get("has_solution"))
    d["source_files"] = json.loads(d.pop("source_files_json", "[]") or "[]")
    dur = d.get("duration_minutes")
    d["duration_minutes"] = int(dur) if dur is not None and int(dur) > 0 else None
    return d


def _bank_item_row_to_dict(
    row: Any,
    allowed_ids: set[str] | None = None,
    lesson_map: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    d = dict(row)
    d["figures"] = json.loads(d.pop("figures_json", "[]") or "[]")
    d["topics"] = json.loads(d.pop("topics_json", "[]") or "[]")
    d["lesson_ids"] = json.loads(d.pop("lesson_ids_json", "[]") or "[]")
    strat_raw = d.pop("strategy_json", None)
    d["strategy"] = json.loads(strat_raw) if strat_raw else None
    if allowed_ids is not None and lesson_map is not None:
        d.update(compute_item_readiness(d, allowed_ids, lesson_map))
    return d


def _session_row_to_dict(row: Any) -> dict[str, Any]:
    d = dict(row)
    d["adapt_mixed"] = bool(d.get("adapt_mixed", 1))
    d["prioritize_weak"] = bool(d.get("prioritize_weak", 1))
    d["scope_lesson_ids"] = json.loads(d.pop("scope_lesson_ids_json", "[]") or "[]")
    d["source_item_ids"] = json.loads(d.pop("source_item_ids_json", "[]") or "[]")
    d["strategy_prefs"] = json.loads(d.pop("strategy_prefs_json", "[]") or "[]")
    d["exercises"] = json.loads(d.pop("exercises_json", "[]") or "[]")
    eval_raw = d.pop("evaluation_json", None)
    d["evaluation"] = json.loads(eval_raw) if eval_raw else None
    return d


def _materialize_session_svgs(
    markdown_text: str,
    course_id: str,
    session_id: str,
) -> str:
    """Extract <teo-file name="*.svg"> blocks in generated exam exercises into persistent session assets."""
    if not markdown_text or "<teo-file" not in markdown_text.lower():
        return markdown_text

    dest_dir = exam_session_uploads_dir(course_id, session_id)

    def _replace(match: re.Match[str]) -> str:
        attrs = {
            m.group(1).lower(): (m.group(2) if m.group(2) is not None else m.group(3))
            for m in _ATTR_RE.finditer(match.group(1))
        }
        raw_name = attrs.get("name", "").strip()
        body = match.group(2).strip()
        if not raw_name or not body:
            return match.group(0)
        safe_stem = obsidian.sanitize_filename(Path(raw_name).stem)[:60]
        ext = Path(raw_name).suffix.lower() or ".svg"
        if ext != ".svg":
            return match.group(0)
        normalized = obsidian.normalize_and_validate_svg(body)
        if normalized is None:
            return match.group(0)
        dest_dir.mkdir(parents=True, exist_ok=True)
        fname = f"{safe_stem}.svg"
        target = dest_dir / fname
        counter = 2
        while target.exists():
            fname = f"{safe_stem}_{counter}.svg"
            target = dest_dir / fname
            counter += 1
        obsidian._atomic_write_text(target, normalized + "\n")
        url = f"/api/exams/session-assets/{course_id}/{session_id}/{fname}"
        return f"![{safe_stem}]({url})"

    return _TEO_FILE_RE.sub(_replace, markdown_text)


def _crop_exam_item_figures(
    raw_figures: list[dict[str, Any]],
    source_images: list[Path | str],
    course_id: str,
    material_id: str,
    item_idx: int,
    prompt_md: str,
) -> tuple[str, list[dict[str, Any]]]:
    """Crop detected figures from exam pages into UPLOADS_DIR/exams/.../figures/ and link them."""
    if not raw_figures or not source_images:
        return prompt_md, []

    mat_dir = exam_uploads_dir(course_id, material_id)
    saved = figures.extract_and_save_figures(
        raw_figures,
        source_images,
        mat_dir,
        material_id,
        note_index=item_idx,
        attachments_subdir="figures",
    )
    if not saved:
        return prompt_md, []

    text = (prompt_md or "").rstrip()
    out_figs: list[dict[str, Any]] = []
    remaining: list[str] = []
    for idx, fig in enumerate(saved, start=1):
        fname = fig["filename"]
        url = f"/api/exams/assets/{course_id}/{material_id}/{fname}"
        caption = (fig.get("caption") or f"Figura {idx}").replace("]", ")").replace("[", "(")
        embed = f"![{caption}]({url})\n*{caption}*"
        out_figs.append(
            {
                "filename": fname,
                "url": url,
                "caption": caption,
                "type": fig.get("type") or "figura",
            }
        )
        if url in text:
            continue
        pat = re.compile(rf"\[FIGURA\s*{idx}(?:\s*:[^\]]*)?\]", re.IGNORECASE)
        if pat.search(text):
            text = pat.sub(lambda _m: embed, text, count=1)
        else:
            remaining.append(embed)

    if remaining:
        text = f"{text}\n\n" + "\n\n".join(remaining)
    return text.strip(), out_figs


async def extract_exam_material_async(material_id: str) -> None:
    """Run Vision/LLM extraction for an exam_materials row and populate exam_bank_items."""
    async with _get_extraction_semaphore():
        await _extract_exam_material_locked(material_id)


async def _extract_exam_material_locked(material_id: str) -> None:
    with get_db() as conn:
        mrow = conn.execute("SELECT * FROM exam_materials WHERE id = ?", (material_id,)).fetchone()
        if not mrow:
            return
        mat = _material_row_to_dict(mrow)
        course = dict(conn.execute("SELECT * FROM courses WHERE id = ?", (mat["course_id"],)).fetchone())
        lesson_rows = [
            dict(r)
            for r in conn.execute(
                "SELECT id, position, number_prefix, title, status, content_md, created_at FROM lessons "
                "WHERE course_id = ? ORDER BY position ASC, created_at ASC, id ASC",
                (mat["course_id"],),
            ).fetchall()
        ]
        model = mat.get("model") or get_setting(conn, "vision_model", config.DEFAULT_VISION_MODEL) or config.DEFAULT_VISION_MODEL
        conn.execute(
            "UPDATE exam_materials SET extraction_status = 'extracting', extraction_error = '', updated_at = ? WHERE id = ?",
            (now_iso(), material_id),
        )

    course_id = mat["course_id"]
    lesson_map = {str(l["id"]): l for l in lesson_rows}
    lessons_catalog = [
        {
            "id": l["id"],
            "position": l.get("position"),
            "number_prefix": l.get("number_prefix") or "",
            "title": l.get("title") or "",
            "status": l.get("status") or "da_fare",
            "outline": prompts.extract_lesson_outline(l.get("content_md") or "", max_chars=400),
        }
        for l in lesson_rows
    ]
    course_notation = course.get("notation_md") or ""
    has_sol = bool(mat.get("has_solution"))
    detected_duration = 0

    try:
        extracted_items: list[dict[str, Any]] = []
        if mat["source_type"] in ("text", "obsidian_note"):
            raw_text = (mat.get("raw_text") or "").strip()
            if not raw_text:
                raise ValueError("Il contenuto testuale del materiale d'esame è vuoto.")
            with get_db() as conn_m:
                text_model = mat.get("model") or get_setting(
                    conn_m, "exam_model", config.DEFAULT_THEORY_MODEL
                )
            prompt = exam_prompts.build_exam_extraction_prompt(
                course_name=course["name"],
                material_title=mat["title"],
                exam_type=mat["exam_type"],
                has_solution=has_sol,
                image_entries=[],
                digital_text_blocks=[raw_text[:45000]],
                lessons_catalog=lessons_catalog,
                course_notation=course_notation,
            )
            payload, _ = await agy_client.run_prompt_json(
                prompt=prompt,
                schema=exam_prompts.EXAM_EXTRACTION_SCHEMA,
                model=text_model or model,
                purpose="esame_estrazione",
                timeout=240.0,
            )
            try:
                cand_dur = int(payload.get("detected_duration_minutes") or 0)
                if cand_dur > 0:
                    detected_duration = min(cand_dur, 600)
            except (TypeError, ValueError):
                pass
            for idx, it in enumerate(payload.get("items") or [], start=1):
                if not isinstance(it, dict):
                    continue
                valid_lids = [str(x) for x in (it.get("matched_lesson_ids") or []) if str(x) in lesson_map]
                extracted_items.append(
                    {
                        "item_type": it.get("item_type") if it.get("item_type") in ("scritto", "orale") else ("orale" if mat["exam_type"] == "orale" else "scritto"),
                        "order_index": idx,
                        "title": str(it.get("title") or f"Esercizio {idx}").strip(),
                        "prompt_md": str(it.get("prompt_md") or "").strip(),
                        "solution_md": str(it.get("solution_md") or "").strip(),
                        "points": str(it.get("points") or "").strip(),
                        "difficulty": it.get("difficulty") if it.get("difficulty") in VALID_DIFFICULTIES else "esame",
                        "topics": [str(t).strip() for t in (it.get("topics") or []) if str(t).strip()],
                        "lesson_ids": valid_lids,
                        "figures": [],
                    }
                )
        else:
            # Files (PDF/images): prepare with force_render=True on PDFs so formulas & vector figures are preserved
            src_files = mat.get("source_files") or []
            if not src_files:
                raise ValueError("Nessun file sorgente presente per l'estrazione.")
            with tempfile.TemporaryDirectory(prefix="teo_exam_extract_") as tmp_dir:
                prep_dir = Path(tmp_dir)
                image_entries: list[dict[str, Any]] = []
                digital_blocks: list[str] = []
                next_img_idx = 0

                def _prepare_files():
                    nonlocal next_img_idx
                    for f_entry in src_files:
                        fpath = Path(f_entry["path"])
                        if not fpath.is_file():
                            continue
                        ext = fpath.suffix.lower()
                        if ext == ".pdf":
                            pdf_res = pdf_utils.prepare_pdf_hybrid(
                                fpath,
                                prep_dir,
                                start_image_index=next_img_idx,
                                force_render=True,
                            )
                            for img in pdf_res["images"]:
                                image_entries.append(img)
                            for pg in pdf_res["pages"]:
                                if (pg.get("text") or "").strip():
                                    digital_blocks.append(f"[{fpath.name} - Pag. {pg['pageNumber']}]\n{pg['text']}")
                            next_img_idx += len(pdf_res["images"])
                        else:
                            opt_path = prep_dir / f"exam_{next_img_idx:04d}.jpg"
                            opt_meta = image_optimizer.prepare_image_for_vision(fpath, opt_path)
                            image_entries.append(
                                {
                                    "imageIndex": next_img_idx,
                                    "pageNumber": next_img_idx + 1,
                                    "sourceName": fpath.name,
                                    "path": str(opt_path),
                                    "mode": "photo",
                                    "optMeta": opt_meta,
                                }
                            )
                            next_img_idx += 1

                await asyncio.to_thread(_prepare_files)
                if not image_entries and not digital_blocks:
                    raise ValueError("Impossibile preparare i file per l'analisi Vision.")

                # Chunk images by PDF_PAGES_PER_ANALYSIS to respect image limits & timeouts
                chunk_size = max(1, int(config.PDF_PAGES_PER_ANALYSIS))
                num_chunks = max(1, math.ceil(len(image_entries) / chunk_size)) if image_entries else 1
                num_chunks = min(num_chunks, int(config.PDF_MAX_ANALYSIS_PARTS))
                all_src_imgs = [Path(e["path"]) for e in image_entries]

                item_counter = 0
                for c_idx in range(num_chunks):
                    start_i = c_idx * chunk_size
                    end_i = len(image_entries) if c_idx == num_chunks - 1 else (c_idx + 1) * chunk_size
                    chunk_imgs = image_entries[start_i:end_i] if image_entries else []
                    # Pair relevant digital text blocks by chunk window
                    chunk_txt = digital_blocks[start_i:end_i] if len(digital_blocks) == len(image_entries) else (digital_blocks if c_idx == 0 else [])
                    part_lbl = f"parte {c_idx + 1} di {num_chunks}" if num_chunks > 1 else ""

                    prompt = exam_prompts.build_exam_extraction_prompt(
                        course_name=course["name"],
                        material_title=mat["title"],
                        exam_type=mat["exam_type"],
                        has_solution=has_sol,
                        image_entries=chunk_imgs,
                        digital_text_blocks=chunk_txt,
                        lessons_catalog=lessons_catalog,
                        course_notation=course_notation,
                        part_label=part_lbl,
                    )
                    payload, _ = await agy_client.run_prompt_json(
                        prompt=prompt,
                        schema=exam_prompts.EXAM_EXTRACTION_SCHEMA,
                        model=model,
                        cwd=str(prep_dir),
                        purpose="esame_estrazione",
                        add_dirs=[prep_dir],
                        timeout=260.0,
                    )
                    if detected_duration <= 0:
                        try:
                            cand_dur = int(payload.get("detected_duration_minutes") or 0)
                            if cand_dur > 0:
                                detected_duration = min(cand_dur, 600)
                        except (TypeError, ValueError):
                            pass
                    for raw_it in payload.get("items") or []:
                        if not isinstance(raw_it, dict):
                            continue
                        item_counter += 1
                        p_md = str(raw_it.get("prompt_md") or "").strip()
                        raw_figs = raw_it.get("figures") or []
                        p_md, saved_figs = await asyncio.to_thread(
                            _crop_exam_item_figures,
                            raw_figs,
                            all_src_imgs,
                            course_id,
                            material_id,
                            item_counter,
                            p_md,
                        )
                        valid_lids = [str(x) for x in (raw_it.get("matched_lesson_ids") or []) if str(x) in lesson_map]
                        extracted_items.append(
                            {
                                "item_type": raw_it.get("item_type") if raw_it.get("item_type") in ("scritto", "orale") else ("orale" if mat["exam_type"] == "orale" else "scritto"),
                                "order_index": item_counter,
                                "title": str(raw_it.get("title") or f"Esercizio {item_counter}").strip(),
                                "prompt_md": p_md,
                                "solution_md": str(raw_it.get("solution_md") or "").strip(),
                                "points": str(raw_it.get("points") or "").strip(),
                                "difficulty": raw_it.get("difficulty") if raw_it.get("difficulty") in VALID_DIFFICULTIES else "esame",
                                "topics": [str(t).strip() for t in (raw_it.get("topics") or []) if str(t).strip()],
                                "lesson_ids": valid_lids,
                                "figures": saved_figs,
                            }
                        )

        def _persist_items():
            ts = now_iso()
            with get_db() as conn:
                # Remove old items if re-extracting
                for old in conn.execute("SELECT id FROM exam_bank_items WHERE material_id = ?", (material_id,)).fetchall():
                    record_deletion(conn, "exam_bank_items", old["id"], ts)
                conn.execute("DELETE FROM exam_bank_items WHERE material_id = ?", (material_id,))

                for it in extracted_items:
                    if not it["prompt_md"]:
                        continue
                    conn.execute(
                        """INSERT INTO exam_bank_items
                           (id, course_id, material_id, item_type, order_index, title, prompt_md, solution_md,
                            figures_json, topics_json, lesson_ids_json, points, difficulty, created_at, updated_at)
                           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                        (
                            new_id(),
                            course_id,
                            material_id,
                            it["item_type"],
                            it["order_index"],
                            it["title"],
                            it["prompt_md"],
                            it["solution_md"],
                            json.dumps(it["figures"], ensure_ascii=False),
                            json.dumps(it["topics"], ensure_ascii=False),
                            json.dumps(it["lesson_ids"], ensure_ascii=False),
                            it["points"],
                            it["difficulty"],
                            ts,
                            ts,
                        ),
                    )
                if detected_duration > 0:
                    conn.execute(
                        "UPDATE exam_materials SET extraction_status = 'ready', extraction_error = '', "
                        "duration_minutes = COALESCE(duration_minutes, ?), updated_at = ? WHERE id = ?",
                        (detected_duration, ts, material_id),
                    )
                else:
                    conn.execute(
                        "UPDATE exam_materials SET extraction_status = 'ready', extraction_error = '', updated_at = ? WHERE id = ?",
                        (ts, material_id),
                    )

        await asyncio.to_thread(_persist_items)
        sync_client.schedule_push()
    except Exception as exc:
        logger.exception("Errore estrazione materiale esame %s", material_id)
        err_msg = str(exc) or type(exc).__name__

        def _mark_failed():
            with get_db() as conn:
                conn.execute(
                    "UPDATE exam_materials SET extraction_status = 'failed', extraction_error = ?, updated_at = ? WHERE id = ?",
                    (err_msg[:500], now_iso(), material_id),
                )

        await asyncio.to_thread(_mark_failed)
        sync_client.schedule_push()


def start_material_extraction(material_id: str) -> None:
    """Spawn background extraction task if not already running."""
    prev = _ACTIVE_EXTRACTION_TASKS.get(material_id)
    if prev and not prev.done():
        return
    task = asyncio.create_task(extract_exam_material_async(material_id))
    _ACTIVE_EXTRACTION_TASKS[material_id] = task
    task.add_done_callback(lambda _t: _ACTIVE_EXTRACTION_TASKS.pop(material_id, None))


def _format_session_markdown_for_obsidian(
    course: dict[str, Any],
    session: dict[str, Any],
    messages: list[dict[str, Any]],
) -> str:
    lines: list[str] = [f"# {session['title']}", ""]
    lines.append(f"- **Corso**: {course['name']}")
    lines.append(f"- **Modalità**: {session['mode']}")
    lines.append(f"- **Difficoltà**: {session.get('difficulty', 'esame')}")
    lines.append(f"- **Stato**: {session.get('status', 'in_corso')}")
    lines.append("")

    exercises = session.get("exercises") or []
    if session["mode"] in ("written_single", "written_mock"):
        for idx, ex in enumerate(exercises, start=1):
            lines.append(f"## Esercizio {idx} — {ex.get('title', '')}")
            if ex.get("points"):
                lines.append(f"*Punteggio: {ex['points']}*")
            lines.append("")
            lines.append(ex.get("statement_md") or "")
            lines.append("")
            if (ex.get("user_answer_md") or "").strip():
                lines.append("### Mio svolgimento")
                lines.append(ex["user_answer_md"].strip())
                lines.append("")
            if ex.get("grading"):
                g = ex["grading"]
                lines.append(f"### Correzione AI ({g.get('score')}/{g.get('max_score')} — {g.get('verdict')})")
                lines.append(g.get("feedback_md") or "")
                lines.append("")
            if (ex.get("solution_md") or "").strip():
                lines.append("### Soluzione")
                lines.append(ex["solution_md"].strip())
                lines.append("")
    elif session["mode"] == "oral_cards":
        for idx, card in enumerate(exercises, start=1):
            lines.append(f"## Domanda {idx} — {card.get('title', '')}")
            lines.append(card.get("question_md") or "")
            lines.append("")
            if card.get("key_points"):
                lines.append("### Punti chiave")
                for kp in card["key_points"]:
                    lines.append(f"- {kp}")
                lines.append("")
            if card.get("common_traps"):
                lines.append("### Trappole comuni")
                for tr in card["common_traps"]:
                    lines.append(f"- {tr}")
                lines.append("")
            if (card.get("model_answer_md") or "").strip():
                lines.append("### Risposta modello")
                lines.append(card["model_answer_md"].strip())
                lines.append("")
    elif session["mode"] == "oral_interview":
        lines.append("## Trascrizione Colloquio Orale")
        lines.append("")
        for m in messages:
            who = "Studente" if m["role"] == "user" else "Commissione"
            lines.append(f"**{who}**:\n\n{m['content']}\n")
        if session.get("evaluation"):
            ev = session["evaluation"]
            lines.append(f"## Valutazione Finale — {ev.get('score_30')}/30 ({ev.get('verdict')})")
            lines.append(ev.get("summary") or "")
            lines.append("")
            if (ev.get("study_plan_md") or "").strip():
                lines.append("### Piano di ripasso")
                lines.append(ev["study_plan_md"].strip())

    return "\n".join(lines).strip() + "\n"


def export_session_to_obsidian(conn, session_id: str) -> dict[str, Any]:
    """Export an exam session to `<course_folder>/Esami/<date> - <title>.md` without polluting lessons."""
    srow = conn.execute("SELECT * FROM exam_sessions WHERE id = ?", (session_id,)).fetchone()
    if not srow:
        raise LookupError("Sessione d'esame non trovata.")
    session = _session_row_to_dict(srow)
    crow = conn.execute("SELECT * FROM courses WHERE id = ?", (session["course_id"],)).fetchone()
    if not crow:
        raise LookupError("Corso non trovato.")
    course = dict(crow)

    raw_vault = get_setting(conn, "vault_path", config.DEFAULT_VAULT_PATH)
    vault_root = Path(raw_vault).expanduser().resolve()
    if not vault_root.is_dir():
        raise FileNotFoundError(f"Vault Obsidian non trovato: {vault_root}")

    course_folder = (course.get("obsidian_folder") or "").strip().strip("/")
    if not course_folder:
        course_folder = f"Uni/{obsidian.sanitize_filename(course['name'])}"

    msgs = [
        dict(r)
        for r in conn.execute(
            "SELECT * FROM exam_session_messages WHERE session_id = ? ORDER BY created_at ASC, id ASC",
            (session_id,),
        ).fetchall()
    ]

    body_md = _format_session_markdown_for_obsidian(course, session, msgs)
    date_part = (session.get("created_at") or now_iso())[:10]
    safe_title = obsidian.sanitize_filename(session["title"], fallback="Sessione Esame")[:80]
    rel_path = session.get("obsidian_rel_path") or f"{course_folder}/Esami/{date_part} - {safe_title}.md"
    target_path = obsidian.safe_vault_path(vault_root, rel_path)

    existing_meta: dict[str, Any] = {}
    if target_path.is_file():
        obsidian.backup_vault_file(vault_root, target_path)
        existing_meta, _ = obsidian.parse_frontmatter(
            target_path.read_text(encoding="utf-8", errors="replace")
        )

    meta = dict(existing_meta)
    meta["title"] = session["title"]
    meta["course"] = course["name"]
    meta["mode"] = session["mode"]
    meta["date"] = date_part
    meta["source"] = "Teo"
    meta["tags"] = sorted(set(list(meta.get("tags") or []) + ["esame", session["mode"]]))

    full_text = obsidian.serialize_frontmatter(meta, body_md)
    obsidian._atomic_write_text(target_path, full_text)

    actual_rel = str(target_path.relative_to(vault_root))
    conn.execute(
        "UPDATE exam_sessions SET obsidian_rel_path = ?, updated_at = ? WHERE id = ?",
        (actual_rel, now_iso(), session_id),
    )
    return {"ok": True, "rel_path": actual_rel}


def get_course_exam_profile(conn, course_id: str) -> dict[str, Any]:
    """Return normalized course exam profile, defaults, playbook, and dynamic staleness metrics."""
    row = conn.execute(
        "SELECT * FROM course_exam_profiles WHERE course_id = ?", (course_id,)
    ).fetchone()
    if row:
        d = dict(row)
        profile_raw = d.pop("profile_json", None)
        playbook_raw = d.pop("playbook_json", None)
        prefs_raw = d.pop("default_strategy_prefs_json", "[]")
        profile_obj = json.loads(profile_raw) if profile_raw else None
        playbook_obj = json.loads(playbook_raw) if playbook_raw else None
        prefs = exam_prompts.normalize_strategy_prefs(json.loads(prefs_raw or "[]"))
        default_dur = d.get("default_written_duration_minutes")
        default_dur = int(default_dur) if default_dur is not None and int(default_dur) > 0 else None
        result = {
            "course_id": course_id,
            "default_written_duration_minutes": default_dur,
            "default_strategy_prefs": prefs,
            "default_strategy_notes": d.get("default_strategy_notes") or "",
            "profile": profile_obj,
            "profile_updated_at": d.get("profile_updated_at") or "",
            "analyzed_material_count": int(d.get("analyzed_material_count") or 0),
            "analyzed_item_count": int(d.get("analyzed_item_count") or 0),
            "playbook": playbook_obj,
            "playbook_updated_at": d.get("playbook_updated_at") or "",
            "obsidian_rel_path": d.get("obsidian_rel_path") or "",
            "updated_at": d.get("updated_at") or "",
        }
    else:
        result = {
            "course_id": course_id,
            "default_written_duration_minutes": None,
            "default_strategy_prefs": [],
            "default_strategy_notes": "",
            "profile": None,
            "profile_updated_at": "",
            "analyzed_material_count": 0,
            "analyzed_item_count": 0,
            "playbook": None,
            "playbook_updated_at": "",
            "obsidian_rel_path": "",
            "updated_at": "",
        }

    # Dynamic staleness & duration suggestion
    mat_rows = conn.execute(
        "SELECT duration_minutes, extraction_status, updated_at FROM exam_materials WHERE course_id = ?",
        (course_id,),
    ).fetchall()
    ready_mat_count = sum(1 for r in mat_rows if r["extraction_status"] == "ready")
    known_durations = [
        int(r["duration_minutes"])
        for r in mat_rows
        if r["duration_minutes"] is not None and int(r["duration_minutes"]) > 0
    ]
    item_agg = conn.execute(
        "SELECT COUNT(*) AS cnt FROM exam_bank_items WHERE course_id = ?",
        (course_id,),
    ).fetchone()
    total_items = int(item_agg["cnt"] or 0) if item_agg else 0
    latest_mat_ts = max(
        (str(r["updated_at"] or "") for r in mat_rows if r["extraction_status"] == "ready"),
        default="",
    )

    prof = result["profile"]
    profile_stale = False
    if total_items > 0:
        if prof is None:
            profile_stale = True
        elif (
            ready_mat_count != result["analyzed_material_count"]
            or total_items != result["analyzed_item_count"]
            or (latest_mat_ts and result["profile_updated_at"] and latest_mat_ts > result["profile_updated_at"])
        ):
            profile_stale = True

    suggested_dur: int | None = None
    if known_durations:
        suggested_dur = int(round(statistics.median(known_durations)))
    elif isinstance(prof, dict) and int(prof.get("typical_duration_minutes") or 0) > 0:
        suggested_dur = int(prof["typical_duration_minutes"])

    result["ready_material_count"] = ready_mat_count
    result["total_item_count"] = total_items
    result["known_durations"] = sorted(known_durations)
    result["suggested_duration_minutes"] = suggested_dur
    result["profile_stale"] = profile_stale
    return result


def upsert_course_exam_profile(conn, course_id: str, **fields: Any) -> dict[str, Any]:
    """Insert or update columns on course_exam_profiles and return refreshed normalized dict."""
    ts = now_iso()
    existing = conn.execute(
        "SELECT * FROM course_exam_profiles WHERE course_id = ?", (course_id,)
    ).fetchone()
    if not existing:
        conn.execute(
            """INSERT INTO course_exam_profiles
               (course_id, default_written_duration_minutes, default_strategy_prefs_json,
                default_strategy_notes, profile_json, profile_updated_at,
                analyzed_material_count, analyzed_item_count, playbook_json,
                playbook_updated_at, obsidian_rel_path, updated_at)
               VALUES (?, NULL, '[]', '', NULL, '', 0, 0, NULL, '', '', ?)""",
            (course_id, ts),
        )
    allowed_cols = {
        "default_written_duration_minutes",
        "default_strategy_prefs_json",
        "default_strategy_notes",
        "profile_json",
        "profile_updated_at",
        "analyzed_material_count",
        "analyzed_item_count",
        "playbook_json",
        "playbook_updated_at",
        "obsidian_rel_path",
    }
    updates = {k: v for k, v in fields.items() if k in allowed_cols}
    if updates:
        set_sql = ", ".join(f"{k} = ?" for k in updates) + ", updated_at = ?"
        conn.execute(
            f"UPDATE course_exam_profiles SET {set_sql} WHERE course_id = ?",
            (*updates.values(), ts, course_id),
        )
    return get_course_exam_profile(conn, course_id)


def format_exam_profile_digest(profile_obj: dict[str, Any] | None, max_chars: int = 4500) -> str:
    """Render a compact text digest of the saved course exam profile for prompt injection."""
    if not isinstance(profile_obj, dict) or not profile_obj:
        return ""
    lines: list[str] = []
    dur = int(profile_obj.get("typical_duration_minutes") or 0)
    cnt = int(profile_obj.get("typical_exercise_count") or 0)
    if dur > 0 or cnt > 0:
        parts = []
        if dur > 0:
            parts.append(f"durata tipica scritta ~{dur} min")
        if cnt > 0:
            parts.append(f"~{cnt} esercizi per appello")
        lines.append("Struttura media: " + ", ".join(parts) + ".")
    summary = (profile_obj.get("summary_md") or "").strip()
    if summary:
        lines.append(summary[:900])
    archs = profile_obj.get("recurring_archetypes") or []
    if archs:
        lines.append("\nArchetipi ricorrenti:")
        for a in archs[:12]:
            if not isinstance(a, dict):
                continue
            pts = a.get("typical_points") or ""
            mins = int(a.get("typical_minutes") or 0)
            meta = ", ".join(x for x in [a.get("frequency") or "", a.get("item_type") or "", pts, f"{mins} min" if mins > 0 else ""] if x)
            lines.append(f"- **{a.get('name', '')}** ({meta}): {(a.get('description_md') or '')[:220]}")
    weights = profile_obj.get("topic_weights") or []
    if weights:
        lines.append("\nPesi argomenti:")
        for w in weights[:12]:
            if not isinstance(w, dict):
                continue
            lines.append(f"- {w.get('topic', '')}: ~{w.get('weight_pct', 0)}%")
    traps = profile_obj.get("professor_style_traps") or []
    if traps:
        lines.append("\nTrappole/stile docente:")
        for tr in traps[:8]:
            lines.append(f"- {str(tr)[:200]}")
    text = "\n".join(lines).strip()
    return text[:max_chars] if len(text) > max_chars else text


def build_all_exams_digest_for_profile(
    materials: list[dict[str, Any]],
    items: list[dict[str, Any]],
    lesson_map: dict[str, dict[str, Any]],
    max_chars: int = 42000,
) -> str:
    """Build a balanced digest covering ALL uploaded exam materials and bank items."""
    lines: list[str] = ["#### MATERIALI / APPELLI CARICATI"]
    mat_by_id: dict[str, dict[str, Any]] = {}
    for m in materials:
        mat_by_id[str(m["id"])] = m
        dur = f", durata: {m['duration_minutes']} min" if m.get("duration_minutes") else ""
        dt = f", data: {m['exam_date']}" if m.get("exam_date") else ""
        lines.append(f"- **{m['title']}** (tipo: {m.get('exam_type', 'scritto')}{dt}{dur})")

    lines.append("\n#### ESERCIZI E DOMANDE ESTRATTE")
    per_item_cap = max(350, min(1400, (max_chars - 3000) // max(1, len(items))))
    for idx, it in enumerate(items, start=1):
        m_info = mat_by_id.get(str(it.get("material_id") or ""))
        m_lbl = f" [da: {m_info['title']}]" if m_info else ""
        mapped_labels = []
        for lid in it.get("lesson_ids") or []:
            linfo = lesson_map.get(str(lid))
            if linfo:
                pref = linfo.get("number_prefix") or ""
                mapped_labels.append(f"{pref} {linfo.get('title', '')}".strip())
        map_str = f" | Lezioni: {', '.join(mapped_labels)}" if mapped_labels else ""
        prompt_snip = (it.get("prompt_md") or "").strip()[:per_item_cap]
        block = (
            f"**{idx}. [{it.get('item_type', 'scritto')}] {it.get('title', '')}**"
            f" (punti: {it.get('points') or '-'}, difficoltà: {it.get('difficulty', 'esame')}){m_lbl}{map_str}\n"
            f"{prompt_snip}"
        )
        lines.append(block)

    text = "\n\n".join(lines).strip()
    return text[:max_chars] if len(text) > max_chars else text


_FREQ_LABELS = {
    "molto_alta": "Molto alta",
    "alta": "Alta",
    "media": "Media",
    "bassa": "Bassa",
}


def _human_freq(raw: str | None) -> str:
    k = str(raw or "").strip().lower()
    return _FREQ_LABELS.get(k, str(raw or "").strip().capitalize())


def _md_table_cell(text: str | None) -> str:
    """Flatten newlines and escape raw vertical bars so Markdown tables stay intact."""
    s = re.sub(r"\s+", " ", str(text or "").strip())
    return s.replace("|", "\\|")


def _callout_block(
    kind: str,
    title: str,
    body_lines: list[str],
    *,
    collapsible: bool = False,
    expanded: bool = False,
) -> list[str]:
    marker = ""
    if collapsible:
        marker = "+" if expanded else "-"
    out = [f"> [!{kind}]{marker} {title}".rstrip()]
    for ln in body_lines:
        out.append(f"> {ln}" if ln else ">")
    return out


def _demote_md_headings(text: str, min_level: int = 4) -> str:
    """Prevent AI-emitted ## / ### headings inside a section from flattening the outline."""
    def _rep(m: re.Match[str]) -> str:
        hashes = m.group(1)
        level = max(len(hashes), min_level)
        level = min(level, 6)
        return ("#" * level) + " " + m.group(2)

    return re.sub(r"^(#{1,6})\s+(.+)$", _rep, text or "", flags=re.MULTILINE)


def _format_profile_playbook_markdown(course: dict[str, Any], ep: dict[str, Any]) -> str:
    prof = ep.get("profile") if isinstance(ep.get("profile"), dict) else None
    pb = ep.get("playbook") if isinstance(ep.get("playbook"), dict) else None

    lines: list[str] = [f"# Profilo & Strategia Esame — {course['name']}", ""]

    # Quick-glance callout
    overview_lines: list[str] = []
    meta_bits: list[str] = []
    dur_std = ep.get("default_written_duration_minutes") or (prof.get("typical_duration_minutes") if prof else None)
    if dur_std:
        meta_bits.append(f"**Durata scritta:** {dur_std} min")
    if prof and prof.get("typical_exercise_count"):
        meta_bits.append(f"**Esercizi medi:** ~{prof['typical_exercise_count']}")
    if ep.get("analyzed_material_count"):
        meta_bits.append(
            f"**Campione:** {ep['analyzed_material_count']} appelli ({ep.get('analyzed_item_count', 0)} item)"
        )
    if meta_bits:
        overview_lines.append("- " + " · ".join(meta_bits))
    if ep.get("default_strategy_prefs"):
        labels = [
            p["label"]
            for p in exam_prompts.STRATEGY_PRESETS
            if p["id"] in ep["default_strategy_prefs"]
        ]
        if labels:
            overview_lines.append(f"- **Obiettivi operativi:** {' · '.join(labels)}")
    if (ep.get("default_strategy_notes") or "").strip():
        overview_lines.append(f"- **Note:** {ep['default_strategy_notes'].strip()}")

    nav_links: list[str] = []
    if prof:
        nav_links.append("[[#1. Profilo degli appelli|Profilo]]")
        if prof.get("recurring_archetypes"):
            nav_links.append("[[#Archetipi ricorrenti|Archetipi]]")
        if prof.get("professor_style_traps"):
            nav_links.append("[[#Trappole tipiche del docente|Trappole]]")
    if pb:
        nav_links.append("[[#2. Playbook strategico|Playbook]]")
        if pb.get("anti_error_checklist"):
            nav_links.append("[[#Checklist anti-errore finale|Checklist]]")
        if pb.get("out_of_scope_warnings"):
            nav_links.append("[[#Argomenti ancora fuori perimetro|Fuori perimetro]]")
    if nav_links:
        overview_lines.append("")
        overview_lines.append("**Navigazione:** " + " · ".join(nav_links))

    if overview_lines:
        lines.extend(_callout_block("abstract", "Colpo d'occhio", overview_lines))
        lines.append("")

    if prof:
        lines.extend(["---", "", "## 1. Profilo degli appelli", ""])
        if (prof.get("summary_md") or "").strip():
            lines.append(_demote_md_headings(prof["summary_md"].strip(), min_level=4))
            lines.append("")
        if (prof.get("typical_structure_md") or "").strip():
            lines.append("### Struttura tipica")
            lines.append("")
            lines.append(_demote_md_headings(prof["typical_structure_md"].strip(), min_level=4))
            lines.append("")
        if prof.get("topic_weights"):
            lines.extend(["### Peso stimato degli argomenti", ""])
            lines.append("| Argomento | Peso | Note |")
            lines.append("| :--- | :---: | :--- |")
            for w in prof["topic_weights"]:
                if not isinstance(w, dict):
                    continue
                lines.append(
                    f"| **{_md_table_cell(w.get('topic', ''))}** | ~{int(w.get('weight_pct') or 0)}% | {_md_table_cell(w.get('notes', ''))} |"
                )
            lines.append("")
        if prof.get("recurring_archetypes"):
            lines.extend(["### Archetipi ricorrenti", ""])
            for idx, a in enumerate(prof["recurring_archetypes"], start=1):
                if not isinstance(a, dict):
                    continue
                meta_parts = [f"**{_human_freq(a.get('frequency'))}**"]
                if a.get("item_type"):
                    meta_parts.append(str(a["item_type"]).capitalize())
                if a.get("typical_points"):
                    meta_parts.append(str(a["typical_points"]))
                if a.get("typical_minutes"):
                    meta_parts.append(f"~{a['typical_minutes']} min")
                body: list[str] = []
                desc = (a.get("description_md") or "").strip()
                if desc:
                    body.extend(desc.splitlines())
                pitfalls = [str(pf).strip() for pf in (a.get("common_pitfalls") or []) if str(pf).strip()]
                if pitfalls:
                    body.append("")
                    body.append("**Trappole chiave:**")
                    for pf in pitfalls:
                        body.append(f"- {pf}")
                lines.extend(
                    _callout_block(
                        "bug",
                        f"{idx}. {a.get('name', '')} — " + " · ".join(meta_parts),
                        body,
                        collapsible=True,
                    )
                )
                lines.append("")
        if prof.get("professor_style_traps"):
            lines.extend(["### Trappole tipiche del docente", ""])
            for tr in prof["professor_style_traps"]:
                lines.append(f"- {str(tr).strip()}")
            lines.append("")

    if pb:
        pb_title = (pb.get("title") or "Playbook strategico").strip()
        lines.extend(["---", "", f"## 2. Playbook strategico — {pb_title}" if pb_title.lower() != "playbook strategico" else "## 2. Playbook strategico", ""])
        if (pb.get("overview_md") or "").strip():
            lines.append(_demote_md_headings(pb["overview_md"].strip(), min_level=4))
            lines.append("")
        if pb.get("attack_order"):
            lines.extend(["### Ordine d'attacco consigliato", ""])
            lines.append("| # | Blocco | Min | Strategia |")
            lines.append("| :-: | :--- | :---: | :--- |")
            for st in pb["attack_order"]:
                if not isinstance(st, dict):
                    continue
                lines.append(
                    f"| **{st.get('step', '-')}** | **{_md_table_cell(st.get('target_archetype', ''))}** | ~{int(st.get('recommended_minutes') or 0)} | {_md_table_cell(st.get('why_md', ''))} |"
                )
            lines.append("")
        if pb.get("archetype_strategies"):
            lines.extend(["### Strategia per archetipo", ""])
            for idx, s in enumerate(pb["archetype_strategies"], start=1):
                if not isinstance(s, dict):
                    continue
                name = str(s.get("archetype_name") or f"Archetipo {idx}").strip()
                lines.extend([f"#### {idx}. {name}", ""])
                method = str(s.get("recommended_method") or "").strip()
                why = str(s.get("why_best_for_constraints_md") or "").strip()
                if method or why:
                    tip_body: list[str] = []
                    if method:
                        tip_body.append(method)
                    if why:
                        if tip_body:
                            tip_body.append("")
                        tip_body.extend(why.splitlines())
                    lines.extend(_callout_block("tip", "Metodo consigliato", tip_body))
                    lines.append("")
                if (s.get("step_by_step_plan_md") or "").strip():
                    lines.append(_demote_md_headings(s["step_by_step_plan_md"].strip(), min_level=5))
                    lines.append("")
                shortcuts = [str(sc).strip() for sc in (s.get("shortcuts_and_checks") or []) if str(sc).strip()]
                if shortcuts:
                    lines.extend(
                        _callout_block(
                            "tip",
                            "Scorciatoie e verifiche rapide",
                            [f"- {sc}" for sc in shortcuts],
                            collapsible=True,
                        )
                    )
                    lines.append("")
                mistakes = [str(av).strip() for av in (s.get("avoid_mistakes") or []) if str(av).strip()]
                if mistakes:
                    lines.extend(
                        _callout_block(
                            "warning",
                            "Errori da evitare",
                            [f"- {av}" for av in mistakes],
                            collapsible=True,
                        )
                    )
                    lines.append("")
        if pb.get("anti_error_checklist"):
            lines.extend(["---", "", "### Checklist anti-errore finale", ""])
            lines.extend(
                _callout_block(
                    "check",
                    "Controllo rapido prima di consegnare",
                    [f"- [ ] {str(ch).strip()}" for ch in pb["anti_error_checklist"] if str(ch).strip()],
                )
            )
            lines.append("")
        if pb.get("out_of_scope_warnings"):
            lines.extend(["### Argomenti ancora fuori perimetro", ""])
            lines.extend(
                _callout_block(
                    "danger",
                    "Non ancora coperti dalle lezioni autorizzate",
                    [f"- {str(w).strip()}" for w in pb["out_of_scope_warnings"] if str(w).strip()],
                )
            )
            lines.append("")

    return "\n".join(lines).strip() + "\n"


def export_profile_playbook_to_obsidian(conn, course_id: str) -> dict[str, Any]:
    """Export the course exam profile and playbook into `<course_folder>/Esami/`."""
    crow = conn.execute("SELECT * FROM courses WHERE id = ?", (course_id,)).fetchone()
    if not crow:
        raise LookupError("Corso non trovato.")
    course = dict(crow)
    ep = get_course_exam_profile(conn, course_id)
    if not ep.get("profile") and not ep.get("playbook"):
        raise ValueError("Genera prima il Profilo Esame o il Playbook Strategico da esportare.")

    raw_vault = get_setting(conn, "vault_path", config.DEFAULT_VAULT_PATH)
    vault_root = Path(raw_vault).expanduser().resolve()
    if not vault_root.is_dir():
        raise FileNotFoundError(f"Vault Obsidian non trovato: {vault_root}")

    course_folder = (course.get("obsidian_folder") or "").strip().strip("/")
    if not course_folder:
        course_folder = f"Uni/{obsidian.sanitize_filename(course['name'])}"

    safe_course = obsidian.sanitize_filename(course["name"], fallback="Corso")[:60]
    rel_path = ep.get("obsidian_rel_path") or f"{course_folder}/Esami/Strategia e Profilo Esame - {safe_course}.md"
    target_path = obsidian.safe_vault_path(vault_root, rel_path)

    existing_meta: dict[str, Any] = {}
    if target_path.is_file():
        obsidian.backup_vault_file(vault_root, target_path)
        existing_meta, _ = obsidian.parse_frontmatter(
            target_path.read_text(encoding="utf-8", errors="replace")
        )

    meta = dict(existing_meta)
    meta["title"] = f"Profilo & Strategia Esame - {course['name']}"
    meta["course"] = course["name"]
    meta["date"] = now_iso()[:10]
    meta["source"] = "Teo"
    meta["tags"] = sorted(set(list(meta.get("tags") or []) + ["esame", "strategia"]))

    body_md = _format_profile_playbook_markdown(course, ep)
    obsidian._atomic_write_text(target_path, obsidian.serialize_frontmatter(meta, body_md))

    actual_rel = str(target_path.relative_to(vault_root))
    upsert_course_exam_profile(conn, course_id, obsidian_rel_path=actual_rel)
    return {"ok": True, "rel_path": actual_rel}
