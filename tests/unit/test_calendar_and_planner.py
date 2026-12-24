"""Unit tests for Teo Calendar, Semesters, Scritto/Orale Exams, Study Goals, Strategic Chat, ICS, Obsidian & Sync."""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

TEO_ROOT = Path(__file__).resolve().parent.parent.parent
if str(TEO_ROOT) not in sys.path:
    sys.path.insert(0, str(TEO_ROOT))

_BOOT_TMP_DIR = Path(tempfile.mkdtemp(dir="/tmp", prefix="teo_planner_boot_"))
os.environ.setdefault("TEO_DB_PATH", str(_BOOT_TMP_DIR / "boot.db"))

import app.config as app_config  # noqa: E402
import app.db as app_db  # noqa: E402
import app.obsidian as app_obsidian  # noqa: E402
import app.planner_prompts as planner_prompts  # noqa: E402
import app.planner_routes as planner_routes  # noqa: E402
import app.planner_service as planner_service  # noqa: E402
from tests.e2e.harness import assert_real_data_untouched, snapshot_real_data  # noqa: E402


class CalendarAndPlannerTests(unittest.TestCase):
    def setUp(self) -> None:
        self._real_data_baseline = snapshot_real_data()
        self.tmp_dir = Path(tempfile.mkdtemp(dir="/tmp", prefix="teo_planner_unit_"))
        self.db_path = self.tmp_dir / "test.db"
        self.backups_dir = self.tmp_dir / "backups"
        self.vault_dir = self.tmp_dir / "vault"
        self.vault_dir.mkdir(parents=True, exist_ok=True)
        self.backups_dir.mkdir(parents=True, exist_ok=True)

        self._orig_config_db = app_config.DB_PATH
        self._orig_db_db = app_db.DB_PATH
        self._orig_config_backups = app_config.BACKUPS_DIR
        self._orig_obs_backups = app_obsidian.BACKUPS_DIR

        app_config.DB_PATH = self.db_path
        app_db.DB_PATH = self.db_path
        app_config.BACKUPS_DIR = self.backups_dir
        app_obsidian.BACKUPS_DIR = self.backups_dir
        app_db.init_db()
        with app_db.get_db() as conn:
            app_db.set_setting(conn, "vault_path", str(self.vault_dir))

    def tearDown(self) -> None:
        app_config.DB_PATH = self._orig_config_db
        app_db.DB_PATH = self._orig_db_db
        app_config.BACKUPS_DIR = self._orig_config_backups
        app_obsidian.BACKUPS_DIR = self._orig_obs_backups
        shutil.rmtree(self.tmp_dir, ignore_errors=True)
        assert_real_data_untouched(self._real_data_baseline)

    def _seed_course_and_lessons(self) -> tuple[str, list[str]]:
        ts = app_db.now_iso()
        cid = app_db.new_id()
        lids = [app_db.new_id(), app_db.new_id(), app_db.new_id()]
        with app_db.get_db() as conn:
            conn.execute(
                "INSERT INTO courses (id, name, obsidian_folder, description, created_at) VALUES (?, ?, ?, ?, ?)",
                (cid, "Scienza delle Costruzioni", "Scienza delle Costruzioni", "De Saint-Venant", ts),
            )
            statuses = ["completata", "in_corso", "da_fare"]
            titles = ["Sforzo normale", "Flessione deviata", "Taglio e Jourawski"]
            for i, (lid, st, title) in enumerate(zip(lids, statuses, titles), start=1):
                conn.execute(
                    """INSERT INTO lessons
                       (id, course_id, position, number_prefix, title, status, obsidian_rel_path, content_md, created_at, updated_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (lid, cid, i, f"{i:03d}", title, st, f"Scienza delle Costruzioni/{i:03d} {title}.md", f"# {title}", ts, ts),
                )
            conn.execute(
                "INSERT INTO lesson_doubts (id, lesson_id, topic, detail, source, integrated, created_at, updated_at) VALUES (?, ?, ?, ?, 'chat', 0, ?, ?)",
                (app_db.new_id(), lids[1], "Segno My in Navier", "Verificare convenzione segni", ts, ts),
            )
            conn.execute(
                "INSERT INTO exam_bank_items (id, course_id, item_type, order_index, title, prompt_md, created_at, updated_at) VALUES (?, ?, 'scritto', 0, 'Traccia L', 'Calcola...', ?, ?)",
                (app_db.new_id(), cid, ts, ts),
            )
            conn.execute(
                "INSERT INTO exam_bank_items (id, course_id, item_type, order_index, title, prompt_md, created_at, updated_at) VALUES (?, ?, 'orale', 1, 'Dimostrazione Navier', 'Dimostra...', ?, ?)",
                (app_db.new_id(), cid, ts, ts),
            )
        return cid, lids

    def test_semester_schedule_breaks_and_exceptions(self) -> None:
        cid, _ = self._seed_course_and_lessons()
        # 2027-03-01 is Monday; 2027-03-14 is Sunday (2 weeks)
        sem_res = planner_routes.api_create_semester(
            planner_routes.SemesterCreate(
                name="2° Semestre 2026/27",
                start_date="2027-03-01",
                end_date="2027-03-14",
                breaks=[planner_routes.SemesterBreakIn(label="Pausa primaverile", start_date="2027-03-08", end_date="2027-03-09")],
                is_active=True,
            )
        )
        sid = sem_res["semester"]["id"]

        # Mon 09:00-11:00 and Wed 14:00-16:00
        r_mon = planner_routes.api_create_schedule_rule(
            planner_routes.ScheduleRuleCreate(
                semester_id=sid,
                course_id=cid,
                weekday=0,
                start_time="09:00",
                end_time="11:00",
                lesson_type="lezione",
                location="Aula A1",
            )
        )["rule"]
        r_wed = planner_routes.api_create_schedule_rule(
            planner_routes.ScheduleRuleCreate(
                semester_id=sid,
                course_id=cid,
                weekday=2,
                start_time="14:00",
                end_time="16:00",
                lesson_type="esercitazione",
                location="Aula B2",
            )
        )["rule"]

        # Skip Mon 2027-03-01; Move Wed 2027-03-03 -> Thu 2027-03-04 16:00-18:00; Extra Fri 2027-03-12 10:00-12:00
        # Note: Mon 2027-03-08 falls inside break (2027-03-08..09) so it must be automatically skipped!
        planner_routes.api_create_schedule_exception(
            planner_routes.ScheduleExceptionCreate(
                semester_id=sid,
                rule_id=r_mon["id"],
                exception_date="2027-03-01",
                action="skip",
                notes="Sciopero",
            )
        )
        planner_routes.api_create_schedule_exception(
            planner_routes.ScheduleExceptionCreate(
                semester_id=sid,
                rule_id=r_wed["id"],
                course_id=cid,
                exception_date="2027-03-03",
                action="move",
                new_date="2027-03-04",
                start_time="16:00",
                end_time="18:00",
                location="Aula C3",
            )
        )
        planner_routes.api_create_schedule_exception(
            planner_routes.ScheduleExceptionCreate(
                semester_id=sid,
                course_id=cid,
                exception_date="2027-03-12",
                action="extra",
                start_time="10:00",
                end_time="12:00",
                notes="Recupero",
            )
        )

        ev = planner_routes.api_calendar_events(start="2027-03-01", end="2027-03-14")
        occ_dates = [(o["date"], o["start_time"], o["exception_action"]) for o in ev["occurrences"]]
        self.assertEqual(
            occ_dates,
            [
                ("2027-03-04", "16:00", "move"),
                ("2027-03-10", "14:00", ""),
                ("2027-03-12", "10:00", "extra"),
            ],
        )
        self.assertEqual(len(ev["skipped_occurrences"]), 2)
        self.assertEqual(len(ev["breaks"]), 1)

    def test_exams_scritto_and_orale_differentiation(self) -> None:
        cid, _ = self._seed_course_and_lessons()
        scritto = planner_routes.api_create_exam(
            planner_routes.CalendarExamCreate(
                course_id=cid,
                title="1° Appello Invernale",
                exam_type="scritto",
                exam_date="2027-02-15",
                start_time="09:00",
                end_time="12:00",
                location="Aula Magna",
                priority="alta",
            )
        )["exam"]
        orale = planner_routes.api_create_exam(
            planner_routes.CalendarExamCreate(
                course_id=cid,
                title="1° Appello Invernale",
                exam_type="orale",
                exam_date="2027-02-22",
                start_time="14:30",
                linked_exam_id=scritto["id"],
                priority="alta",
            )
        )["exam"]

        self.assertEqual(scritto["exam_type"], "scritto")
        self.assertEqual(orale["exam_type"], "orale")
        self.assertEqual(orale["linked_exam_id"], scritto["id"])

        listed = planner_routes.api_list_exams(course_id=cid)["exams"]
        self.assertEqual([e["exam_type"] for e in listed], ["scritto", "orale"])

        # Deleting scritto clears linked_exam_id on orale
        planner_routes.api_delete_exam(scritto["id"])
        listed_after = planner_routes.api_list_exams(course_id=cid)["exams"]
        self.assertEqual(len(listed_after), 1)
        self.assertIsNone(listed_after[0]["linked_exam_id"])

    def test_study_goals_daily_and_weekly_crud(self) -> None:
        cid, lids = self._seed_course_and_lessons()
        ex = planner_routes.api_create_exam(
            planner_routes.CalendarExamCreate(
                course_id=cid,
                title="1° Appello",
                exam_type="scritto",
                exam_date="2027-02-15",
            )
        )["exam"]

        g_daily = planner_routes.api_create_goal(
            planner_routes.StudyGoalCreate(
                granularity="daily",
                target_date="2027-02-03",  # Wednesday -> Monday is 2027-02-01
                estimated_minutes=120,
                course_id=cid,
                exam_id=ex["id"],
                prep_focus="scritto",
                title="2 tracce su flessione deviata",
                lesson_ids=[lids[1]],
            )
        )["goal"]
        self.assertEqual(g_daily["week_start"], "2027-02-01")
        self.assertEqual(len(g_daily["lessons"]), 1)

        g_weekly = planner_routes.api_create_goal(
            planner_routes.StudyGoalCreate(
                granularity="weekly",
                week_start="2027-02-04",  # Thursday -> normalized to Monday 2027-02-01
                course_id=cid,
                exam_id=ex["id"],
                prep_focus="orale",
                title="Ripetere dimostrazioni De Saint-Venant",
            )
        )["goal"]
        self.assertEqual(g_weekly["week_start"], "2027-02-01")
        self.assertEqual(g_weekly["target_date"], "")

        updated = planner_routes.api_update_goal(
            g_daily["id"], planner_routes.StudyGoalUpdate(status="done")
        )["goal"]
        self.assertEqual(updated["status"], "done")

        only_orale = planner_routes.api_list_goals(prep_focus="orale")["goals"]
        self.assertEqual(len(only_orale), 1)
        self.assertEqual(only_orale[0]["id"], g_weekly["id"])

    def test_context_plan_extraction_and_apply_modes(self) -> None:
        cid, lids = self._seed_course_and_lessons()
        ex_scritto = planner_routes.api_create_exam(
            planner_routes.CalendarExamCreate(
                course_id=cid, title="Appello", exam_type="scritto", exam_date="2027-02-15"
            )
        )["exam"]
        ex_orale = planner_routes.api_create_exam(
            planner_routes.CalendarExamCreate(
                course_id=cid,
                title="Appello",
                exam_type="orale",
                exam_date="2027-02-22",
                linked_exam_id=ex_scritto["id"],
            )
        )["exam"]

        with app_db.get_db() as conn:
            ctx = planner_service.build_planner_ai_context(
                conn, focus_course_ids=[cid], focus_exam_id=ex_scritto["id"], today_override=date(2027, 2, 1)
            )
        self.assertIn("Scienza delle Costruzioni", ctx)
        self.assertIn("[SCRITTO]", ctx)
        self.assertIn("[ORALE]", ctx)
        self.assertIn("Segno My in Navier", ctx)
        self.assertIn("1 tracce scritte", ctx)
        self.assertIn("1 domande orali", ctx)

        raw_ai = f"""Ecco il piano differenziato tra scritto e orale.

<teo-study-plan>
```json
{{
  "summary": "Sprint Scritto + Orale Costruzioni",
  "weekly_goals": [
    {{
      "week_start": "2027-02-01",
      "title": "Chiudere esercizi flessione e taglio",
      "course_id": "{cid}",
      "exam_id": "{ex_scritto['id']}",
      "prep_focus": "scritto",
      "estimated_minutes": 480
    }}
  ],
  "daily_goals": [
    {{
      "target_date": "2027-02-02",
      "title": "Simulazione scritta cronometrata",
      "course_id": "{cid}",
      "exam_id": "{ex_scritto['id']}",
      "prep_focus": "scritto",
      "lesson_ids": ["{lids[1]}"],
      "estimated_minutes": 120
    }},
    {{
      "target_date": "2027-02-17",
      "title": "Ripetizione orale dimostrazione Navier",
      "course_id": "{cid}",
      "exam_id": "{ex_orale['id']}",
      "prep_focus": "orale",
      "lesson_ids": ["{lids[1]}"],
      "estimated_minutes": 90
    }}
  ]
}}
```
</teo-study-plan>
"""
        clean_md, plan = planner_service.extract_proposed_plan(raw_ai)
        self.assertNotIn("<teo-study-plan>", clean_md)
        self.assertIsNotNone(plan)
        self.assertEqual(len(plan["weekly_goals"]), 1)
        self.assertEqual(len(plan["daily_goals"]), 2)

        # Create a manual goal that must survive replace_future_ai
        planner_routes.api_create_goal(
            planner_routes.StudyGoalCreate(
                granularity="daily",
                target_date="2027-02-05",
                course_id=cid,
                exam_id=ex_scritto["id"],
                prep_focus="scritto",
                title="Obiettivo manuale intoccabile",
            )
        )

        with app_db.get_db() as conn:
            res1 = planner_service.apply_proposed_plan(
                conn, plan, mode="append", today_override=date(2027, 2, 1)
            )
            self.assertEqual(res1["created_count"], 3)

            # Re-apply only the Scritto items in replace_future_ai mode:
            # replaces only the 2 prior Scritto AI todo goals, preserving both the manual goal AND the Orale goal!
            res2 = planner_service.apply_proposed_plan(
                conn,
                plan,
                mode="replace_future_ai",
                selected_weekly_indices=[0],
                selected_daily_indices=[0],
                today_override=date(2027, 2, 1),
            )
            self.assertEqual(res2["deleted_count"], 2)
            self.assertEqual(res2["created_count"], 2)

        goals_now = planner_routes.api_list_goals()["goals"]
        titles = {g["title"] for g in goals_now}
        self.assertIn("Obiettivo manuale intoccabile", titles)
        self.assertIn("Ripetizione orale dimostrazione Navier", titles)
        self.assertEqual(len(goals_now), 4)

    def test_planner_chat_sse_and_apply_plan_endpoint(self) -> None:
        cid, lids = self._seed_course_and_lessons()
        ex = planner_routes.api_create_exam(
            planner_routes.CalendarExamCreate(
                course_id=cid, title="1° Appello", exam_type="scritto", exam_date="2027-02-20"
            )
        )["exam"]
        th = planner_routes.api_create_planner_thread(
            planner_routes.PlannerThreadCreate(title="Nuovo piano di studio", focus_course_ids=[cid], focus_exam_id=ex["id"])
        )["thread"]

        fake_reply = (
            "Ti propongo questo piano operativo.\n\n"
            "<teo-study-plan>"
            + json.dumps(
                {
                    "summary": "Piano Test SSE",
                    "weekly_goals": [],
                    "daily_goals": [
                        {
                            "target_date": "2027-02-10",
                            "title": "Ripasso mirato scritto",
                            "course_id": cid,
                            "exam_id": ex["id"],
                            "prep_focus": "scritto",
                            "lesson_ids": [lids[0]],
                            "estimated_minutes": 90,
                        }
                    ],
                }
            )
            + "</teo-study-plan>"
        )

        async def _fake_stream(prompt, model="", purpose=""):
            self.assertEqual(purpose, "planner_chat")
            yield {"type": "progress", "phase": "thinking", "thinking_tokens": 120, "elapsed_seconds": 1.2}
            yield {"type": "delta", "text": fake_reply}
            yield {"type": "done", "response": fake_reply, "usage": {"total_tokens": 350}}

        async def _run():
            with patch.object(planner_routes.agy_client, "stream_prompt", side_effect=_fake_stream):
                resp = await planner_routes.api_send_planner_chat(
                    th["id"],
                    planner_routes.PlannerChatSendRequest(
                        message="Fammi il piano per lo scritto del 20 febbraio",
                        request_structured_plan=True,
                    ),
                )
                events = []
                async for chunk in resp.body_iterator:
                    raw = chunk.decode("utf-8") if isinstance(chunk, bytes) else chunk
                    for line in raw.splitlines():
                        if line.startswith("data: "):
                            events.append(json.loads(line[6:]))
                return events

        events = asyncio.run(_run())
        types = [e["type"] for e in events]
        self.assertIn("user_saved", types)
        self.assertIn("progress", types)
        self.assertIn("done", types)
        done_ev = [e for e in events if e["type"] == "done"][0]
        self.assertNotIn("<teo-study-plan>", done_ev["content"])
        self.assertIsNotNone(done_ev["proposed_plan"])

        # Apply the proposed plan via REST endpoint
        applied = planner_routes.api_apply_planner_message_plan(
            done_ev["assistant_message_id"],
            planner_routes.ApplyPlanRequest(mode="append"),
        )
        self.assertEqual(applied["created_count"], 1)

        msgs = planner_routes.api_get_planner_messages(th["id"])["messages"]
        self.assertEqual(len(msgs), 2)
        self.assertTrue(bool(msgs[1]["applied_at"]))

    def test_ics_export_and_obsidian_export_with_backup(self) -> None:
        cid, lids = self._seed_course_and_lessons()
        sem = planner_routes.api_create_semester(
            planner_routes.SemesterCreate(
                name="Semestre Primavera",
                start_date="2027-03-01",
                end_date="2027-03-07",
                breaks=[planner_routes.SemesterBreakIn(label="Festa", start_date="2027-03-03", end_date="2027-03-03")],
            )
        )["semester"]
        planner_routes.api_create_schedule_rule(
            planner_routes.ScheduleRuleCreate(
                semester_id=sem["id"], course_id=cid, weekday=0, start_time="09:00", end_time="11:00"
            )
        )
        planner_routes.api_create_schedule_rule(
            planner_routes.ScheduleRuleCreate(
                semester_id=sem["id"], course_id=cid, weekday=2, start_time="14:00", end_time="16:00"
            )
        )
        ex = planner_routes.api_create_exam(
            planner_routes.CalendarExamCreate(
                course_id=cid, title="Appello 1", exam_type="scritto", exam_date="2027-03-20", start_time="09:30"
            )
        )["exam"]
        planner_routes.api_create_goal(
            planner_routes.StudyGoalCreate(
                granularity="daily",
                target_date="2027-03-05",
                course_id=cid,
                exam_id=ex["id"],
                prep_focus="scritto",
                title="Esercizi trave",
                lesson_ids=[lids[0]],
                estimated_minutes=60,
            )
        )

        # ICS Export
        ics_resp = planner_routes.api_export_calendar_ics(include_exams=True, include_lessons=True, include_goals=True)
        ics_text = ics_resp.body.decode("utf-8")
        self.assertIn("BEGIN:VCALENDAR", ics_text)
        self.assertIn("[SCRITTO] Scienza delle Costruzioni", ics_text)
        self.assertIn("BEGIN:VALARM", ics_text)
        # Monday 2027-03-01 included; Wednesday 2027-03-03 is break so excluded!
        self.assertIn("DTSTART:20270301T090000", ics_text)
        self.assertNotIn("DTSTART:20270303T140000", ics_text)
        self.assertIn("Esercizi trave", ics_text)

        # Obsidian Export + Backup on overwrite
        obs1 = planner_routes.api_export_plan_obsidian(
            planner_routes.ExportObsidianRequest(course_id=None, include_completed=True)
        )
        self.assertFalse(obs1["updated_existing"])
        note_path = self.vault_dir / obs1["rel_path"]
        self.assertTrue(note_path.is_file())
        content = note_path.read_text(encoding="utf-8")
        self.assertIn("teo_type: study_plan", content)
        self.assertIn("- [ ] `[Scritto]` **Scienza delle Costruzioni** — Esercizi trave", content)
        self.assertIn("[[001 Sforzo normale]]", content)

        obs2 = planner_routes.api_export_plan_obsidian(
            planner_routes.ExportObsidianRequest(course_id=None, include_completed=True)
        )
        self.assertTrue(obs2["updated_existing"])
        self.assertGreaterEqual(len(list(self.backups_dir.glob("*_Piano Studio.md"))), 1)

    def test_multi_pc_sync_roundtrip_and_cascading_tombstones(self) -> None:
        cid, _ = self._seed_course_and_lessons()
        sem = planner_routes.api_create_semester(
            planner_routes.SemesterCreate(name="Sem 1", start_date="2027-03-01", end_date="2027-06-01")
        )["semester"]
        rule = planner_routes.api_create_schedule_rule(
            planner_routes.ScheduleRuleCreate(
                semester_id=sem["id"], course_id=cid, weekday=1, start_time="10:00", end_time="12:00"
            )
        )["rule"]
        exc = planner_routes.api_create_schedule_exception(
            planner_routes.ScheduleExceptionCreate(
                semester_id=sem["id"], rule_id=rule["id"], exception_date="2027-03-09", action="skip"
            )
        )["exception"]
        ex = planner_routes.api_create_exam(
            planner_routes.CalendarExamCreate(
                course_id=cid, title="Appello", exam_type="orale", exam_date="2027-06-15"
            )
        )["exam"]
        goal = planner_routes.api_create_goal(
            planner_routes.StudyGoalCreate(
                granularity="daily", target_date="2027-06-01", course_id=cid, exam_id=ex["id"], prep_focus="orale", title="Ripasso"
            )
        )["goal"]
        th = planner_routes.api_create_planner_thread(
            planner_routes.PlannerThreadCreate(title="Piano Orale", focus_course_ids=[cid], focus_exam_id=ex["id"])
        )["thread"]
        with app_db.get_db() as conn:
            ts = app_db.now_iso()
            conn.execute(
                "INSERT INTO planner_messages (id, thread_id, role, content, created_at, updated_at) VALUES (?, ?, 'user', 'Ciao coach', ?, ?)",
                (app_db.new_id(), th["id"], ts, ts),
            )
            planner_service.save_study_profile(conn, {"lecture_day_hours": 3.0, "free_day_hours": 7.0, "rest_days": [5, 6], "preferred_slot": "mattina", "notes": "Sprint"})
            dump_a = app_db.get_sync_dump_payload(conn)

        # Merge into fresh PC B DB
        db_b = self.tmp_dir / "pc_b.db"
        app_config.DB_PATH = db_b
        app_db.DB_PATH = db_b
        app_db.init_db()
        with app_db.get_db() as conn:
            app_db.merge_sync_payload(conn, dump_a)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM semesters").fetchone()[0], 1)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM schedule_rules").fetchone()[0], 1)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM schedule_exceptions").fetchone()[0], 1)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM calendar_exams").fetchone()[0], 1)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM study_goals").fetchone()[0], 1)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM planner_threads").fetchone()[0], 1)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM planner_messages").fetchone()[0], 1)
            prof_b = planner_service.get_study_profile(conn)
            self.assertEqual(prof_b["free_day_hours"], 7.0)

        # Delete semester & thread on PC A -> tombstones must delete them on PC B
        app_config.DB_PATH = self.db_path
        app_db.DB_PATH = self.db_path
        planner_routes.api_delete_semester(sem["id"])
        planner_routes.api_delete_planner_thread(th["id"])
        with app_db.get_db() as conn:
            dump_a2 = app_db.get_sync_dump_payload(conn)

        app_config.DB_PATH = db_b
        app_db.DB_PATH = db_b
        with app_db.get_db() as conn:
            app_db.merge_sync_payload(conn, dump_a2)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM semesters").fetchone()[0], 0)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM schedule_rules").fetchone()[0], 0)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM schedule_exceptions").fetchone()[0], 0)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM planner_threads").fetchone()[0], 0)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM planner_messages").fetchone()[0], 0)
            # Goal & exam still alive on PC B
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM calendar_exams WHERE id = ?", (ex["id"],)).fetchone()[0], 1)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM study_goals WHERE id = ?", (goal["id"],)).fetchone()[0], 1)
            # Re-merging old dump_a must NOT resurrect deleted semester/rules/exceptions/thread
            app_db.merge_sync_payload(conn, dump_a)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM semesters").fetchone()[0], 0)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM planner_threads").fetchone()[0], 0)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM schedule_exceptions WHERE id = ?", (exc["id"],)).fetchone()[0], 0)


if __name__ == "__main__":
    unittest.main()
