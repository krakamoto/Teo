"""Unit tests for cascading tombstones and FK-safe sync payload merging."""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

TEO_ROOT = Path(__file__).resolve().parent.parent.parent
if str(TEO_ROOT) not in sys.path:
    sys.path.insert(0, str(TEO_ROOT))

_BOOT_TMP_DIR = Path(tempfile.mkdtemp(dir="/tmp", prefix="teo_tombstone_boot_"))
os.environ.setdefault("TEO_DB_PATH", str(_BOOT_TMP_DIR / "boot.db"))

import app.config as app_config  # noqa: E402
import app.db as app_db  # noqa: E402
import app.sync_client as sync_client  # noqa: E402


class SyncTombstoneTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp_dir = Path(tempfile.mkdtemp(dir="/tmp", prefix="teo_sync_tomb_"))
        self.db_path = self.tmp_dir / "test.db"
        self._orig_config_db = app_config.DB_PATH
        self._orig_db_db = app_db.DB_PATH
        app_config.DB_PATH = self.db_path
        app_db.DB_PATH = self.db_path
        app_db.init_db()

    def tearDown(self) -> None:
        app_config.DB_PATH = self._orig_config_db
        app_db.DB_PATH = self._orig_db_db
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def _seed_course_tree(self, conn, course_id: str = "c-1") -> dict[str, str]:
        ts = "2026-12-01T10:00:00Z"
        ids = {
            "course_id": course_id,
            "lesson_id": f"{course_id}-l1",
            "source_id": f"{course_id}-src1",
            "chat_id": f"{course_id}-chat1",
            "doubt_id": f"{course_id}-dbt1",
            "quiz_id": f"{course_id}-quiz1",
            "attempt_id": f"{course_id}-att1",
        }
        conn.execute(
            "INSERT INTO courses (id, name, created_at) VALUES (?, ?, ?)",
            (ids["course_id"], f"Course {course_id}", ts),
        )
        conn.execute(
            "INSERT INTO lessons (id, course_id, position, title, created_at, updated_at) VALUES (?, ?, 1, 'L1', ?, ?)",
            (ids["lesson_id"], ids["course_id"], ts, ts),
        )
        conn.execute(
            "INSERT INTO lesson_sources (id, lesson_id, source_type, label, path, created_at) VALUES (?, ?, 'pdf', 'S1', '/tmp/a.pdf', ?)",
            (ids["source_id"], ids["lesson_id"], ts),
        )
        conn.execute(
            "INSERT INTO chat_messages (id, lesson_id, role, content, created_at) VALUES (?, ?, 'user', 'hi', ?)",
            (ids["chat_id"], ids["lesson_id"], ts),
        )
        conn.execute(
            "INSERT INTO lesson_doubts (id, lesson_id, topic, detail, created_at) VALUES (?, ?, 'T', 'D', ?)",
            (ids["doubt_id"], ids["lesson_id"], ts),
        )
        conn.execute(
            "INSERT INTO quizzes (id, lesson_id, title, questions_json, created_at) VALUES (?, ?, 'Q1', '[]', ?)",
            (ids["quiz_id"], ids["lesson_id"], ts),
        )
        conn.execute(
            "INSERT INTO quiz_attempts (id, quiz_id, lesson_id, score, total, answers_json, created_at) VALUES (?, ?, ?, 1, 1, '[]', ?)",
            (ids["attempt_id"], ids["quiz_id"], ids["lesson_id"], ts),
        )
        return ids

    def _payload_for_course(self, course_id: str) -> dict:
        ts = "2026-12-01T11:00:00Z"
        lid = f"{course_id}-l1"
        qid = f"{course_id}-quiz1"
        return {
            "courses": [{"id": course_id, "name": f"Course {course_id}", "created_at": ts}],
            "lessons": [
                {
                    "id": lid,
                    "course_id": course_id,
                    "position": 1,
                    "title": "L1",
                    "created_at": ts,
                    "updated_at": ts,
                }
            ],
            "lesson_sources": [
                {
                    "id": f"{course_id}-src1",
                    "lesson_id": lid,
                    "source_type": "pdf",
                    "label": "S1",
                    "path": "/tmp/a.pdf",
                    "created_at": ts,
                }
            ],
            "chat_messages": [
                {
                    "id": f"{course_id}-chat1",
                    "lesson_id": lid,
                    "role": "user",
                    "content": "hi",
                    "created_at": ts,
                }
            ],
            "lesson_doubts": [
                {
                    "id": f"{course_id}-dbt1",
                    "lesson_id": lid,
                    "topic": "T",
                    "detail": "D",
                    "created_at": ts,
                }
            ],
            "quizzes": [
                {
                    "id": qid,
                    "lesson_id": lid,
                    "title": "Q1",
                    "questions_json": "[]",
                    "created_at": ts,
                }
            ],
            "quiz_attempts": [
                {
                    "id": f"{course_id}-att1",
                    "quiz_id": qid,
                    "lesson_id": lid,
                    "score": 1,
                    "total": 1,
                    "answers_json": "[]",
                    "created_at": ts,
                }
            ],
        }

    def test_record_deletion_cascade_records_all_descendants(self) -> None:
        with app_db.get_db() as conn:
            ids = self._seed_course_tree(conn, "c-del")
            app_db.record_deletion_cascade(conn, "courses", ids["course_id"], "2026-12-01T12:00:00Z")
            conn.execute("DELETE FROM courses WHERE id = ?", (ids["course_id"],))
            deleted = app_db.get_deleted_set(conn)

        expected = {
            ("courses", ids["course_id"]),
            ("lessons", ids["lesson_id"]),
            ("lesson_sources", ids["source_id"]),
            ("chat_messages", ids["chat_id"]),
            ("lesson_doubts", ids["doubt_id"]),
            ("quizzes", ids["quiz_id"]),
            ("quiz_attempts", ids["attempt_id"]),
        }
        self.assertTrue(expected.issubset(deleted))

    def test_merge_with_only_parent_course_tombstone_skips_descendants_without_fk_error(self) -> None:
        # Simulate legacy DB where only ("courses", "c-dead") tombstone exists
        with app_db.get_db() as conn:
            app_db.record_deletion(conn, "courses", "c-dead", "2026-12-01T10:30:00Z")

        payload = self._payload_for_course("c-dead")
        # Also include a valid course to confirm normal rows still merge
        live_payload = self._payload_for_course("c-live")
        combined = {k: payload[k] + live_payload[k] for k in payload}

        sync_client._apply_remote_data(combined)

        with app_db.get_db() as conn:
            courses = {r["id"] for r in conn.execute("SELECT id FROM courses").fetchall()}
            lessons = {r["id"] for r in conn.execute("SELECT id FROM lessons").fetchall()}
            attempts = {r["id"] for r in conn.execute("SELECT id FROM quiz_attempts").fetchall()}

        self.assertEqual(courses, {"c-live"})
        self.assertEqual(lessons, {"c-live-l1"})
        self.assertEqual(attempts, {"c-live-att1"})

    def test_merge_skips_orphaned_child_rows_without_integrity_error(self) -> None:
        # Incoming payload has children referencing a missing parent (no tombstone at all)
        orphan = self._payload_for_course("c-missing")
        orphan["courses"] = []
        live = self._payload_for_course("c-ok")
        combined = {k: orphan[k] + live[k] for k in orphan}

        with app_db.get_db() as conn:
            app_db.merge_sync_payload(conn, combined)
            courses = {r["id"] for r in conn.execute("SELECT id FROM courses").fetchall()}
            lessons = {r["id"] for r in conn.execute("SELECT id FROM lessons").fetchall()}
            sources = {r["id"] for r in conn.execute("SELECT id FROM lesson_sources").fetchall()}
            attempts = {r["id"] for r in conn.execute("SELECT id FROM quiz_attempts").fetchall()}

        self.assertEqual(courses, {"c-ok"})
        self.assertEqual(lessons, {"c-ok-l1"})
        self.assertEqual(sources, {"c-ok-src1"})
        self.assertEqual(attempts, {"c-ok-att1"})

    def test_apply_deletions_course_tombstone_cascades_and_records_children(self) -> None:
        with app_db.get_db() as conn:
            ids = self._seed_course_tree(conn, "c-cascade")
            app_db.apply_deletions(
                conn,
                [{"table_name": "courses", "record_id": ids["course_id"], "deleted_at": "2026-12-01T13:00:00Z"}],
            )
            deleted = app_db.get_deleted_set(conn)
            remaining_courses = conn.execute("SELECT COUNT(*) FROM courses").fetchone()[0]
            remaining_lessons = conn.execute("SELECT COUNT(*) FROM lessons").fetchone()[0]

        self.assertEqual(remaining_courses, 0)
        self.assertEqual(remaining_lessons, 0)
        self.assertIn(("courses", ids["course_id"]), deleted)
        self.assertIn(("lessons", ids["lesson_id"]), deleted)
        self.assertIn(("quiz_attempts", ids["attempt_id"]), deleted)


if __name__ == "__main__":
    unittest.main()
