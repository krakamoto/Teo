"""Calendar, Semester Schedule, Study Goals, AI Context, ICS & Obsidian Export service."""
from __future__ import annotations

import json
import re
import sqlite3
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from . import obsidian
from .db import get_setting, new_id, now_iso, record_deletion, set_setting

WEEKDAY_NAMES_IT = [
    "Lunedì",
    "Martedì",
    "Mercoledì",
    "Giovedì",
    "Venerdì",
    "Sabato",
    "Domenica",
]
WEEKDAY_SHORT_IT = ["Lun", "Mar", "Mer", "Gio", "Ven", "Sab", "Dom"]

EXAM_TYPES = frozenset({"scritto", "orale", "scritto_orale", "parziale", "progetto"})
EXAM_TYPE_LABELS = {
    "scritto": "Scritto",
    "orale": "Orale",
    "scritto_orale": "Scritto + Orale",
    "parziale": "Parziale",
    "progetto": "Progetto",
}
EXAM_STATUSES = frozenset({"pianificato", "superato", "rimandato", "saltato"})
EXAM_PRIORITIES = frozenset({"alta", "media", "bassa"})
LESSON_TYPES = frozenset({"lezione", "esercitazione", "laboratorio"})
EXCEPTION_ACTIONS = frozenset({"skip", "move", "extra"})
GOAL_GRANULARITIES = frozenset({"daily", "weekly"})
PREP_FOCUSES = frozenset({"scritto", "orale", "teoria", "ripasso", "generale"})
PREP_FOCUS_LABELS = {
    "scritto": "Scritto",
    "orale": "Orale",
    "teoria": "Teoria",
    "ripasso": "Ripasso",
    "generale": "Generale",
}
GOAL_STATUSES = frozenset({"todo", "done", "skipped"})
PREFERRED_SLOTS = frozenset({"mattina", "pomeriggio", "sera", "misto"})

COURSE_COLORS = [
    "#38bdf8",
    "#818cf8",
    "#34d399",
    "#fbbf24",
    "#f472b6",
    "#fb923c",
    "#2dd4bf",
    "#a78bfa",
]

DEFAULT_STUDY_PROFILE: dict[str, Any] = {
    "lecture_day_hours": 2.5,
    "free_day_hours": 6.0,
    "rest_days": [6],
    "preferred_slot": "misto",
    "notes": "",
}

_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_TIME_RE = re.compile(r"^(?:[01]\d|2[0-3]):[0-5]\d$")
_PLAN_TAG_RE = re.compile(r"<teo-study-plan>\s*([\s\S]*?)\s*</teo-study-plan>", re.IGNORECASE)


# ---------------------------------------------------------------------------
# Validation & Date Helpers
# ---------------------------------------------------------------------------


def parse_iso_date(value: str, field_name: str = "data") -> date:
    raw = (value or "").strip()
    if not _DATE_RE.match(raw):
        raise ValueError(f"{field_name} non valida (usa formato YYYY-MM-DD): {value!r}")
    try:
        return date.fromisoformat(raw)
    except ValueError as exc:
        raise ValueError(f"{field_name} non valida: {value!r}") from exc


def validate_hhmm(value: str | None, *, allow_empty: bool = True, field_name: str = "orario") -> str:
    raw = (value or "").strip()
    if not raw:
        if allow_empty:
            return ""
        raise ValueError(f"{field_name} obbligatorio (formato HH:MM)")
    if not _TIME_RE.match(raw):
        raise ValueError(f"{field_name} non valido (usa formato HH:MM): {value!r}")
    return raw


def monday_of_week(d: date) -> str:
    return (d - timedelta(days=d.weekday())).isoformat()


def minutes_between(start_hhmm: str, end_hhmm: str) -> int:
    if not start_hhmm or not end_hhmm:
        return 0
    sh, sm = map(int, start_hhmm.split(":"))
    eh, em = map(int, end_hhmm.split(":"))
    return max(0, (eh * 60 + em) - (sh * 60 + sm))


def course_color_for(course_id: str | None, fallback_label: str = "") -> str:
    seed = (course_id or fallback_label or "teo").encode("utf-8")
    idx = sum(seed) % len(COURSE_COLORS)
    return COURSE_COLORS[idx]


def normalize_breaks(raw_breaks: Any) -> list[dict[str, str]]:
    if not raw_breaks:
        return []
    if isinstance(raw_breaks, str):
        try:
            raw_breaks = json.loads(raw_breaks)
        except Exception:
            return []
    if not isinstance(raw_breaks, list):
        return []
    out: list[dict[str, str]] = []
    for item in raw_breaks:
        if not isinstance(item, dict):
            continue
        s_raw = str(item.get("start_date") or "").strip()
        e_raw = str(item.get("end_date") or s_raw).strip()
        if not s_raw:
            continue
        sd = parse_iso_date(s_raw, "inizio pausa")
        ed = parse_iso_date(e_raw, "fine pausa")
        if ed < sd:
            raise ValueError("La data di fine pausa non può precedere la data di inizio")
        label = str(item.get("label") or "Pausa didattica").strip()[:100]
        out.append({"label": label, "start_date": sd.isoformat(), "end_date": ed.isoformat()})
    out.sort(key=lambda b: (b["start_date"], b["end_date"]))
    return out


# ---------------------------------------------------------------------------
# Study Profile
# ---------------------------------------------------------------------------


def normalize_study_profile(raw: dict[str, Any] | None) -> dict[str, Any]:
    data = dict(DEFAULT_STUDY_PROFILE)
    if not isinstance(raw, dict):
        return data
    for key in ("lecture_day_hours", "free_day_hours"):
        if key in raw and raw[key] is not None:
            try:
                val = float(raw[key])
                data[key] = round(max(0.0, min(16.0, val)), 2)
            except (TypeError, ValueError):
                pass
    if "rest_days" in raw and isinstance(raw["rest_days"], list):
        clean_days = sorted({int(d) for d in raw["rest_days"] if isinstance(d, int) and 0 <= d <= 6})
        data["rest_days"] = clean_days
    if "preferred_slot" in raw:
        slot = str(raw["preferred_slot"] or "").strip().lower()
        if slot in PREFERRED_SLOTS:
            data["preferred_slot"] = slot
    if "notes" in raw:
        data["notes"] = str(raw["notes"] or "").strip()[:1000]
    return data


def get_study_profile(conn: sqlite3.Connection) -> dict[str, Any]:
    raw = get_setting(conn, "study_profile_json", "")
    if not raw:
        return dict(DEFAULT_STUDY_PROFILE)
    try:
        parsed = json.loads(raw)
        return normalize_study_profile(parsed)
    except Exception:
        return dict(DEFAULT_STUDY_PROFILE)


def save_study_profile(conn: sqlite3.Connection, payload: dict[str, Any]) -> dict[str, Any]:
    clean = normalize_study_profile(payload)
    set_setting(conn, "study_profile_json", json.dumps(clean, ensure_ascii=False))
    return clean


# ---------------------------------------------------------------------------
# Row Serialization Helpers
# ---------------------------------------------------------------------------


def serialize_semester(row: sqlite3.Row | dict[str, Any]) -> dict[str, Any]:
    d = dict(row)
    try:
        d["breaks"] = normalize_breaks(d.get("breaks_json") or "[]")
    except ValueError:
        d["breaks"] = []
    d["is_active"] = bool(d.get("is_active"))
    return d


