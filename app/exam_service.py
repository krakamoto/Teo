from __future__ import annotations

import asyncio
import json
import logging
import math
import re
import shutil
import statistics
import tempfile
import time
import weakref
from contextlib import aclosing
from datetime import date
from pathlib import Path
from typing import Any, Callable, Sequence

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
_ACTIVE_GENERATION_TASKS: dict[str, asyncio.Task] = {}
_ACTIVE_SOLUTION_TASKS: dict[str, asyncio.Task] = {}
_GENERATION_PROGRESS: dict[str, dict[str, Any]] = {}
_SOLUTION_PROGRESS: dict[str, dict[str, Any]] = {}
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

    # Past exam session errors (written grading errors, oral evaluation gaps, self_rating='rivedere')
    exam_rows = conn.execute(
        "SELECT id, mode, exercises_json, evaluation_json FROM exam_sessions "
        "WHERE course_id = ? AND status NOT IN ('generating', 'failed') "
        "ORDER BY updated_at DESC LIMIT 12",
        (course_id,),
    ).fetchall()
    exam_error_count = 0
    review_count = 0
    seen_exam_err: set[tuple[str, str]] = set()
    for er in exam_rows:
        if exam_error_count >= 12 and review_count >= 6:
            break
        try:
            exs = json.loads(er["exercises_json"] or "[]")
        except Exception:
            exs = []
        for ex in exs:
            if not isinstance(ex, dict):
                continue
            ex_lids = [str(x) for x in (ex.get("lesson_ids") or []) if str(x) in allowed_ids]
            fallback_lid = ex_lids[0] if ex_lids else ""
            grading = ex.get("grading")
            grading_errors = grading.get("errors") if isinstance(grading, dict) else None
            if isinstance(grading_errors, list) and grading_errors:
                for gerr in grading_errors:
                    if exam_error_count >= 12:
                        break
                    if not isinstance(gerr, dict):
                        continue
                    raw_lid = str(gerr.get("lesson_id") or "").strip()
                    lid = raw_lid if raw_lid in allowed_ids else fallback_lid
                    if not lid:
                        continue
                    topic = str(gerr.get("topic") or "Errore").strip()
                    detail = str(gerr.get("detail") or "").strip()
                    ekey = (lid, topic[:80].lower())
                    if ekey in seen_exam_err:
                        continue
                    seen_exam_err.add(ekey)
                    exam_error_count += 1
                    if lid not in seen_weak_lids:
                        seen_weak_lids.add(lid)
                        weak_lesson_ids.append(lid)
                    linfo = lesson_map.get(lid) or {}
                    pref = linfo.get("number_prefix") or ""
                    lines.append(
                        f"- [Errore esame {pref} {linfo.get('title', '')}] **{topic}**: {detail[:240]}"
                    )
            elif review_count < 6 and fallback_lid:
                verdict = str(grading.get("verdict") or "") if isinstance(grading, dict) else ""
                if ex.get("self_rating") == "rivedere" or verdict in ("errato", "parziale"):
                    ex_title = str(ex.get("title") or "Esercizio").strip()
                    ekey = (fallback_lid, ex_title[:80].lower())
                    if ekey not in seen_exam_err:
                        seen_exam_err.add(ekey)
                        review_count += 1
                        if fallback_lid not in seen_weak_lids:
                            seen_weak_lids.add(fallback_lid)
                            weak_lesson_ids.append(fallback_lid)
                        linfo = lesson_map.get(fallback_lid) or {}
                        pref = linfo.get("number_prefix") or ""
                        lines.append(
                            f"- [Esercizio da rivedere {pref} {linfo.get('title', '')}] {ex_title[:160]}"
                        )

        eval_raw = er["evaluation_json"]
        if eval_raw and exam_error_count < 12:
            try:
                eval_obj = json.loads(eval_raw)
            except Exception:
                eval_obj = None
            gaps = eval_obj.get("gaps") if isinstance(eval_obj, dict) else None
            if isinstance(gaps, list):
                for gap in gaps:
                    if exam_error_count >= 12:
                        break
                    if not isinstance(gap, dict):
                        continue
                    lid = str(gap.get("lesson_id") or "").strip()
                    if lid not in allowed_ids:
                        continue
                    topic = str(gap.get("topic") or "Lacuna").strip()
                    detail = str(gap.get("detail") or "").strip()
                    ekey = (lid, topic[:80].lower())
                    if ekey in seen_exam_err:
                        continue
                    seen_exam_err.add(ekey)
                    exam_error_count += 1
                    if lid not in seen_weak_lids:
                        seen_weak_lids.add(lid)
                        weak_lesson_ids.append(lid)
                    linfo = lesson_map.get(lid) or {}
                    pref = linfo.get("number_prefix") or ""
                    lines.append(
                        f"- [Lacuna orale {pref} {linfo.get('title', '')}] **{topic}**: {detail[:240]}"
                    )

    text = "\n".join(lines) if lines else "(Nessun dubbio aperto o errore quiz recente nel perimetro selezionato.)"
    if len(text) > max_chars:
        text = text[:max_chars].rstrip() + "\n[...]"
    summary = {
        "open_doubts": open_doubts,
        "missed_quiz_questions": missed_count,
        "exam_errors": exam_error_count,
        "weak_lesson_ids": weak_lesson_ids,
    }
    return text, summary


_FOCUS_STOPWORDS = frozenset({
    "di", "del", "della", "delle", "dei", "degli", "con", "per", "tra", "fra",
    "sul", "sulla", "sulle", "sui", "una", "uno", "gli", "che", "non", "piu",
    "più", "sono", "come", "solo", "senza", "esercizio", "esercizi", "prova",
    "esame", "esami", "scritta", "scritto", "orale", "fammi", "genera", "voglio",
    "domanda", "domande", "punti", "calcolo", "simulazione", "lezione", "lezioni",
})
_FOCUS_TOKEN_RE = re.compile(r"[a-zA-Z0-9àèéìòùÀÈÉÌÒÙ]{3,}")
_FOCUS_LESSON_NUM_RE = re.compile(r"(?:lezione|lez\.?|#)\s*0*(\d+)", re.IGNORECASE)
_MD_HEADING_LINE_RE = re.compile(r"^#{1,4}\s+(.+?)\s*$", re.MULTILINE)


def _extract_focus_tokens(text: str) -> set[str]:
    if not text:
        return set()
    return {
        tok.lower()
        for tok in _FOCUS_TOKEN_RE.findall(text)
        if tok.lower() not in _FOCUS_STOPWORDS
    }


def _score_lessons_against_tokens(
    allowed_lessons: list[dict[str, Any]],
    tokens: set[str],
    explicit_nums: set[int] | None = None,
    *,
    limit: int = 8,
) -> list[str]:
    if not tokens and not explicit_nums:
        return []
    scored: list[tuple[int, int, str]] = []
    for idx, l in enumerate(allowed_lessons):
        lid = str(l["id"])
        score = 0
        if explicit_nums:
            pref_raw = str(l.get("number_prefix") or "").strip()
            pref_num = int(pref_raw) if pref_raw.isdigit() else None
            pos_num = int(l["position"]) if l.get("position") is not None else None
            if (pref_num is not None and pref_num in explicit_nums) or (
                pos_num is not None and pos_num in explicit_nums
            ):
                score += 8
        if tokens:
            title_l = str(l.get("title") or "").lower()
            body = str(l.get("content_md") or "")
            headings_l = " ".join(_MD_HEADING_LINE_RE.findall(body)).lower()
            body_l = body.lower()
            for tok in tokens:
                if tok in title_l:
                    score += 4
                elif tok in headings_l:
                    score += 2
                elif tok in body_l:
                    score += 1
        if score > 0:
            scored.append((score, -idx, lid))
    scored.sort(key=lambda item: (-item[0], item[1]))
    return [lid for _, _, lid in scored[:limit]]


def match_lessons_to_focus_text(
    allowed_lessons: list[dict[str, Any]],
    *,
    instructions: str = "",
    exam_profile: dict[str, Any] | None = None,
) -> tuple[list[str], list[str]]:
    """Return (instruction_lesson_ids, profile_lesson_ids) ranked by lexical relevance."""
    instr = (instructions or "").strip()
    instr_tokens = _extract_focus_tokens(instr)
    explicit_nums = {int(n) for n in _FOCUS_LESSON_NUM_RE.findall(instr)} if instr else set()
    instr_lids = _score_lessons_against_tokens(
        allowed_lessons, instr_tokens, explicit_nums, limit=8
    )

    prof_lids: list[str] = []
    if isinstance(exam_profile, dict) and exam_profile:
        prof_parts: list[str] = []
        for arch in exam_profile.get("recurring_archetypes") or []:
            if isinstance(arch, dict) and str(arch.get("frequency") or "").lower() in (
                "molto_alta",
                "alta",
            ):
                prof_parts.append(str(arch.get("name") or ""))
                prof_parts.append(str(arch.get("description_md") or "")[:180])
        weights = [
            tw for tw in (exam_profile.get("topics_weight") or []) if isinstance(tw, dict)
        ]
        weights.sort(key=lambda item: float(item.get("weight_pct") or item.get("weight") or 0), reverse=True)
        for tw in weights[:5]:
            prof_parts.append(str(tw.get("topic") or tw.get("name") or ""))
        prof_tokens = _extract_focus_tokens(" ".join(prof_parts))
        prof_lids = _score_lessons_against_tokens(
            allowed_lessons, prof_tokens, None, limit=4
        )

    return instr_lids, prof_lids


