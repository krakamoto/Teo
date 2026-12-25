"""FastAPI routes for Teo Calendar, Semester Schedule, Study Goals, and Strategic Planner Chat."""
from __future__ import annotations

import asyncio
import json
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel, Field

from . import agy_client, google_sync_service, planner_prompts, planner_service, sync_client
from .config import DEFAULT_THEORY_MODEL
from .db import (
    get_db,
    get_setting,
    new_id,
    now_iso,
    record_deletion,
    record_deletion_cascade,
)

router = APIRouter()


def _sse(data: dict[str, Any]) -> str:
    return f"data: {json.dumps(data, ensure_ascii=False)}\n\n"


def _sse_progress(ev: dict[str, Any]) -> str:
    return _sse(
        {
            "type": "progress",
            "phase": ev.get("phase") or "thinking",
            "elapsed_seconds": float(ev.get("elapsed_seconds") or 0.0),
            "chars": int(ev.get("chars") or 0),
            "thinking_tokens": int(ev.get("thinking_tokens") or 0),
        }
    )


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


# ---------------------------------------------------------------------------
# Pydantic Schemas
# ---------------------------------------------------------------------------


class StudyProfileUpdate(BaseModel):
    lecture_day_hours: float | None = Field(default=None, ge=0.0, le=16.0)
    free_day_hours: float | None = Field(default=None, ge=0.0, le=16.0)
    rest_days: list[int] | None = None
    preferred_slot: str | None = None
    notes: str | None = None


class SemesterBreakIn(BaseModel):
    label: str = "Pausa didattica"
    start_date: str
    end_date: str = ""


class SemesterCreate(BaseModel):
    name: str
    start_date: str
    end_date: str
    breaks: list[SemesterBreakIn] = Field(default_factory=list)
    notes: str = ""
    is_active: bool = True


class SemesterUpdate(BaseModel):
    name: str | None = None
    start_date: str | None = None
    end_date: str | None = None
    breaks: list[SemesterBreakIn] | None = None
    notes: str | None = None
    is_active: bool | None = None


class ScheduleRuleCreate(BaseModel):
    semester_id: str
    course_id: str | None = None
    course_label: str = ""
    weekday: int = Field(ge=0, le=6)
    start_time: str
    end_time: str
    lesson_type: str = "lezione"
    location: str = ""
    color: str = ""
    notes: str = ""


class ScheduleRuleUpdate(BaseModel):
    course_id: str | None = None
    course_label: str | None = None
    weekday: int | None = Field(default=None, ge=0, le=6)
    start_time: str | None = None
    end_time: str | None = None
    lesson_type: str | None = None
    location: str | None = None
    color: str | None = None
    notes: str | None = None


class ScheduleExceptionCreate(BaseModel):
    semester_id: str
    rule_id: str | None = None
    course_id: str | None = None
    course_label: str = ""
    exception_date: str
    action: str = "skip"  # skip | move | extra
    new_date: str = ""
    start_time: str = ""
    end_time: str = ""
    lesson_type: str = "lezione"
    location: str = ""
    notes: str = ""


class CalendarExamCreate(BaseModel):
    semester_id: str | None = None
    course_id: str | None = None
    course_label: str = ""
    title: str
    exam_type: str = "scritto"
    exam_date: str
    start_time: str = ""
    end_time: str = ""
    location: str = ""
    status: str = "pianificato"
    priority: str = "alta"
    linked_exam_id: str | None = None
    notes: str = ""


class CalendarExamUpdate(BaseModel):
    semester_id: str | None = None
    course_id: str | None = None
    course_label: str | None = None
    title: str | None = None
    exam_type: str | None = None
    exam_date: str | None = None
    start_time: str | None = None
    end_time: str | None = None
    location: str | None = None
    status: str | None = None
    priority: str | None = None
    linked_exam_id: str | None = None
    notes: str | None = None


class StudyGoalCreate(BaseModel):
    granularity: str = "daily"  # daily | weekly
    target_date: str = ""
    week_start: str = ""
    start_time: str = ""
    estimated_minutes: int | None = Field(default=None, ge=5, le=3600)
    course_id: str | None = None
    exam_id: str | None = None
    prep_focus: str = "generale"
    title: str
    description: str = ""
    lesson_ids: list[str] = Field(default_factory=list)
    status: str = "todo"
    sort_order: int = 0


class StudyGoalUpdate(BaseModel):
    granularity: str | None = None
    target_date: str | None = None
    week_start: str | None = None
    start_time: str | None = None
    estimated_minutes: int | None = Field(default=None, ge=0, le=3600)
    course_id: str | None = None
    exam_id: str | None = None
    prep_focus: str | None = None
    title: str | None = None
    description: str | None = None
    lesson_ids: list[str] | None = None
    status: str | None = None
    sort_order: int | None = None


class PlannerThreadCreate(BaseModel):
    title: str = ""
    focus_course_ids: list[str] = Field(default_factory=list)
    focus_exam_id: str | None = None


class PlannerThreadUpdate(BaseModel):
    title: str | None = None
    focus_course_ids: list[str] | None = None
    focus_exam_id: str | None = None


class PlannerChatSendRequest(BaseModel):
    message: str
    model: str = ""
    request_structured_plan: bool = False


class ApplyPlanRequest(BaseModel):
    mode: str = "append"  # append | replace_future_ai
    selected_weekly_indices: list[int] | None = None
    selected_daily_indices: list[int] | None = None


class ExportObsidianRequest(BaseModel):
    course_id: str | None = None
    include_completed: bool = True


# ---------------------------------------------------------------------------
# Summary & Study Profile
# ---------------------------------------------------------------------------


@router.get("/api/planner/summary")
def api_planner_summary():
    today = date.today()
    today_iso = today.isoformat()
    curr_week = planner_service.monday_of_week(today)
    with get_db() as conn:
        courses_map = {r["id"]: r["name"] for r in conn.execute("SELECT id, name FROM courses").fetchall()}
        upcoming_rows = conn.execute(
            """SELECT * FROM calendar_exams
               WHERE status = 'pianificato' AND exam_date >= ?
               ORDER BY exam_date ASC, start_time ASC
               LIMIT 6""",
            (today_iso,),
        ).fetchall()
        upcoming_exams = []
        for r in upcoming_rows:
            ex = planner_service.serialize_exam(r, courses_map)
            ex["days_left"] = (planner_service.parse_iso_date(ex["exam_date"]) - today).days
            upcoming_exams.append(ex)

        today_todo = conn.execute(
            "SELECT COUNT(*) FROM study_goals WHERE granularity = 'daily' AND target_date = ? AND status = 'todo'",
            (today_iso,),
        ).fetchone()[0]
        today_done = conn.execute(
            "SELECT COUNT(*) FROM study_goals WHERE granularity = 'daily' AND target_date = ? AND status = 'done'",
            (today_iso,),
        ).fetchone()[0]
        week_todo = conn.execute(
            "SELECT COUNT(*) FROM study_goals WHERE granularity = 'weekly' AND week_start = ? AND status = 'todo'",
            (curr_week,),
        ).fetchone()[0]
        active_sem_row = conn.execute(
            "SELECT * FROM semesters WHERE is_active = 1 ORDER BY start_date DESC LIMIT 1"
        ).fetchone()
        active_semester = planner_service.serialize_semester(active_sem_row) if active_sem_row else None
        profile = planner_service.get_study_profile(conn)

    return {
        "today": today_iso,
        "week_start": curr_week,
        "upcoming_exams": upcoming_exams,
        "today_goals_todo": today_todo,
        "today_goals_done": today_done,
        "week_goals_todo": week_todo,
        "active_semester": active_semester,
        "study_profile": profile,
    }