def serialize_exam(row: sqlite3.Row | dict[str, Any], courses_map: dict[str, str] | None = None) -> dict[str, Any]:
    d = dict(row)
    cid = d.get("course_id")
    cname = (courses_map or {}).get(cid or "", "") if cid else ""
    d["course_name"] = cname or d.get("course_label") or "Generale"
    d["exam_type_label"] = EXAM_TYPE_LABELS.get(d.get("exam_type") or "scritto", d.get("exam_type") or "Esame")
    return d


def serialize_goal(
    row: sqlite3.Row | dict[str, Any],
    courses_map: dict[str, str] | None = None,
    exams_map: dict[str, dict[str, Any]] | None = None,
    lessons_map: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    d = dict(row)
    try:
        raw_lids = json.loads(d.get("lesson_ids_json") or "[]")
        lids = [str(x) for x in raw_lids if x] if isinstance(raw_lids, list) else []
    except Exception:
        lids = []
    d["lesson_ids"] = lids
    cid = d.get("course_id")
    d["course_name"] = (courses_map or {}).get(cid or "", "") if cid else ""
    eid = d.get("exam_id")
    exam = (exams_map or {}).get(eid or "") if eid else None
    d["exam_summary"] = (
        {
            "id": exam["id"],
            "title": exam["title"],
            "exam_type": exam["exam_type"],
            "exam_date": exam["exam_date"],
            "course_name": exam.get("course_name", ""),
        }
        if exam
        else None
    )
    if lessons_map is not None:
        d["lessons"] = [
            {
                "id": lid,
                "course_id": lessons_map[lid]["course_id"],
                "number_prefix": lessons_map[lid].get("number_prefix") or "",
                "title": lessons_map[lid]["title"],
                "status": lessons_map[lid].get("status") or "da_fare",
            }
            for lid in lids
            if lid in lessons_map
        ]
    return d


def serialize_thread(row: sqlite3.Row | dict[str, Any]) -> dict[str, Any]:
    d = dict(row)
    try:
        cids = json.loads(d.get("focus_course_ids_json") or "[]")
        d["focus_course_ids"] = [str(x) for x in cids if x] if isinstance(cids, list) else []
    except Exception:
        d["focus_course_ids"] = []
    return d


def serialize_planner_message(row: sqlite3.Row | dict[str, Any]) -> dict[str, Any]:
    d = dict(row)
    raw_plan = d.get("proposed_plan_json")
    if raw_plan:
        try:
            d["proposed_plan"] = json.loads(raw_plan)
        except Exception:
            d["proposed_plan"] = None
    else:
        d["proposed_plan"] = None
    return d


# ---------------------------------------------------------------------------
# Calendar Recurrence & Range Expansion
# ---------------------------------------------------------------------------


def expand_calendar_range(
    conn: sqlite3.Connection,
    start_str: str,
    end_str: str,
    *,
    course_id: str | None = None,
    semester_id: str | None = None,
) -> dict[str, Any]:
    """Expand semesters, recurring lecture rules, exceptions, exams, and goals over [start, end]."""
    range_start = parse_iso_date(start_str, "data inizio")
    range_end = parse_iso_date(end_str, "data fine")
    if range_end < range_start:
        raise ValueError("La data di fine intervallo non può precedere la data di inizio")
    if (range_end - range_start).days > 400:
        raise ValueError("Intervallo calendario troppo ampio (max 400 giorni)")

    courses_map = {
        r["id"]: r["name"] for r in conn.execute("SELECT id, name FROM courses").fetchall()
    }
    lessons_map = {
        r["id"]: dict(r)
        for r in conn.execute("SELECT id, course_id, number_prefix, title, status FROM lessons").fetchall()
    }

    sem_query = "SELECT * FROM semesters WHERE start_date <= ? AND end_date >= ?"
    sem_params: list[Any] = [range_end.isoformat(), range_start.isoformat()]
    if semester_id:
        sem_query += " AND id = ?"
        sem_params.append(semester_id)
    sem_query += " ORDER BY start_date ASC, created_at ASC"
    sem_rows = [serialize_semester(r) for r in conn.execute(sem_query, sem_params).fetchall()]
    sem_ids = [s["id"] for s in sem_rows]

    rules_by_sem: dict[str, list[dict[str, Any]]] = {sid: [] for sid in sem_ids}
    rules_by_id: dict[str, dict[str, Any]] = {}
    exceptions_by_sem: dict[str, list[dict[str, Any]]] = {sid: [] for sid in sem_ids}

    if sem_ids:
        ph = ",".join("?" for _ in sem_ids)
        for r in conn.execute(
            f"SELECT * FROM schedule_rules WHERE semester_id IN ({ph}) ORDER BY weekday ASC, start_time ASC",
            sem_ids,
        ).fetchall():
            rd = dict(r)
            if course_id and rd.get("course_id") != course_id:
                continue
            rules_by_sem[rd["semester_id"]].append(rd)
            rules_by_id[rd["id"]] = rd

        for r in conn.execute(
            f"SELECT * FROM schedule_exceptions WHERE semester_id IN ({ph}) ORDER BY exception_date ASC, start_time ASC",
            sem_ids,
        ).fetchall():
            ed = dict(r)
            exceptions_by_sem[ed["semester_id"]].append(ed)

    occurrences: list[dict[str, Any]] = []
    skipped_occurrences: list[dict[str, Any]] = []
    breaks_in_range: list[dict[str, Any]] = []

    for sem in sem_rows:
        sid = sem["id"]
        sem_start = parse_iso_date(sem["start_date"])
        sem_end = parse_iso_date(sem["end_date"])
        eff_start = max(range_start, sem_start)
        eff_end = min(range_end, sem_end)

        # Build break date set for this semester
        break_dates: dict[str, str] = {}
        for brk in sem["breaks"]:
            bs = parse_iso_date(brk["start_date"])
            be = parse_iso_date(brk["end_date"])
            if be >= range_start and bs <= range_end:
                breaks_in_range.append(
                    {
                        "semester_id": sid,
                        "semester_name": sem["name"],
                        "label": brk["label"],
                        "start_date": brk["start_date"],
                        "end_date": brk["end_date"],
                    }
                )
            cur_b = max(eff_start, bs)
            end_b = min(eff_end, be)
            while cur_b <= end_b:
                break_dates[cur_b.isoformat()] = brk["label"]
                cur_b += timedelta(days=1)

        # Index exceptions
        rule_exc_map: dict[tuple[str, str], dict[str, Any]] = {}
        extra_excs: list[dict[str, Any]] = []
        moved_excs: list[dict[str, Any]] = []
        for exc in exceptions_by_sem.get(sid, []):
            act = exc.get("action") or "skip"
            if act in ("skip", "move") and exc.get("rule_id"):
                rule_exc_map[(exc["rule_id"], exc["exception_date"])] = exc
                if act == "move" and exc.get("new_date"):
                    moved_excs.append(exc)
            elif act == "extra":
                extra_excs.append(exc)

        # Expand recurring rules day by day
        rules_by_weekday: dict[int, list[dict[str, Any]]] = {i: [] for i in range(7)}
        for rule in rules_by_sem.get(sid, []):
            wd = int(rule["weekday"])
            if 0 <= wd <= 6:
                rules_by_weekday[wd].append(rule)

        cur = eff_start
        while cur <= eff_end:
            d_iso = cur.isoformat()
            if d_iso not in break_dates:
                for rule in rules_by_weekday.get(cur.weekday(), []):
                    exc = rule_exc_map.get((rule["id"], d_iso))
                    cname = courses_map.get(rule.get("course_id") or "", "") or rule.get("course_label") or "Lezione"
                    color = rule.get("color") or course_color_for(rule.get("course_id"), cname)
                    if exc:
                        skipped_occurrences.append(
                            {
                                "exception_id": exc["id"],
                                "action": exc["action"],
                                "rule_id": rule["id"],
                                "semester_id": sid,
                                "course_id": rule.get("course_id"),
                                "course_name": cname,
                                "date": d_iso,
                                "new_date": exc.get("new_date") or "",
                                "start_time": rule["start_time"],
                                "end_time": rule["end_time"],
                                "location": rule.get("location") or "",
                                "notes": exc.get("notes") or "",
                            }
                        )
                        continue
                    occurrences.append(
                        {
                            "occurrence_id": f"rule:{rule['id']}:{d_iso}",
                            "rule_id": rule["id"],
                            "exception_id": None,
                            "semester_id": sid,
                            "course_id": rule.get("course_id"),
                            "course_name": cname,
                            "date": d_iso,
                            "start_time": rule["start_time"],
                            "end_time": rule["end_time"],
                            "lesson_type": rule.get("lesson_type") or "lezione",
                            "location": rule.get("location") or "",
                            "color": color,
                            "notes": rule.get("notes") or "",
                            "is_exception": False,
                            "exception_action": "",
                        }
                    )
            cur += timedelta(days=1)

        # Add moved occurrences targeting [range_start, range_end]
        for exc in moved_excs:
            nd_str = exc.get("new_date") or ""
            if not nd_str:
                continue
            nd = parse_iso_date(nd_str)
            if not (range_start <= nd <= range_end):
                continue
            base_rule = rules_by_id.get(exc.get("rule_id") or "")
            eff_cid = exc.get("course_id") or (base_rule.get("course_id") if base_rule else None)
            if course_id and eff_cid != course_id:
                continue
            cname = (
                courses_map.get(eff_cid or "", "")
                or exc.get("course_label")
                or (base_rule.get("course_label") if base_rule else "")
                or "Lezione spostata"
            )
            color = (base_rule.get("color") if base_rule else "") or course_color_for(eff_cid, cname)
            occurrences.append(
                {
                    "occurrence_id": f"exc:{exc['id']}",
                    "rule_id": exc.get("rule_id"),
                    "exception_id": exc["id"],
                    "semester_id": sid,
                    "course_id": eff_cid,
                    "course_name": cname,
                    "date": nd_str,
                    "start_time": exc.get("start_time") or (base_rule["start_time"] if base_rule else "09:00"),
                    "end_time": exc.get("end_time") or (base_rule["end_time"] if base_rule else "11:00"),
                    "lesson_type": exc.get("lesson_type") or (base_rule.get("lesson_type") if base_rule else "lezione"),
                    "location": exc.get("location") or (base_rule.get("location") if base_rule else ""),
                    "color": color,
                    "notes": exc.get("notes") or f"Spostata dal {exc['exception_date']}",
                    "is_exception": True,
                    "exception_action": "move",
                }
            )

        # Add extra/recovery occurrences in [range_start, range_end]
        for exc in extra_excs:
            ed = parse_iso_date(exc["exception_date"])
            if not (range_start <= ed <= range_end):
                continue
            eff_cid = exc.get("course_id")
            if course_id and eff_cid != course_id:
                continue
            cname = courses_map.get(eff_cid or "", "") or exc.get("course_label") or "Lezione extra"
            color = course_color_for(eff_cid, cname)
            occurrences.append(
                {
                    "occurrence_id": f"exc:{exc['id']}",
                    "rule_id": None,
                    "exception_id": exc["id"],
                    "semester_id": sid,
                    "course_id": eff_cid,
                    "course_name": cname,
                    "date": exc["exception_date"],
                    "start_time": exc.get("start_time") or "09:00",
                    "end_time": exc.get("end_time") or "11:00",
                    "lesson_type": exc.get("lesson_type") or "lezione",
                    "location": exc.get("location") or "",
                    "color": color,
                    "notes": exc.get("notes") or "Recupero / Lezione extra",
                    "is_exception": True,
                    "exception_action": "extra",
                }
            )

    occurrences.sort(key=lambda o: (o["date"], o["start_time"], o["course_name"]))
    skipped_occurrences.sort(key=lambda o: (o["date"], o["start_time"]))

    # Exams in range
    ex_query = "SELECT * FROM calendar_exams WHERE exam_date >= ? AND exam_date <= ?"
    ex_params: list[Any] = [range_start.isoformat(), range_end.isoformat()]
    if course_id:
        ex_query += " AND course_id = ?"
        ex_params.append(course_id)
    if semester_id:
        ex_query += " AND (semester_id = ? OR semester_id IS NULL)"
        ex_params.append(semester_id)
    ex_query += " ORDER BY exam_date ASC, start_time ASC, created_at ASC"
    exams = [serialize_exam(r, courses_map) for r in conn.execute(ex_query, ex_params).fetchall()]

    all_exams_map = {
        r["id"]: serialize_exam(r, courses_map)
        for r in conn.execute("SELECT * FROM calendar_exams").fetchall()
    }

    # Daily goals in range
    dg_query = "SELECT * FROM study_goals WHERE granularity = 'daily' AND target_date >= ? AND target_date <= ?"
    dg_params: list[Any] = [range_start.isoformat(), range_end.isoformat()]
    if course_id:
        dg_query += " AND course_id = ?"
        dg_params.append(course_id)
    dg_query += " ORDER BY target_date ASC, sort_order ASC, created_at ASC"
    daily_goals = [
        serialize_goal(r, courses_map, all_exams_map, lessons_map)
        for r in conn.execute(dg_query, dg_params).fetchall()
    ]

    # Weekly goals overlapping range (week_start within [range_start - 6d, range_end])
    week_min = (range_start - timedelta(days=6)).isoformat()
    wg_query = "SELECT * FROM study_goals WHERE granularity = 'weekly' AND week_start >= ? AND week_start <= ?"
    wg_params: list[Any] = [week_min, range_end.isoformat()]
    if course_id:
        wg_query += " AND course_id = ?"
        wg_params.append(course_id)
    wg_query += " ORDER BY week_start ASC, sort_order ASC, created_at ASC"
    weekly_goals = [
        serialize_goal(r, courses_map, all_exams_map, lessons_map)
        for r in conn.execute(wg_query, wg_params).fetchall()
    ]

    return {
        "start": range_start.isoformat(),
        "end": range_end.isoformat(),
        "semesters": sem_rows,
        "breaks": breaks_in_range,
        "occurrences": occurrences,
        "skipped_occurrences": skipped_occurrences,
        "exams": exams,
        "daily_goals": daily_goals,
        "weekly_goals": weekly_goals,
    }


# ---------------------------------------------------------------------------
# Cross-Course AI Context Builder
# ---------------------------------------------------------------------------


def build_planner_ai_context(
    conn: sqlite3.Connection,
    *,
    focus_course_ids: list[str] | None = None,
    focus_exam_id: str | None = None,
    today_override: date | None = None,
) -> str:
    """Build compact, rich cross-course study context for the Strategic Planner AI chat."""
    today = today_override or date.today()
    today_iso = today.isoformat()
    current_week_start = monday_of_week(today)

    courses = [dict(r) for r in conn.execute("SELECT * FROM courses ORDER BY created_at ASC").fetchall()]
    courses_map = {c["id"]: c["name"] for c in courses}

    all_exams = [
        serialize_exam(r, courses_map)
        for r in conn.execute(
            "SELECT * FROM calendar_exams ORDER BY exam_date ASC, start_time ASC"
        ).fetchall()
    ]
    exams_by_id = {e["id"]: e for e in all_exams}

    focus_set = {str(cid) for cid in (focus_course_ids or []) if cid}
    focus_exam = exams_by_id.get(focus_exam_id or "") if focus_exam_id else None
    if focus_exam and focus_exam.get("course_id"):
        focus_set.add(focus_exam["course_id"])
    detailed_all = len(focus_set) == 0

    profile = get_study_profile(conn)
    rest_labels = [WEEKDAY_NAMES_IT[d] for d in profile["rest_days"] if 0 <= d <= 6]

    lines: list[str] = [
        f"### Data e Settimana Corrente",
        f"- Oggi: **{WEEKDAY_NAMES_IT[today.weekday()]} {today_iso}** (inizio settimana ISO: `{current_week_start}`)",
        "",
        "### Preferenze di Disponibilità dello Studente",
        f"- Ore studio nei giorni con lezione: **{profile['lecture_day_hours']} h/giorno**",
        f"- Ore studio nei giorni liberi: **{profile['free_day_hours']} h/giorno**",
        f"- Giorni di riposo preferiti: **{', '.join(rest_labels) if rest_labels else 'Nessuno'}**",
        f"- Fascia oraria preferita: **{profile['preferred_slot']}**",
    ]
    if profile.get("notes"):
        lines.append(f"- Note personali sul ritmo: {profile['notes']}")

    # Semesters & weekly lecture load
    semesters = [
        serialize_semester(r)
        for r in conn.execute(
            "SELECT * FROM semesters ORDER BY is_active DESC, start_date ASC"
        ).fetchall()
    ]
    lines.append("")
    lines.append("### Semestri & Orario Lezioni Settimanali")
    if not semesters:
        lines.append("- Nessun semestre configurato nel calendario.")
    else:
        for sem in semesters[:3]:
            active_tag = " *(attivo)*" if sem["is_active"] else ""
            lines.append(f"- **{sem['name']}**{active_tag}: dal `{sem['start_date']}` al `{sem['end_date']}`")
            if sem["breaks"]:
                brk_txt = "; ".join(f"{b['label']} ({b['start_date']}..{b['end_date']})" for b in sem["breaks"])
                lines.append(f"  - Pause/vacanze: {brk_txt}")
            rules = [
                dict(r)
                for r in conn.execute(
                    "SELECT * FROM schedule_rules WHERE semester_id = ? ORDER BY weekday ASC, start_time ASC",
                    (sem["id"],),
                ).fetchall()
            ]
            if rules:
                by_wd: dict[int, list[str]] = {i: [] for i in range(7)}
                mins_by_wd: dict[int, int] = {i: 0 for i in range(7)}
                for rule in rules:
                    wd = int(rule["weekday"])
                    cname = courses_map.get(rule.get("course_id") or "", "") or rule.get("course_label") or "Lezione"
                    mins_by_wd[wd] += minutes_between(rule["start_time"], rule["end_time"])
                    by_wd[wd].append(f"{rule['start_time']}-{rule['end_time']} {cname} ({rule['lesson_type']})")
                for wd in range(7):
                    if by_wd[wd]:
                        hrs = mins_by_wd[wd] / 60.0
                        lines.append(f"  - {WEEKDAY_NAMES_IT[wd]} ({hrs:.1f}h): " + ", ".join(by_wd[wd]))

    # Upcoming & relevant exams
    lines.append("")
    lines.append("### Esami nel Calendario (Scritto / Orale differenziati)")
    upcoming_exams = [
        e for e in all_exams
        if e.get("status") == "pianificato" and e.get("exam_date", "") >= today_iso
    ]
    if not upcoming_exams:
        lines.append("- Nessun esame futuro pianificato nel calendario.")
    else:
        for ex in upcoming_exams[:20]:
            ex_date = parse_iso_date(ex["exam_date"])
            days_left = (ex_date - today).days
            focus_mark = " **[IN FOCUS]**" if focus_exam and ex["id"] == focus_exam["id"] else ""
            time_part = f" {ex['start_time']}" if ex.get("start_time") else ""
            cid_part = f" | course_id=`{ex['course_id']}`" if ex.get("course_id") else ""
            linked_part = ""
            if ex.get("linked_exam_id") and ex["linked_exam_id"] in exams_by_id:
                le = exams_by_id[ex["linked_exam_id"]]
                linked_part = f" | collegato a {le['exam_type_label']} del {le['exam_date']}"
            notes_part = f" — Note: {ex['notes']}" if ex.get("notes") else ""
            lines.append(
                f"- **{ex['course_name']}** [{ex['exam_type_label'].upper()}] — *{ex['title']}* | "
                f"data `{ex['exam_date']}`{time_part} (tra **{days_left} giorni**) | priorità: {ex['priority']} | "
                f"exam_id=`{ex['id']}`{cid_part}{linked_part}{focus_mark}{notes_part}"
            )

    # Course readiness snapshots
    lines.append("")
    lines.append("### Stato dei Corsi, Lezioni, Dubbi, Quiz & Preparazione Esame")
    if not courses:
        lines.append("- Nessun corso presente in Teo.")
    else:
        for course in courses:
            cid = course["id"]
            is_focused = detailed_all or (cid in focus_set)
            lessons = [
                dict(r)
                for r in conn.execute(
                    "SELECT id, position, number_prefix, title, status FROM lessons WHERE course_id = ? ORDER BY position ASC",
                    (cid,),
                ).fetchall()
            ]
            done_n = sum(1 for l in lessons if l["status"] == "completata")
            in_prog = [l for l in lessons if l["status"] == "in_corso"]
            todo = [l for l in lessons if l["status"] == "da_fare"]

            open_doubts = [
                dict(r)
                for r in conn.execute(
                    """SELECT ld.topic, ld.source, l.title AS lesson_title
                       FROM lesson_doubts ld
                       JOIN lessons l ON l.id = ld.lesson_id
                       WHERE l.course_id = ? AND ld.integrated = 0
                       ORDER BY ld.created_at DESC LIMIT 12""",
                    (cid,),
                ).fetchall()
            ]
            quiz_stats = conn.execute(
                """SELECT COUNT(*) AS cnt, COALESCE(SUM(qa.score), 0) AS s, COALESCE(SUM(qa.total), 0) AS t
                   FROM quiz_attempts qa
                   JOIN lessons l ON l.id = qa.lesson_id
                   WHERE l.course_id = ?""",
                (cid,),
            ).fetchone()
            quiz_pct = (
                f"{round((quiz_stats['s'] / quiz_stats['t']) * 100)}% ({quiz_stats['cnt']} tentativi)"
                if quiz_stats and quiz_stats["t"]
                else "nessun quiz svolto"
            )

            bank_rows = conn.execute(
                "SELECT item_type, COUNT(*) AS cnt FROM exam_bank_items WHERE course_id = ? GROUP BY item_type",
                (cid,),
            ).fetchall()
            bank_counts = {r["item_type"]: r["cnt"] for r in bank_rows}

            sess_rows = conn.execute(
                "SELECT mode, status, title, created_at FROM exam_sessions WHERE course_id = ? ORDER BY created_at DESC LIMIT 6",
                (cid,),
            ).fetchall()

            if not is_focused:
                lines.append(
                    f"- **{course['name']}** (`{cid}`): {done_n}/{len(lessons)} lezioni completate, "
                    f"{len(in_prog)} in corso, {len(todo)} da fare | dubbi aperti: {len(open_doubts)} | quiz: {quiz_pct}"
                )
                continue

            lines.append(f"#### Corso: {course['name']} (`course_id={cid}`)")
            lines.append(
                f"- Avanzamento lezioni: **{done_n}/{len(lessons)} completate**, {len(in_prog)} in corso, {len(todo)} da fare"
            )
            lines.append(
                f"- Quiz: {quiz_pct} | Banco esame: {bank_counts.get('scritto', 0)} tracce scritte, "
                f"{bank_counts.get('orale', 0)} domande orali"
            )
            if sess_rows:
                sess_txt = "; ".join(f"{r['mode']} ({r['status']})" for r in sess_rows)
                lines.append(f"- Ultime simulazioni esame svolte: {sess_txt}")
            if in_prog:
                items = ", ".join(
                    f"{l['number_prefix'] or l['position']} {l['title']} [`{l['id']}`]"
                    for l in in_prog[:15]
                )
                lines.append(f"- Lezioni **in corso**: {items}")
            if todo:
                items = ", ".join(
                    f"{l['number_prefix'] or l['position']} {l['title']} [`{l['id']}`]"
                    for l in todo[:30]
                )
                extra = f" (+ altre {len(todo) - 30})" if len(todo) > 30 else ""
                lines.append(f"- Lezioni **da fare**: {items}{extra}")
            if open_doubts:
                d_txt = "; ".join(f"{d['topic']} ({d['lesson_title']})" for d in open_doubts[:10])
                lines.append(f"- Punti critici/dubbi aperti: {d_txt}")

    # Current study goals
    lines.append("")
    lines.append("### Obiettivi Giornalieri e Settimanali Attuali")
    active_goals = [
        serialize_goal(r, courses_map, exams_by_id)
        for r in conn.execute(
            """SELECT * FROM study_goals
               WHERE status = 'todo' AND (
                   (granularity = 'daily' AND target_date >= ?)
                   OR (granularity = 'weekly' AND week_start >= ?)
               )
               ORDER BY granularity DESC, target_date ASC, week_start ASC, sort_order ASC
               LIMIT 30""",
            (today_iso, current_week_start),
        ).fetchall()
    ]
    recent_done = conn.execute(
        "SELECT COUNT(*) FROM study_goals WHERE status = 'done' AND updated_at >= ?",
        ((datetime.now(timezone.utc) - timedelta(days=7)).replace(microsecond=0).isoformat().replace("+00:00", "Z"),),
    ).fetchone()[0]
    lines.append(f"- Obiettivi completati negli ultimi 7 giorni: **{recent_done}**")
    if not active_goals:
        lines.append("- Nessun obiettivo futuro attivo ancora pianificato.")
    else:
        for g in active_goals:
            when = f"Settimana {g['week_start']}" if g["granularity"] == "weekly" else g["target_date"]
            dur = f" ({g['estimated_minutes']} min)" if g.get("estimated_minutes") else ""
            cname = f" · {g['course_name']}" if g.get("course_name") else ""
            lines.append(f"- [{g['granularity'].upper()} · {g['prep_focus'].upper()}] {when}{cname}: {g['title']}{dur}")

    return "\n".join(lines)


# ---------------------------------------------------------------------------
# AI Structured Study Plan Parsing & Application
# ---------------------------------------------------------------------------


def _clean_json_snippet(raw: str) -> str:
    txt = (raw or "").strip()
    if txt.startswith("```"):
        txt = re.sub(r"^```(?:json)?\s*", "", txt, flags=re.IGNORECASE)
        txt = re.sub(r"\s*```$", "", txt)
    return txt.strip()


def extract_proposed_plan(raw_response: str) -> tuple[str, dict[str, Any] | None]:
    """Extract and validate `<teo-study-plan>JSON</teo-study-plan>` from AI response text."""
    text = str(raw_response or "")
    matches = list(_PLAN_TAG_RE.finditer(text))
    if not matches:
        return text.strip(), None

    raw_json = _clean_json_snippet(matches[-1].group(1))
    visible_md = _PLAN_TAG_RE.sub("", text).strip()

    try:
        parsed = json.loads(raw_json)
    except Exception:
        return visible_md or text.strip(), None
    if not isinstance(parsed, dict):
        return visible_md, None

    summary = str(parsed.get("summary") or "Piano di studio proposto").strip()[:240]

    weekly_goals: list[dict[str, Any]] = []
    for item in parsed.get("weekly_goals") or []:
        if not isinstance(item, dict):
            continue
        title = str(item.get("title") or "").strip()[:240]
        if not title:
            continue
        raw_ws = str(item.get("week_start") or item.get("target_date") or "").strip()
        try:
            ws = monday_of_week(parse_iso_date(raw_ws))
        except ValueError:
            ws = monday_of_week(date.today())
        focus = str(item.get("prep_focus") or "generale").strip().lower()
        if focus not in PREP_FOCUSES:
            focus = "generale"
        est = item.get("estimated_minutes")
        est_int = max(10, min(3600, int(est))) if isinstance(est, (int, float)) and est > 0 else None
        weekly_goals.append(
            {
                "week_start": ws,
                "title": title,
                "description": str(item.get("description") or "").strip()[:1000],
                "course_id": str(item.get("course_id") or "").strip() or None,
                "exam_id": str(item.get("exam_id") or "").strip() or None,
                "prep_focus": focus,
                "estimated_minutes": est_int,
            }
        )

    daily_goals: list[dict[str, Any]] = []
    for item in parsed.get("daily_goals") or []:
        if not isinstance(item, dict):
            continue
        title = str(item.get("title") or "").strip()[:240]
        if not title:
            continue
        raw_td = str(item.get("target_date") or "").strip()
        try:
            td = parse_iso_date(raw_td)
        except ValueError:
            continue
        focus = str(item.get("prep_focus") or "generale").strip().lower()
        if focus not in PREP_FOCUSES:
            focus = "generale"
        start_time = ""
        try:
            start_time = validate_hhmm(item.get("start_time"), allow_empty=True)
        except ValueError:
            start_time = ""
        est = item.get("estimated_minutes")
        est_int = max(10, min(720, int(est))) if isinstance(est, (int, float)) and est > 0 else None
        raw_lids = item.get("lesson_ids") or []
        lids = [str(x).strip() for x in raw_lids if str(x).strip()] if isinstance(raw_lids, list) else []
        daily_goals.append(
            {
                "target_date": td.isoformat(),
                "week_start": monday_of_week(td),
                "start_time": start_time,
                "title": title,
                "description": str(item.get("description") or "").strip()[:1000],
                "course_id": str(item.get("course_id") or "").strip() or None,
                "exam_id": str(item.get("exam_id") or "").strip() or None,
                "prep_focus": focus,
                "lesson_ids": lids,
                "estimated_minutes": est_int,
            }
        )

    if not weekly_goals and not daily_goals:
        return visible_md, None

    return visible_md, {
        "summary": summary,
        "weekly_goals": weekly_goals,
        "daily_goals": daily_goals,
    }


def apply_proposed_plan(
    conn: sqlite3.Connection,
    plan: dict[str, Any],
    *,
    mode: str = "append",
    selected_weekly_indices: list[int] | None = None,
    selected_daily_indices: list[int] | None = None,
    message_id: str | None = None,
    today_override: date | None = None,
) -> dict[str, Any]:
    """Persist selected weekly and daily goals from an AI-proposed study plan."""
    valid_courses = {r[0] for r in conn.execute("SELECT id FROM courses").fetchall()}
    valid_exams = {r[0]: r[1] for r in conn.execute("SELECT id, course_id FROM calendar_exams").fetchall()}
    valid_lessons = {r[0] for r in conn.execute("SELECT id FROM lessons").fetchall()}

    weekly_src = list(plan.get("weekly_goals") or [])
    daily_src = list(plan.get("daily_goals") or [])

    if selected_weekly_indices is not None:
        sel_w = [weekly_src[i] for i in selected_weekly_indices if 0 <= i < len(weekly_src)]
    else:
        sel_w = weekly_src

    if selected_daily_indices is not None:
        sel_d = [daily_src[i] for i in selected_daily_indices if 0 <= i < len(daily_src)]
    else:
        sel_d = daily_src

    if not sel_w and not sel_d:
        raise ValueError("Seleziona almeno un obiettivo da applicare")

    def _resolve_refs(item: dict[str, Any]) -> tuple[str | None, str | None, list[str]]:
        eid = item.get("exam_id")
        eid = str(eid) if eid and str(eid) in valid_exams else None
        cid = item.get("course_id")
        cid = str(cid) if cid and str(cid) in valid_courses else None
        if not cid and eid:
            cid = valid_exams.get(eid)
        lids = [str(x) for x in (item.get("lesson_ids") or []) if str(x) in valid_lessons]
        return cid, eid, lids

    ts = now_iso()
    deleted_count = 0
    if mode == "replace_future_ai":
        today = today_override or date.today()
        today_iso = today.isoformat()
        curr_week = monday_of_week(today)
        touched_exams: set[str] = set()
        touched_courses: set[str] = set()
        for item in sel_w + sel_d:
            cid, eid, _ = _resolve_refs(item)
            if eid:
                touched_exams.add(eid)
            if cid:
                touched_courses.add(cid)

        clauses: list[str] = []
        params: list[Any] = [today_iso, curr_week]
        if touched_exams:
            ph = ",".join("?" for _ in touched_exams)
            clauses.append(f"exam_id IN ({ph})")
            params.extend(sorted(touched_exams))
        if touched_courses:
            ph = ",".join("?" for _ in touched_courses)
            clauses.append(f"(exam_id IS NULL AND course_id IN ({ph}))")
            params.extend(sorted(touched_courses))

        if clauses:
            rows = conn.execute(
                f"""SELECT id FROM study_goals
                    WHERE source = 'ai_plan' AND status = 'todo'
                      AND ((granularity = 'daily' AND target_date >= ?) OR (granularity = 'weekly' AND week_start >= ?))
                      AND ({' OR '.join(clauses)})""",
                params,
            ).fetchall()
            for r in rows:
                record_deletion(conn, "study_goals", r["id"], ts)
                conn.execute("DELETE FROM study_goals WHERE id = ?", (r["id"],))
                deleted_count += 1

    batch_id = new_id()
    created_ids: list[str] = []

    for idx, item in enumerate(sel_w):
        cid, eid, _ = _resolve_refs(item)
        ws = monday_of_week(parse_iso_date(item["week_start"]))
        gid = new_id()
        focus = item.get("prep_focus") if item.get("prep_focus") in PREP_FOCUSES else "generale"
        conn.execute(
            """INSERT INTO study_goals
               (id, granularity, target_date, week_start, start_time, estimated_minutes,
                course_id, exam_id, prep_focus, title, description, lesson_ids_json,
                status, source, plan_batch_id, sort_order, created_at, updated_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                gid,
                "weekly",
                "",
                ws,
                "",
                item.get("estimated_minutes"),
                cid,
                eid,
                focus,
                item["title"].strip(),
                (item.get("description") or "").strip(),
                "[]",
                "todo",
                "ai_plan",
                batch_id,
                idx,
                ts,
                ts,
            ),
        )
        created_ids.append(gid)

    for idx, item in enumerate(sel_d):
        cid, eid, lids = _resolve_refs(item)
        td = parse_iso_date(item["target_date"])
        ws = monday_of_week(td)
        gid = new_id()
        focus = item.get("prep_focus") if item.get("prep_focus") in PREP_FOCUSES else "generale"
        conn.execute(
            """INSERT INTO study_goals
               (id, granularity, target_date, week_start, start_time, estimated_minutes,
                course_id, exam_id, prep_focus, title, description, lesson_ids_json,
                status, source, plan_batch_id, sort_order, created_at, updated_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                gid,
                "daily",
                td.isoformat(),
                ws,
                item.get("start_time") or "",
                item.get("estimated_minutes"),
                cid,
                eid,
                focus,
                item["title"].strip(),
                (item.get("description") or "").strip(),
                json.dumps(lids, ensure_ascii=False),
                "todo",
                "ai_plan",
                batch_id,
                idx,
                ts,
                ts,
            ),
        )
        created_ids.append(gid)

    if message_id:
        conn.execute(
            "UPDATE planner_messages SET applied_at = ?, updated_at = ? WHERE id = ?",
            (ts, ts, message_id),
        )

    return {
        "created_count": len(created_ids),
        "deleted_count": deleted_count,
        "plan_batch_id": batch_id,
        "applied_at": ts,
        "goal_ids": created_ids,
    }


# ---------------------------------------------------------------------------
# RFC 5545 (.ics) Calendar Export
# ---------------------------------------------------------------------------


def _ics_escape(value: str) -> str:
    return (
        str(value or "")
        .replace("\\", "\\\\")
        .replace("\r\n", "\n")
        .replace("\r", "\n")
        .replace("\n", "\\n")
        .replace(";", "\\;")
        .replace(",", "\\,")
    )


def _ics_fold_line(line: str) -> str:
    encoded = line.encode("utf-8")
    if len(encoded) <= 75:
        return line
    chunks: list[str] = []
    cur = ""
    limit = 75
    for ch in line:
        cand = cur + ch
        if len(cand.encode("utf-8")) > limit:
            chunks.append(cur)
            cur = " " + ch
            limit = 75
        else:
            cur = cand
    if cur:
        chunks.append(cur)
    return "\r\n".join(chunks)


def _ics_dt_local(date_iso: str, hhmm: str) -> str:
    return date_iso.replace("-", "") + "T" + hhmm.replace(":", "") + "00"


def build_ics_calendar(
    conn: sqlite3.Connection,
    *,
    include_exams: bool = True,
    include_lessons: bool = True,
    include_goals: bool = False,
    course_id: str | None = None,
    semester_id: str | None = None,
) -> str:
    """Generate a standards-compliant RFC 5545 `.ics` file for Teo exams, semester lessons, and optional goals."""
    dtstamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    courses_map = {r["id"]: r["name"] for r in conn.execute("SELECT id, name FROM courses").fetchall()}

    raw_lines: list[str] = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//Teo//Calendario Universitario//IT",
        "CALSCALE:GREGORIAN",
        "X-WR-CALNAME:Teo - Calendario Universitario",
    ]

    if include_exams:
        q = "SELECT * FROM calendar_exams WHERE status != 'saltato'"
        params: list[Any] = []
        if course_id:
            q += " AND course_id = ?"
            params.append(course_id)
        if semester_id:
            q += " AND (semester_id = ? OR semester_id IS NULL)"
            params.append(semester_id)
        q += " ORDER BY exam_date ASC, start_time ASC"
        for row in conn.execute(q, params).fetchall():
            ex = serialize_exam(row, courses_map)
            tag = ex["exam_type_label"].upper()
            summary = f"[{tag}] {ex['course_name']} — {ex['title']}"
            raw_lines.append("BEGIN:VEVENT")
            raw_lines.append(f"UID:teo-exam-{ex['id']}@teo.local")
            raw_lines.append(f"DTSTAMP:{dtstamp}")
            if ex.get("start_time"):
                st = ex["start_time"]
                et = ex.get("end_time") or ""
                if not et:
                    # Default 2h duration if end_time omitted
                    sh, sm = map(int, st.split(":"))
                    end_dt = datetime(2000, 1, 1, sh, sm) + timedelta(hours=2)
                    et = end_dt.strftime("%H:%M")
                raw_lines.append(f"DTSTART:{_ics_dt_local(ex['exam_date'], st)}")
                raw_lines.append(f"DTEND:{_ics_dt_local(ex['exam_date'], et)}")
            else:
                d_start = parse_iso_date(ex["exam_date"])
                d_end = d_start + timedelta(days=1)
                raw_lines.append(f"DTSTART;VALUE=DATE:{d_start.strftime('%Y%m%d')}")
                raw_lines.append(f"DTEND;VALUE=DATE:{d_end.strftime('%Y%m%d')}")
            raw_lines.append(f"SUMMARY:{_ics_escape(summary)}")
            if ex.get("location"):
                raw_lines.append(f"LOCATION:{_ics_escape(ex['location'])}")
            desc_parts = [f"Prova: {ex['exam_type_label']}", f"Priorità: {ex['priority']}", f"Stato: {ex['status']}"]
            if ex.get("notes"):
                desc_parts.append(ex["notes"])
            raw_lines.append(f"DESCRIPTION:{_ics_escape(' | '.join(desc_parts))}")
            raw_lines.append(f"CATEGORIES:Esame,{_ics_escape(ex['exam_type_label'])}")
            raw_lines.append("BEGIN:VALARM")
            raw_lines.append("TRIGGER:-P1D")
            raw_lines.append("ACTION:DISPLAY")
            raw_lines.append(f"DESCRIPTION:{_ics_escape('Domani: ' + summary)}")
            raw_lines.append("END:VALARM")
            raw_lines.append("END:VEVENT")

    if include_lessons:
        sem_q = "SELECT * FROM semesters"
        sem_p: list[Any] = []
        if semester_id:
            sem_q += " WHERE id = ?"
            sem_p.append(semester_id)
        sem_q += " ORDER BY start_date ASC"
        for sem_row in conn.execute(sem_q, sem_p).fetchall():
            sem = serialize_semester(sem_row)
            expanded = expand_calendar_range(
                conn,
                sem["start_date"],
                sem["end_date"],
                course_id=course_id,
                semester_id=sem["id"],
            )
            for occ in expanded["occurrences"]:
                lt = (occ.get("lesson_type") or "lezione").capitalize()
                summary = f"{occ['course_name']} ({lt})"
                raw_lines.append("BEGIN:VEVENT")
                raw_lines.append(f"UID:teo-occ-{occ['occurrence_id'].replace(':', '-')}@teo.local")
                raw_lines.append(f"DTSTAMP:{dtstamp}")
                raw_lines.append(f"DTSTART:{_ics_dt_local(occ['date'], occ['start_time'])}")
                raw_lines.append(f"DTEND:{_ics_dt_local(occ['date'], occ['end_time'])}")
                raw_lines.append(f"SUMMARY:{_ics_escape(summary)}")
                if occ.get("location"):
                    raw_lines.append(f"LOCATION:{_ics_escape(occ['location'])}")
                if occ.get("notes"):
                    raw_lines.append(f"DESCRIPTION:{_ics_escape(occ['notes'])}")
                raw_lines.append(f"CATEGORIES:Lezione,{_ics_escape(sem['name'])}")
                raw_lines.append("END:VEVENT")

    if include_goals:
        gq = "SELECT * FROM study_goals WHERE granularity = 'daily' AND target_date != ''"
        gp: list[Any] = []
        if course_id:
            gq += " AND course_id = ?"
            gp.append(course_id)
        gq += " ORDER BY target_date ASC, sort_order ASC"
        for row in conn.execute(gq, gp).fetchall():
            g = serialize_goal(row, courses_map)
            focus_lbl = PREP_FOCUS_LABELS.get(g["prep_focus"], g["prep_focus"]).upper()
            prefix = f"[{focus_lbl}] "
            if g.get("course_name"):
                prefix += f"{g['course_name']}: "
            summary = f"{prefix}{g['title']}"
            raw_lines.append("BEGIN:VEVENT")
            raw_lines.append(f"UID:teo-goal-{g['id']}@teo.local")
            raw_lines.append(f"DTSTAMP:{dtstamp}")
            if g.get("start_time"):
                sh, sm = map(int, g["start_time"].split(":"))
                dur = int(g.get("estimated_minutes") or 60)
                end_dt = datetime(2000, 1, 1, sh, sm) + timedelta(minutes=dur)
                raw_lines.append(f"DTSTART:{_ics_dt_local(g['target_date'], g['start_time'])}")
                raw_lines.append(f"DTEND:{_ics_dt_local(g['target_date'], end_dt.strftime('%H:%M'))}")
            else:
                d_start = parse_iso_date(g["target_date"])
                d_end = d_start + timedelta(days=1)
                raw_lines.append(f"DTSTART;VALUE=DATE:{d_start.strftime('%Y%m%d')}")
                raw_lines.append(f"DTEND;VALUE=DATE:{d_end.strftime('%Y%m%d')}")
            raw_lines.append(f"SUMMARY:{_ics_escape(summary)}")
            if g.get("description"):
                raw_lines.append(f"DESCRIPTION:{_ics_escape(g['description'])}")
            raw_lines.append("CATEGORIES:Studio,Obiettivo")
            raw_lines.append("END:VEVENT")

    raw_lines.append("END:VCALENDAR")
    return "\r\n".join(_ics_fold_line(line) for line in raw_lines) + "\r\n"


