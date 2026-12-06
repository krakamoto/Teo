"""Unit tests for Milestone M1 (Unified Server Foundation, Auth, Sync, DB & Config)."""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import threading
import unittest
from dataclasses import dataclass
from pathlib import Path
from unittest import mock

# Ensure Teo root is on sys.path and set TEO_DB_PATH to a safe /tmp path before importing app.*
TEO_ROOT = Path(__file__).resolve().parent.parent.parent
if str(TEO_ROOT) not in sys.path:
    sys.path.insert(0, str(TEO_ROOT))

_BOOT_TMP_DIR = Path(tempfile.mkdtemp(dir="/tmp", prefix="teo_m1_boot_"))
os.environ["TEO_DB_PATH"] = str(_BOOT_TMP_DIR / "boot.db")

from fastapi import Request, Response  # noqa: E402
from fastapi.exceptions import HTTPException  # noqa: E402

import app.agy_client as agy_client  # noqa: E402
import app.auth as auth  # noqa: E402
import app.config as app_config  # noqa: E402
import app.db as app_db  # noqa: E402
import app.main as app_main  # noqa: E402
import app.sync_client as sync_client  # noqa: E402
import app.sync_routes as sync_routes  # noqa: E402
import sync_server.main as sync_server_main  # noqa: E402


@dataclass
class ASGIResponse:
    status_code: int
    headers: dict[str, str]
    raw_headers: list[tuple[str, str]]
    body: bytes

    @property
    def text(self) -> str:
        return self.body.decode("utf-8", errors="replace")

    def json(self):
        return json.loads(self.body.decode("utf-8"))

    def get_set_cookies(self) -> list[str]:
        return [v for k, v in self.raw_headers if k.lower() == "set-cookie"]


class ASGITestClient:
    """Minimal pure-ASGI test client (no httpx/TestClient dependency)."""

    def __init__(self, asgi_app) -> None:
        self.app = asgi_app
        self.cookies: dict[str, str] = {}

    def request(
        self,
        method: str,
        path: str,
        *,
        client: tuple[str, int] = ("127.0.0.1", 12345),
        headers: dict[str, str] | None = None,
        json_body: dict | list | None = None,
        use_cookies: bool = True,
    ) -> ASGIResponse:
        return asyncio.run(
            self._request_async(
                method,
                path,
                client=client,
                headers=headers,
                json_body=json_body,
                use_cookies=use_cookies,
            )
        )

    def get(self, path: str, **kwargs) -> ASGIResponse:
        return self.request("GET", path, **kwargs)

    def post(self, path: str, **kwargs) -> ASGIResponse:
        return self.request("POST", path, **kwargs)

    def put(self, path: str, **kwargs) -> ASGIResponse:
        return self.request("PUT", path, **kwargs)

    def delete(self, path: str, **kwargs) -> ASGIResponse:
        return self.request("DELETE", path, **kwargs)

    def options(self, path: str, **kwargs) -> ASGIResponse:
        return self.request("OPTIONS", path, **kwargs)

    async def _request_async(
        self,
        method: str,
        path: str,
        *,
        client: tuple[str, int],
        headers: dict[str, str] | None,
        json_body: dict | list | None,
        use_cookies: bool,
    ) -> ASGIResponse:
        if "?" in path:
            raw_path, query_str = path.split("?", 1)
        else:
            raw_path, query_str = path, ""

        req_headers: list[tuple[bytes, bytes]] = []
        hdrs = dict(headers or {})
        body_bytes = b""
        if json_body is not None:
            body_bytes = json.dumps(json_body).encode("utf-8")
            if not any(k.lower() == "content-type" for k in hdrs):
                hdrs["content-type"] = "application/json"
            hdrs.setdefault("content-length", str(len(body_bytes)))

        if use_cookies and self.cookies and not any(k.lower() == "cookie" for k in hdrs):
            hdrs["cookie"] = "; ".join(f"{k}={v}" for k, v in self.cookies.items())

        for k, v in hdrs.items():
            req_headers.append((k.lower().encode("latin-1"), str(v).encode("latin-1")))

        scope = {
            "type": "http",
            "asgi": {"version": "3.0", "spec_version": "2.3"},
            "http_version": "1.1",
            "method": method.upper(),
            "scheme": "http",
            "path": raw_path,
            "raw_path": raw_path.encode("latin-1"),
            "query_string": query_str.encode("latin-1"),
            "headers": req_headers,
            "client": client,
            "server": ("testserver", 80),
        }

        sent_body = False
        status_code = 500
        raw_resp_headers: list[tuple[str, str]] = []
        chunks: list[bytes] = []

        async def receive():
            nonlocal sent_body
            if not sent_body:
                sent_body = True
                return {"type": "http.request", "body": body_bytes, "more_body": False}
            return {"type": "http.disconnect"}

        async def send(message):
            nonlocal status_code, raw_resp_headers
            if message["type"] == "http.response.start":
                status_code = int(message["status"])
                raw_resp_headers = [
                    (k.decode("latin-1"), v.decode("latin-1"))
                    for k, v in message.get("headers") or ()
                ]
            elif message["type"] == "http.response.body":
                chunks.append(message.get("body") or b"")

        await self.app(scope, receive, send)

        headers_map: dict[str, str] = {}
        for k, v in raw_resp_headers:
            headers_map[k.lower()] = v
            if k.lower() == "set-cookie" and use_cookies:
                first_part = v.split(";", 1)[0].strip()
                if "=" in first_part:
                    ck, cv = first_part.split("=", 1)
                    if "max-age=0" in v.lower() or not cv:
                        self.cookies.pop(ck.strip(), None)
                    else:
                        self.cookies[ck.strip()] = cv.strip()

        return ASGIResponse(
            status_code=status_code,
            headers=headers_map,
            raw_headers=raw_resp_headers,
            body=b"".join(chunks),
        )