def collect_recent_sessions_summary(
    conn,
    course_id: str,
    *,
    mode: str | None = None,
    exclude_session_id: str | None = None,
    limit: int = 6,
    max_chars: int = 1200,
) -> str:
    """Summarize recent completed/active exam sessions to discourage repeating identical problems."""
    params: list[Any] = [course_id]
    where_extra = ""
    if exclude_session_id:
        where_extra += " AND id != ?"
        params.append(exclude_session_id)
    if mode in ("written_single", "written_mock"):
        where_extra += " AND mode IN ('written_single', 'written_mock')"
    elif mode in ("oral_cards", "oral_interview"):
        where_extra += " AND mode IN ('oral_cards', 'oral_interview')"
    params.append(max(1, int(limit)))

    rows = conn.execute(
        f"SELECT title, mode, exercises_json FROM exam_sessions "
        f"WHERE course_id = ? AND status NOT IN ('generating', 'failed'){where_extra} "
        f"ORDER BY created_at DESC LIMIT ?",
        tuple(params),
    ).fetchall()
    if not rows:
        return ""

    out_lines: list[str] = []
    used = 0
    for r in rows:
        s_title = str(r["title"] or "").strip()
        try:
            exs = json.loads(r["exercises_json"] or "[]")
        except Exception:
            exs = []
        item_bits: list[str] = []
        for ex in exs[:4]:
            if not isinstance(ex, dict):
                continue
            et = str(ex.get("title") or "").strip()
            topics = [str(t).strip() for t in (ex.get("topics") or [])[:2] if str(t).strip()]
            if et and topics:
                item_bits.append(f"{et} ({', '.join(topics)})")
            elif et:
                item_bits.append(et)
        line = f"- {s_title}" + (f": {'; '.join(item_bits)}" if item_bits else "")
        sep = 1 if out_lines else 0
        if used + sep + len(line) > max_chars:
            if not out_lines:
                out_lines.append(line[: max(0, max_chars - 3)].rstrip() + "...")
            break
        out_lines.append(line)
        used += sep + len(line)
    return "\n".join(out_lines)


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

    excerpt_budget = 26000
    target_slots = max(1, min(len(priority_order), 12))
    per_excerpt_cap = min(2600, max(1400, excerpt_budget // target_slots))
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
        snippet = prompts.extract_high_density_lesson_excerpt(body, max_chars=cap)
        if not snippet:
            continue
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
    d["generation_error"] = d.get("generation_error") or ""
    d["scope_lesson_ids"] = json.loads(d.pop("scope_lesson_ids_json", "[]") or "[]")
    d["source_item_ids"] = json.loads(d.pop("source_item_ids_json", "[]") or "[]")
    d["strategy_prefs"] = json.loads(d.pop("strategy_prefs_json", "[]") or "[]")
    d["exercises"] = json.loads(d.pop("exercises_json", "[]") or "[]")
    eval_raw = d.pop("evaluation_json", None)
    d["evaluation"] = json.loads(eval_raw) if eval_raw else None
    raw_params = d.pop("generation_params_json", "{}") or "{}"
    try:
        parsed_params = json.loads(raw_params)
        d["generation_params"] = parsed_params if isinstance(parsed_params, dict) else {}
    except Exception:
        d["generation_params"] = {}
    return d


def get_generation_progress(session_id: str) -> dict[str, Any] | None:
    """Return live generation progress metadata for an active session, if running."""
    cur = _GENERATION_PROGRESS.get(str(session_id))
    if not cur:
        return None
    started_at = cur.get("started_at")
    elapsed = (
        round(max(0.0, time.monotonic() - float(started_at)), 1)
        if started_at is not None
        else float(cur.get("elapsed_seconds") or 0.0)
    )
    return {
        "phase": cur.get("phase") or "starting",
        "elapsed_seconds": elapsed,
        "thinking_tokens": int(cur.get("thinking_tokens") or 0),
        "chars": int(cur.get("chars") or 0),
        "queue_position": int(cur.get("queue_position") or 0),
    }


def get_solutions_progress(session_id: str) -> dict[str, Any] | None:
    """Return live Phase-2 background solutions progress for a session, if running."""
    cur = _SOLUTION_PROGRESS.get(str(session_id))
    if not cur:
        return None
    started_at = cur.get("started_at")
    elapsed = (
        round(max(0.0, time.monotonic() - float(started_at)), 1)
        if started_at is not None
        else float(cur.get("elapsed_seconds") or 0.0)
    )
    return {
        "phase": cur.get("phase") or "starting",
        "elapsed_seconds": elapsed,
        "thinking_tokens": int(cur.get("thinking_tokens") or 0),
        "chars": int(cur.get("chars") or 0),
        "queue_position": int(cur.get("queue_position") or 0),
        "pending_count": int(cur.get("pending_count") or 0),
    }


def enrich_session_dict(sess: dict[str, Any]) -> dict[str, Any]:
    """Attach live in-memory generation/solutions progress to a serialized exam session."""
    sid = str(sess["id"])
    if sess.get("status") == "generating":
        sess["generation_progress"] = get_generation_progress(sid)
        sess["solutions_progress"] = None
    elif sess.get("status") == "in_corso":
        sess["generation_progress"] = None
        sess["solutions_progress"] = get_solutions_progress(sid)
    else:
        sess["generation_progress"] = None
        sess["solutions_progress"] = None
    return sess


def default_session_title(mode: str, difficulty: str = "esame") -> str:
    if mode == "written_mock":
        return "Simulazione Prova Scritta"
    if mode == "written_single":
        return "Esercitazione Scritta"
    if mode == "oral_cards":
        return "Allenamento Orale"
    if mode == "oral_interview":
        return f"Colloquio Orale ({difficulty})"
    return "Sessione d'Esame"


def select_reference_items(
    all_bank: list[dict[str, Any]],
    *,
    has_explicit_ids: bool,
    adapt_mixed: bool,
) -> list[dict[str, Any]]:
    """Filter and rank archive items so fully covered / high-coverage items come first."""
    if has_explicit_ids:
        return all_bank
    if adapt_mixed:
        candidates = [
            it
            for it in all_bank
            if it.get("readiness") in ("pronto", "parziale", "da_mappare")
        ]
        if not candidates:
            candidates = all_bank[:6]
    else:
        candidates = [it for it in all_bank if it.get("readiness") == "pronto"]

    rank_map = {"pronto": 0, "da_mappare": 1, "parziale": 2, "futuro": 3}

    def _sort_key(it: dict[str, Any]) -> tuple[int, float, int]:
        readiness = str(it.get("readiness") or "da_mappare")
        total = int(it.get("total_mapped") or 0)
        covered = int(it.get("covered_count") or 0)
        ratio = (covered / total) if total > 0 else 0.0
        return (rank_map.get(readiness, 4), -ratio, -covered)

    return sorted(candidates, key=_sort_key)


async def call_structured_json(
    prompt: str,
    schema: dict[str, Any],
    model: str,
    *,
    cwd: str | None = None,
    purpose: str = "",
    add_dirs: Sequence[Path | str] | None = None,
    timeout: float = 600.0,
    stall_timeout: float = 240.0,
    on_progress: Callable[[dict[str, Any]], Any] | None = None,
    priority: int | None = None,
) -> tuple[Any, dict[str, Any]]:
    """Execute structured JSON prompt via stream-json (honoring patched run_prompt_json in tests)."""
    if agy_client.run_prompt_json is not agy_client._DEFAULT_RUN_PROMPT_JSON:
        return await agy_client.run_prompt_json(
            prompt=prompt,
            schema=schema,
            model=model,
            cwd=cwd,
            purpose=purpose,
            add_dirs=add_dirs,
            timeout=timeout,
        )
    return await agy_client.run_prompt_json_streaming(
        prompt=prompt,
        schema=schema,
        model=model,
        cwd=cwd,
        purpose=purpose,
        add_dirs=add_dirs,
        timeout=timeout,
        stall_timeout=stall_timeout,
        on_progress=on_progress,
        priority=priority,
    )


def recover_interrupted_sessions() -> int:
    """Mark orphaned 'generating' sessions as failed and reset stuck 'solution_status=generating' flags."""
    ts = now_iso()
    with get_db() as conn:
        active_ids = {sid for sid, t in _ACTIVE_GENERATION_TASKS.items() if not t.done()}
        active_sol_ids = {sid for sid, t in _ACTIVE_SOLUTION_TASKS.items() if not t.done()}
        recovered = 0
        rows = conn.execute(
            "SELECT id FROM exam_sessions WHERE status = 'generating'"
        ).fetchall()
        for r in rows:
            sid = str(r["id"])
            if sid in active_ids:
                continue
            conn.execute(
                "UPDATE exam_sessions SET status = 'failed', generation_error = ?, updated_at = ? "
                "WHERE id = ? AND status = 'generating'",
                ("Generazione interrotta dal riavvio del server. Puoi riprovare.", ts, sid),
            )
            recovered += 1

        sol_rows = conn.execute(
            "SELECT id, exercises_json FROM exam_sessions "
            "WHERE status = 'in_corso' AND exercises_json LIKE '%\"solution_status\"%\"generating\"%'"
        ).fetchall()
        for sr in sol_rows:
            sid = str(sr["id"])
            if sid in active_sol_ids:
                continue
            try:
                exs = json.loads(sr["exercises_json"] or "[]")
            except Exception:
                continue
            changed = False
            for ex in exs:
                if isinstance(ex, dict) and ex.get("solution_status") == "generating":
                    ex["solution_status"] = "pending"
                    changed = True
            if changed:
                conn.execute(
                    "UPDATE exam_sessions SET exercises_json = ?, updated_at = ? WHERE id = ?",
                    (json.dumps(exs, ensure_ascii=False), ts, sid),
                )
        return recovered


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


async def execute_session_generation(
    *,
    sid: str,
    ts: str,
    course: dict[str, Any],
    mode: str,
    requested_title: str,
    scope_mode: str,
    allowed_id_list: list[str],
    allowed_ids: set[str],
    excluded: list[dict[str, Any]],
    src_id_list: list[str],
    has_explicit_ids: bool,
    ref_items: list[dict[str, Any]],
    ctx_bundle: dict[str, Any],
    profile_digest: str,
    model: str,
    difficulty: str,
    adapt_mixed: bool,
    prioritize_weak: bool,
    eff_duration: int | None,
    eff_strategy_prefs: list[str],
    num_items: int,
    auto_num_items: bool,
    instructions: str,
    recent_sessions_text: str = "",
    fast_two_phase: bool = False,
    gen_params_snapshot: dict[str, Any] | None = None,
    persist_placeholder: bool = False,
) -> dict[str, Any]:
    """Generate exercises/cards/opening turn for an exam session (sync or background)."""
    course_id = str(course["id"])
    _GENERATION_PROGRESS[sid] = {
        "phase": "starting",
        "elapsed_seconds": 0.0,
        "thinking_tokens": 0,
        "chars": 0,
        "queue_position": 0,
        "started_at": time.monotonic(),
    }

    def _on_progress(ev: dict[str, Any]) -> None:
        cur = _GENERATION_PROGRESS.get(sid)
        if cur is None:
            return
        if ev.get("phase"):
            cur["phase"] = ev["phase"]
        if "thinking_tokens" in ev:
            cur["thinking_tokens"] = int(ev["thinking_tokens"] or 0)
        if "chars" in ev:
            cur["chars"] = int(ev["chars"] or 0)
        if "elapsed_seconds" in ev:
            cur["elapsed_seconds"] = float(ev["elapsed_seconds"] or 0.0)
        if "queue_position" in ev:
            cur["queue_position"] = int(ev["queue_position"] or 0)

    usage_data: dict[str, Any] = {}
    exercises: list[dict[str, Any]] = []
    opening_text = ""

    try:
        if mode in ("written_single", "written_mock"):
            prompt = exam_prompts.build_written_generate_prompt(
                course_name=course["name"],
                mode=mode,
                num_exercises=num_items,
                difficulty=difficulty,
                allowed_lessons_context=ctx_bundle["allowed_context"],
                excluded_lessons=excluded,
                course_notation=ctx_bundle["filtered_notation"],
                weak_signals_text=ctx_bundle["weak_text"],
                reference_items=ref_items,
                adapt_mixed=adapt_mixed,
                user_instructions=instructions,
                target_duration_minutes=eff_duration,
                auto_num_exercises=(auto_num_items and mode == "written_mock"),
                exam_profile_text=profile_digest,
                strategy_prefs=eff_strategy_prefs,
                user_selected_items=has_explicit_ids,
                recent_sessions_text=recent_sessions_text,
                include_solutions=not fast_two_phase,
            )
            use_schema = (
                exam_prompts.WRITTEN_STATEMENTS_SCHEMA
                if fast_two_phase
                else exam_prompts.WRITTEN_SESSION_SCHEMA
            )
            use_purpose = "esame_scritto_tracce" if fast_two_phase else "esame_scritto_genera"
            data, usage_data = await call_structured_json(
                prompt=prompt,
                schema=use_schema,
                model=model,
                purpose=use_purpose,
                timeout=600.0,
                stall_timeout=240.0,
                on_progress=_on_progress,
                priority=1,
            )
            raw_exs = data.get("exercises") if isinstance(data, dict) else None
            if not isinstance(raw_exs, list) or not raw_exs:
                raise ValueError("Il modello non ha generato esercizi validi.")

            if sid in _GENERATION_PROGRESS:
                _GENERATION_PROGRESS[sid]["phase"] = "saving"

            for idx, ex in enumerate(raw_exs, start=1):
                if not isinstance(ex, dict):
                    continue
                stmt = await asyncio.to_thread(
                    _materialize_session_svgs,
                    str(ex.get("statement_md") or "").strip(),
                    course_id,
                    sid,
                )
                if fast_two_phase:
                    sol = ""
                    sol_status = "pending"
                else:
                    sol = await asyncio.to_thread(
                        _materialize_session_svgs,
                        str(ex.get("solution_md") or "").strip(),
                        course_id,
                        sid,
                    )
                    sol_status = "ready" if sol else "pending"
                valid_lids = [str(x) for x in (ex.get("lesson_ids") or []) if str(x) in allowed_ids]
                try:
                    est_min = int(ex.get("estimated_minutes") or 0)
                except (TypeError, ValueError):
                    est_min = 0
                exercises.append(
                    {
                        "title": str(ex.get("title") or f"Esercizio {idx}").strip(),
                        "statement_md": stmt,
                        "points": str(ex.get("points") or "").strip(),
                        "estimated_minutes": est_min if est_min > 0 else None,
                        "difficulty": ex.get("difficulty") if ex.get("difficulty") in VALID_DIFFICULTIES else difficulty,
                        "lesson_ids": valid_lids,
                        "topics": [str(t).strip() for t in (ex.get("topics") or []) if str(t).strip()],
                        "hints": [str(h).strip() for h in (ex.get("hints") or []) if str(h).strip()][:3],
                        "solution_md": sol,
                        "solution_status": sol_status,
                        "solution_error": "",
                        "strategy": None,
                        "user_answer_md": "",
                        "answer_attachments": [],
                        "grading": None,
                        "self_rating": "",
                    }
                )
            sess_title = requested_title.strip() or str(data.get("title") or "Esercitazione Scritta").strip()

        elif mode == "oral_cards":
            prompt = exam_prompts.build_oral_cards_prompt(
                course_name=course["name"],
                num_cards=num_items,
                difficulty=difficulty,
                allowed_lessons_context=ctx_bundle["allowed_context"],
                excluded_lessons=excluded,
                course_notation=ctx_bundle["filtered_notation"],
                weak_signals_text=ctx_bundle["weak_text"],
                reference_items=ref_items,
                adapt_mixed=adapt_mixed,
                user_instructions=instructions,
                exam_profile_text=profile_digest,
                user_selected_items=has_explicit_ids,
                recent_sessions_text=recent_sessions_text,
            )
            data, usage_data = await call_structured_json(
                prompt=prompt,
                schema=exam_prompts.ORAL_CARDS_SCHEMA,
                model=model,
                purpose="esame_orale_schede",
                timeout=600.0,
                stall_timeout=240.0,
                on_progress=_on_progress,
                priority=1,
            )
            raw_cards = data.get("cards") if isinstance(data, dict) else None
            if not isinstance(raw_cards, list) or not raw_cards:
                raise ValueError("Il modello non ha generato schede orali valide.")

            if sid in _GENERATION_PROGRESS:
                _GENERATION_PROGRESS[sid]["phase"] = "saving"

            for idx, c in enumerate(raw_cards, start=1):
                if not isinstance(c, dict):
                    continue
                valid_lids = [str(x) for x in (c.get("lesson_ids") or []) if str(x) in allowed_ids]
                exercises.append(
                    {
                        "title": str(c.get("title") or f"Domanda {idx}").strip(),
                        "question_md": str(c.get("question_md") or "").strip(),
                        "key_points": [str(k).strip() for k in (c.get("key_points") or []) if str(k).strip()],
                        "common_traps": [str(t).strip() for t in (c.get("common_traps") or []) if str(t).strip()],
                        "model_answer_md": str(c.get("model_answer_md") or "").strip(),
                        "lesson_ids": valid_lids,
                        "topics": [str(t).strip() for t in (c.get("topics") or []) if str(t).strip()],
                        "self_rating": "",
                    }
                )
            sess_title = requested_title.strip() or str(data.get("title") or "Allenamento Orale").strip()

        else:
            prompt = exam_prompts.build_oral_interview_turn_prompt(
                course_name=course["name"],
                difficulty=difficulty,
                allowed_lessons_context=ctx_bundle["allowed_context"],
                excluded_lessons=excluded,
                course_notation=ctx_bundle["filtered_notation"],
                weak_signals_text=ctx_bundle["weak_text"],
                reference_items=ref_items,
                adapt_mixed=adapt_mixed,
                history=[],
                current_user_message="",
                user_instructions=instructions,
                exam_profile_text=profile_digest,
                user_selected_items=has_explicit_ids,
                recent_sessions_text=recent_sessions_text,
            )
            async with aclosing(
                agy_client.stream_prompt(
                    prompt,
                    model=model,
                    purpose="esame_orale_colloquio",
                    timeout=600.0,
                    stall_timeout=240.0,
                    priority=0,
                )
            ) as stream:
                async for ev in stream:
                    if ev["type"] in ("progress", "heartbeat"):
                        _on_progress(ev)
                    elif ev["type"] == "delta":
                        cur = _GENERATION_PROGRESS.get(sid)
                        if cur is not None:
                            cur["phase"] = "writing"
                            cur["chars"] = int(cur.get("chars") or 0) + len(ev.get("text") or "")
                    elif ev["type"] == "error":
                        msg = ev.get("message") or "Errore avvio colloquio orale."
                        if ev.get("error_kind") in ("timeout", "stall_timeout"):
                            raise asyncio.TimeoutError(msg)
                        raise RuntimeError(msg)
                    elif ev["type"] == "done":
                        opening_text = (ev.get("response") or "").strip()
                        usage_data = ev.get("usage") or {}

            if not opening_text:
                raise ValueError("Il docente AI non ha formulato la domanda iniziale.")
            sess_title = requested_title.strip() or f"Colloquio Orale ({difficulty})"

        def _persist_ready() -> tuple[dict[str, Any], list[dict[str, Any]]]:
            done_ts = now_iso()
            with get_db() as conn:
                if persist_placeholder:
                    cur_row = conn.execute("SELECT id FROM exam_sessions WHERE id = ?", (sid,)).fetchone()
                    if not cur_row:
                        raise LookupError("Sessione rimossa prima del salvataggio.")
                    conn.execute(
                        """UPDATE exam_sessions
                           SET title = ?, status = 'in_corso', exercises_json = ?, generation_error = '', updated_at = ?
                           WHERE id = ?""",
                        (sess_title, json.dumps(exercises, ensure_ascii=False), done_ts, sid),
                    )
                else:
                    conn.execute(
                        """INSERT INTO exam_sessions
                           (id, course_id, mode, title, status, scope_mode, scope_lesson_ids_json,
                            source_item_ids_json, difficulty, adapt_mixed, prioritize_weak, timer_minutes,
                            strategy_prefs_json, exercises_json, evaluation_json, generation_error, generation_params_json, model, obsidian_rel_path, created_at, updated_at)
                           VALUES (?,?,?,?, 'in_corso', ?,?,?,?,?,?,?,?,?,?, '', ?, ?, '', ?,?)""",
                        (
                            sid,
                            course_id,
                            mode,
                            sess_title,
                            scope_mode,
                            json.dumps(allowed_id_list),
                            json.dumps(src_id_list),
                            difficulty,
                            1 if adapt_mixed else 0,
                            1 if prioritize_weak else 0,
                            eff_duration if mode != "oral_interview" else None,
                            json.dumps(eff_strategy_prefs),
                            json.dumps(exercises, ensure_ascii=False),
                            None,
                            json.dumps(gen_params_snapshot or {}, ensure_ascii=False),
                            model,
                            ts,
                            ts,
                        ),
                    )

                msgs: list[dict[str, Any]] = []
                if mode == "oral_interview":
                    mid_msg = new_id()
                    tot_tok = int(usage_data.get("total_tokens") or 0)
                    conn.execute(
                        """INSERT INTO exam_session_messages
                           (id, session_id, exercise_index, role, content, attachments_json, model, tokens, created_at)
                           VALUES (?, ?, NULL, 'assistant', ?, '[]', ?, ?, ?)""",
                        (mid_msg, sid, opening_text, model, tot_tok, done_ts),
                    )
                    for r in conn.execute(
                        "SELECT * FROM exam_session_messages WHERE session_id = ? ORDER BY created_at ASC, id ASC",
                        (sid,),
                    ).fetchall():
                        mdict = dict(r)
                        mdict["attachments"] = json.loads(mdict.pop("attachments_json", "[]") or "[]")
                        msgs.append(mdict)

                s_row = _session_row_to_dict(
                    conn.execute("SELECT * FROM exam_sessions WHERE id = ?", (sid,)).fetchone()
                )
                return s_row, msgs

        sess, msgs = await asyncio.to_thread(_persist_ready)
        sync_client.schedule_push()
        if fast_two_phase and mode in ("written_single", "written_mock") and exercises:
            start_session_solutions_task(
                sid=sid,
                course_id=course_id,
                model=model,
                strategy_prefs=eff_strategy_prefs,
            )
        return {"session": enrich_session_dict(sess), "messages": msgs, "usage": usage_data}
    except asyncio.CancelledError:
        logger.info("Generazione sessione esame %s (%s) annullata", sid, mode)
        raise
    except Exception as exc:
        logger.exception("Errore generazione sessione esame %s (%s)", sid, mode)
        if persist_placeholder:
            err_msg = (str(exc).strip() or type(exc).__name__)[:600]

            def _mark_failed() -> None:
                with get_db() as conn:
                    conn.execute(
                        "UPDATE exam_sessions SET status = 'failed', generation_error = ?, updated_at = ? "
                        "WHERE id = ? AND status = 'generating'",
                        (err_msg, now_iso(), sid),
                    )

            await asyncio.to_thread(_mark_failed)
            sync_client.schedule_push()
            return {"session": None, "messages": [], "usage": {}, "error": err_msg}
        raise
    finally:
        _GENERATION_PROGRESS.pop(sid, None)


def start_session_generation_task(*, sid: str, **kwargs: Any) -> asyncio.Task:
    """Spawn background generation task for an already-persisted 'generating' session."""
    prev = _ACTIVE_GENERATION_TASKS.get(sid)
    if prev and not prev.done():
        return prev
    task = asyncio.create_task(execute_session_generation(sid=sid, persist_placeholder=True, **kwargs))
    _ACTIVE_GENERATION_TASKS[sid] = task
    task.add_done_callback(lambda _t: _ACTIVE_GENERATION_TASKS.pop(sid, None))
    return task


async def generate_session_solutions_bg(
    sid: str,
    *,
    course_id: str,
    model: str,
    strategy_prefs: list[str] | None = None,
    target_indices: list[int] | None = None,
    priority: int = 2,
) -> dict[str, Any]:
    """Generate step-by-step solutions for pending written exercises without clobbering user drafts."""
    is_targeted = target_indices is not None

    def _prepare_targets() -> tuple[dict[str, Any] | None, list[dict[str, Any]], list[int], str, str]:
        with get_db() as conn:
            srow = conn.execute("SELECT * FROM exam_sessions WHERE id = ?", (sid,)).fetchone()
            if not srow:
                return None, [], [], "", ""
            sess = _session_row_to_dict(srow)
            if sess.get("status") in ("generating", "failed"):
                return sess, [], [], "", ""
            exs = list(sess.get("exercises") or [])
            if target_indices is None:
                indices = [
                    i for i, ex in enumerate(exs)
                    if isinstance(ex, dict) and not (ex.get("solution_md") or "").strip()
                ]
            else:
                indices = [
                    int(i) for i in target_indices
                    if 0 <= int(i) < len(exs) and isinstance(exs[int(i)], dict)
                ]
            if not indices:
                return sess, exs, [], "", ""

            for idx in indices:
                cur_ex = dict(exs[idx])
                cur_ex["solution_status"] = "generating"
                cur_ex["solution_error"] = ""
                exs[idx] = cur_ex
            conn.execute(
                "UPDATE exam_sessions SET exercises_json = ?, updated_at = ? WHERE id = ?",
                (json.dumps(exs, ensure_ascii=False), now_iso(), sid),
            )

            crow = conn.execute("SELECT * FROM courses WHERE id = ?", (course_id,)).fetchone()
            course = dict(crow) if crow else {"id": course_id, "name": "", "notation_md": ""}
            all_lessons = [
                dict(r)
                for r in conn.execute(
                    "SELECT id, course_id, position, number_prefix, title, status, content_md, created_at, updated_at "
                    "FROM lessons WHERE course_id = ? ORDER BY position ASC, created_at ASC, id ASC",
                    (course_id,),
                ).fetchall()
            ]
            scope_ids = set(sess.get("scope_lesson_ids") or [])
            allowed = [l for l in all_lessons if not scope_ids or str(l["id"]) in scope_ids]
            allowed_ids = {str(l["id"]) for l in allowed}
            ref_lids: list[str] = []
            for idx in indices:
                for lid in exs[idx].get("lesson_ids") or []:
                    sl = str(lid)
                    if sl in allowed_ids and sl not in ref_lids:
                        ref_lids.append(sl)
            ctx = build_course_context_bundle(
                conn,
                course,
                allowed,
                priority_lesson_ids=ref_lids,
                prioritize_weak=False,
            )
            return sess, exs, indices, ctx["allowed_context"], ctx["filtered_notation"], course.get("name") or ""

    def _prepare_safe():
        res = _prepare_targets()
        if len(res) == 5:
            return (*res, "")
        return res

    sess, exs, indices, allowed_ctx, filt_notation, course_name = await asyncio.to_thread(_prepare_safe)
    if not sess or not indices:
        return {"exercises": exs, "usage": {}, "updated_indices": []}

    _SOLUTION_PROGRESS[sid] = {
        "phase": "starting",
        "elapsed_seconds": 0.0,
        "thinking_tokens": 0,
        "chars": 0,
        "queue_position": 0,
        "pending_count": len(indices),
        "started_at": time.monotonic(),
    }

    def _on_sol_progress(ev: dict[str, Any]) -> None:
        cur = _SOLUTION_PROGRESS.get(sid)
        if cur is None:
            return
        if ev.get("phase"):
            cur["phase"] = ev["phase"]
        if "thinking_tokens" in ev:
            cur["thinking_tokens"] = int(ev["thinking_tokens"] or 0)
        if "chars" in ev:
            cur["chars"] = int(ev["chars"] or 0)
        if "elapsed_seconds" in ev:
            cur["elapsed_seconds"] = float(ev["elapsed_seconds"] or 0.0)
        if "queue_position" in ev:
            cur["queue_position"] = int(ev["queue_position"] or 0)

    try:
        prompt = exam_prompts.build_written_solutions_prompt(
            course_name=course_name,
            exercises=exs,
            target_indices=indices,
            allowed_lessons_context=allowed_ctx,
            course_notation=filt_notation,
            strategy_prefs=strategy_prefs,
        )
        purpose = "esame_soluzione_singola" if is_targeted else "esame_scritto_soluzioni_bg"
        data, usage_data = await call_structured_json(
            prompt=prompt,
            schema=exam_prompts.WRITTEN_SOLUTIONS_SCHEMA,
            model=model,
            purpose=purpose,
            timeout=600.0,
            stall_timeout=240.0,
            on_progress=_on_sol_progress,
            priority=priority,
        )
        raw_sols = data.get("solutions") if isinstance(data, dict) else None
        if not isinstance(raw_sols, list) or not raw_sols:
            raise ValueError("Il modello non ha generato soluzioni valide.")

        sol_map: dict[int, str] = {}
        allowed_idx_set = set(indices)
        for item in raw_sols:
            if not isinstance(item, dict):
                continue
            try:
                eidx = int(item.get("exercise_index"))
            except (TypeError, ValueError):
                continue
            if eidx not in allowed_idx_set:
                continue
            raw_md = str(item.get("solution_md") or "").strip()
            if not raw_md:
                continue
            sol_md = await asyncio.to_thread(_materialize_session_svgs, raw_md, course_id, sid)
            sol_map[eidx] = sol_md

        if not sol_map:
            raise ValueError("Nessuna soluzione valida restituita dal modello.")

        def _merge_solutions() -> tuple[list[dict[str, Any]], list[int]]:
            updated: list[int] = []
            with get_db() as conn:
                row = conn.execute("SELECT exercises_json FROM exam_sessions WHERE id = ?", (sid,)).fetchone()
                if not row:
                    return [], []
                latest_exs = json.loads(row["exercises_json"] or "[]")
                for idx in indices:
                    if idx < 0 or idx >= len(latest_exs) or not isinstance(latest_exs[idx], dict):
                        continue
                    cur_ex = dict(latest_exs[idx])
                    if idx in sol_map:
                        # In background mode, never overwrite a solution already generated on-demand
                        if not is_targeted and (cur_ex.get("solution_md") or "").strip():
                            continue
                        cur_ex["solution_md"] = sol_map[idx]
                        cur_ex["solution_status"] = "ready"
                        cur_ex["solution_error"] = ""
                        updated.append(idx)
                    elif not (cur_ex.get("solution_md") or "").strip():
                        cur_ex["solution_status"] = "pending"
                    latest_exs[idx] = cur_ex
                conn.execute(
                    "UPDATE exam_sessions SET exercises_json = ?, updated_at = ? WHERE id = ?",
                    (json.dumps(latest_exs, ensure_ascii=False), now_iso(), sid),
                )
                return latest_exs, updated

        latest_exs, updated_indices = await asyncio.to_thread(_merge_solutions)
        sync_client.schedule_push()
        return {"exercises": latest_exs, "usage": usage_data, "updated_indices": updated_indices}
    except asyncio.CancelledError:
        logger.info("Generazione soluzioni Phase-2 %s annullata", sid)

        def _reset_cancelled() -> None:
            with get_db() as conn:
                row = conn.execute("SELECT exercises_json FROM exam_sessions WHERE id = ?", (sid,)).fetchone()
                if not row:
                    return
                latest_exs = json.loads(row["exercises_json"] or "[]")
                changed = False
                for idx in indices:
                    if 0 <= idx < len(latest_exs) and isinstance(latest_exs[idx], dict):
                        if not (latest_exs[idx].get("solution_md") or "").strip() and latest_exs[idx].get("solution_status") == "generating":
                            latest_exs[idx]["solution_status"] = "pending"
                            changed = True
                if changed:
                    conn.execute(
                        "UPDATE exam_sessions SET exercises_json = ?, updated_at = ? WHERE id = ?",
                        (json.dumps(latest_exs, ensure_ascii=False), now_iso(), sid),
                    )

        await asyncio.to_thread(_reset_cancelled)
        raise
    except Exception as exc:
        err_msg = (str(exc).strip() or type(exc).__name__)[:300]
        logger.exception("Errore generazione soluzioni Phase-2 sessione %s", sid)

        def _mark_sol_failed() -> list[dict[str, Any]]:
            with get_db() as conn:
                row = conn.execute("SELECT exercises_json FROM exam_sessions WHERE id = ?", (sid,)).fetchone()
                if not row:
                    return []
                latest_exs = json.loads(row["exercises_json"] or "[]")
                for idx in indices:
                    if 0 <= idx < len(latest_exs) and isinstance(latest_exs[idx], dict):
                        if not (latest_exs[idx].get("solution_md") or "").strip():
                            latest_exs[idx]["solution_status"] = "failed"
                            latest_exs[idx]["solution_error"] = err_msg
                conn.execute(
                    "UPDATE exam_sessions SET exercises_json = ?, updated_at = ? WHERE id = ?",
                    (json.dumps(latest_exs, ensure_ascii=False), now_iso(), sid),
                )
                return latest_exs

        await asyncio.to_thread(_mark_sol_failed)
        sync_client.schedule_push()
        if is_targeted:
            raise
        return {"exercises": [], "usage": {}, "updated_indices": [], "error": err_msg}
    finally:
        _SOLUTION_PROGRESS.pop(sid, None)


def start_session_solutions_task(*, sid: str, **kwargs: Any) -> asyncio.Task:
    """Spawn background Phase-2 solutions task for a written exam session."""
    prev = _ACTIVE_SOLUTION_TASKS.get(sid)
    if prev and not prev.done():
        return prev
    task = asyncio.create_task(generate_session_solutions_bg(sid, **kwargs))
    _ACTIVE_SOLUTION_TASKS[sid] = task
    task.add_done_callback(lambda _t: _ACTIVE_SOLUTION_TASKS.pop(sid, None))
    return task


async def cancel_session_solutions_task(session_id: str) -> None:
    """Cancel any in-flight Phase-2 solutions background task for a session."""
    task = _ACTIVE_SOLUTION_TASKS.get(session_id)
    if task and not task.done():
        task.cancel()
        try:
            await asyncio.wait_for(asyncio.gather(task, return_exceptions=True), timeout=5.0)
        except asyncio.TimeoutError:
            pass


async def cancel_session_generation(session_id: str) -> dict[str, Any]:
    """Cancel an in-flight background exam session generation and remove the placeholder if unfinished."""
    await cancel_session_solutions_task(session_id)
    task = _ACTIVE_GENERATION_TASKS.get(session_id)
    if task and not task.done():
        task.cancel()
        try:
            await asyncio.wait_for(asyncio.gather(task, return_exceptions=True), timeout=5.0)
        except asyncio.TimeoutError:
            pass

    def _cleanup_db() -> dict[str, Any]:
        with get_db() as conn:
            row = conn.execute("SELECT * FROM exam_sessions WHERE id = ?", (session_id,)).fetchone()
            if not row:
                return {"cancelled": True, "deleted": True, "session": None}
            if row["status"] != "generating":
                return {
                    "cancelled": False,
                    "deleted": False,
                    "session": enrich_session_dict(_session_row_to_dict(row)),
                }
            course_id = row["course_id"]
            record_deletion_cascade(conn, "exam_sessions", session_id)
            conn.execute("DELETE FROM exam_sessions WHERE id = ?", (session_id,))
        s_dir = exam_session_uploads_dir(course_id, session_id).resolve()
        u_root = config.UPLOADS_DIR.resolve()
        if s_dir.is_relative_to(u_root) and s_dir.is_dir():
            shutil.rmtree(s_dir, ignore_errors=True)
        return {"cancelled": True, "deleted": True, "session": None}

    res = await asyncio.to_thread(_cleanup_db)
    if res["deleted"]:
        sync_client.schedule_push()
    return res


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
    if session.get("status") == "generating":
        raise ValueError("Attendi il completamento della generazione prima di esportare.")
    if session.get("status") == "failed":
        raise ValueError("Impossibile esportare una sessione fallita.")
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
    pb_obj = result.get("playbook")
    result["cheatsheet"] = sanitize_cheatsheet_obj(
        pb_obj.get("cheatsheet") if isinstance(pb_obj, dict) else None
    )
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


# ---------------------------------------------------------------------------
# Barebones + Progressive Cheatsheet (C2) & Next Exam Countdown
# ---------------------------------------------------------------------------

_VALID_CHEATSHEET_NOTE_KINDS = frozenset({"note", "warning", "unit", "sign"})
_VALID_CHEATSHEET_NOTE_SOURCES = frozenset({"barebones", "manual", "error", "doubt"})
_SLUG_CLEAN_RE = re.compile(r"[^a-z0-9_-]+")


def _slugify_id(raw: str, fallback: str) -> str:
    s = _SLUG_CLEAN_RE.sub("-", str(raw or "").strip().lower()).strip("-_")
    return s[:40] or fallback


def sanitize_cheatsheet_obj(
    raw: dict[str, Any] | None,
    valid_lesson_ids: set[str] | None = None,
) -> dict[str, Any] | None:
    """Validate and normalize a structured Cheatsheet object (including safe SVG sanitization)."""
    if not isinstance(raw, dict):
        return None

    sections_out: list[dict[str, Any]] = []
    seen_sec_ids: set[str] = set()
    for idx, sec in enumerate(raw.get("sections") or [], start=1):
        if not isinstance(sec, dict):
            continue
        base_id = _slugify_id(sec.get("id") or sec.get("title") or "", f"sez-{idx}")
        sec_id = base_id
        suffix = 2
        while sec_id in seen_sec_ids:
            sec_id = f"{base_id}-{suffix}"
            suffix += 1
        seen_sec_ids.add(sec_id)

        rows_out: list[dict[str, Any]] = []
        for r in sec.get("rows") or []:
            if not isinstance(r, dict):
                continue
            label = str(r.get("label") or "").strip()
            formula = str(r.get("formula_md") or "").strip()
            note = str(r.get("note_md") or "").strip()
            if not (label or formula or note):
                continue
            rows_out.append(
                {
                    "label": label,
                    "formula_md": formula,
                    "note_md": note,
                    "warning_highlight": bool(r.get("warning_highlight")),
                }
            )

        raw_svg = str(sec.get("svg_diagram") or "").strip()
        clean_svg = ""
        if raw_svg:
            normalized = obsidian.normalize_and_validate_svg(raw_svg)
            if normalized:
                clean_svg = normalized

        lids = [str(x) for x in (sec.get("lesson_ids") or []) if str(x)]
        if valid_lesson_ids is not None:
            lids = [x for x in lids if x in valid_lesson_ids]

        sections_out.append(
            {
                "id": sec_id,
                "title": str(sec.get("title") or f"Sezione {idx}").strip(),
                "rows": rows_out,
                "formulas_md": str(sec.get("formulas_md") or "").strip(),
                "rule_md": str(sec.get("rule_md") or "").strip(),
                "svg_diagram": clean_svg,
                "svg_caption": str(sec.get("svg_caption") or "").strip() if clean_svg else "",
                "lesson_ids": lids,
            }
        )

    notes_out: list[dict[str, Any]] = []
    seen_note_ids: set[str] = set()
    for idx, n in enumerate(raw.get("margin_notes") or [], start=1):
        if not isinstance(n, dict):
            continue
        body_md = str(n.get("body_md") or "").strip()
        title = str(n.get("title") or "").strip()
        if not body_md and not title:
            continue
        nid = str(n.get("id") or "").strip() or f"mn-{idx}-{new_id()[-6:]}"
        while nid in seen_note_ids:
            nid = f"{nid}-{new_id()[-4:]}"
        seen_note_ids.add(nid)
        kind = str(n.get("kind") or "note").strip().lower()
        if kind not in _VALID_CHEATSHEET_NOTE_KINDS:
            kind = "note"
        source = str(n.get("source") or "manual").strip().lower()
        if source not in _VALID_CHEATSHEET_NOTE_SOURCES:
            source = "manual"
        notes_out.append(
            {
                "id": nid,
                "section_id": str(n.get("section_id") or "").strip(),
                "kind": kind,
                "title": title,
                "body_md": body_md,
                "source": source,
                "source_label": str(n.get("source_label") or "").strip(),
            }
        )

    sugs_out: list[dict[str, Any]] = []
    seen_sug_ids: set[str] = set()
    for idx, sg in enumerate(raw.get("pending_suggestions") or [], start=1):
        if not isinstance(sg, dict):
            continue
        body_md = str(sg.get("body_md") or "").strip()
        title = str(sg.get("title") or "").strip()
        if not body_md and not title:
            continue
        sid = str(sg.get("id") or "").strip() or f"sg-{idx}-{new_id()[-6:]}"
        while sid in seen_sug_ids:
            sid = f"{sid}-{new_id()[-4:]}"
        seen_sug_ids.add(sid)
        kind = str(sg.get("kind") or "warning").strip().lower()
        if kind not in _VALID_CHEATSHEET_NOTE_KINDS:
            kind = "warning"
        source = str(sg.get("source") or "error").strip().lower()
        if source not in ("error", "doubt"):
            source = "error"
        sugs_out.append(
            {
                "id": sid,
                "section_id": str(sg.get("section_id") or "").strip(),
                "kind": kind,
                "title": title,
                "body_md": body_md,
                "source": source,
                "source_label": str(sg.get("source_label") or "").strip(),
                "reason": str(sg.get("reason") or "").strip(),
            }
        )

    return {
        "title": str(raw.get("title") or "Formulario Operativo").strip(),
        "sections": sections_out,
        "margin_notes": notes_out,
        "pending_suggestions": sugs_out,
        "obsidian_rel_path": str(raw.get("obsidian_rel_path") or "").strip(),
        "updated_at": str(raw.get("updated_at") or "").strip(),
        "meta": raw.get("meta") if isinstance(raw.get("meta"), dict) else {},
    }


def _load_playbook_container(conn, course_id: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT playbook_json FROM course_exam_profiles WHERE course_id = ?",
        (course_id,),
    ).fetchone()
    if not row or not row["playbook_json"]:
        return {}
    try:
        parsed = json.loads(row["playbook_json"])
        return parsed if isinstance(parsed, dict) else {}
    except Exception:
        return {}


def save_course_cheatsheet(conn, course_id: str, cheatsheet: dict[str, Any]) -> dict[str, Any]:
    """Persist cheatsheet inside course_exam_profiles.playbook_json['cheatsheet'] without touching playbook fields."""
    container = _load_playbook_container(conn, course_id)
    ts = now_iso()
    cs_copy = dict(cheatsheet)
    cs_copy["updated_at"] = ts
    container["cheatsheet"] = cs_copy
    return upsert_course_exam_profile(
        conn,
        course_id,
        playbook_json=json.dumps(container, ensure_ascii=False),
        playbook_updated_at=ts,
    )


def get_next_course_exam(conn, course_id: str) -> dict[str, Any] | None:
    """Return the earliest upcoming non-skipped calendar exam for this course."""
    today = date.today()
    today_iso = today.isoformat()
    row = conn.execute(
        """SELECT id, title, exam_date, start_time, exam_type
           FROM calendar_exams
           WHERE course_id = ? AND status != 'saltato' AND exam_date >= ?
           ORDER BY exam_date ASC, start_time ASC
           LIMIT 1""",
        (course_id, today_iso),
    ).fetchone()
    if not row:
        return None
    try:
        ex_date = date.fromisoformat(str(row["exam_date"])[:10])
        days_left = max(0, (ex_date - today).days)
    except Exception:
        days_left = 0
    return {
        "id": str(row["id"]),
        "title": str(row["title"] or "Appello"),
        "exam_date": str(row["exam_date"]),
        "start_time": str(row["start_time"] or ""),
        "exam_type": str(row["exam_type"] or ""),
        "days_left": days_left,
    }


def build_cheatsheet_context_digest(
    conn,
    course: dict[str, Any],
    allowed_lessons: list[dict[str, Any]],
    *,
    full_course: bool = False,
) -> dict[str, Any]:
    """Build a balanced formula-dense digest covering every allowed lesson in chronological order."""
    ordered = sorted(
        allowed_lessons,
        key=lambda l: (int(l.get("position") or 0), l.get("created_at") or "", str(l.get("id") or "")),
    )
    total_budget = 54000 if (full_course or len(ordered) > 40) else 42000

    # Preload lesson_sources.extracted_md only for lessons whose content_md is empty
    empty_lids = [str(l["id"]) for l in ordered if not (l.get("content_md") or "").strip()]
    sources_fallback: dict[str, str] = {}
    if empty_lids:
        chunk_size = 200
        for i in range(0, len(empty_lids), chunk_size):
            chunk = empty_lids[i : i + chunk_size]
            placeholders = ",".join("?" for _ in chunk)
            rows = conn.execute(
                f"SELECT lesson_id, extracted_md FROM lesson_sources "
                f"WHERE lesson_id IN ({placeholders}) AND length(trim(coalesce(extracted_md, ''))) > 0 "
                f"ORDER BY created_at ASC, id ASC",
                tuple(chunk),
            ).fetchall()
            grouped: dict[str, list[str]] = {}
            for r in rows:
                lid = str(r["lesson_id"])
                txt = str(r["extracted_md"] or "").strip()
                if txt:
                    grouped.setdefault(lid, []).append(txt)
            for lid, parts in grouped.items():
                sources_fallback[lid] = "\n\n".join(parts)

    catalog_lines: list[str] = []
    blocks: list[str] = []
    used = 0
    empty_lessons_count = 0
    n_lessons = len(ordered)

    for idx, l in enumerate(ordered):
        lid = str(l["id"])
        pref = (l.get("number_prefix") or "").strip() or f"{int(l.get('position') or 0):03d}"
        title = (l.get("title") or "").strip()
        status = (l.get("status") or "da_fare").strip()
        catalog_lines.append(f"- ID: `{lid}` — [{pref}] {title} ({status})")

        header = f"### [{pref}] {title} (stato: {status})"
        body = (l.get("content_md") or "").strip() or sources_fallback.get(lid, "").strip()

        remaining = max(1, n_lessons - idx)
        sep_cost = 2 if blocks else 0
        avail = max(0, total_budget - used - sep_cost - len(header) - 1)
        fair = max(220, avail // remaining) if remaining > 0 else 220
        eff_cap = min(2400, fair)

        if not body:
            empty_lessons_count += 1
            snippet = "(appunti non ancora redatti — usa titolo/programma, notazione del corso e appelli d'esame)"
        elif avail <= 0:
            snippet = "(sintesi omessa per budget — riferimento presente nel catalogo)"
        else:
            snippet = prompts.extract_high_density_lesson_excerpt(body, max_chars=eff_cap)
            if not snippet:
                snippet = "(nessun contenuto testuale estraibile)"

        block = f"{header}\n{snippet}"
        blocks.append(block)
        used += sep_cost + len(block)

    digest = "\n\n".join(blocks)
    catalog = "\n".join(catalog_lines)

    raw_notation = (course.get("notation_md") or "").strip()
    if full_course:
        filtered_notation = raw_notation[:14000]
    else:
        allowed_prefixes: set[str] = set()
        for l in ordered:
            pref = (l.get("number_prefix") or "").strip()
            if pref:
                allowed_prefixes.add(pref)
            if l.get("position") is not None:
                pos_int = int(l["position"])
                allowed_prefixes.add(f"{pos_int:03d}")
                allowed_prefixes.add(str(pos_int))
        filtered_notation = notation.filter_notation_for_lesson(
            raw_notation,
            lesson_prefix="",
            prior_prefixes=allowed_prefixes,
            max_chars=9000,
            focus_text=digest[:12000],
        )

    return {
        "digest": digest,
        "catalog": catalog,
        "filtered_notation": filtered_notation,
        "empty_lessons_count": empty_lessons_count,
    }


def collect_recent_exam_struggles(
    conn,
    course_id: str,
    allowed_ids: set[str],
    lesson_map: dict[str, dict[str, Any]],
    *,
    max_items: int = 24,
) -> list[dict[str, str]]:
    """Collect recent exam grading errors, oral gaps, open lesson doubts, and missed quizzes in scope."""
    struggles: list[dict[str, str]] = []

    def _lbl(lid: str | None) -> str:
        if not lid:
            return ""
        info = lesson_map.get(str(lid))
        if not info:
            return ""
        pref = info.get("number_prefix") or ""
        return f"Lez. {pref}".strip() if pref else str(info.get("title") or "")[:28]

    # 1. Recent exam session grading errors & oral gaps
    sess_rows = conn.execute(
        """SELECT title, mode, exercises_json, evaluation_json, status
           FROM exam_sessions
           WHERE course_id = ? AND status IN ('in_corso', 'completata')
           ORDER BY updated_at DESC, created_at DESC
           LIMIT 10""",
        (course_id,),
    ).fetchall()
    for sr in sess_rows:
        stitle = str(sr["title"] or "Sessione")[:34]
        try:
            exs = json.loads(sr["exercises_json"] or "[]")
        except Exception:
            exs = []
        for idx, ex in enumerate(exs, start=1):
            if not isinstance(ex, dict):
                continue
            grading = ex.get("grading")
            if isinstance(grading, dict):
                for er in grading.get("errors") or []:
                    if not isinstance(er, dict):
                        continue
                    topic = str(er.get("topic") or "Errore").strip()
                    detail = str(er.get("detail") or "").strip()
                    if not topic and not detail:
                        continue
                    lid = str(er.get("lesson_id") or "")
                    if lid and allowed_ids and lid not in allowed_ids:
                        continue
                    struggles.append(
                        {
                            "source": "error",
                            "source_label": f"Errore Es. #{idx}",
                            "topic": topic,
                            "detail": detail[:260],
                            "lesson_label": _lbl(lid) or stitle,
                        }
                    )
        try:
            ev = json.loads(sr["evaluation_json"] or "null")
        except Exception:
            ev = None
        if isinstance(ev, dict):
            for gap in ev.get("gaps") or []:
                if not isinstance(gap, dict):
                    continue
                lid = str(gap.get("lesson_id") or "")
                if lid and allowed_ids and lid not in allowed_ids:
                    continue
                struggles.append(
                    {
                        "source": "error",
                        "source_label": "Lacuna Orale",
                        "topic": str(gap.get("topic") or "Lacuna").strip(),
                        "detail": str(gap.get("detail") or "").strip()[:260],
                        "lesson_label": _lbl(lid) or stitle,
                    }
                )

    # 2. Open lesson doubts in scope
    if allowed_ids:
        placeholders = ",".join("?" for _ in allowed_ids)
        d_rows = conn.execute(
            f"""SELECT lesson_id, topic, detail
                FROM lesson_doubts
                WHERE integrated = 0 AND lesson_id IN ({placeholders})
                ORDER BY created_at DESC
                LIMIT 12""",
            tuple(allowed_ids),
        ).fetchall()
        for dr in d_rows:
            ll = _lbl(dr["lesson_id"])
            struggles.append(
                {
                    "source": "doubt",
                    "source_label": f"Dubbio {ll}" if ll else "Dubbio",
                    "topic": str(dr["topic"] or "Dubbio").strip(),
                    "detail": str(dr["detail"] or "").strip()[:260],
                    "lesson_label": ll,
                }
            )

        # 3. Missed quiz questions in scope
        q_rows = conn.execute(
            f"""SELECT qa.lesson_id, qa.answers_json, q.questions_json
                FROM quiz_attempts qa
                JOIN quizzes q ON q.id = qa.quiz_id
                WHERE qa.lesson_id IN ({placeholders}) AND qa.score < qa.total
                ORDER BY qa.created_at DESC
                LIMIT 6""",
            tuple(allowed_ids),
        ).fetchall()
        for qr in q_rows:
            ll = _lbl(qr["lesson_id"])
            try:
                answers = json.loads(qr["answers_json"] or "[]")
                questions = json.loads(qr["questions_json"] or "[]")
            except Exception:
                continue
            for q_idx, ans in enumerate(answers):
                if q_idx >= len(questions):
                    break
                if isinstance(ans, dict) and not ans.get("is_correct", True):
                    qobj = questions[q_idx]
                    qtext = str(qobj.get("question") or "").strip()[:180]
                    if qtext:
                        struggles.append(
                            {
                                "source": "error",
                                "source_label": f"Quiz {ll}" if ll else "Quiz errato",
                                "topic": str(qobj.get("topic") or "Domanda errata").strip()[:80],
                                "detail": qtext,
                                "lesson_label": ll,
                            }
                        )

    return struggles[:max_items]


def _format_cheatsheet_markdown(
    course: dict[str, Any],
    cs: dict[str, Any],
    svg_embeds: dict[str, str],
) -> str:
    default_title = f"Cheatsheet Operativo — {course['name']}"
    lines: list[str] = [f"# {cs.get('title') or default_title}", ""]
    meta = cs.get("meta") if isinstance(cs.get("meta"), dict) else {}
    if meta.get("full_course") or meta.get("scope_mode") == "all":
        allowed_c = int(meta.get("allowed_count") or 0)
        total_c = int(meta.get("total_count") or allowed_c)
        if allowed_c > 0 and total_c > 0:
            lines.extend(
                [
                    f"*Copertura: Corso completo ({allowed_c}/{total_c} lezioni, incluse non completate)*",
                    "",
                ]
            )
        else:
            lines.extend(["*Copertura: Corso completo (incluse lezioni non completate)*", ""])
    notes = cs.get("margin_notes") or []
    notes_by_sec: dict[str, list[dict[str, Any]]] = {}
    orphan_notes: list[dict[str, Any]] = []
    sec_ids = {str(s.get("id") or "") for s in (cs.get("sections") or [])}
    for n in notes:
        sid = str(n.get("section_id") or "")
        if sid in sec_ids:
            notes_by_sec.setdefault(sid, []).append(n)
        else:
            orphan_notes.append(n)

    for idx, sec in enumerate(cs.get("sections") or [], start=1):
        sid = str(sec.get("id") or f"sez-{idx}")
        lines.extend([f"## {idx}. {sec.get('title') or f'Sezione {idx}'}", ""])
        rows = sec.get("rows") or []
        if rows:
            lines.append("| Contributo | Formula | Nota |")
            lines.append("| :--- | :--- | :--- |")
            for r in rows:
                lbl = _md_table_cell(r.get("label", ""))
                if r.get("warning_highlight"):
                    lbl = f"⚠ **{lbl}**"
                form = _md_table_cell(r.get("formula_md", ""))
                note = _md_table_cell(r.get("note_md", ""))
                lines.append(f"| {lbl} | {form} | {note} |")
            lines.append("")
        if (sec.get("formulas_md") or "").strip():
            lines.append(sec["formulas_md"].strip())
            lines.append("")
        if sid in svg_embeds:
            lines.append(f"![[{svg_embeds[sid]}]]")
            if (sec.get("svg_caption") or "").strip():
                lines.append(f"*{sec['svg_caption'].strip()}*")
            lines.append("")
        if (sec.get("rule_md") or "").strip():
            lines.append(f"**Regola:** {sec['rule_md'].strip()}")
            lines.append("")
        for n in notes_by_sec.get(sid, []):
            kind = n.get("kind") or "note"
            ckind = "danger" if kind == "warning" else "tip"
            default_t = "ATTENZIONE!!!" if kind == "warning" else "Nota"
            ntitle = (n.get("title") or default_t).strip()
            src_lbl = (n.get("source_label") or "").strip()
            head = f"{ntitle} ({src_lbl})" if src_lbl else ntitle
            lines.extend(_callout_block(ckind, head, (n.get("body_md") or "").splitlines()))
            lines.append("")

    if orphan_notes:
        lines.extend(["---", "", "## Note generali e avvertenze", ""])
        for n in orphan_notes:
            kind = n.get("kind") or "note"
            ckind = "danger" if kind == "warning" else "tip"
            ntitle = (n.get("title") or ("ATTENZIONE!!!" if kind == "warning" else "Nota")).strip()
            src_lbl = (n.get("source_label") or "").strip()
            head = f"{ntitle} ({src_lbl})" if src_lbl else ntitle
            lines.extend(_callout_block(ckind, head, (n.get("body_md") or "").splitlines()))
            lines.append("")

    return "\n".join(lines).strip() + "\n"


def export_cheatsheet_to_obsidian(conn, course_id: str) -> dict[str, Any]:
    """Export the course barebones/progressive Cheatsheet and its SVG figures into Obsidian."""
    crow = conn.execute("SELECT * FROM courses WHERE id = ?", (course_id,)).fetchone()
    if not crow:
        raise LookupError("Corso non trovato.")
    course = dict(crow)
    container = _load_playbook_container(conn, course_id)
    cs = sanitize_cheatsheet_obj(container.get("cheatsheet"))
    if not cs or (not cs["sections"] and not cs["margin_notes"]):
        raise ValueError("Genera prima una Cheatsheet o aggiungi almeno una nota da esportare.")

    raw_vault = get_setting(conn, "vault_path", config.DEFAULT_VAULT_PATH)
    vault_root = Path(raw_vault).expanduser().resolve()
    if not vault_root.is_dir():
        raise FileNotFoundError(f"Vault Obsidian non trovato: {vault_root}")

    course_folder = (course.get("obsidian_folder") or "").strip().strip("/")
    if not course_folder:
        course_folder = f"Uni/{obsidian.sanitize_filename(course['name'])}"

    safe_course = obsidian.sanitize_filename(course["name"], fallback="Corso")[:60]
    safe_course_slug = _slugify_id(safe_course, "corso")[:32]
    rel_path = cs.get("obsidian_rel_path") or f"{course_folder}/Esami/Cheatsheet - {safe_course}.md"
    target_path = obsidian.safe_vault_path(vault_root, rel_path)

    # Save valid SVG diagrams into <course_folder>/Allegati/
    svg_embeds: dict[str, str] = {}
    for idx, sec in enumerate(cs.get("sections") or [], start=1):
        svg_src = (sec.get("svg_diagram") or "").strip()
        if not svg_src:
            continue
        clean_svg = obsidian.normalize_and_validate_svg(svg_src)
        if not clean_svg:
            continue
        sid = _slugify_id(sec.get("id") or f"sez-{idx}", f"sez-{idx}")
        svg_name = f"cheatsheet-{safe_course_slug}-{sid}.svg"
        svg_rel = f"{course_folder}/Allegati/{svg_name}"
        svg_target = obsidian.safe_vault_path(vault_root, svg_rel)
        svg_target.parent.mkdir(parents=True, exist_ok=True)
        obsidian._atomic_write_text(svg_target, clean_svg + "\n")
        svg_embeds[str(sec.get("id") or "")] = svg_name

    existing_meta: dict[str, Any] = {}
    if target_path.is_file():
        obsidian.backup_vault_file(vault_root, target_path)
        existing_meta, _ = obsidian.parse_frontmatter(
            target_path.read_text(encoding="utf-8", errors="replace")
        )

    meta = dict(existing_meta)
    meta["title"] = cs.get("title") or f"Cheatsheet Operativo - {course['name']}"
    meta["course"] = course["name"]
    meta["date"] = now_iso()[:10]
    meta["source"] = "Teo"
    meta["tags"] = sorted(set(list(meta.get("tags") or []) + ["esame", "cheatsheet"]))

    body_md = _format_cheatsheet_markdown(course, cs, svg_embeds)
    obsidian._atomic_write_text(target_path, obsidian.serialize_frontmatter(meta, body_md))

    actual_rel = str(target_path.relative_to(vault_root))
    cs["obsidian_rel_path"] = actual_rel
    ep = save_course_cheatsheet(conn, course_id, cs)
    return {"ok": True, "rel_path": actual_rel, "svg_count": len(svg_embeds), "exam_profile": ep}


def maybe_autosave_cheatsheet_to_obsidian(conn, course_id: str) -> str | None:
    """Best-effort auto-sync of the Cheatsheet to Obsidian when auto_save_obsidian is active."""
    auto_save = str(get_setting(conn, "auto_save_obsidian", "true")).strip().lower()
    if auto_save not in ("1", "true", "yes", "si", "sì"):
        return None
    try:
        res = export_cheatsheet_to_obsidian(conn, course_id)
        return res.get("rel_path")
    except Exception as exc:
        logger.info("Auto-save cheatsheet Obsidian saltato per corso %s: %s", course_id, exc)
        return None
