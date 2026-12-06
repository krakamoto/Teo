"""Regression tests for security hardening, quota/agy diagnostics, sync, WebDAV, and worker stability."""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

TEO_ROOT = Path(__file__).resolve().parent.parent.parent
if str(TEO_ROOT) not in sys.path:
    sys.path.insert(0, str(TEO_ROOT))

_BOOT_TMP_DIR = Path(tempfile.mkdtemp(dir="/tmp", prefix="teo_sec_boot_"))
os.environ["TEO_DB_PATH"] = str(_BOOT_TMP_DIR / "boot.db")

from starlette.requests import Request  # noqa: E402

import app.agy_client as agy_client  # noqa: E402
import app.auth as auth  # noqa: E402
import app.config as app_config  # noqa: E402
import app.db as app_db  # noqa: E402
import app.main as app_main  # noqa: E402
import app.obsidian as obsidian  # noqa: E402
import app.quota as quota  # noqa: E402
import app.vision_pipeline as vision_pipeline  # noqa: E402
import app.webdav as webdav  # noqa: E402
from tests.unit.test_m1_foundation import ASGITestClient  # noqa: E402


class SecurityAndStabilityTests(unittest.TestCase):
    _ENV_KEYS = ("TEO_DB_PATH", "TEO_SYNC_TOKEN", "WEBDAV_USERNAME", "WEBDAV_PASSWORD", "APP_PASSWORD")

    def setUp(self) -> None:
        self._saved_env = {k: os.environ.get(k) for k in self._ENV_KEYS}
        self._tmp_ctx = tempfile.TemporaryDirectory(dir="/tmp", prefix="teo_sec_test_")
        self.tmp_dir = Path(self._tmp_ctx.name)
        self.db_path = self.tmp_dir / "study.db"
        self.vault_dir = self.tmp_dir / "vault"
        self.vault_dir.mkdir(parents=True, exist_ok=True)

        self._orig_paths = {
            "cfg_db": app_config.DB_PATH,
            "db_db": app_db.DB_PATH,
            "cfg_data": app_config.DATA_DIR,
            "quota_data": quota.DATA_DIR,
            "cfg_backups": app_config.BACKUPS_DIR,
            "db_backups": app_db.BACKUPS_DIR,
            "cfg_uploads": app_config.UPLOADS_DIR,
            "main_uploads": app_main.UPLOADS_DIR,
            "cfg_capture": app_config.CAPTURE_DIR,
        }

        os.environ["TEO_DB_PATH"] = str(self.db_path)
        for k in ("TEO_SYNC_TOKEN", "WEBDAV_USERNAME", "WEBDAV_PASSWORD", "APP_PASSWORD"):
            os.environ.pop(k, None)

        app_config.DB_PATH = self.db_path
        app_db.DB_PATH = self.db_path
        app_config.DATA_DIR = self.tmp_dir
        quota.DATA_DIR = self.tmp_dir
        app_config.BACKUPS_DIR = self.tmp_dir / "backups"
        app_db.BACKUPS_DIR = self.tmp_dir / "backups"
        app_config.UPLOADS_DIR = self.tmp_dir / "uploads"
        app_main.UPLOADS_DIR = self.tmp_dir / "uploads"
        app_config.CAPTURE_DIR = self.tmp_dir / "capture"

        auth.clear_sessions()
        auth.login_limiter.reset()
        auth.upload_limiter.reset()
        app_db.init_db()
        with app_db.get_db() as conn:
            app_db.set_setting(conn, "vault_path", str(self.vault_dir))
        self.client = ASGITestClient(app_main.app)

    def tearDown(self) -> None:
        auth.clear_sessions()
        auth.login_limiter.reset()
        auth.upload_limiter.reset()

        app_config.DB_PATH = self._orig_paths["cfg_db"]
        app_db.DB_PATH = self._orig_paths["db_db"]
        app_config.DATA_DIR = self._orig_paths["cfg_data"]
        quota.DATA_DIR = self._orig_paths["quota_data"]
        app_config.BACKUPS_DIR = self._orig_paths["cfg_backups"]
        app_db.BACKUPS_DIR = self._orig_paths["db_backups"]
        app_config.UPLOADS_DIR = self._orig_paths["cfg_uploads"]
        app_main.UPLOADS_DIR = self._orig_paths["main_uploads"]
        app_config.CAPTURE_DIR = self._orig_paths["cfg_capture"]

        for k, v in self._saved_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self._tmp_ctx.cleanup()

    def test_sync_routes_fail_closed_when_token_unset(self) -> None:
        os.environ.pop("TEO_SYNC_TOKEN", None)
        with mock.patch.object(app_config, "TEO_SYNC_TOKEN", ""):
            res = self.client.get("/sync/health", client=("192.168.1.90", 51000))
            self.assertEqual(res.status_code, 503)
            self.assertIn("TEO_SYNC_TOKEN", res.json()["detail"])

        os.environ["TEO_SYNC_TOKEN"] = "tok-valid"
        ok = self.client.get("/sync/health", client=("192.168.1.90", 51000), headers={"X-Teo-Token": "tok-valid"})
        self.assertEqual(ok.status_code, 200)

    def test_settings_masks_sync_token_and_preserves_on_empty_put(self) -> None:
        with app_db.get_db() as conn:
            app_db.set_setting(conn, "sync_token", "super-secret-token-123")

        res = self.client.get("/api/settings")
        self.assertEqual(res.status_code, 200)
        s = res.json()["settings"]
        self.assertEqual(s["sync_token"], "")
        self.assertTrue(s["sync_token_set"])
        self.assertEqual(s["sync_token_hint"], "supe***")

        # Empty/masked PUT must not wipe the real token
        upd = self.client.put("/api/settings", json_body={"sync_server_url": "http://192.168.1.50:8765", "sync_token": ""})
        self.assertEqual(upd.status_code, 200)
        with app_db.get_db() as conn:
            self.assertEqual(app_db.get_setting(conn, "sync_token"), "super-secret-token-123")

    def test_cors_restricts_external_origins_and_allows_localhost(self) -> None:
        ok = self.client.options(
            "/api/settings",
            headers={"Origin": "http://127.0.0.1:8765", "Access-Control-Request-Method": "GET"},
        )
        self.assertEqual(ok.headers.get("access-control-allow-origin"), "http://127.0.0.1:8765")

        blocked = self.client.options(
            "/api/settings",
            headers={"Origin": "https://evil.example", "Access-Control-Request-Method": "GET"},
        )
        self.assertNotIn("access-control-allow-origin", blocked.headers)

    def test_webdav_non_ascii_password_supported(self) -> None:
        import base64

        os.environ["WEBDAV_USERNAME"] = "teo"
        os.environ["WEBDAV_PASSWORD"] = "pàsswörd€"
        raw = base64.b64encode("teo:pàsswörd€".encode("utf-8")).decode("ascii")
        scope = {
            "type": "http",
            "method": "PROPFIND",
            "path": "/webdav",
            "headers": [(b"authorization", f"Basic {raw}".encode("ascii"))],
            "client": ("127.0.0.1", 12345),
            "query_string": b"",
        }
        req = Request(scope)
        self.assertIsNone(webdav._require_basic_auth(req))

    def test_obsidian_rejects_html_attachment_and_writes_atomically(self) -> None:
        md = '<teo-file name="danger.html"><h1>XSS</h1></teo-file>'
        cleaned, saved = obsidian.extract_and_save_vault_attachments(
            self.vault_dir, "Corso", "Corso", md
        )
        self.assertEqual(len(saved), 1)
        self.assertTrue(saved[0].endswith("danger.txt"))
        self.assertIn("[[danger.txt]]", cleaned)

        # Rapid backups don't collide
        note = self.vault_dir / "Corso" / "001 Test.md"
        b1 = obsidian.backup_vault_file(self.vault_dir, self.vault_dir / saved[0])
        b2 = obsidian.backup_vault_file(self.vault_dir, self.vault_dir / saved[0])
        self.assertNotEqual(b1, b2)
        self.assertTrue(b1.is_file() and b2.is_file())
        self.assertFalse(note.exists())

    def test_upload_source_pdf_enforces_max_upload_mb(self) -> None:
        with app_db.get_db() as conn:
            conn.execute("INSERT INTO courses (id, name, created_at) VALUES ('c1', 'Fisica', '2026-12-01T00:00:00Z')")
            conn.execute(
                "INSERT INTO lessons (id, course_id, position, title, created_at, updated_at) "
                "VALUES ('l1', 'c1', 1, 'Moto', '2026-12-01T00:00:00Z', '2026-12-01T00:00:00Z')"
            )

        class FakeUpload:
            filename = "huge.pdf"

            def __init__(self, payload: bytes) -> None:
                self._payload = payload
                self._offset = 0

            async def read(self, size: int = -1) -> bytes:
                if self._offset >= len(self._payload):
                    return b""
                chunk = self._payload[self._offset :] if size < 0 else self._payload[self._offset : self._offset + size]
                self._offset += len(chunk)
                return chunk

        with mock.patch.object(app_main, "MAX_UPLOAD_MB", 1):
            oversize = FakeUpload(b"x" * (1024 * 1024 + 10))
            with self.assertRaises(app_main.HTTPException) as ctx:
                asyncio.run(app_main.api_upload_source_pdf("l1", file=oversize))
            self.assertEqual(ctx.exception.status_code, 413)

    def test_quota_detects_auth_error_and_preserves_cache_file(self) -> None:
        cache_file = self.tmp_dir / "quota_statusline.json"
        cached_payload = {"quota": {"gemini-5h": {"remaining_fraction": 0.9}}, "plan_tier": "Google AI Pro"}
        cache_file.write_text(json.dumps(cached_payload), encoding="utf-8")

        r_fd, w_fd = os.pipe()
        os.write(w_fd, b"\x1b[31mError: Please sign in to view available models.\x1b[0m\n")
        os.close(w_fd)

        with mock.patch("app.quota.pty.fork", return_value=(99999, r_fd)), \
             mock.patch("app.quota.os.killpg"), \
             mock.patch("app.quota.os.waitpid", return_value=(99999, 0)), \
             mock.patch("app.quota.os.write", return_value=1):
            with self.assertRaises(RuntimeError) as ctx:
                quota._capture_statusline_blocking(timeout=5.0)
            self.assertIn("non autenticata", str(ctx.exception).lower())

        # Pre-existing valid quota_statusline.json must still exist intact
        self.assertTrue(cache_file.is_file())
        self.assertEqual(json.loads(cache_file.read_text(encoding="utf-8")), cached_payload)

    def test_agy_list_models_terminates_process_on_timeout(self) -> None:
        class HangModelsProc:
            returncode = None
            terminated = False
            killed = False

            async def communicate(self):
                await asyncio.sleep(5)
                return b"", b""

            def terminate(self):
                self.terminated = True
                self.returncode = -15

            def kill(self):
                self.killed = True
                self.returncode = -9

            async def wait(self):
                return self.returncode

        proc = HangModelsProc()

        async def fake_exec(*args, **kwargs):
            return proc

        async def fake_wait_for(coro, timeout=None):
            if hasattr(coro, "close"):
                coro.close()
            raise asyncio.TimeoutError()

        agy_client._MODELS_CACHE.update(ts=0.0, models=[])
        with mock.patch("asyncio.create_subprocess_exec", side_effect=fake_exec), \
             mock.patch("asyncio.wait_for", side_effect=fake_wait_for):
            models = asyncio.run(agy_client.list_models(force=True))

        self.assertEqual(models, agy_client.FALLBACK_MODELS)
        self.assertTrue(proc.terminated or proc.killed)

    def test_capture_worker_recovers_processing_and_save_is_idempotent(self) -> None:
        with app_db.get_db() as conn:
            conn.execute(
                "INSERT INTO capture_jobs (id, status, saved_lesson_ids_json, vault_paths_json, created_at, updated_at) "
                "VALUES ('j-proc', 'processing', '[]', '[]', '2026-12-01T00:00:00Z', '2026-12-01T00:00:00Z')"
            )
            conn.execute(
                "INSERT INTO capture_jobs (id, status, course_id, saved_lesson_ids_json, vault_paths_json, created_at, updated_at) "
                "VALUES ('j-saved', 'saved', 'c1', '[\"l1\"]', '[\"Corso/001.md\"]', '2026-12-01T00:00:00Z', '2026-12-01T00:00:00Z')"
            )

        worker = vision_pipeline.CaptureWorker()
        worker._recover_stale_processing_jobs()
        with app_db.get_db() as conn:
            row = conn.execute("SELECT status FROM capture_jobs WHERE id = 'j-proc'").fetchone()
            self.assertEqual(row["status"], "uploaded")

        res = vision_pipeline.save_capture_job_to_vault("j-saved")
        self.assertTrue(res["ok"])
        self.assertTrue(res["already_saved"])
        self.assertEqual(res["saved_lesson_ids"], ["l1"])


def tearDownModule() -> None:
    shutil.rmtree(_BOOT_TMP_DIR, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
