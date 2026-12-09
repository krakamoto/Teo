"""Unit tests for hybrid offline-first architecture, portable paths, and rclone fallback."""

from __future__ import annotations

import asyncio
import gzip
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

TEO_ROOT = Path(__file__).resolve().parent.parent.parent
if str(TEO_ROOT) not in sys.path:
    sys.path.insert(0, str(TEO_ROOT))

_BOOT_TMP_DIR = Path(tempfile.mkdtemp(dir="/tmp", prefix="teo_hybrid_boot_"))
os.environ.setdefault("TEO_DB_PATH", str(_BOOT_TMP_DIR / "boot.db"))

import app.config as app_config  # noqa: E402
import app.db as app_db  # noqa: E402
import app.main as app_main  # noqa: E402
import app.sync_client as sync_client  # noqa: E402
import app.sync_fallback as sync_fallback  # noqa: E402
import sync_server.main as sync_srv_main  # noqa: E402


class HybridSyncArchitectureTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp_dir = Path(tempfile.mkdtemp(dir="/tmp", prefix="teo_hybrid_"))
        self.db_path = self.tmp_dir / "test.db"
        self.uploads_dir = self.tmp_dir / "uploads"
        self.materials_dir = self.tmp_dir / "materials"
        self.uploads_dir.mkdir(parents=True, exist_ok=True)
        self.materials_dir.mkdir(parents=True, exist_ok=True)

        self._orig_config_db = app_config.DB_PATH
        self._orig_db_db = app_db.DB_PATH
        self._orig_main_uploads = app_main.UPLOADS_DIR
        app_config.DB_PATH = self.db_path
        app_db.DB_PATH = self.db_path
        app_main.UPLOADS_DIR = self.uploads_dir
        app_db.init_db()

    def tearDown(self) -> None:
        app_config.DB_PATH = self._orig_config_db
        app_db.DB_PATH = self._orig_db_db
        app_main.UPLOADS_DIR = self._orig_main_uploads
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def test_local_only_settings_not_syncable(self) -> None:
        for key in ("vault_path", "materials_path", "sync_fallback_rclone", "sync_device_id", "sync_url"):
            self.assertFalse(app_db.is_syncable_setting(key), f"{key} must not be syncable")
        self.assertTrue(app_db.is_syncable_setting("theory_model"))

    def test_extracted_md_collected_even_when_source_older_than_last_sync(self) -> None:
        with app_db.get_db() as conn:
            conn.execute(
                "INSERT INTO courses (id, name, created_at) VALUES (?, ?, ?)",
                ("c1", "Analisi", "2026-12-01T10:00:00Z"),
            )
            conn.execute(
                "INSERT INTO lessons (id, course_id, position, title, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                ("l1", "c1", 1, "Limiti", "2026-12-01T10:00:00Z", "2026-12-01T10:00:00Z"),
            )
            conn.execute(
                "INSERT INTO lesson_sources (id, lesson_id, source_type, label, path, extracted_md, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                ("s1", "l1", "pdf_upload", "appunti.pdf", "appunti.pdf", "Teorema estratto", "2026-12-01T10:00:00Z"),
            )

        changes = sync_client._collect_local_changes("2026-12-05T00:00:00Z")
        source_ids = [s["id"] for s in changes["lesson_sources"]]
        self.assertIn("s1", source_ids)

    def test_portable_source_paths_upload_and_materials(self) -> None:
        up_file = self.uploads_dir / "lesson_1234_test.pdf"
        up_file.write_bytes(b"%PDF-1.4")

        stored_up = app_main._store_source_path("pdf_upload", up_file, uploads_dir=self.uploads_dir)
        self.assertEqual(stored_up, "lesson_1234_test.pdf")
        resolved_up = app_main._resolve_source_path("pdf_upload", stored_up, uploads_dir=self.uploads_dir)
        self.assertEqual(resolved_up, up_file.resolve())

        # Legacy absolute path from another machine falls back to filename in local UPLOADS_DIR
        resolved_legacy = app_main._resolve_source_path(
            "pdf_upload",
            "/home/otheruser/Teo/data/uploads/lesson_1234_test.pdf",
            uploads_dir=self.uploads_dir,
        )
        self.assertEqual(resolved_legacy, up_file.resolve())

        # Path traversal blocked
        with self.assertRaises(ValueError):
            app_main._resolve_source_path("pdf_upload", "../../etc/passwd", uploads_dir=self.uploads_dir)

        # pdf_local inside materials_path stored relatively and resolved against local materials_root
        sub = self.materials_dir / "Fisica1"
        sub.mkdir(parents=True, exist_ok=True)
        mat_pdf = sub / "lez1.pdf"
        mat_pdf.write_bytes(b"%PDF-1.4")

        stored_mat = app_main._store_source_path("pdf_local", mat_pdf, materials_root=self.materials_dir)
        self.assertEqual(stored_mat, "Fisica1/lez1.pdf")
        resolved_mat = app_main._resolve_source_path("pdf_local", stored_mat, materials_root=self.materials_dir)
        self.assertEqual(resolved_mat, mat_pdf.resolve())

        with self.assertRaises(ValueError):
            app_main._resolve_source_path("pdf_local", "../secret.pdf", materials_root=self.materials_dir)

    def test_rclone_remote_validation(self) -> None:
        self.assertEqual(sync_fallback.validate_remote("gdrive:TeoSync/"), "gdrive:TeoSync")
        with self.assertRaises(ValueError):
            sync_fallback.validate_remote("--exec=evil:path")
        with self.assertRaises(ValueError):
            sync_fallback.validate_remote("no_colon_path")

    def test_rclone_fallback_pull_merge_and_push(self) -> None:
        with app_db.get_db() as conn:
            conn.execute(
                "INSERT INTO courses (id, name, created_at) VALUES (?, ?, ?)",
                ("c-local", "Algebra", "2026-12-01T10:00:00Z"),
            )

        peer_payload = {
            "courses": [{"id": "c-peer", "name": "Geometria", "created_at": "2026-12-02T10:00:00Z"}],
            "lessons": [],
            "lesson_sources": [],
            "chat_messages": [],
            "lesson_doubts": [],
            "quizzes": [],
            "quiz_attempts": [],
            "token_usage": [],
            "deletions": [],
            "settings": {},
            "settings_updated_at": {},
        }
        pushed_snapshots: list[dict] = []

        def fake_run(args: list[str], timeout: float) -> subprocess.CompletedProcess[str]:
            cmd = args[0]
            if cmd == "copy":
                dest_dir = Path(args[2])
                with gzip.open(dest_dir / "peer-pc.json.gz", "wt", encoding="utf-8") as gz:
                    json.dump(peer_payload, gz)
                return subprocess.CompletedProcess(["rclone", *args], 0, "", "")
            if cmd == "copyto":
                src_file = Path(args[1])
                with gzip.open(src_file, "rt", encoding="utf-8") as gz:
                    pushed_snapshots.append(json.load(gz))
                return subprocess.CompletedProcess(["rclone", *args], 0, "", "")
            return subprocess.CompletedProcess(["rclone", *args], 1, "", "unexpected")

        with mock.patch.object(sync_fallback, "is_rclone_available", return_value=True), \
             mock.patch.object(sync_fallback, "_run_rclone", side_effect=fake_run):
            res = sync_fallback.sync_via_rclone("gdrive:TeoSync", "my-laptop", direction="both")

        self.assertTrue(res["ok"])
        self.assertEqual(res["via"], "rclone_fallback")
        self.assertEqual(res["merged_peers"], 1)
        self.assertEqual(len(pushed_snapshots), 1)
        pushed_ids = {c["id"] for c in pushed_snapshots[0]["courses"]}
        self.assertEqual(pushed_ids, {"c-local", "c-peer"})

        with app_db.get_db() as conn:
            names = {r["id"]: r["name"] for r in conn.execute("SELECT id, name FROM courses").fetchall()}
        self.assertEqual(names, {"c-local": "Algebra", "c-peer": "Geometria"})

    def test_sync_now_uses_fallback_on_network_error_but_not_401(self) -> None:
        with app_db.get_db() as conn:
            app_db.set_setting(conn, "sync_enabled", "true")
            app_db.set_setting(conn, "sync_server_url", "https://teo-srv.tail1234.ts.net")
            app_db.set_setting(conn, "sync_token", "tok")
            app_db.set_setting(conn, "sync_fallback_rclone", "gdrive:TeoSync")
            app_db.set_setting(conn, "sync_device_id", "dev-1")

        with mock.patch.object(sync_client, "_pull_blocking", side_effect=OSError("unreachable")), \
             mock.patch.object(
                 sync_fallback,
                 "sync_via_rclone",
                 return_value={"ok": True, "error": None, "auth_error": False, "synced_at": "2026-12-09T20:00:00Z", "via": "rclone_fallback"},
             ) as fb_mock:
            res = asyncio.run(sync_client.sync_now("both"))
        self.assertTrue(res["ok"])
        self.assertEqual(res["via"], "rclone_fallback")
        fb_mock.assert_called_once()

        err_401 = urllib.error.HTTPError("https://teo-srv.tail1234.ts.net/sync/dump", 401, "Unauthorized", {}, None)
        with mock.patch.object(sync_client, "_pull_blocking", side_effect=err_401), \
             mock.patch.object(sync_fallback, "sync_via_rclone") as fb_mock_401:
            res_401 = asyncio.run(sync_client.sync_now("both"))
        self.assertFalse(res_401["ok"])
        self.assertTrue(res_401["auth_error"])
        fb_mock_401.assert_not_called()

    def test_tailscale_cors_regex_and_sync_server_lightweight(self) -> None:
        cors_mw = next(m for m in app_main.app.user_middleware if m.cls.__name__ == "CORSMiddleware")
        pattern = re.compile(cors_mw.kwargs["allow_origin_regex"])
        self.assertIsNotNone(pattern.match("https://teo-srv.tail1234.ts.net"))
        self.assertIsNotNone(pattern.match("http://100.100.1.2:8765"))
        self.assertIsNone(pattern.match("https://evil.example.com"))

        openapi_paths = set(sync_srv_main.app.openapi().get("paths", {}).keys())
        self.assertIn("/sync/health", openapi_paths)
        self.assertFalse(any(p.startswith("/webdav") for p in openapi_paths))


if __name__ == "__main__":
    unittest.main()