@router.get("/api/planner/profile")
def api_get_study_profile():
    with get_db() as conn:
        return {"profile": planner_service.get_study_profile(conn)}


@router.put("/api/planner/profile")
def api_update_study_profile(payload: StudyProfileUpdate):
    with get_db() as conn:
        current = planner_service.get_study_profile(conn)
        updates = payload.model_dump(exclude_none=True)
        current.update(updates)
        saved = planner_service.save_study_profile(conn, current)
    sync_client.schedule_push()
    return {"profile": saved}


# ---------------------------------------------------------------------------
# Semesters & Recurring Schedule Rules + Exceptions
# ---------------------------------------------------------------------------


@router.get("/api/calendar/semesters")
def api_list_semesters():
    with get_db() as conn:
        rows = conn.execute(
            "SELECT * FROM semesters ORDER BY is_active DESC, start_date DESC, created_at DESC"
        ).fetchall()
        semesters = [planner_service.serialize_semester(r) for r in rows]
    return {"semesters": semesters}


@router.post("/api/calendar/semesters")
def api_create_semester(payload: SemesterCreate):
    name = payload.name.strip()
    if not name:
        raise HTTPException(status_code=400, detail="Nome semestre obbligatorio")
    try:
        sd = planner_service.parse_iso_date(payload.start_date, "data inizio")
        ed = planner_service.parse_iso_date(payload.end_date, "data fine")
        if ed < sd:
            raise ValueError("La data di fine semestre non può precedere la data di inizio")
        breaks = planner_service.normalize_breaks([b.model_dump() for b in payload.breaks])
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    ts = now_iso()
    sid = new_id()
    with get_db() as conn:
        if payload.is_active:
            conn.execute("UPDATE semesters SET is_active = 0, updated_at = ? WHERE is_active = 1", (ts,))
        conn.execute(
            """INSERT INTO semesters (id, name, start_date, end_date, breaks_json, notes, is_active, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                sid,
                name,
                sd.isoformat(),
                ed.isoformat(),
                json.dumps(breaks, ensure_ascii=False),
                payload.notes.strip(),
                1 if payload.is_active else 0,
                ts,
                ts,
            ),
        )
        row = conn.execute("SELECT * FROM semesters WHERE id = ?", (sid,)).fetchone()
    sync_client.schedule_push()
    google_sync_service.schedule_google_sync()
    return {"semester": planner_service.serialize_semester(row)}


@router.patch("/api/calendar/semesters/{semester_id}")
def api_update_semester(semester_id: str, payload: SemesterUpdate):
    with get_db() as conn:
        existing = conn.execute("SELECT * FROM semesters WHERE id = ?", (semester_id,)).fetchone()
        if not existing:
            raise HTTPException(status_code=404, detail="Semestre non trovato")
        cur = planner_service.serialize_semester(existing)
        name = payload.name.strip() if payload.name is not None else cur["name"]
        if not name:
            raise HTTPException(status_code=400, detail="Nome semestre obbligatorio")
        try:
            sd = planner_service.parse_iso_date(payload.start_date or cur["start_date"], "data inizio")
            ed = planner_service.parse_iso_date(payload.end_date or cur["end_date"], "data fine")
            if ed < sd:
                raise ValueError("La data di fine semestre non può precedere la data di inizio")
            breaks = (
                planner_service.normalize_breaks([b.model_dump() for b in payload.breaks])
                if payload.breaks is not None
                else cur["breaks"]
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        notes = payload.notes.strip() if payload.notes is not None else cur["notes"]
        is_active = payload.is_active if payload.is_active is not None else cur["is_active"]
        ts = now_iso()
        if is_active:
            conn.execute(
                "UPDATE semesters SET is_active = 0, updated_at = ? WHERE is_active = 1 AND id != ?",
                (ts, semester_id),
            )
        conn.execute(
            """UPDATE semesters SET name=?, start_date=?, end_date=?, breaks_json=?, notes=?, is_active=?, updated_at=?
               WHERE id=?""",
            (
                name,
                sd.isoformat(),
                ed.isoformat(),
                json.dumps(breaks, ensure_ascii=False),
                notes,
                1 if is_active else 0,
                ts,
                semester_id,
            ),
        )
        row = conn.execute("SELECT * FROM semesters WHERE id = ?", (semester_id,)).fetchone()
    sync_client.schedule_push()
    google_sync_service.schedule_google_sync()
    return {"semester": planner_service.serialize_semester(row)}


@router.delete("/api/calendar/semesters/{semester_id}")
def api_delete_semester(semester_id: str):
    with get_db() as conn:
        existing = conn.execute("SELECT id FROM semesters WHERE id = ?", (semester_id,)).fetchone()
        if not existing:
            raise HTTPException(status_code=404, detail="Semestre non trovato")
        record_deletion_cascade(conn, "semesters", semester_id)
        conn.execute("DELETE FROM semesters WHERE id = ?", (semester_id,))
    sync_client.schedule_push()
    google_sync_service.schedule_google_sync()
    return {"deleted": True}


@router.get("/api/calendar/schedule-rules")
def api_list_schedule_rules(semester_id: str | None = None):
    with get_db() as conn:
        courses_map = {r["id"]: r["name"] for r in conn.execute("SELECT id, name FROM courses").fetchall()}
        q = "SELECT * FROM schedule_rules"
        params: list[Any] = []
        if semester_id:
            q += " WHERE semester_id = ?"
            params.append(semester_id)
        q += " ORDER BY weekday ASC, start_time ASC, created_at ASC"
        rules = []
        for r in conn.execute(q, params).fetchall():
            d = dict(r)
            d["course_name"] = courses_map.get(d.get("course_id") or "", "") or d.get("course_label") or "Lezione"
            if not d.get("color"):
                d["color"] = planner_service.course_color_for(d.get("course_id"), d["course_name"])
            rules.append(d)
    return {"rules": rules}


@router.post("/api/calendar/schedule-rules")
def api_create_schedule_rule(payload: ScheduleRuleCreate):
    lesson_type = (payload.lesson_type or "lezione").strip().lower()
    if lesson_type not in planner_service.LESSON_TYPES:
        raise HTTPException(status_code=400, detail="Tipo lezione non valido")
    try:
        st = planner_service.validate_hhmm(payload.start_time, allow_empty=False, field_name="ora inizio")
        et = planner_service.validate_hhmm(payload.end_time, allow_empty=False, field_name="ora fine")
        if et <= st:
            raise ValueError("L'ora di fine deve essere successiva all'ora di inizio")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    cid = (payload.course_id or "").strip() or None
    clabel = payload.course_label.strip()
    if not cid and not clabel:
        raise HTTPException(status_code=400, detail="Seleziona un corso o indica il nome della materia")

    ts = now_iso()
    rid = new_id()
    with get_db() as conn:
        if not conn.execute("SELECT 1 FROM semesters WHERE id = ?", (payload.semester_id,)).fetchone():
            raise HTTPException(status_code=404, detail="Semestre non trovato")
        if cid and not conn.execute("SELECT 1 FROM courses WHERE id = ?", (cid,)).fetchone():
            raise HTTPException(status_code=404, detail="Corso non trovato")
        color = payload.color.strip() or planner_service.course_color_for(cid, clabel)
        conn.execute(
            """INSERT INTO schedule_rules
               (id, semester_id, course_id, course_label, weekday, start_time, end_time,
                lesson_type, location, color, notes, created_at, updated_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                rid,
                payload.semester_id,
                cid,
                clabel,
                payload.weekday,
                st,
                et,
                lesson_type,
                payload.location.strip(),
                color,
                payload.notes.strip(),
                ts,
                ts,
            ),
        )
        row = dict(conn.execute("SELECT * FROM schedule_rules WHERE id = ?", (rid,)).fetchone())
    sync_client.schedule_push()
    google_sync_service.schedule_google_sync()
    return {"rule": row}