# ---------------------------------------------------------------------------
# Obsidian Markdown Plan Export
# ---------------------------------------------------------------------------


def export_study_plan_to_obsidian(
    conn: sqlite3.Connection,
    vault_root: Path,
    *,
    course_id: str | None = None,
    include_completed: bool = True,
) -> dict[str, Any]:
    """Export upcoming exams and daily/weekly study goals as an Obsidian Markdown note with backup."""
    if not vault_root.is_dir():
        raise FileNotFoundError(f"Vault Obsidian non trovato: {vault_root}")

    courses_map = {r["id"]: r["name"] for r in conn.execute("SELECT id, name FROM courses").fetchall()}
    lessons_map = {
        r["id"]: dict(r)
        for r in conn.execute(
            "SELECT id, course_id, number_prefix, title, obsidian_rel_path, status FROM lessons"
        ).fetchall()
    }

    target_folder = ""
    title_scope = "Piano di Studio Generale"
    if course_id:
        crow = conn.execute("SELECT name, obsidian_folder FROM courses WHERE id = ?", (course_id,)).fetchone()
        if not crow:
            raise ValueError("Corso non trovato")
        target_folder = (crow["obsidian_folder"] or "").strip().strip("/")
        title_scope = f"Piano di Studio — {crow['name']}"

    rel_path = f"{target_folder}/_Piano Studio.md" if target_folder else "_Piano Studio.md"
    dest = obsidian.safe_vault_path(vault_root, rel_path)
    dest.parent.mkdir(parents=True, exist_ok=True)

    existing_meta: dict[str, Any] = {}
    updated_existing = False
    if dest.is_file():
        updated_existing = True
        obsidian.backup_vault_file(vault_root, dest)
        existing_meta, _ = obsidian.parse_frontmatter(dest.read_text(encoding="utf-8", errors="replace"))

    today = date.today()
    ex_q = "SELECT * FROM calendar_exams WHERE status != 'saltato'"
    ex_p: list[Any] = []
    if course_id:
        ex_q += " AND course_id = ?"
        ex_p.append(course_id)
    ex_q += " ORDER BY exam_date ASC, start_time ASC"
    exams = [serialize_exam(r, courses_map) for r in conn.execute(ex_q, ex_p).fetchall()]
    exams_map = {e["id"]: e for e in exams}

    g_q = "SELECT * FROM study_goals WHERE 1=1"
    g_p: list[Any] = []
    if course_id:
        g_q += " AND course_id = ?"
        g_p.append(course_id)
    if not include_completed:
        g_q += " AND status = 'todo'"
    g_q += " ORDER BY granularity DESC, week_start ASC, target_date ASC, sort_order ASC"
    goals = [serialize_goal(r, courses_map, exams_map, lessons_map) for r in conn.execute(g_q, g_p).fetchall()]

    weekly_goals = [g for g in goals if g["granularity"] == "weekly"]
    daily_goals = [g for g in goals if g["granularity"] == "daily"]

    lines: list[str] = [
        f"# {title_scope}",
        "",
        f"> [!info] Aggiornato da Teo il {today.isoformat()}",
        "> Questa nota raccoglie gli esami pianificati (Scritto / Orale) e gli obiettivi settimanali e giornalieri.",
        "",
        "## Prossimi Esami",
        "",
    ]
    if not exams:
        lines.append("*Nessun esame pianificato.*")
    else:
        lines.append("| Data | Materia | Prova | Appello | Giorni | Stato |")
        lines.append("| --- | --- | --- | --- | --- | --- |")
        for ex in exams:
            ex_d = parse_iso_date(ex["exam_date"])
            diff = (ex_d - today).days
            days_txt = f"tra {diff}g" if diff > 0 else ("oggi" if diff == 0 else f"{abs(diff)}g fa")
            time_txt = f" {ex['start_time']}" if ex.get("start_time") else ""
            lines.append(
                f"| `{ex['exam_date']}`{time_txt} | **{ex['course_name']}** | `{ex['exam_type_label']}` | "
                f"{ex['title']} | {days_txt} | {ex['status']} |"
            )

    lines.extend(["", "## Obiettivi Settimanali", ""])
    if not weekly_goals:
        lines.append("*Nessun obiettivo settimanale registrato.*")
    else:
        by_week: dict[str, list[dict[str, Any]]] = {}
        for g in weekly_goals:
            by_week.setdefault(g["week_start"] or "Senza settimana", []).append(g)
        for wk, items in sorted(by_week.items()):
            lines.append(f"### Settimana dal {wk}")
            for g in items:
                chk = "x" if g["status"] == "done" else " "
                focus = PREP_FOCUS_LABELS.get(g["prep_focus"], g["prep_focus"])
                dur = f" *({g['estimated_minutes']} min)*" if g.get("estimated_minutes") else ""
                cname = f"**{g['course_name']}** — " if g.get("course_name") else ""
                lines.append(f"- [{chk}] `[{focus}]` {cname}{g['title']}{dur}")
                if g.get("description"):
                    lines.append(f"  - {g['description']}")
            lines.append("")

    lines.extend(["## Obiettivi Giornalieri", ""])
    if not daily_goals:
        lines.append("*Nessun obiettivo giornaliero registrato.*")
    else:
        by_day: dict[str, list[dict[str, Any]]] = {}
        for g in daily_goals:
            by_day.setdefault(g["target_date"] or "Senza data", []).append(g)
        for day_str, items in sorted(by_day.items()):
            try:
                d_obj = parse_iso_date(day_str)
                day_hdr = f"{WEEKDAY_NAMES_IT[d_obj.weekday()]} {day_str}"
            except ValueError:
                day_hdr = day_str
            lines.append(f"### {day_hdr}")
            for g in items:
                chk = "x" if g["status"] == "done" else " "
                focus = PREP_FOCUS_LABELS.get(g["prep_focus"], g["prep_focus"])
                dur = f" *({g['estimated_minutes']} min)*" if g.get("estimated_minutes") else ""
                cname = f"**{g['course_name']}** — " if g.get("course_name") else ""
                link_parts: list[str] = []
                for lid in g.get("lesson_ids") or []:
                    lrow = lessons_map.get(lid)
                    if lrow:
                        stem = Path(lrow["obsidian_rel_path"]).stem if lrow.get("obsidian_rel_path") else lrow["title"]
                        link_parts.append(f"[[{stem}]]")
                links_txt = (" — " + ", ".join(link_parts)) if link_parts else ""
                lines.append(f"- [{chk}] `[{focus}]` {cname}{g['title']}{dur}{links_txt}")
                if g.get("description"):
                    lines.append(f"  - {g['description']}")
            lines.append("")

    meta = dict(existing_meta)
    meta["teo_type"] = "study_plan"
    meta["updated_at"] = now_iso()
    full_md = obsidian.serialize_frontmatter(meta, "\n".join(lines).rstrip() + "\n")
    obsidian._atomic_write_text(dest, full_md)

    return {
        "rel_path": rel_path,
        "updated_existing": updated_existing,
        "exams_count": len(exams),
        "weekly_goals_count": len(weekly_goals),
        "daily_goals_count": len(daily_goals),
    }
