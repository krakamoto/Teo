"""Unit tests for Google Calendar API v3 & Google Tasks API v1 OAuth + bidirectional & multi-PC sync."""

from __future__ import annotations

import json
import os
import shutil
import stat
import sys
import tempfile
import unittest
import urllib.parse
from pathlib import Path
from typing import Any
from unittest.mock import patch

TEO_ROOT = Path(__file__).resolve().parent.parent.parent
if str(TEO_ROOT) not in sys.path:
    sys.path.insert(0, str(TEO_ROOT))

_BOOT_TMP_DIR = Path(tempfile.mkdtemp(dir="/tmp", prefix="teo_gcal_boot_"))
os.environ.setdefault("TEO_DB_PATH", str(_BOOT_TMP_DIR / "boot.db"))
os.environ.setdefault("TEO_GOOGLE_OAUTH_PATH", str(_BOOT_TMP_DIR / "boot_oauth.json"))

import app.config as app_config  # noqa: E402
import app.db as app_db  # noqa: E402
import app.google_sync_service as gsync  # noqa: E402
import app.planner_routes as planner_routes  # noqa: E402
from tests.e2e.harness import assert_real_data_untouched, snapshot_real_data  # noqa: E402


class FakeGoogleServer:
    """In-memory mock of Google OAuth 2.0, Calendar API v3, and Tasks API v1."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []
        self.calendars: dict[str, dict[str, Any]] = {
            "primary": {
                "id": "student@gmail.com",
                "summary": "student@gmail.com",
                "primary": True,
                "timeZone": "Europe/Rome",
            }
        }
        self.events: dict[str, dict[str, dict[str, Any]]] = {}  # cal_id -> {ev_id -> ev}
        self.tasklists: dict[str, dict[str, Any]] = {
            "@default": {"id": "@default", "title": "Le mie attività", "updated": "2027-01-01T00:00:00Z"}
        }
        self.tasks: dict[str, dict[str, dict[str, Any]]] = {"@default": {}}
        self._seq = 0
        self.clock_sec = 100
        self.fail_first_bearer = False
        self.token_exchanges = 0
        self.token_refreshes = 0
        self.revoked_tokens: list[str] = []

    def _next_id(self, prefix: str) -> str:
        self._seq += 1
        return f"{prefix}_{self._seq}"

    def next_updated(self) -> str:
        self.clock_sec += 1
        m, s = divmod(self.clock_sec, 60)
        return f"2027-02-01T10:{m:02d}:{s:02d}Z"

    def write_calls(self) -> list[tuple[str, str]]:
        return [(m, u) for m, u in self.calls if m in ("POST", "PUT", "PATCH", "DELETE") and "oauth2" not in u]

    def reset_call_log(self) -> None:
        self.calls.clear()

    def handle(
        self,
        method: str,
        url: str,
        *,
        headers: dict[str, str] | None = None,
        json_body: dict[str, Any] | None = None,
        form_body: dict[str, str] | None = None,
        timeout: float = 20.0,
    ) -> tuple[int, dict[str, Any]]:
        m = method.upper()
        self.calls.append((m, url))

        if url == gsync.GOOGLE_TOKEN_URL:
            gt = (form_body or {}).get("grant_type")
            if gt == "authorization_code":
                self.token_exchanges += 1
                return 200, {
                    "access_token": "tok_initial",
                    "refresh_token": "ref_initial",
                    "expires_in": 3600,
                    "scope": " ".join(gsync.GOOGLE_SCOPES),
                }
            if gt == "refresh_token":
                self.token_refreshes += 1
                if (form_body or {}).get("refresh_token") == "revoked_refresh":
                    return 400, {"error": "invalid_grant", "error_description": "Token has been expired or revoked."}
                return 200, {
                    "access_token": f"tok_refreshed_{self.token_refreshes}",
                    "expires_in": 3600,
                }
            return 400, {"error": "unsupported_grant_type"}

        if url == gsync.GOOGLE_REVOKE_URL:
            self.revoked_tokens.append((form_body or {}).get("token", ""))
            return 200, {}

        if self.fail_first_bearer and (headers or {}).get("Authorization") == "Bearer tok_initial":
            self.fail_first_bearer = False
            return 401, {"error": {"code": 401, "message": "Invalid Credentials"}}

        parsed = urllib.parse.urlparse(url)
        path = parsed.path
        qs = urllib.parse.parse_qs(parsed.query)

        # ---- Calendar API v3 ----
        if path == "/calendar/v3/calendars/primary" and m == "GET":
            return 200, dict(self.calendars["primary"])

        if path == "/calendar/v3/users/me/calendarList" and m == "GET":
            return 200, {"items": list(self.calendars.values())}

        if path == "/calendar/v3/calendars" and m == "POST":
            cid = self._next_id("cal")
            cal = {
                "id": cid,
                "summary": (json_body or {}).get("summary", ""),
                "description": (json_body or {}).get("description", ""),
                "timeZone": (json_body or {}).get("timeZone", "Europe/Rome"),
            }
            self.calendars[cid] = cal
            self.events[cid] = {}
            return 200, dict(cal)

        if path.startswith("/calendar/v3/calendars/"):
            rest = path[len("/calendar/v3/calendars/"):]
            parts = rest.split("/")
            cal_id = urllib.parse.unquote(parts[0])
            if len(parts) == 1 and m == "GET":
                if cal_id in self.calendars:
                    return 200, dict(self.calendars[cal_id])
                return 404, {"error": {"code": 404, "message": "Not Found"}}

            if len(parts) == 2 and parts[1] == "events":
                if cal_id not in self.calendars:
                    return 404, {"error": {"code": 404, "message": "Calendar not found"}}
                if m == "GET":
                    evs = list(self.events.setdefault(cal_id, {}).values())
                    priv_filters = qs.get("privateExtendedProperty") or []
                    for pf in priv_filters:
                        if "=" in pf:
                            fk, fv = pf.split("=", 1)
                            evs = [
                                e
                                for e in evs
                                if ((e.get("extendedProperties") or {}).get("private") or {}).get(fk) == fv
                            ]
                    if (qs.get("showDeleted") or ["false"])[0].lower() != "true":
                        evs = [e for e in evs if e.get("status") != "cancelled"]
                    return 200, {"items": [dict(e) for e in evs]}
                if m == "POST":
                    eid = self._next_id("ev")
                    ev = dict(json_body or {})
                    ev["id"] = eid
                    ev["status"] = "confirmed"
                    ev["updated"] = self.next_updated()
                    self.events.setdefault(cal_id, {})[eid] = ev
                    return 200, dict(ev)

            if len(parts) == 3 and parts[1] == "events":
                ev_id = urllib.parse.unquote(parts[2])
                cal_evs = self.events.setdefault(cal_id, {})
                if m == "PUT":
                    if ev_id not in cal_evs:
                        return 404, {"error": {"code": 404, "message": "Event not found"}}
                    ev = dict(json_body or {})
                    ev["id"] = ev_id
                    ev["status"] = "confirmed"
                    ev["updated"] = self.next_updated()
                    cal_evs[ev_id] = ev
                    return 200, dict(ev)
                if m == "DELETE":
                    if ev_id not in cal_evs:
                        return 404, {"error": {"code": 404, "message": "Event not found"}}
                    cal_evs[ev_id]["status"] = "cancelled"
                    cal_evs[ev_id]["updated"] = self.next_updated()
                    return 204, {}

        # ---- Tasks API v1 ----
        if path == "/tasks/v1/users/@me/lists":
            if m == "GET":
                return 200, {"items": list(self.tasklists.values())}
            if m == "POST":
                tlid = self._next_id("tl")
                tl = {"id": tlid, "title": (json_body or {}).get("title", ""), "updated": self.next_updated()}
                self.tasklists[tlid] = tl
                self.tasks[tlid] = {}
                return 200, dict(tl)

        if path.startswith("/tasks/v1/users/@me/lists/"):
            tlid = urllib.parse.unquote(path[len("/tasks/v1/users/@me/lists/"):])
            if m == "GET":
                if tlid in self.tasklists:
                    return 200, dict(self.tasklists[tlid])
                return 404, {"error": {"code": 404, "message": "List not found"}}

        if path.startswith("/tasks/v1/lists/"):
            rest = path[len("/tasks/v1/lists/"):]
            parts = rest.split("/")
            tlid = urllib.parse.unquote(parts[0])
            if tlid not in self.tasklists:
                return 404, {"error": {"code": 404, "message": "List not found"}}
            if len(parts) == 2 and parts[1] == "tasks":
                if m == "GET":
                    items = list(self.tasks.setdefault(tlid, {}).values())
                    return 200, {"items": [dict(t) for t in items]}
                if m == "POST":
                    tid = self._next_id("tk")
                    t = dict(json_body or {})
                    t["id"] = tid
                    t.setdefault("status", "needsAction")
                    t["updated"] = self.next_updated()
                    self.tasks.setdefault(tlid, {})[tid] = t
                    return 200, dict(t)
            if len(parts) == 3 and parts[1] == "tasks":
                tid = urllib.parse.unquote(parts[2])
                tl_tasks = self.tasks.setdefault(tlid, {})
                if m == "PATCH":
                    if tid not in tl_tasks:
                        return 404, {"error": {"code": 404, "message": "Task not found"}}
                    cur = dict(tl_tasks[tid])
                    for k, v in (json_body or {}).items():
                        if v is None:
                            cur.pop(k, None)
                        else:
                            cur[k] = v
                    cur["updated"] = self.next_updated()
                    tl_tasks[tid] = cur
                    return 200, dict(cur)
                if m == "DELETE":
                    if tid not in tl_tasks:
                        return 404, {"error": {"code": 404, "message": "Task not found"}}
                    tl_tasks[tid]["deleted"] = True
                    tl_tasks[tid]["updated"] = self.next_updated()
                    return 204, {}

        return 404, {"error": {"code": 404, "message": f"Unhandled mock route: {m} {url}"}}


class GoogleCalendarSyncTests(unittest.TestCase):
    def setUp(self) -> None:
        self._real_data_baseline = snapshot_real_data()
        self.tmp_dir = Path(tempfile.mkdtemp(dir="/tmp", prefix="teo_gcal_unit_"))
        self.db_path = self.tmp_dir / "pc.db"
        self.oauth_path = self.tmp_dir / "google_oauth.json"

        self._orig_config_db = app_config.DB_PATH
        self._orig_db_db = app_db.DB_PATH
        self._orig_oauth_path = app_config.GOOGLE_OAUTH_PATH

        app_config.DB_PATH = self.db_path
        app_db.DB_PATH = self.db_path
        app_config.GOOGLE_OAUTH_PATH = self.oauth_path
        app_db.init_db()
        gsync.reset_auth_pause()

        self.fake_google = FakeGoogleServer()
        self._http_patcher = patch.object(gsync, "_http_json_request", side_effect=self.fake_google.handle)
        self._http_patcher.start()

    def tearDown(self) -> None:
        self._http_patcher.stop()
        app_config.DB_PATH = self._orig_config_db
        app_db.DB_PATH = self._orig_db_db
        app_config.GOOGLE_OAUTH_PATH = self._orig_oauth_path
        shutil.rmtree(self.tmp_dir, ignore_errors=True)
        assert_real_data_untouched(self._real_data_baseline)

    def _connect_google(self) -> None:
        desktop_json = json.dumps(
            {
                "installed": {
                    "client_id": "1234567890-abc.apps.googleusercontent.com",
                    "client_secret": "GOCSPX-test-secret",
                    "redirect_uris": ["http://localhost"],
                }
            }
        )
        gsync.save_client_credentials(raw_json=desktop_json)
        start = gsync.build_oauth_start_url("http://127.0.0.1:8765/api/google/oauth/callback")
        res = gsync.complete_oauth_callback("mock_auth_code", start["state"])
        self.assertTrue(res["connected"])
        self.assertEqual(res["account_email"], "student@gmail.com")

    def _seed_sample_planner_data(self) -> dict[str, str]:
        ts = app_db.now_iso()
        cid = app_db.new_id()
        with app_db.get_db() as conn:
            conn.execute(
                "INSERT INTO courses (id, name, obsidian_folder, description, created_at) VALUES (?,?,?,?,?)",
                (cid, "Scienza delle Costruzioni", "Scienza", "", ts),
            )
        # 2027-03-01 is Monday; 2027-03-21 is Sunday (3 weeks)
        sem = planner_routes.api_create_semester(
            planner_routes.SemesterCreate(
                name="2° Semestre",
                start_date="2027-03-01",
                end_date="2027-03-21",
                breaks=[
                    planner_routes.SemesterBreakIn(
                        label="Pausa", start_date="2027-03-08", end_date="2027-03-09"
                    )
                ],
                is_active=True,
            )
        )["semester"]
        rule = planner_routes.api_create_schedule_rule(
            planner_routes.ScheduleRuleCreate(
                semester_id=sem["id"],
                course_id=cid,
                weekday=0,  # Mondays: Mar 1, Mar 8 (break!), Mar 15
                start_time="09:00",
                end_time="11:00",
                lesson_type="lezione",
                location="Aula A1",
            )
        )["rule"]
        exc_extra = planner_routes.api_create_schedule_exception(
            planner_routes.ScheduleExceptionCreate(
                semester_id=sem["id"],
                course_id=cid,
                exception_date="2027-03-12",
                action="extra",
                start_time="15:00",
                end_time="17:00",
                location="Aula B2",
                notes="Recupero",
            )
        )["exception"]
        exam = planner_routes.api_create_exam(
            planner_routes.CalendarExamCreate(
                semester_id=sem["id"],
                course_id=cid,
                title="1° Appello",
                exam_type="scritto",
                exam_date="2027-06-15",
                start_time="09:00",
                end_time="12:00",
                location="Aula Magna",
            )
        )["exam"]
        goal_timed = planner_routes.api_create_goal(
            planner_routes.StudyGoalCreate(
                granularity="daily",
                target_date="2027-03-05",
                start_time="15:00",
                estimated_minutes=90,
                course_id=cid,
                exam_id=exam["id"],
                prep_focus="scritto",
                title="Esercizi flessione deviata",
                description="Tracce 2024 e 2025",
            )
        )["goal"]
        goal_untimed = planner_routes.api_create_goal(
            planner_routes.StudyGoalCreate(
                granularity="daily",
                target_date="2027-03-06",
                course_id=cid,
                prep_focus="teoria",
                title="Ripassare cerchio di Mohr",
            )
        )["goal"]
        goal_weekly = planner_routes.api_create_goal(
            planner_routes.StudyGoalCreate(
                granularity="weekly",
                week_start="2027-03-01",
                course_id=cid,
                prep_focus="orale",
                title="Completare dimostrazioni De Saint-Venant",
            )
        )["goal"]
        return {
            "course_id": cid,
            "semester_id": sem["id"],
            "rule_id": rule["id"],
            "exc_id": exc_extra["id"],
            "exam_id": exam["id"],
            "goal_timed_id": goal_timed["id"],
            "goal_untimed_id": goal_untimed["id"],
            "goal_weekly_id": goal_weekly["id"],
        }

    def test_oauth_credentials_permissions_pkce_and_disconnect(self) -> None:
        self._connect_google()
        # OAuth JSON file must be chmod 0600
        mode = stat.S_IMODE(self.oauth_path.stat().st_mode)
        self.assertEqual(mode, 0o600)

        st = gsync.get_google_status(redirect_uri_hint="http://127.0.0.1:8765/api/google/oauth/callback")
        self.assertTrue(st["configured"])
        self.assertTrue(st["connected"])
        self.assertEqual(st["account_email"], "student@gmail.com")
        self.assertTrue(st["settings"]["gcal_calendar_id"].startswith("cal_"))
        self.assertTrue(st["settings"]["gcal_tasklist_id"].startswith("tl_"))
        self.assertEqual(st["redirect_uri_warning"], "")

        # Refresh on 401 should work transparently
        self.fake_google.fail_first_bearer = True
        cals = gsync.list_google_calendars()
        self.assertEqual(self.fake_google.token_refreshes, 1)
        self.assertGreaterEqual(len(cals), 2)

        # Disconnect revokes token and preserves client credentials
        gsync.disconnect_google(clear_credentials=False)
        self.assertIn("ref_initial", self.fake_google.revoked_tokens)
        st2 = gsync.get_google_status()
        self.assertTrue(st2["configured"])
        self.assertFalse(st2["connected"])

    def test_full_push_rrule_exdate_idempotency_and_deletions(self) -> None:
        self._connect_google()
        ids = self._seed_sample_planner_data()
        self.fake_google.reset_call_log()

        res1 = gsync.sync_with_google(direction="both")
        self.assertTrue(res1["ok"], res1)
        # Expected calendar events: 1 recurring rule + 1 extra exception + 1 exam + 1 timed goal (default mode='timed') = 4
        self.assertEqual(res1["stats"]["events_created"], 4)
        # Expected Google tasks: 2 daily goals only (weekly goals stay inside Teo)
        self.assertEqual(res1["stats"]["tasks_created"], 2)

        # Verify RRULE + EXDATE on the recurring lesson event (Mar 1 & Mar 15 valid, Mar 8 break excluded)
        with app_db.get_db() as conn:
            cal_id = app_db.get_setting(conn, "gcal_calendar_id")
            tl_id = app_db.get_setting(conn, "gcal_tasklist_id")

        cal_evs = list(self.fake_google.events[cal_id].values())
        rule_ev = next(
            e for e in cal_evs if e["extendedProperties"]["private"]["teo_entity_type"] == "schedule_rule"
        )
        self.assertEqual(rule_ev["start"]["dateTime"][:16], "2027-03-01T09:00")
        self.assertIn("RRULE:FREQ=WEEKLY;COUNT=3", rule_ev["recurrence"])
        self.assertTrue(any(r.startswith("EXDATE;TZID=Europe/Rome:20270308T090000") for r in rule_ev["recurrence"]))

        # Verify weekly goals are NOT pushed to Google Tasks (so Sundays stay clean on Google Calendar)
        tl_tasks = list(self.fake_google.tasks[tl_id].values())
        self.assertFalse(any("[Settimana]" in t.get("title", "") for t in tl_tasks))
        self.assertFalse(any(f"[teo-goal:{ids['goal_weekly_id']}]" in t.get("notes", "") for t in tl_tasks))

        # Verify legacy previously-synced weekly goal tasks are cleaned up remotely without deleting the local weekly goal
        self.fake_google.tasks[tl_id]["tk_legacy_weekly"] = {
            "id": "tk_legacy_weekly",
            "title": "[Settimana] Completare dimostrazioni De Saint-Venant",
            "notes": f"Focus: Orale\n[teo-goal:{ids['goal_weekly_id']}]",
            "due": "2027-03-07T00:00:00.000Z",
            "status": "needsAction",
            "updated": "2027-03-01T10:00:00Z",
        }
        with app_db.get_db() as conn:
            gsync._upsert_link(
                conn,
                link_id=f"goal:{ids['goal_weekly_id']}:task",
                entity_type="goal",
                entity_id=ids["goal_weekly_id"],
                target_kind="task",
                google_container_id=tl_id,
                google_item_id="tk_legacy_weekly",
                last_pushed_hash="legacy",
                last_remote_updated="2027-03-01T10:00:00Z",
                status="active",
            )
        res_clean = gsync.sync_with_google(direction="both")
        self.assertTrue(res_clean["ok"], res_clean)
        self.assertEqual(res_clean["stats"]["tasks_deleted"], 1)
        self.assertTrue(self.fake_google.tasks[tl_id]["tk_legacy_weekly"].get("deleted"))
        with app_db.get_db() as conn:
            wk_row = conn.execute("SELECT id FROM study_goals WHERE id = ?", (ids["goal_weekly_id"],)).fetchone()
            self.assertIsNotNone(wk_row)

        # Second sync must be 100% idempotent (0 writes!)
        self.fake_google.reset_call_log()
        res2 = gsync.sync_with_google(direction="both")
        self.assertTrue(res2["ok"])
        self.assertEqual(self.fake_google.write_calls(), [])

        # Deleting exam locally deletes remote Google Calendar event on next sync
        planner_routes.api_delete_exam(ids["exam_id"])
        res3 = gsync.sync_with_google(direction="both")
        self.assertTrue(res3["ok"])
        self.assertEqual(res3["stats"]["events_deleted"], 1)
        exam_evs = [
            e
            for e in self.fake_google.events[cal_id].values()
            if e["extendedProperties"]["private"]["teo_entity_type"] == "exam"
        ]
        self.assertEqual(exam_evs[0]["status"], "cancelled")

    def test_bidirectional_google_tasks_pull_import_and_delete(self) -> None:
        self._connect_google()
        ids = self._seed_sample_planner_data()
        res1 = gsync.sync_with_google(direction="both")
        self.assertTrue(res1["ok"])

        with app_db.get_db() as conn:
            cal_id = app_db.get_setting(conn, "gcal_calendar_id")
            tl_id = app_db.get_setting(conn, "gcal_tasklist_id")
            link_timed = conn.execute(
                "SELECT google_item_id FROM google_sync_links WHERE id = ?",
                (f"goal:{ids['goal_timed_id']}:task",),
            ).fetchone()["google_item_id"]
            link_untimed = conn.execute(
                "SELECT google_item_id FROM google_sync_links WHERE id = ?",
                (f"goal:{ids['goal_untimed_id']}:task",),
            ).fetchone()["google_item_id"]

        # 1. On phone in Google Tasks: check off timed goal + change date + edit title
        rt_timed = self.fake_google.tasks[tl_id][link_timed]
        rt_timed["status"] = "completed"
        rt_timed["title"] = "[Scienza delle Costruzioni] Esercizi flessione completati"
        rt_timed["due"] = "2027-03-07T00:00:00.000Z"
        rt_timed["updated"] = "2099-01-01T12:00:00Z"

        # 2. On phone: delete untimed goal
        rt_untimed = self.fake_google.tasks[tl_id][link_untimed]
        rt_untimed["deleted"] = True
        rt_untimed["updated"] = "2099-01-01T12:01:00Z"

        # 3. On phone: create a brand-new task directly in "Teo — Piano Studio"
        self.fake_google.tasks[tl_id]["tk_phone_new"] = {
            "id": "tk_phone_new",
            "title": "Rivedere appunti torsione",
            "notes": "Capitolo Prandtl",
            "due": "2027-03-10T00:00:00.000Z",
            "status": "needsAction",
            "updated": "2099-01-01T12:02:00Z",
        }

        res2 = gsync.sync_with_google(direction="both")
        self.assertTrue(res2["ok"], res2)
        self.assertEqual(res2["stats"]["pulled_tasks_updated"], 1)
        self.assertEqual(res2["stats"]["pulled_tasks_deleted"], 1)
        self.assertEqual(res2["stats"]["pulled_tasks_created"], 1)
        # Timed calendar event should also have been updated with "✓ " and new date 2027-03-07!
        self.assertEqual(res2["stats"]["events_updated"], 1)

        with app_db.get_db() as conn:
            g_timed = dict(conn.execute("SELECT * FROM study_goals WHERE id = ?", (ids["goal_timed_id"],)).fetchone())
            self.assertEqual(g_timed["status"], "done")
            self.assertEqual(g_timed["title"], "Esercizi flessione completati")
            self.assertEqual(g_timed["target_date"], "2027-03-07")

            g_untimed = conn.execute("SELECT * FROM study_goals WHERE id = ?", (ids["goal_untimed_id"],)).fetchone()
            self.assertIsNone(g_untimed)

            g_imported = dict(
                conn.execute("SELECT * FROM study_goals WHERE source = 'google_tasks'").fetchone()
            )
            self.assertEqual(g_imported["title"], "Rivedere appunti torsione")
            self.assertEqual(g_imported["description"], "Capitolo Prandtl")
            self.assertEqual(g_imported["target_date"], "2027-03-10")

        # Verify calendar time-block now shows checkmark
        goal_ev = next(
            e
            for e in self.fake_google.events[cal_id].values()
            if e["extendedProperties"]["private"]["teo_entity_id"] == ids["goal_timed_id"]
        )
        self.assertTrue(goal_ev["summary"].startswith("✓ "))
        self.assertTrue(goal_ev["start"]["dateTime"].startswith("2027-03-07T15:00"))

    def test_multi_pc_server_sync_zero_duplicates_and_no_secret_leak(self) -> None:
        """PC fisso syncs to Google -> dumps to teo-srv -> Portatile merges -> Portatile syncs to Google with 0 duplicates."""
        self._connect_google()
        self._seed_sample_planner_data()

        res_pc = gsync.sync_with_google(direction="both")
        self.assertTrue(res_pc["ok"])
        self.assertEqual(res_pc["stats"]["events_created"], 4)
        self.assertEqual(res_pc["stats"]["tasks_created"], 2)

        # Dump PC DB (what goes to teo-srv / rclone fallback)
        with app_db.get_db() as conn:
            dump = app_db.get_sync_dump_payload(conn)

        # Verify NO OAuth secrets or google_local_* keys leak into sync dump
        dump_str = json.dumps(dump)
        self.assertNotIn("GOCSPX-test-secret", dump_str)
        self.assertNotIn("ref_initial", dump_str)
        self.assertNotIn("tok_initial", dump_str)
        for k in dump["settings"]:
            self.assertFalse(k.startswith("google_local_"))
            self.assertFalse(k.startswith("google_auth_"))
        # Verify shared target IDs & google_sync_links ARE present in dump
        self.assertTrue(dump["settings"]["gcal_calendar_id"].startswith("cal_"))
        self.assertTrue(dump["settings"]["gcal_tasklist_id"].startswith("tl_"))
        self.assertEqual(len(dump["google_sync_links"]), 6)

        # Switch to a brand-new Portatile DB & separate local OAuth file
        laptop_db = self.tmp_dir / "laptop.db"
        laptop_oauth = self.tmp_dir / "laptop_oauth.json"
        app_config.DB_PATH = laptop_db
        app_db.DB_PATH = laptop_db
        app_config.GOOGLE_OAUTH_PATH = laptop_oauth
        app_db.init_db()

        # Portatile pulls from teo-srv
        with app_db.get_db() as conn:
            app_db.merge_sync_payload(conn, dump)

        # Portatile connects its own OAuth session to the same Google account
        self._connect_google()
        self.fake_google.reset_call_log()

        # Portatile runs Google sync -> MUST reuse same calendar/tasklist and create ZERO duplicates!
        res_laptop = gsync.sync_with_google(direction="both")
        self.assertTrue(res_laptop["ok"], res_laptop)
        self.assertEqual(self.fake_google.write_calls(), [])
        self.assertEqual(res_laptop["stats"]["events_created"], 0)
        self.assertEqual(res_laptop["stats"]["tasks_created"], 0)

    def test_split_brain_deduplication_and_bidirectional_exam_move(self) -> None:
        """Even without synced google_sync_links, extendedProperties + [teo-goal:] prevent duplicates; exam moves pull back when enabled."""
        self._connect_google()
        ids = self._seed_sample_planner_data()
        res1 = gsync.sync_with_google(direction="both")
        self.assertTrue(res1["ok"])

        with app_db.get_db() as conn:
            cal_id = app_db.get_setting(conn, "gcal_calendar_id")
            tl_id = app_db.get_setting(conn, "gcal_tasklist_id")
            # Simulate split-brain: clear local google_sync_links table (e.g. another PC synced before Teo sync)
            conn.execute("DELETE FROM google_sync_links")

        res2 = gsync.sync_with_google(direction="both")
        self.assertTrue(res2["ok"])
        # Must re-attach to existing remote events/tasks rather than creating duplicates!
        self.assertEqual(res2["stats"]["events_created"], 0)
        self.assertEqual(res2["stats"]["tasks_created"], 0)
        active_evs = [e for e in self.fake_google.events[cal_id].values() if e.get("status") != "cancelled"]
        active_tks = [t for t in self.fake_google.tasks[tl_id].values() if not t.get("deleted")]
        self.assertEqual(len(active_evs), 4)
        self.assertEqual(len(active_tks), 2)

        # Enable bidirectional exam move and move exam date/time/location on Google Calendar
        with app_db.get_db() as conn:
            app_db.set_setting(conn, "gcal_bidir_exams", "true")
            ev_id = conn.execute(
                "SELECT google_item_id FROM google_sync_links WHERE id = ?",
                (f"exam:{ids['exam_id']}:calendar_event",),
            ).fetchone()["google_item_id"]

        rem_ex = self.fake_google.events[cal_id][ev_id]
        rem_ex["start"] = {"dateTime": "2027-06-20T14:30:00+02:00", "timeZone": "Europe/Rome"}
        rem_ex["end"] = {"dateTime": "2027-06-20T17:00:00+02:00", "timeZone": "Europe/Rome"}
        rem_ex["location"] = "Aula D4"
        rem_ex["updated"] = "2099-01-01T12:05:00Z"

        res3 = gsync.sync_with_google(direction="both")
        self.assertTrue(res3["ok"])
        self.assertEqual(res3["stats"]["pulled_exams_updated"], 1)
        with app_db.get_db() as conn:
            ex_row = dict(conn.execute("SELECT * FROM calendar_exams WHERE id = ?", (ids["exam_id"],)).fetchone())
            self.assertEqual(ex_row["exam_date"], "2027-06-20")
            self.assertEqual(ex_row["start_time"], "14:30")
            self.assertEqual(ex_row["end_time"], "17:00")
            self.assertEqual(ex_row["location"], "Aula D4")

    def test_sync_route_response_has_no_circular_reference_and_scope_validation(self) -> None:
        """Regress bug: api_google_sync_now attaching status must not create a circular JSON ref via _last_sync_result."""
        import asyncio
        from types import SimpleNamespace
        import app.google_sync_routes as groutes

        desktop_json = json.dumps(
            {
                "installed": {
                    "client_id": "1234567890-abc.apps.googleusercontent.com",
                    "client_secret": "GOCSPX-test-secret",
                    "redirect_uris": ["http://localhost"],
                }
            }
        )
        gsync.save_client_credentials(raw_json=desktop_json)
        start = gsync.build_oauth_start_url("http://127.0.0.1:8765/api/google/oauth/callback")
        self.assertNotIn("include_granted_scopes", start["auth_url"])

        # Missing Calendar & Tasks scopes (e.g. only Drive returned by Google) must fail clearly
        orig_handle = self.fake_google.handle

        def _drive_only_handle(method, url, **kwargs):
            if url == gsync.GOOGLE_TOKEN_URL:
                return 200, {
                    "access_token": "tok_drive_only",
                    "refresh_token": "ref_drive_only",
                    "expires_in": 3600,
                    "scope": "https://www.googleapis.com/auth/drive",
                }
            return orig_handle(method, url, **kwargs)

        with patch.object(gsync, "_http_json_request", side_effect=_drive_only_handle):
            with self.assertRaises(ValueError) as ctx:
                gsync.complete_oauth_callback("mock_code", start["state"])
            self.assertIn("Google Calendar", str(ctx.exception))
            self.assertIn("Google Tasks", str(ctx.exception))
        self.assertFalse(gsync.is_google_connected())

        # Full valid OAuth + route sync call must serialize cleanly to JSON twice
        self._connect_google()
        self._seed_sample_planner_data()
        fake_req = SimpleNamespace(base_url="http://127.0.0.1:8765/")
        resp = asyncio.run(
            groutes.api_google_sync_now(
                fake_req,
                groutes.GoogleSyncRequest(direction="both", pull_teo_first=False),
            )
        )
        self.assertTrue(resp["ok"])
        self.assertNotIn("status", resp["status"]["last_result"])
        # Must not raise ValueError: Circular reference detected
        json.dumps(resp)
        json.dumps(groutes.api_google_status(fake_req))


if __name__ == "__main__":
    unittest.main()