@router.patch("/api/calendar/schedule-rules/{rule_id}")
def api_update_schedule_rule(rule_id: str, payload: ScheduleRuleUpdate):
    with get_db() as conn:
        existing = conn.execute("SELECT * FROM schedule_rules WHERE id = ?", (rule_id,)).fetchone()
        if not existing:
            raise HTTPException(status_code=404, detail="Slot orario non trovato")
        cur = dict(existing)
        cid = (
            (payload.course_id.strip() or None)
            if payload.course_id is not None
            else cur.get("course_id")
        )
        if cid and not conn.execute("SELECT 1 FROM courses WHERE id = ?", (cid,)).fetchone():
            raise HTTPException(status_code=404, detail="Corso non trovato")
        clabel = payload.course_label.strip() if payload.course_label is not None else cur.get("course_label", "")
        weekday = payload.weekday if payload.weekday is not None else cur["weekday"]
        lesson_type = (payload.lesson_type or cur["lesson_type"]).strip().lower()
        if lesson_type not in planner_service.LESSON_TYPES:
            raise HTTPException(status_code=400, detail="Tipo lezione non valido")
        try:
            st = planner_service.validate_hhmm(payload.start_time or cur["start_time"], allow_empty=False, field_name="ora inizio")
            et = planner_service.validate_hhmm(payload.end_time or cur["end_time"], allow_empty=False, field_name="ora fine")
            if et <= st:
                raise ValueError("L'ora di fine deve essere successiva all'ora di inizio")
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        location = payload.location.strip() if payload.location is not None else cur.get("location", "")
        color = payload.color.strip() if payload.color is not None else cur.get("color", "")
        notes = payload.notes.strip() if payload.notes is not None else cur.get("notes", "")
        ts = now_iso()
        conn.execute(
            """UPDATE schedule_rules SET
               course_id=?, course_label=?, weekday=?, start_time=?, end_time=?,
               lesson_type=?, location=?, color=?, notes=?, updated_at=?
               WHERE id=?""",
            (cid, clabel, weekday, st, et, lesson_type, location, color, notes, ts, rule_id),
        )
        row = dict(conn.execute("SELECT * FROM schedule_rules WHERE id = ?", (rule_id,)).fetchone())
    sync_client.schedule_push()
    google_sync_service.schedule_google_sync()
    return {"rule": row}


@router.delete("/api/calendar/schedule-rules/{rule_id}")
def api_delete_schedule_rule(rule_id: str):
    with get_db() as conn:
        if not conn.execute("SELECT 1 FROM schedule_rules WHERE id = ?", (rule_id,)).fetchone():
            raise HTTPException(status_code=404, detail="Slot orario non trovato")
        record_deletion(conn, "schedule_rules", rule_id)
        conn.execute("DELETE FROM schedule_rules WHERE id = ?", (rule_id,))
    sync_client.schedule_push()
    google_sync_service.schedule_google_sync()
    return {"deleted": True}