class M1FoundationTests(unittest.TestCase):
    _ENV_KEYS = (
        "TEO_DB_PATH",
        "APP_PASSWORD",
        "COOKIE_SECURE",
        "TRUST_PROXY",
        "TEO_SYNC_TOKEN",
        "WEBDAV_ENABLED",
        "WEBDAV_PATH",
    )

    def setUp(self) -> None:
        self._saved_env = {k: os.environ.get(k) for k in self._ENV_KEYS}
        self._tmp_ctx = tempfile.TemporaryDirectory(dir="/tmp", prefix="teo_m1_test_")
        self.tmp_dir = Path(self._tmp_ctx.name)
        self.db_path = self.tmp_dir / "study.db"

        self._orig_paths = {
            "cfg_db": app_config.DB_PATH,
            "db_db": app_db.DB_PATH,
            "cfg_data": app_config.DATA_DIR,
            "cfg_backups": app_config.BACKUPS_DIR,
            "db_backups": app_db.BACKUPS_DIR,
            "cfg_uploads": app_config.UPLOADS_DIR,
            "cfg_capture": app_config.CAPTURE_DIR,
        }

        os.environ["TEO_DB_PATH"] = str(self.db_path)
        for k in ("APP_PASSWORD", "COOKIE_SECURE", "TRUST_PROXY", "TEO_SYNC_TOKEN", "WEBDAV_ENABLED", "WEBDAV_PATH"):
            os.environ.pop(k, None)

        app_config.DB_PATH = self.db_path
        app_db.DB_PATH = self.db_path
        app_config.DATA_DIR = self.tmp_dir
        app_config.BACKUPS_DIR = self.tmp_dir / "backups"
        app_db.BACKUPS_DIR = self.tmp_dir / "backups"
        app_config.UPLOADS_DIR = self.tmp_dir / "uploads"
        app_config.CAPTURE_DIR = self.tmp_dir / "capture"

        auth.clear_sessions()
        auth.login_limiter.reset()
        auth.upload_limiter.reset()

        app_db.init_db()
        self.client = ASGITestClient(app_main.app)

    def tearDown(self) -> None:
        auth.clear_sessions()
        auth.login_limiter.reset()
        auth.upload_limiter.reset()

        app_config.DB_PATH = self._orig_paths["cfg_db"]
        app_db.DB_PATH = self._orig_paths["db_db"]
        app_config.DATA_DIR = self._orig_paths["cfg_data"]
        app_config.BACKUPS_DIR = self._orig_paths["cfg_backups"]
        app_db.BACKUPS_DIR = self._orig_paths["db_backups"]
        app_config.UPLOADS_DIR = self._orig_paths["cfg_uploads"]
        app_config.CAPTURE_DIR = self._orig_paths["cfg_capture"]

        for k, v in self._saved_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

        self._tmp_ctx.cleanup()

    # ------------------------------------------------------------------
    # 1. Config & Model Defaults
    # ------------------------------------------------------------------

    def test_config_defaults_and_dynamic_webdav_helpers(self) -> None:
        self.assertEqual(app_config.DEFAULT_THEORY_MODEL, "gemini-4-neon-medium")
        self.assertEqual(app_config.DEFAULT_FAST_MODEL, "gemini-4-hydrogen-medium")
        self.assertEqual(app_config.DEFAULT_VISION_MODEL, "gemini-4-carbon-medium")
        self.assertEqual(app_config.TEO_HOST, "127.0.0.1")
        self.assertEqual(app_config.TEO_PORT, 8765)
        self.assertEqual(app_config.PDF_MAX_PAGES_PER_FILE, 60)
        self.assertEqual(app_config.PDF_PAGES_PER_ANALYSIS, 6)
        self.assertEqual(app_config.AI_MAX_IMAGES_PER_JOB, 50)

        app_config.ensure_dirs()
        self.assertTrue(app_config.CAPTURE_DIR.is_dir())

        self.assertFalse(app_config.is_webdav_enabled())
        self.assertEqual(app_config.get_webdav_path(), "/webdav")
        os.environ["WEBDAV_ENABLED"] = "true"
        os.environ["WEBDAV_PATH"] = "dav/"
        self.assertTrue(app_config.is_webdav_enabled())
        self.assertEqual(app_config.get_webdav_path(), "/dav")

    # ------------------------------------------------------------------
    # 2. DB Schema, Migrations & LWW
    # ------------------------------------------------------------------

    def test_db_schema_capture_jobs_and_settings_seeded(self) -> None:
        with app_db.get_db() as conn:
            tables = {
                r["name"]
                for r in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                ).fetchall()
            }
            self.assertIn("capture_jobs", tables)
            indexes = {
                r["name"]
                for r in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='index'"
                ).fetchall()
            }
            self.assertIn("idx_capture_jobs_status", indexes)
            self.assertIn("idx_capture_jobs_course", indexes)
            self.assertIn("idx_capture_jobs_created", indexes)

            ls_cols = {
                r["name"]
                for r in conn.execute("PRAGMA table_info(lesson_sources)").fetchall()
            }
            self.assertIn("extracted_md", ls_cols)

            row_vm = conn.execute(
                "SELECT value, updated_at FROM settings WHERE key='vision_model'"
            ).fetchone()
            row_as = conn.execute(
                "SELECT value, updated_at FROM settings WHERE key='auto_save_capture'"
            ).fetchone()
            self.assertEqual(row_vm["value"], "gemini-4-carbon-medium")
            self.assertEqual(row_vm["updated_at"], "")
            self.assertEqual(row_as["value"], "false")
            self.assertEqual(row_as["updated_at"], "")

            self.assertNotIn("capture_jobs", app_db.DELETABLE_TABLES)
            with self.assertRaises(ValueError):
                app_db.record_deletion(conn, "capture_jobs", "job-1")

    def test_legacy_db_migration_adds_extracted_md_and_upgrades_unedited_fast_model(self) -> None:
        legacy_db = self.tmp_dir / "legacy.db"
        conn = sqlite3.connect(legacy_db)
        conn.executescript(
            """
            CREATE TABLE settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL,
                updated_at TEXT NOT NULL DEFAULT ''
            );
            CREATE TABLE courses (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                obsidian_folder TEXT DEFAULT '',
                description TEXT DEFAULT '',
                created_at TEXT NOT NULL
            );
            CREATE TABLE lessons (
                id TEXT PRIMARY KEY,
                course_id TEXT NOT NULL,
                position INTEGER NOT NULL,
                number_prefix TEXT DEFAULT '',
                title TEXT NOT NULL,
                status TEXT DEFAULT 'da_fare',
                obsidian_rel_path TEXT DEFAULT '',
                content_md TEXT DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE lesson_sources (
                id TEXT PRIMARY KEY,
                lesson_id TEXT NOT NULL,
                source_type TEXT NOT NULL,
                label TEXT NOT NULL,
                path TEXT NOT NULL,
                page_start INTEGER,
                page_end INTEGER,
                created_at TEXT NOT NULL
            );
            INSERT INTO settings (key, value, updated_at) VALUES
                ('fast_model', 'gemini-3.8-flash-medium', ''),
                ('quiz_model', 'gemini-3.8-flash-low', '2026-01-01T00:00:00Z');
            """
        )
        conn.commit()
        conn.close()

        app_config.DB_PATH = legacy_db
        app_db.DB_PATH = legacy_db
        app_db.init_db()

        with app_db.get_db() as c2:
            cols = {
                r["name"]: r["dflt_value"]
                for r in c2.execute("PRAGMA table_info(lesson_sources)").fetchall()
            }
            self.assertIn("extracted_md", cols)
            self.assertEqual(app_db.get_setting(c2, "fast_model"), "gemini-4-hydrogen-medium")
            # User-edited setting (non-empty updated_at) must not be overwritten
            self.assertEqual(app_db.get_setting(c2, "quiz_model"), "gemini-3.8-flash-low")

    def test_legacy_integer_id_db_without_updated_at_migrates_cleanly(self) -> None:
        legacy_int_db = self.tmp_dir / "legacy_int.db"
        conn = sqlite3.connect(legacy_int_db)
        conn.executescript(
            """
            CREATE TABLE settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );
            CREATE TABLE courses (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                obsidian_folder TEXT DEFAULT '',
                description TEXT DEFAULT '',
                created_at TEXT NOT NULL
            );
            CREATE TABLE lessons (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                course_id INTEGER NOT NULL,
                position INTEGER NOT NULL,
                number_prefix TEXT DEFAULT '',
                title TEXT NOT NULL,
                status TEXT DEFAULT 'da_fare',
                obsidian_rel_path TEXT DEFAULT '',
                content_md TEXT DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE lesson_sources (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                lesson_id INTEGER NOT NULL,
                source_type TEXT NOT NULL,
                label TEXT NOT NULL,
                path TEXT NOT NULL,
                page_start INTEGER,
                page_end INTEGER,
                created_at TEXT NOT NULL
            );
            INSERT INTO settings (key, value) VALUES ('fast_model', 'gemini-3.8-flash-medium');
            INSERT INTO courses (id, name, obsidian_folder, description, created_at)
                VALUES (1, 'Fisica I', 'Fisica I', 'Meccanica', '2025-01-01T00:00:00Z');
            INSERT INTO lessons (id, course_id, position, number_prefix, title, status,
                obsidian_rel_path, content_md, created_at, updated_at)
                VALUES (1, 1, 1, '01', 'Cinematica', 'da_fare', '', '', '2025-01-01T00:00:00Z', '2025-01-01T00:00:00Z');
            INSERT INTO lesson_sources (id, lesson_id, source_type, label, path, page_start, page_end, created_at)
                VALUES (1, 1, 'pdf_local', 'Dispensa', '/tmp/disp.pdf', 1, 5, '2025-01-01T00:00:00Z');
            """
        )
        conn.commit()
        conn.close()

        app_config.DB_PATH = legacy_int_db
        app_db.DB_PATH = legacy_int_db
        app_db.init_db()

        with app_db.get_db() as c2:
            settings_cols = {r["name"] for r in c2.execute("PRAGMA table_info(settings)").fetchall()}
            courses_cols = {r["name"] for r in c2.execute("PRAGMA table_info(courses)").fetchall()}
            sources_cols = {r["name"] for r in c2.execute("PRAGMA table_info(lesson_sources)").fetchall()}
            self.assertIn("updated_at", settings_cols)
            self.assertIn("notation_md", courses_cols)
            self.assertIn("extracted_md", sources_cols)

            course = c2.execute("SELECT id, name, notation_md FROM courses").fetchone()
            self.assertIsNotNone(course)
            self.assertNotEqual(str(course["id"]), "1")
            self.assertEqual(course["name"], "Fisica I")
            self.assertEqual(course["notation_md"], "")

            lesson = c2.execute("SELECT id, course_id, title FROM lessons").fetchone()
            self.assertEqual(lesson["course_id"], course["id"])
            self.assertEqual(lesson["title"], "Cinematica")

            src = c2.execute("SELECT lesson_id, extracted_md FROM lesson_sources").fetchone()
            self.assertEqual(src["lesson_id"], lesson["id"])
            self.assertEqual(src["extracted_md"], "")

            self.assertEqual(app_db.get_setting(c2, "sync_last_at"), "2000-01-01T00:00:00Z")
            self.assertEqual(app_db.get_setting(c2, "fast_model"), "gemini-4-hydrogen-medium")
            self.assertEqual(app_db.get_setting(c2, "vision_model"), "gemini-4-carbon-medium")
            self.assertEqual(app_db.get_setting(c2, "auto_save_capture"), "false")

    def test_syncable_settings_and_lww(self) -> None:
        self.assertTrue(app_db.is_syncable_setting("vision_model"))
        self.assertTrue(app_db.is_syncable_setting("auto_save_capture"))
        self.assertFalse(app_db.is_syncable_setting("vault_path"))
        self.assertFalse(app_db.is_syncable_setting("sync_token"))

        with app_db.get_db() as conn:
            # Seeded empty updated_at is overwritten by timestamped remote value
            self.assertTrue(
                app_db.set_setting_lww(conn, "vision_model", "gemini-4-carbon-high", "2026-05-01T10:00:00Z")
            )
            self.assertEqual(app_db.get_setting(conn, "vision_model"), "gemini-4-carbon-high")
            # Older timestamp is ignored
            self.assertFalse(
                app_db.set_setting_lww(conn, "vision_model", "gemini-4-carbon-medium", "2026-04-01T10:00:00Z")
            )
            self.assertEqual(app_db.get_setting(conn, "vision_model"), "gemini-4-carbon-high")
            # Newer timestamp wins
            self.assertTrue(
                app_db.set_setting_lww(conn, "vision_model", "gemini-4-neon-medium", "2026-06-01T10:00:00Z")
            )
            self.assertEqual(app_db.get_setting(conn, "vision_model"), "gemini-4-neon-medium")

    # ------------------------------------------------------------------
    # 3. Auth, Localhost Bypass, Rate Limiting & Security Headers
    # ------------------------------------------------------------------

    def test_auth_disabled_when_no_app_password(self) -> None:
        os.environ["APP_PASSWORD"] = ""
        res = self.client.get("/api/settings", client=("192.168.1.50", 50000))
        self.assertEqual(res.status_code, 200)

        st = self.client.get("/api/auth/status", client=("192.168.1.50", 50000))
        self.assertEqual(st.status_code, 200)
        data = st.json()
        self.assertFalse(data["password_required"])
        self.assertFalse(data["passwordRequired"])
        self.assertTrue(data["authenticated"])
        self.assertFalse(data["is_localhost"])
        self.assertFalse(data["isLocalhost"])

    def test_auth_localhost_bypass_and_trust_proxy(self) -> None:
        os.environ["APP_PASSWORD"] = "segreto123"
        for host in ("127.0.0.1", "::1", "::ffff:127.0.0.1"):
            res = self.client.get("/api/settings", client=(host, 12345))
            self.assertEqual(res.status_code, 200, f"Expected localhost bypass for {host}")
            st = self.client.get("/api/auth/status", client=(host, 12345)).json()
            self.assertTrue(st["is_localhost"])
            self.assertTrue(st["isLocalhost"])
            self.assertTrue(st["authenticated"])

        os.environ["TRUST_PROXY"] = "true"
        res_proxy = self.client.get("/api/settings", client=("127.0.0.1", 12345))
        self.assertEqual(res_proxy.status_code, 401)
        st_proxy = self.client.get("/api/auth/status", client=("127.0.0.1", 12345)).json()
        self.assertFalse(st_proxy["is_localhost"])
        self.assertFalse(st_proxy["authenticated"])

    def test_auth_remote_protection_exemptions_login_logout_cookies(self) -> None:
        os.environ["APP_PASSWORD"] = "segreto123"
        remote = ("192.168.1.50", 54321)

        # Protected endpoints require auth remotely (including /api/sync/*)
        for path in ("/api/settings", "/api/courses", "/api/sync/status", "/api/sync/check"):
            r = self.client.get(path, client=remote, headers={"Origin": "http://192.168.1.50:8765"})
            self.assertEqual(r.status_code, 401, f"Expected 401 on {path}")
            body = r.json()
            self.assertEqual(body["detail"], body["error"])
            self.assertIn("Autenticazione", body["detail"])
            # Security & CORS headers applied even on 401 for allowed LAN origin
            self.assertEqual(r.headers.get("x-content-type-options"), "nosniff")
            self.assertEqual(r.headers.get("x-frame-options"), "DENY")
            self.assertEqual(r.headers.get("referrer-policy"), "no-referrer")
            self.assertIn("content-security-policy", r.headers)
            self.assertEqual(r.headers.get("access-control-allow-origin"), "http://192.168.1.50:8765")

        r_ext = self.client.get("/api/settings", client=remote, headers={"Origin": "http://example.local"})
        self.assertEqual(r_ext.status_code, 401)
        self.assertNotIn("access-control-allow-origin", r_ext.headers)

        r_now = self.client.post("/api/sync/now", client=remote)
        self.assertEqual(r_now.status_code, 401)

        # Exempt routes
        for path in ("/", "/static/app.js", "/api/health", "/api/auth/status"):
            r = self.client.get(path, client=remote)
            self.assertEqual(r.status_code, 200, f"Expected 200 on exempt path {path}")
            self.assertEqual(r.headers.get("x-content-type-options"), "nosniff")

        # OPTIONS preflight passes for LAN origin
        r_opt = self.client.options(
            "/api/settings",
            client=remote,
            headers={"Origin": "http://192.168.1.50:8765", "Access-Control-Request-Method": "GET"},
        )
        self.assertEqual(r_opt.status_code, 200)

        # Wrong password -> 401 Italian
        bad = self.client.post("/api/login", client=remote, json_body={"password": "wrong"})
        self.assertEqual(bad.status_code, 401)
        self.assertIn("non corretta", bad.json()["error"].lower())

        # Correct password -> sets HttpOnly SameSite=Lax cookie (no Secure by default)
        ok = self.client.post("/api/login", client=remote, json_body={"password": "segreto123"})
        self.assertEqual(ok.status_code, 200)
        set_cookies = ok.get_set_cookies()
        self.assertEqual(len(set_cookies), 1)
        sc_lower = set_cookies[0].lower()
        self.assertIn("teo_session=", sc_lower)
        self.assertIn("httponly", sc_lower)
        self.assertIn("samesite=lax", sc_lower)
        self.assertNotIn("; secure", sc_lower)

        # Authenticated access works with cookie
        self.assertEqual(self.client.get("/api/settings", client=remote).status_code, 200)

        # COOKIE_SECURE=true sets Secure flag
        os.environ["COOKIE_SECURE"] = "true"
        ok_sec = self.client.post("/api/login", client=remote, json_body={"password": "segreto123"})
        self.assertIn("; secure", ok_sec.get_set_cookies()[0].lower())

        # Logout clears cookie (preserving Secure when COOKIE_SECURE=true) and invalidates session
        out = self.client.post("/api/logout", client=remote)
        self.assertEqual(out.status_code, 200)
        self.assertIn("; secure", out.get_set_cookies()[0].lower())
        self.assertEqual(self.client.get("/api/settings", client=remote).status_code, 401)

    def test_auth_dot_segment_traversal_blocked_with_csp(self) -> None:
        os.environ["APP_PASSWORD"] = "segreto123"
        remote = ("192.168.1.50", 54322)

        for traversal_path in (
            "/sync/../api/settings",
            "/static/../api/settings",
            "/webdav/../api/settings",
            "//sync/../api/settings",
            "//api/settings",
        ):
            self.assertFalse(
                auth.is_exempt_path(traversal_path),
                f"Path {traversal_path} must not be treated as exempt",
            )
            r = self.client.get(traversal_path, client=remote)
            self.assertEqual(r.status_code, 401, f"Expected 401 on {traversal_path}, got {r.status_code}")
            self.assertIn(
                "content-security-policy",
                r.headers,
                f"Expected Content-Security-Policy on {traversal_path}",
            )

        self.assertTrue(auth.is_exempt_path("/sync/./health"))
        self.assertTrue(auth.is_exempt_path(""))

    def test_session_and_rate_limiter_thread_safety(self) -> None:
        errors: list[Exception] = []
        limiter = auth.RateLimiter(window_seconds=60, max_requests=1000)

        def worker(idx: int) -> None:
            try:
                for i in range(400):
                    tok = auth.create_session()
                    if i % 5 == 0:
                        auth.is_valid_session(tok)
                    limiter.check(f"10.0.{idx}.{i % 50}", "POST", "/api/login")
            except Exception as exc:  # pragma: no cover
                errors.append(exc)

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        self.assertEqual(errors, [])

    def test_systemd_unit_env_precedence(self) -> None:
        unit_text = (TEO_ROOT / "teo.service").read_text(encoding="utf-8")
        lines = [line.strip() for line in unit_text.splitlines() if line.strip()]
        idx_host = next(i for i, l in enumerate(lines) if l.startswith("Environment=TEO_HOST="))
        idx_port = next(i for i, l in enumerate(lines) if l.startswith("Environment=TEO_PORT="))
        idx_path = next(i for i, l in enumerate(lines) if l.startswith("Environment=PATH="))
        idx_envfile = next(i for i, l in enumerate(lines) if l.startswith("EnvironmentFile="))
        self.assertLess(idx_host, idx_envfile)
        self.assertLess(idx_port, idx_envfile)
        self.assertLess(idx_path, idx_envfile)

    def test_rate_limiters_login_and_upload(self) -> None:
        os.environ["APP_PASSWORD"] = "segreto123"
        remote = ("192.168.1.77", 40000)

        for i in range(20):
            r = self.client.post(
                "/api/login",
                client=remote,
                json_body={"password": "bad"},
                use_cookies=False,
            )
            self.assertEqual(r.status_code, 401, f"Attempt {i + 1} should be 401")
            self.assertEqual(r.headers.get("x-ratelimit-limit"), "20")

        r21 = self.client.post(
            "/api/login",
            client=remote,
            json_body={"password": "segreto123"},
            use_cookies=False,
        )
        self.assertEqual(r21.status_code, 429)
        self.assertIn("Troppi tentativi", r21.json()["error"])
        self.assertIn("retry-after", r21.headers)
        self.assertEqual(r21.headers.get("x-ratelimit-remaining"), "0")

        # Test upload_limiter / require_upload_rate_limit dependency (60/15m)
        scope = {
            "type": "http",
            "method": "POST",
            "path": "/api/uploads",
            "headers": [],
            "client": remote,
            "query_string": b"",
        }
        req = Request(scope)
        for _ in range(60):
            resp = Response()
            auth.require_upload_rate_limit(req, resp)
            self.assertEqual(resp.headers["X-RateLimit-Limit"], "60")
        with self.assertRaises(HTTPException) as ctx:
            auth.require_upload_rate_limit(req, Response())
        self.assertEqual(ctx.exception.status_code, 429)

    def test_sse_streaming_not_buffered_by_middlewares(self) -> None:
        async def sse_app(scope, receive, send):
            await send({
                "type": "http.response.start",
                "status": 200,
                "headers": [(b"content-type", b"text/event-stream")],
            })
            await send({"type": "http.response.body", "body": b"data: 1\n\n", "more_body": True})
            await send({"type": "http.response.body", "body": b"data: 2\n\n", "more_body": False})

        wrapped = auth.SecurityHeadersMiddleware(auth.AuthMiddleware(sse_app))
        received_events = []

        async def run():
            scope = {
                "type": "http",
                "method": "GET",
                "path": "/api/lessons/1/generate",
                "headers": [],
                "client": ("127.0.0.1", 1111),
                "query_string": b"",
            }

            async def receive():
                return {"type": "http.disconnect"}

            async def send(msg):
                received_events.append(msg)

            await wrapped(scope, receive, send)

        asyncio.run(run())
        body_events = [e for e in received_events if e["type"] == "http.response.body"]
        self.assertEqual(len(body_events), 2)
        self.assertTrue(body_events[0]["more_body"])
        self.assertFalse(body_events[1]["more_body"])

    # ------------------------------------------------------------------
    # 4. Unified Sync (/sync/*) & sync_client
    # ------------------------------------------------------------------

    def test_sync_endpoints_token_auth_and_roles(self) -> None:
        os.environ["APP_PASSWORD"] = "segreto123"
        os.environ["TEO_SYNC_TOKEN"] = "tok-super-segreto"
        remote = ("192.168.1.90", 51000)

        # Missing/wrong token fails 401 even without APP_PASSWORD cookie
        self.assertEqual(self.client.get("/sync/health", client=remote).status_code, 401)
        self.assertEqual(
            self.client.get("/sync/dump", client=remote, headers={"X-Teo-Token": "wrong"}).status_code,
            401,
        )

        # Valid token succeeds on unified server without cookie
        h_uni = self.client.get(
            "/sync/health", client=remote, headers={"X-Teo-Token": "tok-super-segreto"}
        )
        self.assertEqual(h_uni.status_code, 200)
        self.assertEqual(h_uni.json()["role"], "unified-server")
        self.assertEqual(h_uni.json()["status"], "ok")

        # Standalone sync_server.main:app reports role="sync-server"
        sync_only = ASGITestClient(sync_server_main.app)
        h_sync = sync_only.get(
            "/sync/health", client=remote, headers={"X-Teo-Token": "tok-super-segreto"}
        )
        self.assertEqual(h_sync.status_code, 200)
        self.assertEqual(h_sync.json()["role"], "sync-server")

    def test_sync_dump_push_courses_and_client_pull_extracted_md(self) -> None:
        os.environ["TEO_SYNC_TOKEN"] = "tok-123"
        hdrs = {"X-Teo-Token": "tok-123"}
        remote = ("192.168.1.90", 51000)

        # Insert local capture_jobs row (must NEVER appear in /sync/dump)
        with app_db.get_db() as conn:
            conn.execute(
                "INSERT INTO capture_jobs (id, status, created_at, updated_at) VALUES (?, 'uploaded', ?, ?)",
                ("job-local-1", "2026-05-01T10:00:00Z", "2026-05-01T10:00:00Z"),
            )

        # Push old-format + new-format lesson_sources + LWW vision_model
        push_payload = {
            "courses": [
                {
                    "id": "course-1",
                    "name": "Analisi I",
                    "obsidian_folder": "Analisi I",
                    "notation_md": "$\\mathbb{R}$",
                    "notation_updated_at": "2026-05-01T10:00:00Z",
                    "created_at": "2026-05-01T10:00:00Z",
                }
            ],
            "lessons": [
                {
                    "id": "lesson-1",
                    "course_id": "course-1",
                    "position": 1,
                    "title": "Limiti",
                    "created_at": "2026-05-01T10:00:00Z",
                    "updated_at": "2026-05-01T10:00:00Z",
                }
            ],
            "lesson_sources": [
                {
                    "id": "src-old",
                    "lesson_id": "lesson-1",
                    "source_type": "pdf_local",
                    "label": "Dispensa",
                    "path": "/tmp/a.pdf",
                    "created_at": "2026-05-01T10:00:00Z",
                },
                {
                    "id": "src-img",
                    "lesson_id": "lesson-1",
                    "source_type": "image_upload",
                    "label": "Lavagna",
                    "path": "/tmp/lavagna.jpg",
                    "extracted_md": "# Teorema\n$$\\lim_{x\\to 0} \\frac{\\sin x}{x} = 1$$",
                    "created_at": "2026-05-01T10:01:00Z",
                },
            ],
            "settings": {
                "vision_model": "gemini-4-carbon-high",
                "auto_save_capture": "true",
                "vault_path": "/should/not/overwrite",
            },
            "settings_updated_at": {
                "vision_model": "2026-05-01T10:00:00Z",
                "auto_save_capture": "2026-05-01T10:00:00Z",
                "vault_path": "2099-01-01T00:00:00Z",
            },
            "capture_jobs": [{"id": "ignored-job"}],
        }
        r_push = self.client.post("/sync/push", client=remote, headers=hdrs, json_body=push_payload)
        self.assertEqual(r_push.status_code, 200)
        self.assertTrue(r_push.json()["ok"])

        # /sync/dump excludes capture_jobs and returns extracted_md + synced settings
        r_dump = self.client.get("/sync/dump", client=remote, headers=hdrs)
        self.assertEqual(r_dump.status_code, 200)
        dump = r_dump.json()
        self.assertNotIn("capture_jobs", dump)
        self.assertEqual(dump["settings"]["vision_model"], "gemini-4-carbon-high")
        self.assertEqual(dump["settings"]["auto_save_capture"], "true")
        self.assertNotIn("vault_path", dump["settings"])
        src_map = {s["id"]: s for s in dump["lesson_sources"]}
        self.assertEqual(src_map["src-old"]["extracted_md"], "")
        self.assertIn("\\sin x", src_map["src-img"]["extracted_md"])

        # /sync/courses notation LWW
        r_courses = self.client.post(
            "/sync/courses",
            client=remote,
            headers=hdrs,
            json_body={
                "courses": [
                    {
                        "id": "course-1",
                        "name": "Analisi I",
                        "notation_md": "$\\mathbb{C}$",
                        "notation_updated_at": "2026-05-02T10:00:00Z",
                    }
                ]
            },
        )
        self.assertEqual(r_courses.status_code, 200)
        with app_db.get_db() as conn:
            c_row = conn.execute("SELECT notation_md FROM courses WHERE id='course-1'").fetchone()
            self.assertEqual(c_row["notation_md"], "$\\mathbb{C}$")

        # Verify sync_client._apply_remote_data persists extracted_md on a fresh laptop DB
        laptop_db = self.tmp_dir / "laptop.db"
        app_config.DB_PATH = laptop_db
        app_db.DB_PATH = laptop_db
        app_db.init_db()
        sync_client._apply_remote_data(dump)
        with app_db.get_db() as conn:
            row = conn.execute("SELECT extracted_md FROM lesson_sources WHERE id='src-img'").fetchone()
            self.assertIsNotNone(row)
            self.assertIn("\\sin x", row["extracted_md"])

    # ------------------------------------------------------------------
    # 5. agy_client models, --add-dir, --print-timeout & timeout cleanup
    # ------------------------------------------------------------------

    def test_agy_client_models_flags_and_timeout_cleanup(self) -> None:
        ids = [m["id"] for m in agy_client.FALLBACK_MODELS]
        self.assertIn("gemini-4-carbon-medium", ids)
        self.assertFalse(any(i.startswith("gemini-3.8-flash-") for i in ids))

        captured_cmds = []

        class FakeProc:
            def __init__(self, stdout_data=b"", stderr_data=b"", rc=0, hang=False):
                self._stdout_data = stdout_data
                self._stderr_data = stderr_data
                self.returncode = None if hang else rc
                self._hang = hang
                self.terminated = False
                self.killed = False
                self.stdout = asyncio.StreamReader()
                self.stderr = asyncio.StreamReader()
                if not hang:
                    self.stdout.feed_data(stdout_data)
                    self.stdout.feed_eof()
                    self.stderr.feed_data(stderr_data)
                    self.stderr.feed_eof()

            async def communicate(self):
                if self._hang:
                    await asyncio.sleep(10)
                return self._stdout_data, self._stderr_data

            def terminate(self):
                self.terminated = True
                self.returncode = -15

            def kill(self):
                self.killed = True
                self.returncode = -9

            async def wait(self):
                return self.returncode if self.returncode is not None else 0

        async def run_tests():
            # 1) run_prompt_json flags
            payload_json = json.dumps({"response": json.dumps({"ok": True}), "usage": {}})

            async def fake_exec_json(*cmd, **kwargs):
                captured_cmds.append(list(cmd))
                return FakeProc(stdout_data=payload_json.encode("utf-8"), rc=0)

            with mock.patch("asyncio.create_subprocess_exec", side_effect=fake_exec_json), \
                 mock.patch.object(agy_client, "_schedule_quota_refresh"):
                res, _ = await agy_client.run_prompt_json(
                    "Analizza",
                    {"type": "object"},
                    "gemini-4-carbon-medium",
                    add_dirs=["/tmp/job1", Path("/tmp/job1"), "/tmp/job2"],
                    timeout=120,
                )
                self.assertEqual(res, {"ok": True})

            cmd_json = captured_cmds[-1]
            idx_schema = cmd_json.index("--json-schema")
            idx_p = cmd_json.index("-p")
            add_indices = [i for i, x in enumerate(cmd_json) if x == "--add-dir"]
            self.assertEqual(len(add_indices), 2)
            self.assertEqual(cmd_json[add_indices[0] + 1], "/tmp/job1")
            self.assertEqual(cmd_json[add_indices[1] + 1], "/tmp/job2")
            self.assertLess(add_indices[1], idx_schema)
            self.assertIn("--print-timeout", cmd_json)
            pt_idx = cmd_json.index("--print-timeout")
            self.assertEqual(cmd_json[pt_idx + 1], "120s")
            self.assertLess(pt_idx, idx_p)

            # 2) stream_prompt flags
            stream_lines = (
                json.dumps({"event": "result", "result": {"status": "SUCCESS", "response": "ciao", "usage": {}}})
                + "\n"
            ).encode("utf-8")

            async def fake_exec_stream(*cmd, **kwargs):
                captured_cmds.append(list(cmd))
                return FakeProc(stdout_data=stream_lines, rc=0)

            with mock.patch("asyncio.create_subprocess_exec", side_effect=fake_exec_stream), \
                 mock.patch.object(agy_client, "_schedule_quota_refresh"):
                events = []
                async for ev in agy_client.stream_prompt(
                    "Ciao",
                    "gemini-4-neon-medium",
                    add_dirs=["/tmp/s1"],
                    timeout=30,
                ):
                    events.append(ev)
                self.assertEqual(events[-1]["type"], "done")

            cmd_stream = captured_cmds[-1]
            self.assertIn("--add-dir", cmd_stream)
            self.assertEqual(cmd_stream[cmd_stream.index("--add-dir") + 1], "/tmp/s1")
            self.assertEqual(cmd_stream[cmd_stream.index("--print-timeout") + 1], "30s")

            # 3) Timeout cleanup in run_prompt_json
            hanging = FakeProc(hang=True)

            async def fake_exec_hang(*cmd, **kwargs):
                return hanging

            with mock.patch("asyncio.create_subprocess_exec", side_effect=fake_exec_hang):
                with self.assertRaises(asyncio.TimeoutError):
                    await agy_client.run_prompt_json(
                        "Hang", {"type": "object"}, "gemini-4-carbon-medium", timeout=0.05
                    )
                self.assertTrue(hanging.terminated or hanging.killed)

            # 4) Timeout cleanup in stream_prompt
            hanging_stream = FakeProc(hang=True)

            async def fake_exec_hang_stream(*cmd, **kwargs):
                return hanging_stream

            with mock.patch("asyncio.create_subprocess_exec", side_effect=fake_exec_hang_stream):
                evs = []
                async for ev in agy_client.stream_prompt(
                    "Hang", "gemini-4-neon-medium", timeout=0.05
                ):
                    evs.append(ev)
                self.assertEqual(evs[-1]["type"], "error")
                self.assertIn("Timeout", evs[-1]["message"])
                self.assertTrue(hanging_stream.terminated or hanging_stream.killed)

            # 5) Non-SUCCESS result with hanging proc.wait() still terminates cleanly
            class HangingWaitProc(FakeProc):
                async def wait(self):
                    if self.returncode is None:
                        await asyncio.sleep(10)
                    return self.returncode

            err_stream_lines = (
                json.dumps({"event": "result", "result": {"status": "ERROR", "error": "Fallito", "usage": {}}})
                + "\n"
            ).encode("utf-8")
            hanging_after_err = HangingWaitProc(stdout_data=err_stream_lines, rc=0)
            hanging_after_err.returncode = None

            async def fake_exec_err_hang(*cmd, **kwargs):
                return hanging_after_err

            with mock.patch("asyncio.create_subprocess_exec", side_effect=fake_exec_err_hang):
                evs_err = []
                async for ev in agy_client.stream_prompt("ErrHang", "gemini-4-neon-medium"):
                    evs_err.append(ev)
                self.assertEqual(evs_err[-1]["type"], "error")
                self.assertIn("Fallito", evs_err[-1]["message"])
                self.assertTrue(hanging_after_err.terminated or hanging_after_err.killed)

        asyncio.run(run_tests())

    # ------------------------------------------------------------------
    # 6. /api/health, /api/settings & /api/quota
    # ------------------------------------------------------------------

    def test_health_settings_and_quota(self) -> None:
        h = self.client.get("/api/health")
        self.assertEqual(h.status_code, 200)
        hd = h.json()
        self.assertEqual(hd["status"], "ok")
        self.assertIs(hd["ok"], True)
        self.assertIn("pid", hd)
        self.assertIn("version", hd)
        self.assertIn("disk_version", hd)
        self.assertIn("stale", hd)
        self.assertEqual(hd["vision_model"], "gemini-4-carbon-medium")
        self.assertFalse(hd["webdav_enabled"])
        self.assertEqual(hd["webdav_path"], "/webdav")

        bad = self.client.put("/api/settings", json_body={"auto_save_capture": "forse"})
        self.assertEqual(bad.status_code, 400)
        self.assertIn("non valido", bad.json()["detail"].lower())

        upd = self.client.put(
            "/api/settings",
            json_body={
                "vision_model": "gemini-4-carbon-high",
                "auto_save_capture": "true",
            },
        )
        self.assertEqual(upd.status_code, 200)
        settings = upd.json()["settings"]
        self.assertEqual(settings["vision_model"], "gemini-4-carbon-high")
        self.assertEqual(settings["auto_save_capture"], "true")

        with app_db.get_db() as conn:
            row = conn.execute(
                "SELECT value, updated_at FROM settings WHERE key='vision_model'"
            ).fetchone()
            self.assertEqual(row["value"], "gemini-4-carbon-high")
            self.assertNotEqual(row["updated_at"], "")

        with mock.patch("app.quota.build_quota_report", return_value={"pools": {}}):
            q = self.client.get("/api/quota")
            self.assertEqual(q.status_code, 200)
            pools = q.json()["teo_pools"]
            self.assertIn("vision", pools)


def tearDownModule() -> None:
    shutil.rmtree(_BOOT_TMP_DIR, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