@router.post("/api/calendar/schedule-exceptions")
def api_create_schedule_exception(payload: ScheduleExceptionCreate):
    action = (payload.action or "skip").strip().lower()
    if action not in planner_service.EXCEPTION_ACTIONS:
        raise HTTPException(status_code=400, detail="Azione eccezione non valida (usa: skip, move, extra)")
    lesson_type = (payload.lesson_type or "lezione").strip().lower()
    if lesson_type not in planner_service.LESSON_TYPES:
        lesson_type = "lezione"
    try:
        exc_date = planner_service.parse_iso_date(payload.exception_date, "data eccezione").isoformat()
        new_date = (
            planner_service.parse_iso_date(payload.new_date, "nuova data").isoformat()
            if payload.new_date.strip()
            else ""
        )
        if action == "move" and not new_date:
            raise ValueError("Per spostare una lezione indica la nuova data")
        st = planner_service.validate_hhmm(payload.start_time, allow_empty=(action == "skip"), field_name="ora inizio")
        et = planner_service.validate_hhmm(payload.end_time, allow_empty=(action == "skip"), field_name="ora fine")
        if st and et and et <= st:
            raise ValueError("L'ora di fine deve essere successiva all'ora di inizio")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    ts = now_iso()
    eid = new_id()
    rule_id = (payload.rule_id or "").strip() or None
    cid = (payload.course_id or "").strip() or None
    with get_db() as conn:
        if not conn.execute("SELECT 1 FROM semesters WHERE id = ?", (payload.semester_id,)).fetchone():
            raise HTTPException(status_code=404, detail="Semestre non trovato")
        if rule_id and not conn.execute("SELECT 1 FROM schedule_rules WHERE id = ?", (rule_id,)).fetchone():
            raise HTTPException(status_code=404, detail="Slot orario non trovato")
        if cid and not conn.execute("SELECT 1 FROM courses WHERE id = ?", (cid,)).fetchone():
            raise HTTPException(status_code=404, detail="Corso non trovato")
        # Prevent duplicate skip/move on same (rule_id, exception_date)
        if rule_id and action in ("skip", "move"):
            dup = conn.execute(
                "SELECT id FROM schedule_exceptions WHERE rule_id = ? AND exception_date = ?",
                (rule_id, exc_date),
            ).fetchone()
            if dup:
                record_deletion(conn, "schedule_exceptions", dup["id"], ts)
                conn.execute("DELETE FROM schedule_exceptions WHERE id = ?", (dup["id"],))
        conn.execute(
            """INSERT INTO schedule_exceptions
               (id, semester_id, rule_id, course_id, course_label, exception_date, action,
                new_date, start_time, end_time, lesson_type, location, notes, created_at, updated_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                eid,
                payload.semester_id,
                rule_id,
                cid,
                payload.course_label.strip(),
                exc_date,
                action,
                new_date,
                st,
                et,
                lesson_type,
                payload.location.strip(),
                payload.notes.strip(),
                ts,
                ts,
            ),
        )
        row = dict(conn.execute("SELECT * FROM schedule_exceptions WHERE id = ?", (eid,)).fetchone())
    sync_client.schedule_push()
    google_sync_service.schedule_google_sync()
    return {"exception": row}


@router.delete("/api/calendar/schedule-exceptions/{exception_id}")
def api_delete_schedule_exception(exception_id: str):
    with get_db() as conn:
        if not conn.execute("SELECT 1 FROM schedule_exceptions WHERE id = ?", (exception_id,)).fetchone():
            raise HTTPException(status_code=404, detail="Eccezione non trovata")
        record_deletion(conn, "schedule_exceptions", exception_id)
        conn.execute("DELETE FROM schedule_exceptions WHERE id = ?", (exception_id,))
    sync_client.schedule_push()
    google_sync_service.schedule_google_sync()
    return {"deleted": True}


@router.get("/api/calendar/events")
def api_calendar_events(
    start: str = Query(..., description="YYYY-MM-DD"),
    end: str = Query(..., description="YYYY-MM-DD"),
    course_id: str | None = None,
    semester_id: str | None = None,
):
    with get_db() as conn:
        try:
            data = planner_service.expand_calendar_range(
                conn,
                start,
                end,
                course_id=(course_id or "").strip() or None,
                semester_id=(semester_id or "").strip() or None,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
    return data


# ---------------------------------------------------------------------------
# Exams (Scritto / Orale differentiation)
# ---------------------------------------------------------------------------


@router.get("/api/calendar/exams")
def api_list_exams(course_id: str | None = None, include_past: bool = True):
    today = date.today()
    with get_db() as conn:
        courses_map = {r["id"]: r["name"] for r in conn.execute("SELECT id, name FROM courses").fetchall()}
        q = "SELECT * FROM calendar_exams WHERE 1=1"
        params: list[Any] = []
        if course_id:
            q += " AND course_id = ?"
            params.append(course_id)
        if not include_past:
            q += " AND exam_date >= ?"
            params.append(today.isoformat())
        q += " ORDER BY exam_date ASC, start_time ASC, created_at ASC"
        exams = []
        for r in conn.execute(q, params).fetchall():
            ex = planner_service.serialize_exam(r, courses_map)
            ex["days_left"] = (planner_service.parse_iso_date(ex["exam_date"]) - today).days
            exams.append(ex)
    return {"exams": exams}


@router.post("/api/calendar/exams")
def api_create_exam(payload: CalendarExamCreate):
    title = payload.title.strip()
    if not title:
        raise HTTPException(status_code=400, detail="Titolo o appello dell'esame obbligatorio")
    exam_type = (payload.exam_type or "scritto").strip().lower()
    if exam_type not in planner_service.EXAM_TYPES:
        raise HTTPException(status_code=400, detail="Tipo prova non valido")
    status = (payload.status or "pianificato").strip().lower()
    if status not in planner_service.EXAM_STATUSES:
        raise HTTPException(status_code=400, detail="Stato esame non valido")
    priority = (payload.priority or "alta").strip().lower()
    if priority not in planner_service.EXAM_PRIORITIES:
        raise HTTPException(status_code=400, detail="Priorità non valida")
    try:
        ex_date = planner_service.parse_iso_date(payload.exam_date, "data esame").isoformat()
        st = planner_service.validate_hhmm(payload.start_time, allow_empty=True, field_name="ora inizio")
        et = planner_service.validate_hhmm(payload.end_time, allow_empty=True, field_name="ora fine")
        if st and et and et <= st:
            raise ValueError("L'ora di fine deve essere successiva all'ora di inizio")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    cid = (payload.course_id or "").strip() or None
    sid = (payload.semester_id or "").strip() or None
    linked_id = (payload.linked_exam_id or "").strip() or None
    clabel = payload.course_label.strip()
    if not cid and not clabel:
        clabel = title

    ts = now_iso()
    eid = new_id()
    with get_db() as conn:
        courses_map = {r["id"]: r["name"] for r in conn.execute("SELECT id, name FROM courses").fetchall()}
        if cid and cid not in courses_map:
            raise HTTPException(status_code=404, detail="Corso non trovato")
        if sid and not conn.execute("SELECT 1 FROM semesters WHERE id = ?", (sid,)).fetchone():
            sid = None
        if linked_id and not conn.execute("SELECT 1 FROM calendar_exams WHERE id = ?", (linked_id,)).fetchone():
            linked_id = None
        conn.execute(
            """INSERT INTO calendar_exams
               (id, semester_id, course_id, course_label, title, exam_type, exam_date,
                start_time, end_time, location, status, priority, linked_exam_id, notes, created_at, updated_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                eid,
                sid,
                cid,
                clabel,
                title,
                exam_type,
                ex_date,
                st,
                et,
                payload.location.strip(),
                status,
                priority,
                linked_id,
                payload.notes.strip(),
                ts,
                ts,
            ),
        )
        row = conn.execute("SELECT * FROM calendar_exams WHERE id = ?", (eid,)).fetchone()
        ex = planner_service.serialize_exam(row, courses_map)
        ex["days_left"] = (planner_service.parse_iso_date(ex["exam_date"]) - date.today()).days
    sync_client.schedule_push()
    google_sync_service.schedule_google_sync()
    return {"exam": ex}


@router.patch("/api/calendar/exams/{exam_id}")
def api_update_exam(exam_id: str, payload: CalendarExamUpdate):
    with get_db() as conn:
        existing = conn.execute("SELECT * FROM calendar_exams WHERE id = ?", (exam_id,)).fetchone()
        if not existing:
            raise HTTPException(status_code=404, detail="Esame non trovato")
        cur = dict(existing)
        courses_map = {r["id"]: r["name"] for r in conn.execute("SELECT id, name FROM courses").fetchall()}

        title = payload.title.strip() if payload.title is not None else cur["title"]
        if not title:
            raise HTTPException(status_code=400, detail="Titolo esame obbligatorio")
        exam_type = (payload.exam_type or cur["exam_type"]).strip().lower()
        if exam_type not in planner_service.EXAM_TYPES:
            raise HTTPException(status_code=400, detail="Tipo prova non valido")
        status = (payload.status or cur["status"]).strip().lower()
        if status not in planner_service.EXAM_STATUSES:
            raise HTTPException(status_code=400, detail="Stato esame non valido")
        priority = (payload.priority or cur["priority"]).strip().lower()
        if priority not in planner_service.EXAM_PRIORITIES:
            raise HTTPException(status_code=400, detail="Priorità non valida")
        try:
            ex_date = planner_service.parse_iso_date(payload.exam_date or cur["exam_date"], "data esame").isoformat()
            st = planner_service.validate_hhmm(
                payload.start_time if payload.start_time is not None else cur.get("start_time", ""),
                allow_empty=True,
                field_name="ora inizio",
            )
            et = planner_service.validate_hhmm(
                payload.end_time if payload.end_time is not None else cur.get("end_time", ""),
                allow_empty=True,
                field_name="ora fine",
            )
            if st and et and et <= st:
                raise ValueError("L'ora di fine deve essere successiva all'ora di inizio")
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

        cid = (payload.course_id.strip() or None) if payload.course_id is not None else cur.get("course_id")
        if cid and cid not in courses_map:
            raise HTTPException(status_code=404, detail="Corso non trovato")
        sid = (payload.semester_id.strip() or None) if payload.semester_id is not None else cur.get("semester_id")
        linked_id = (
            (payload.linked_exam_id.strip() or None)
            if payload.linked_exam_id is not None
            else cur.get("linked_exam_id")
        )
        if linked_id == exam_id:
            linked_id = None
        clabel = payload.course_label.strip() if payload.course_label is not None else cur.get("course_label", "")
        location = payload.location.strip() if payload.location is not None else cur.get("location", "")
        notes = payload.notes.strip() if payload.notes is not None else cur.get("notes", "")
        ts = now_iso()

        conn.execute(
            """UPDATE calendar_exams SET
               semester_id=?, course_id=?, course_label=?, title=?, exam_type=?, exam_date=?,
               start_time=?, end_time=?, location=?, status=?, priority=?, linked_exam_id=?, notes=?, updated_at=?
               WHERE id=?""",
            (
                sid,
                cid,
                clabel,
                title,
                exam_type,
                ex_date,
                st,
                et,
                location,
                status,
                priority,
                linked_id,
                notes,
                ts,
                exam_id,
            ),
        )
        row = conn.execute("SELECT * FROM calendar_exams WHERE id = ?", (exam_id,)).fetchone()
        ex = planner_service.serialize_exam(row, courses_map)
        ex["days_left"] = (planner_service.parse_iso_date(ex["exam_date"]) - date.today()).days
    sync_client.schedule_push()
    google_sync_service.schedule_google_sync()
    return {"exam": ex}


@router.delete("/api/calendar/exams/{exam_id}")
def api_delete_exam(exam_id: str):
    with get_db() as conn:
        if not conn.execute("SELECT 1 FROM calendar_exams WHERE id = ?", (exam_id,)).fetchone():
            raise HTTPException(status_code=404, detail="Esame non trovato")
        ts = now_iso()
        conn.execute("UPDATE calendar_exams SET linked_exam_id = NULL, updated_at = ? WHERE linked_exam_id = ?", (ts, exam_id))
        record_deletion(conn, "calendar_exams", exam_id, ts)
        conn.execute("DELETE FROM calendar_exams WHERE id = ?", (exam_id,))
    sync_client.schedule_push()
    google_sync_service.schedule_google_sync()
    return {"deleted": True}


# ---------------------------------------------------------------------------
# Study Goals (Daily & Weekly)
# ---------------------------------------------------------------------------


@router.get("/api/planner/goals")
def api_list_goals(
    granularity: str | None = None,
    course_id: str | None = None,
    exam_id: str | None = None,
    prep_focus: str | None = None,
    status: str | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
):
    with get_db() as conn:
        courses_map = {r["id"]: r["name"] for r in conn.execute("SELECT id, name FROM courses").fetchall()}
        exams_map = {
            r["id"]: planner_service.serialize_exam(r, courses_map)
            for r in conn.execute("SELECT * FROM calendar_exams").fetchall()
        }
        lessons_map = {
            r["id"]: dict(r)
            for r in conn.execute("SELECT id, course_id, number_prefix, title, status FROM lessons").fetchall()
        }
        q = "SELECT * FROM study_goals WHERE 1=1"
        params: list[Any] = []
        if granularity:
            q += " AND granularity = ?"
            params.append(granularity)
        if course_id:
            q += " AND course_id = ?"
            params.append(course_id)
        if exam_id:
            q += " AND exam_id = ?"
            params.append(exam_id)
        if prep_focus:
            q += " AND prep_focus = ?"
            params.append(prep_focus)
        if status:
            q += " AND status = ?"
            params.append(status)
        if date_from:
            q += " AND ((granularity = 'daily' AND target_date >= ?) OR (granularity = 'weekly' AND week_start >= ?))"
            ws_from = planner_service.monday_of_week(planner_service.parse_iso_date(date_from, "date_from"))
            params.extend([date_from, ws_from])
        if date_to:
            q += " AND ((granularity = 'daily' AND target_date <= ?) OR (granularity = 'weekly' AND week_start <= ?))"
            params.extend([date_to, date_to])
        q += " ORDER BY granularity DESC, week_start ASC, target_date ASC, sort_order ASC, created_at ASC"
        goals = [
            planner_service.serialize_goal(r, courses_map, exams_map, lessons_map)
            for r in conn.execute(q, params).fetchall()
        ]
    return {"goals": goals}


@router.post("/api/planner/goals")
def api_create_goal(payload: StudyGoalCreate):
    title = payload.title.strip()
    if not title:
        raise HTTPException(status_code=400, detail="Titolo obiettivo obbligatorio")
    gran = (payload.granularity or "daily").strip().lower()
    if gran not in planner_service.GOAL_GRANULARITIES:
        raise HTTPException(status_code=400, detail="Granularità non valida (daily | weekly)")
    focus = (payload.prep_focus or "generale").strip().lower()
    if focus not in planner_service.PREP_FOCUSES:
        raise HTTPException(status_code=400, detail="Focus preparazione non valido")
    status = (payload.status or "todo").strip().lower()
    if status not in planner_service.GOAL_STATUSES:
        raise HTTPException(status_code=400, detail="Stato obiettivo non valido")

    try:
        if gran == "daily":
            td = planner_service.parse_iso_date(payload.target_date or date.today().isoformat(), "data obiettivo")
            target_date = td.isoformat()
            week_start = planner_service.monday_of_week(td)
        else:
            ref_str = payload.week_start or payload.target_date or date.today().isoformat()
            ref_d = planner_service.parse_iso_date(ref_str, "settimana obiettivo")
            target_date = ""
            week_start = planner_service.monday_of_week(ref_d)
        start_time = planner_service.validate_hhmm(payload.start_time, allow_empty=True, field_name="orario")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    cid = (payload.course_id or "").strip() or None
    eid = (payload.exam_id or "").strip() or None
    ts = now_iso()
    gid = new_id()
    with get_db() as conn:
        courses_map = {r["id"]: r["name"] for r in conn.execute("SELECT id, name FROM courses").fetchall()}
        exams_map = {
            r["id"]: planner_service.serialize_exam(r, courses_map)
            for r in conn.execute("SELECT * FROM calendar_exams").fetchall()
        }
        lessons_map = {
            r["id"]: dict(r)
            for r in conn.execute("SELECT id, course_id, number_prefix, title, status FROM lessons").fetchall()
        }
        if cid and cid not in courses_map:
            raise HTTPException(status_code=404, detail="Corso non trovato")
        if eid and eid not in exams_map:
            raise HTTPException(status_code=404, detail="Esame non trovato")
        if not cid and eid:
            cid = exams_map[eid].get("course_id")
        clean_lids = [str(lid) for lid in payload.lesson_ids if str(lid) in lessons_map]
        conn.execute(
            """INSERT INTO study_goals
               (id, granularity, target_date, week_start, start_time, estimated_minutes,
                course_id, exam_id, prep_focus, title, description, lesson_ids_json,
                status, source, plan_batch_id, sort_order, created_at, updated_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                gid,
                gran,
                target_date,
                week_start,
                start_time,
                payload.estimated_minutes,
                cid,
                eid,
                focus,
                title,
                payload.description.strip(),
                json.dumps(clean_lids, ensure_ascii=False),
                status,
                "manual",
                "",
                payload.sort_order,
                ts,
                ts,
            ),
        )
        row = conn.execute("SELECT * FROM study_goals WHERE id = ?", (gid,)).fetchone()
        goal = planner_service.serialize_goal(row, courses_map, exams_map, lessons_map)
    sync_client.schedule_push()
    google_sync_service.schedule_google_sync()
    return {"goal": goal}


@router.patch("/api/planner/goals/{goal_id}")
def api_update_goal(goal_id: str, payload: StudyGoalUpdate):
    with get_db() as conn:
        existing = conn.execute("SELECT * FROM study_goals WHERE id = ?", (goal_id,)).fetchone()
        if not existing:
            raise HTTPException(status_code=404, detail="Obiettivo non trovato")
        cur = dict(existing)
        courses_map = {r["id"]: r["name"] for r in conn.execute("SELECT id, name FROM courses").fetchall()}
        exams_map = {
            r["id"]: planner_service.serialize_exam(r, courses_map)
            for r in conn.execute("SELECT * FROM calendar_exams").fetchall()
        }
        lessons_map = {
            r["id"]: dict(r)
            for r in conn.execute("SELECT id, course_id, number_prefix, title, status FROM lessons").fetchall()
        }

        title = payload.title.strip() if payload.title is not None else cur["title"]
        if not title:
            raise HTTPException(status_code=400, detail="Titolo obiettivo obbligatorio")
        gran = (payload.granularity or cur["granularity"]).strip().lower()
        if gran not in planner_service.GOAL_GRANULARITIES:
            raise HTTPException(status_code=400, detail="Granularità non valida")
        focus = (payload.prep_focus or cur["prep_focus"]).strip().lower()
        if focus not in planner_service.PREP_FOCUSES:
            raise HTTPException(status_code=400, detail="Focus preparazione non valido")
        status = (payload.status or cur["status"]).strip().lower()
        if status not in planner_service.GOAL_STATUSES:
            raise HTTPException(status_code=400, detail="Stato non valido")

        try:
            if gran == "daily":
                raw_td = payload.target_date if payload.target_date is not None else (cur["target_date"] or date.today().isoformat())
                td = planner_service.parse_iso_date(raw_td, "data obiettivo")
                target_date = td.isoformat()
                week_start = planner_service.monday_of_week(td)
            else:
                raw_ws = payload.week_start if payload.week_start is not None else (cur["week_start"] or cur["target_date"] or date.today().isoformat())
                wd = planner_service.parse_iso_date(raw_ws, "settimana obiettivo")
                target_date = ""
                week_start = planner_service.monday_of_week(wd)
            start_time = planner_service.validate_hhmm(
                payload.start_time if payload.start_time is not None else cur.get("start_time", ""),
                allow_empty=True,
                field_name="orario",
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

        est_min = cur.get("estimated_minutes")
        if payload.estimated_minutes is not None:
            est_min = payload.estimated_minutes if payload.estimated_minutes > 0 else None
        cid = (payload.course_id.strip() or None) if payload.course_id is not None else cur.get("course_id")
        eid = (payload.exam_id.strip() or None) if payload.exam_id is not None else cur.get("exam_id")
        if cid and cid not in courses_map:
            raise HTTPException(status_code=404, detail="Corso non trovato")
        if eid and eid not in exams_map:
            raise HTTPException(status_code=404, detail="Esame non trovato")
        desc = payload.description.strip() if payload.description is not None else cur.get("description", "")
        if payload.lesson_ids is not None:
            lids_json = json.dumps([str(x) for x in payload.lesson_ids if str(x) in lessons_map], ensure_ascii=False)
        else:
            lids_json = cur.get("lesson_ids_json", "[]")
        sort_order = payload.sort_order if payload.sort_order is not None else int(cur.get("sort_order", 0))
        ts = now_iso()

        conn.execute(
            """UPDATE study_goals SET
               granularity=?, target_date=?, week_start=?, start_time=?, estimated_minutes=?,
               course_id=?, exam_id=?, prep_focus=?, title=?, description=?, lesson_ids_json=?,
               status=?, sort_order=?, updated_at=?
               WHERE id=?""",
            (
                gran,
                target_date,
                week_start,
                start_time,
                est_min,
                cid,
                eid,
                focus,
                title,
                desc,
                lids_json,
                status,
                sort_order,
                ts,
                goal_id,
            ),
        )
        row = conn.execute("SELECT * FROM study_goals WHERE id = ?", (goal_id,)).fetchone()
        goal = planner_service.serialize_goal(row, courses_map, exams_map, lessons_map)
    sync_client.schedule_push()
    google_sync_service.schedule_google_sync()
    return {"goal": goal}


@router.delete("/api/planner/goals/{goal_id}")
def api_delete_goal(goal_id: str):
    with get_db() as conn:
        if not conn.execute("SELECT 1 FROM study_goals WHERE id = ?", (goal_id,)).fetchone():
            raise HTTPException(status_code=404, detail="Obiettivo non trovato")
        record_deletion(conn, "study_goals", goal_id)
        conn.execute("DELETE FROM study_goals WHERE id = ?", (goal_id,))
    sync_client.schedule_push()
    google_sync_service.schedule_google_sync()
    return {"deleted": True}


# ---------------------------------------------------------------------------
# Strategic Planner Multi-Thread Chat (SSE) + 1-Click Plan Application
# ---------------------------------------------------------------------------


@router.get("/api/planner/threads")
def api_list_planner_threads():
    with get_db() as conn:
        rows = conn.execute(
            """SELECT t.*,
                      (SELECT COUNT(*) FROM planner_messages m WHERE m.thread_id = t.id) AS message_count
               FROM planner_threads t
               ORDER BY t.updated_at DESC, t.created_at DESC"""
        ).fetchall()
        threads = [planner_service.serialize_thread(r) for r in rows]
    return {"threads": threads}


@router.post("/api/planner/threads")
def api_create_planner_thread(payload: PlannerThreadCreate):
    title = payload.title.strip() or "Nuovo piano di studio"
    ts = now_iso()
    tid = new_id()
    focus_exam_id = (payload.focus_exam_id or "").strip() or None
    with get_db() as conn:
        valid_courses = {r[0] for r in conn.execute("SELECT id FROM courses").fetchall()}
        focus_cids = [str(cid) for cid in payload.focus_course_ids if str(cid) in valid_courses]
        if focus_exam_id:
            ex = conn.execute("SELECT id, course_id FROM calendar_exams WHERE id = ?", (focus_exam_id,)).fetchone()
            if not ex:
                focus_exam_id = None
            elif ex["course_id"] and ex["course_id"] not in focus_cids:
                focus_cids.append(ex["course_id"])
        conn.execute(
            """INSERT INTO planner_threads (id, title, focus_course_ids_json, focus_exam_id, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (tid, title, json.dumps(focus_cids, ensure_ascii=False), focus_exam_id, ts, ts),
        )
        row = conn.execute("SELECT * FROM planner_threads WHERE id = ?", (tid,)).fetchone()
        thread = planner_service.serialize_thread(row)
        thread["message_count"] = 0
    sync_client.schedule_push()
    return {"thread": thread}


@router.patch("/api/planner/threads/{thread_id}")
def api_update_planner_thread(thread_id: str, payload: PlannerThreadUpdate):
    with get_db() as conn:
        existing = conn.execute("SELECT * FROM planner_threads WHERE id = ?", (thread_id,)).fetchone()
        if not existing:
            raise HTTPException(status_code=404, detail="Conversazione non trovata")
        cur = planner_service.serialize_thread(existing)
        title = payload.title.strip() if payload.title is not None else cur["title"]
        if not title:
            raise HTTPException(status_code=400, detail="Titolo conversazione obbligatorio")
        valid_courses = {r[0] for r in conn.execute("SELECT id FROM courses").fetchall()}
        focus_cids = (
            [str(cid) for cid in payload.focus_course_ids if str(cid) in valid_courses]
            if payload.focus_course_ids is not None
            else cur["focus_course_ids"]
        )
        if payload.focus_exam_id is not None:
            feid = payload.focus_exam_id.strip() or None
            if feid and not conn.execute("SELECT 1 FROM calendar_exams WHERE id = ?", (feid,)).fetchone():
                feid = None
        else:
            feid = cur.get("focus_exam_id")
        ts = now_iso()
        conn.execute(
            """UPDATE planner_threads SET title=?, focus_course_ids_json=?, focus_exam_id=?, updated_at=?
               WHERE id=?""",
            (title, json.dumps(focus_cids, ensure_ascii=False), feid, ts, thread_id),
        )
        row = conn.execute("SELECT * FROM planner_threads WHERE id = ?", (thread_id,)).fetchone()
        thread = planner_service.serialize_thread(row)
    sync_client.schedule_push()
    return {"thread": thread}


@router.delete("/api/planner/threads/{thread_id}")
def api_delete_planner_thread(thread_id: str):
    with get_db() as conn:
        if not conn.execute("SELECT 1 FROM planner_threads WHERE id = ?", (thread_id,)).fetchone():
            raise HTTPException(status_code=404, detail="Conversazione non trovata")
        record_deletion_cascade(conn, "planner_threads", thread_id)
        conn.execute("DELETE FROM planner_threads WHERE id = ?", (thread_id,))
    sync_client.schedule_push()
    return {"deleted": True}


@router.get("/api/planner/threads/{thread_id}/messages")
def api_get_planner_messages(thread_id: str):
    with get_db() as conn:
        thread_row = conn.execute("SELECT * FROM planner_threads WHERE id = ?", (thread_id,)).fetchone()
        if not thread_row:
            raise HTTPException(status_code=404, detail="Conversazione non trovata")
        rows = conn.execute(
            """SELECT * FROM planner_messages
               WHERE thread_id = ?
               ORDER BY created_at ASC, CASE WHEN role = 'user' THEN 0 ELSE 1 END ASC, id ASC""",
            (thread_id,),
        ).fetchall()
        messages = [planner_service.serialize_planner_message(r) for r in rows]
    return {"thread": planner_service.serialize_thread(thread_row), "messages": messages}


@router.post("/api/planner/threads/{thread_id}/chat")
async def api_send_planner_chat(thread_id: str, payload: PlannerChatSendRequest):
    user_msg = payload.message.strip()
    if not user_msg:
        raise HTTPException(status_code=400, detail="Messaggio vuoto")

    def _prepare():
        with get_db() as conn:
            trow = conn.execute("SELECT * FROM planner_threads WHERE id = ?", (thread_id,)).fetchone()
            if not trow:
                raise HTTPException(status_code=404, detail="Conversazione non trovata")
            thread = planner_service.serialize_thread(trow)
            history = [
                dict(r)
                for r in conn.execute(
                    """SELECT role, content FROM planner_messages
                       WHERE thread_id = ?
                       ORDER BY created_at ASC, CASE WHEN role = 'user' THEN 0 ELSE 1 END ASC, id ASC""",
                    (thread_id,),
                ).fetchall()
            ]
            context_md = planner_service.build_planner_ai_context(
                conn,
                focus_course_ids=thread["focus_course_ids"],
                focus_exam_id=thread.get("focus_exam_id"),
            )
            model = (
                payload.model.strip()
                or get_setting(conn, "planner_model")
                or get_setting(conn, "chat_model")
                or get_setting(conn, "theory_model", DEFAULT_THEORY_MODEL)
            )
            ts = now_iso()
            user_msg_id = new_id()
            conn.execute(
                """INSERT INTO planner_messages
                   (id, thread_id, role, content, proposed_plan_json, applied_at, model, tokens, created_at, updated_at)
                   VALUES (?, ?, 'user', ?, NULL, '', ?, 0, ?, ?)""",
                (user_msg_id, thread_id, user_msg, model, ts, ts),
            )
            # Auto-title thread on first user message if it still has default title
            auto_title = None
            if len(history) == 0 and thread["title"] in ("Nuovo piano di studio", "Nuova chat"):
                snippet = " ".join(user_msg.split())[:58]
                if len(user_msg) > 58:
                    snippet += "…"
                if snippet:
                    auto_title = snippet
                    conn.execute(
                        "UPDATE planner_threads SET title = ?, updated_at = ? WHERE id = ?",
                        (auto_title, ts, thread_id),
                    )
            else:
                conn.execute("UPDATE planner_threads SET updated_at = ? WHERE id = ?", (ts, thread_id))
        return context_md, history, model, user_msg_id, auto_title

    context_md, history, model, user_msg_id, auto_title = await asyncio.to_thread(_prepare)

    prompt = planner_prompts.build_planner_chat_prompt(
        context_md=context_md,
        chat_history=history,
        user_message=user_msg,
        request_structured_plan=payload.request_structured_plan,
    )

    def _save_reply(raw_reply: str, total_tokens: int) -> tuple[str, str, dict[str, Any] | None]:
        clean_md, proposed_plan = planner_service.extract_proposed_plan(raw_reply)
        plan_json = json.dumps(proposed_plan, ensure_ascii=False) if proposed_plan else None
        ts = now_iso()
        assistant_id = new_id()
        with get_db() as conn:
            conn.execute(
                """INSERT INTO planner_messages
                   (id, thread_id, role, content, proposed_plan_json, applied_at, model, tokens, created_at, updated_at)
                   VALUES (?, ?, 'assistant', ?, ?, '', ?, ?, ?, ?)""",
                (assistant_id, thread_id, clean_md, plan_json, model, total_tokens, ts, ts),
            )
            conn.execute("UPDATE planner_threads SET updated_at = ? WHERE id = ?", (ts, thread_id))
        return assistant_id, clean_md, proposed_plan

    async def event_stream():
        yield _sse(
            {
                "type": "user_saved",
                "user_message_id": user_msg_id,
                "thread_title": auto_title,
            }
        )
        try:
            async for ev in agy_client.stream_prompt(prompt, model=model, purpose="planner_chat"):
                if ev["type"] in ("progress", "heartbeat"):
                    yield _sse_progress(ev)
                elif ev["type"] == "delta":
                    yield _sse({"type": "delta", "text": ev["text"]})
                elif ev["type"] == "error":
                    yield _sse({"type": "error", "message": ev["message"]})
                    return
                elif ev["type"] == "done":
                    raw_reply = (ev.get("response") or "").strip()
                    usage = ev.get("usage") or {}
                    total_tokens = int(usage.get("total_tokens") or 0)
                    assistant_id, clean_md, proposed_plan = await asyncio.to_thread(
                        _save_reply, raw_reply, total_tokens
                    )
                    sync_client.schedule_push()
                    yield _sse(
                        {
                            "type": "done",
                            "assistant_message_id": assistant_id,
                            "content": clean_md,
                            "proposed_plan": proposed_plan,
                            "usage": usage,
                        }
                    )
        except Exception as exc:
            yield _sse({"type": "error", "message": str(exc)})

    return _sse_response(event_stream())


@router.post("/api/planner/messages/{message_id}/apply-plan")
def api_apply_planner_message_plan(message_id: str, payload: ApplyPlanRequest):
    mode = (payload.mode or "append").strip().lower()
    if mode not in ("append", "replace_future_ai"):
        raise HTTPException(status_code=400, detail="Modalità non valida (append | replace_future_ai)")
    with get_db() as conn:
        row = conn.execute("SELECT * FROM planner_messages WHERE id = ?", (message_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Messaggio non trovato")
        msg = planner_service.serialize_planner_message(row)
        if not msg.get("proposed_plan"):
            raise HTTPException(status_code=400, detail="Questo messaggio non contiene un piano strutturato")
        try:
            res = planner_service.apply_proposed_plan(
                conn,
                msg["proposed_plan"],
                mode=mode,
                selected_weekly_indices=payload.selected_weekly_indices,
                selected_daily_indices=payload.selected_daily_indices,
                message_id=message_id,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
    sync_client.schedule_push()
    google_sync_service.schedule_google_sync()
    return res


# ---------------------------------------------------------------------------
# Exports (.ics & Obsidian Markdown)
# ---------------------------------------------------------------------------


@router.get("/api/calendar/export.ics")
def api_export_calendar_ics(
    include_exams: bool = True,
    include_lessons: bool = True,
    include_goals: bool = False,
    course_id: str | None = None,
    semester_id: str | None = None,
):
    with get_db() as conn:
        ics_content = planner_service.build_ics_calendar(
            conn,
            include_exams=include_exams,
            include_lessons=include_lessons,
            include_goals=include_goals,
            course_id=(course_id or "").strip() or None,
            semester_id=(semester_id or "").strip() or None,
        )
    return Response(
        content=ics_content,
        media_type="text/calendar; charset=utf-8",
        headers={
            "Content-Disposition": 'attachment; filename="teo-calendario.ics"',
            "Cache-Control": "no-store",
        },
    )


@router.post("/api/planner/export-obsidian")
def api_export_plan_obsidian(payload: ExportObsidianRequest):
    with get_db() as conn:
        root = _vault_root(conn)
        try:
            res = planner_service.export_study_plan_to_obsidian(
                conn,
                root,
                course_id=(payload.course_id or "").strip() or None,
                include_completed=payload.include_completed,
            )
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
    return res
