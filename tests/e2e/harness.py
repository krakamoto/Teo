"""Strict /tmp isolation harness and stdlib HTTP/WebDAV/SSE/SQLite client for Teo E2E tests.

Guarantees R6 compliance: never touches `/home/giacomo/UniAi/Teo/data/*`,
`/home/giacomo/Documents`, or `/home/giacomo/UniAi/uniai/**`.
Uses Python 3.11 stdlib only (no pytest, httpx, or Pillow required).
"""

from __future__ import annotations

import base64
import http.client
import json
import mimetypes
import os
import signal
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
import urllib.parse
import uuid
from dataclasses import dataclass
from http.cookies import SimpleCookie
from pathlib import Path
from typing import Any, Sequence

TESTS_E2E_DIR = Path(__file__).resolve().parent
TEO_ROOT = TESTS_E2E_DIR.parent.parent
VENV_PYTHON = TEO_ROOT / ".venv" / "bin" / "python"
FAKE_AGY_SCRIPT = TESTS_E2E_DIR / "fake_agy.py"
REAL_DATA_DIR = TEO_ROOT / "data"
REAL_VAULT_DIR = Path.home() / "Documents"


def _stat_file_info(path: Path) -> dict[str, Any]:
    try:
        st = path.stat()
        return {
            "exists": True,
            "size": st.st_size,
            "mtime_ns": st.st_mtime_ns,
            "ino": st.st_ino,
        }
    except FileNotFoundError:
        return {"exists": False}


def _snapshot_tree(dir_path: Path) -> list[tuple[str, int, int]]:
    if not dir_path.exists():
        return []
    entries: list[tuple[str, int, int]] = []
    for p in sorted(dir_path.rglob("*")):
        try:
            st = p.stat()
            entries.append((str(p.relative_to(dir_path)), st.st_size, st.st_mtime_ns))
        except FileNotFoundError:
            continue
    return entries


def snapshot_real_data() -> dict[str, Any]:
    """Capture a baseline snapshot of `Teo/data/` for R6 integrity assertions."""
    return {
        "study.db": _stat_file_info(REAL_DATA_DIR / "study.db"),
        "study.db-wal": _stat_file_info(REAL_DATA_DIR / "study.db-wal"),
        "study.db-shm": _stat_file_info(REAL_DATA_DIR / "study.db-shm"),
        "study.db-journal": _stat_file_info(REAL_DATA_DIR / "study.db-journal"),
        "quota_statusline.json": _stat_file_info(REAL_DATA_DIR / "quota_statusline.json"),
        "uploads": _snapshot_tree(REAL_DATA_DIR / "uploads"),
        "backups": _snapshot_tree(REAL_DATA_DIR / "backups"),
        "capture": _snapshot_tree(REAL_DATA_DIR / "capture"),
    }


_INITIAL_REAL_DATA_BASELINE = snapshot_real_data()


def assert_real_data_untouched(baseline: dict[str, Any] | None = None) -> None:
    """Assert that `Teo/data/` has not changed relative to `baseline` (or import-time snapshot)."""
    ref = _INITIAL_REAL_DATA_BASELINE if baseline is None else baseline
    current = snapshot_real_data()
    diffs: list[str] = []
    for key, ref_val in ref.items():
        cur_val = current.get(key)
        if cur_val != ref_val:
            diffs.append(f"{key}: expected {ref_val!r}, got {cur_val!r}")
    if diffs:
        raise AssertionError("R6 violation: Teo/data/ was modified during tests:\n" + "\n".join(diffs))


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@dataclass
class HttpResponse:
    status: int
    headers: dict[str, str]
    raw_headers: list[tuple[str, str]]
    body: bytes

    def text(self, encoding: str = "utf-8", errors: str = "replace") -> str:
        return self.body.decode(encoding, errors=errors)

    def json(self) -> Any:
        return json.loads(self.body.decode("utf-8"))

    def header(self, name: str, default: str | None = None) -> str | None:
        target = name.lower()
        for k, v in self.raw_headers:
            if k.lower() == target:
                return v
        return default


_RUN_ISOLATED_TEMPLATE = """import importlib
import os
import sys
from pathlib import Path

ROOT_DIR = Path({root_dir!r}).resolve()
DATA_DIR = Path({data_dir!r}).resolve()
DB_PATH = Path({db_path!r}).resolve()
BACKUPS_DIR = Path({backups_dir!r}).resolve()
UPLOADS_DIR = Path({uploads_dir!r}).resolve()
CAPTURE_DIR = Path({capture_dir!r}).resolve()
VAULT_PATH = str(Path({vault_path!r}).resolve())
TEO_ROOT = str(Path({teo_root!r}).resolve())
REAL_DATA_DIR = Path({real_data_dir!r}).resolve()
REAL_VAULT_DIR = Path({real_vault_dir!r}).resolve()
APP_TARGET = {app_target!r}
PORT = int({port!r})

if TEO_ROOT not in sys.path:
    sys.path.insert(0, TEO_ROOT)

ENV_DEFAULTS = {env_defaults!r}
for k, v in ENV_DEFAULTS.items():
    os.environ[k] = v

# Import app.config first and patch all path constants BEFORE importing app.main or sync_server.main
import app.config as _cfg
_cfg.DATA_DIR = DATA_DIR
_cfg.DB_PATH = DB_PATH
_cfg.BACKUPS_DIR = BACKUPS_DIR
_cfg.UPLOADS_DIR = UPLOADS_DIR
_cfg.CAPTURE_DIR = CAPTURE_DIR
_cfg.DEFAULT_VAULT_PATH = VAULT_PATH

module_name, attr_name = APP_TARGET.split(":", 1)
target_mod = importlib.import_module(module_name)
asgi_app = getattr(target_mod, attr_name)

PATH_OVERRIDES = {{
    "DATA_DIR": DATA_DIR,
    "DB_PATH": DB_PATH,
    "BACKUPS_DIR": BACKUPS_DIR,
    "UPLOADS_DIR": UPLOADS_DIR,
    "CAPTURE_DIR": CAPTURE_DIR,
    "DEFAULT_VAULT_PATH": VAULT_PATH,
}}

# Defensive post-import sweep across all loaded app.* and sync_server.* modules
for mod_name, mod in list(sys.modules.items()):
    if mod is None:
        continue
    if not (
        mod_name == "app"
        or mod_name.startswith("app.")
        or mod_name == "sync_server"
        or mod_name.startswith("sync_server.")
    ):
        continue
    for attr, override_val in PATH_OVERRIDES.items():
        if hasattr(mod, attr):
            setattr(mod, attr, override_val)
            cur = Path(str(getattr(mod, attr))).resolve()
            if cur == REAL_DATA_DIR or cur.is_relative_to(REAL_DATA_DIR):
                raise RuntimeError(f"Isolation breach in {{mod_name}}.{{attr}}: {{cur}}")
            if cur == REAL_VAULT_DIR or cur.is_relative_to(REAL_VAULT_DIR):
                raise RuntimeError(f"Vault isolation breach in {{mod_name}}.{{attr}}: {{cur}}")
            if not cur.is_relative_to(ROOT_DIR):
                raise RuntimeError(f"Path outside tmp root in {{mod_name}}.{{attr}}: {{cur}}")

import uvicorn

uvicorn.run(asgi_app, host="127.0.0.1", port=PORT, log_level="warning")
"""


class IsolatedTeoServer:
    """Context manager running an isolated Teo or sync_server instance inside a `/tmp` directory."""

    def __init__(
        self,
        env_overrides: dict[str, str] | None = None,
        use_fake_agy: bool = True,
        vault_subdir: str | None = None,
        app_target: str = "app.main:app",
        startup_timeout: float = 15.0,
    ) -> None:
        self.env_overrides = dict(env_overrides or {})
        self.use_fake_agy = use_fake_agy
        self.vault_subdir = vault_subdir
        self.app_target = app_target
        self.startup_timeout = startup_timeout

        self._tmp_ctx: tempfile.TemporaryDirectory[str] | None = None
        self._root_dir: Path | None = None
        self._data_dir: Path | None = None
        self._db_path: Path | None = None
        self._uploads_dir: Path | None = None
        self._backups_dir: Path | None = None
        self._capture_dir: Path | None = None
        self._vault_dir: Path | None = None
        self._vault_path: Path | None = None
        self._bin_dir: Path | None = None
        self._agy_log_path: Path | None = None
        self._server_log_path: Path | None = None
        self._port: int = 0
        self._proc: subprocess.Popen[bytes] | None = None
        self._log_fh: Any = None
        self._cookies: dict[str, str] = {}

    def __enter__(self) -> "IsolatedTeoServer":
        keep_tmp = os.environ.get("TEO_E2E_KEEP_TMP") == "1"
        if keep_tmp:
            root = Path(tempfile.mkdtemp(prefix="teo_e2e_")).resolve()
            self._tmp_ctx = None
        else:
            self._tmp_ctx = tempfile.TemporaryDirectory(prefix="teo_e2e_")
            root = Path(self._tmp_ctx.name).resolve()

        self._root_dir = root
        self._data_dir = root / "data"
        self._db_path = self._data_dir / "study.db"
        self._uploads_dir = self._data_dir / "uploads"
        self._backups_dir = self._data_dir / "backups"
        self._capture_dir = self._data_dir / "capture"
        self._vault_dir = root / "vault"
        self._vault_path = (self._vault_dir / self.vault_subdir) if self.vault_subdir else self._vault_dir
        self._bin_dir = root / "bin"
        self._server_log_path = root / "server.log"

        for d in (
            self._data_dir,
            self._uploads_dir,
            self._backups_dir,
            self._capture_dir,
            self._vault_dir,
            self._vault_path,
            self._bin_dir,
        ):
            d.mkdir(parents=True, exist_ok=True)

        agy_log_override = self.env_overrides.get("TEO_FAKE_AGY_LOG")
        self._agy_log_path = Path(agy_log_override) if agy_log_override else (root / "fake_agy_calls.jsonl")

        proc_env = os.environ.copy()
        if self.use_fake_agy:
            agy_wrapper = self._bin_dir / "agy"
            python_bin = str(VENV_PYTHON if VENV_PYTHON.is_file() else Path(sys.executable))
            agy_wrapper.write_text(
                f"#!/bin/sh\nexec {python_bin!r} {str(FAKE_AGY_SCRIPT)!r} \"$@\"\n",
                encoding="utf-8",
            )
            os.chmod(agy_wrapper, 0o755)
            proc_env["PATH"] = f"{self._bin_dir}:{proc_env.get('PATH', '')}"
            proc_env.setdefault("TEO_FAKE_AGY_LOG", str(self._agy_log_path))

        self._port = _find_free_port()

        isolated_env = {
            "TEO_DATA_DIR": str(self._data_dir),
            "TEO_DB_PATH": str(self._db_path),
            "TEO_UPLOADS_DIR": str(self._uploads_dir),
            "TEO_BACKUPS_DIR": str(self._backups_dir),
            "CAPTURE_DIR": str(self._capture_dir),
            "TEO_VAULT_PATH": str(self._vault_path),
            "TEO_HOST": "127.0.0.1",
            "TEO_PORT": str(self._port),
            "APP_PASSWORD": "",
            "TEO_SYNC_TOKEN": "",
            "TRUST_PROXY": "false",
            "WEBDAV_ENABLED": "false",
        }
        if self.use_fake_agy:
            isolated_env["TEO_FAKE_AGY_LOG"] = str(self._agy_log_path)

        isolated_env.update(self.env_overrides)
        proc_env.update(isolated_env)

        launcher_path = root / "run_isolated.py"
        launcher_code = _RUN_ISOLATED_TEMPLATE.format(
            root_dir=str(root),
            data_dir=str(self._data_dir),
            db_path=str(self._db_path),
            backups_dir=str(self._backups_dir),
            uploads_dir=str(self._uploads_dir),
            capture_dir=str(self._capture_dir),
            vault_path=str(self._vault_path),
            teo_root=str(TEO_ROOT),
            real_data_dir=str(REAL_DATA_DIR),
            real_vault_dir=str(REAL_VAULT_DIR),
            app_target=self.app_target,
            port=self._port,
            env_defaults=isolated_env,
        )
        launcher_path.write_text(launcher_code, encoding="utf-8")

        python_exe = str(VENV_PYTHON if VENV_PYTHON.is_file() else Path(sys.executable))
        self._log_fh = open(self._server_log_path, "wb")
        self._proc = subprocess.Popen(
            [python_exe, str(launcher_path)],
            cwd=str(TEO_ROOT),
            env=proc_env,
            stdout=self._log_fh,
            stderr=subprocess.STDOUT,
        )

        try:
            self._wait_until_ready()
        except Exception:
            self.__exit__(None, None, None)
            raise
        return self

    def _wait_until_ready(self) -> None:
        health_path = "/sync/health" if self.app_target.startswith("sync_server.") else "/api/health"
        headers: dict[str, str] = {}
        sync_token = self.env_overrides.get("TEO_SYNC_TOKEN")
        if health_path == "/sync/health" and sync_token:
            headers["X-Teo-Token"] = sync_token

        deadline = time.monotonic() + self.startup_timeout
        last_err: str = ""
        while time.monotonic() < deadline:
            assert self._proc is not None
            rc = self._proc.poll()
            if rc is not None:
                log_txt = self.read_server_log()
                raise RuntimeError(
                    f"Isolated server exited early with code {rc}.\n--- server.log ---\n{log_txt}"
                )
            try:
                resp = self.request("GET", health_path, headers=headers, use_cookies=False, timeout=2.0)
                if resp.status in (200, 401, 403):
                    return
                last_err = f"HTTP {resp.status}: {resp.text()[:200]}"
            except (OSError, http.client.HTTPException) as exc:
                last_err = str(exc)
            time.sleep(0.05)

        log_txt = self.read_server_log()
        raise RuntimeError(
            f"Timed out after {self.startup_timeout}s waiting for {health_path} ({last_err}).\n"
            f"--- server.log ---\n{log_txt}"
        )

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        if self._proc is not None and self._proc.poll() is None:
            try:
                self._proc.send_signal(signal.SIGTERM)
                self._proc.wait(timeout=5.0)
            except subprocess.TimeoutExpired:
                self._proc.kill()
                self._proc.wait(timeout=3.0)
            except Exception:
                pass
        self._proc = None

        if self._log_fh is not None:
            try:
                self._log_fh.close()
            except OSError:
                pass
            self._log_fh = None

        if self._tmp_ctx is not None:
            try:
                self._tmp_ctx.cleanup()
            except OSError:
                pass
            self._tmp_ctx = None

    # ------------------------------------------------------------------
    # Properties
    # ------------------------------------------------------------------

    @property
    def port(self) -> int:
        return self._port

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self._port}"

    @property
    def root_dir(self) -> Path:
        assert self._root_dir is not None
        return self._root_dir

    @property
    def data_dir(self) -> Path:
        assert self._data_dir is not None
        return self._data_dir

    @property
    def db_path(self) -> Path:
        assert self._db_path is not None
        return self._db_path

    @property
    def uploads_dir(self) -> Path:
        assert self._uploads_dir is not None
        return self._uploads_dir

    @property
    def backups_dir(self) -> Path:
        assert self._backups_dir is not None
        return self._backups_dir

    @property
    def capture_dir(self) -> Path:
        assert self._capture_dir is not None
        return self._capture_dir

    @property
    def vault_dir(self) -> Path:
        assert self._vault_dir is not None
        return self._vault_dir

    @property
    def vault_path(self) -> Path:
        assert self._vault_path is not None
        return self._vault_path

    @property
    def bin_dir(self) -> Path:
        assert self._bin_dir is not None
        return self._bin_dir

    @property
    def agy_log_path(self) -> Path:
        assert self._agy_log_path is not None
        return self._agy_log_path

    @property
    def server_log_path(self) -> Path:
        assert self._server_log_path is not None
        return self._server_log_path

    @property
    def cookies(self) -> dict[str, str]:
        return dict(self._cookies)

    # ------------------------------------------------------------------
    # Cookie helpers
    # ------------------------------------------------------------------

    def set_cookie(self, name: str, value: str) -> None:
        self._cookies[name] = value

    def clear_cookies(self) -> None:
        self._cookies.clear()

    def _update_cookies_from_headers(self, raw_headers: list[tuple[str, str]]) -> None:
        for k, v in raw_headers:
            if k.lower() != "set-cookie":
                continue
            sc = SimpleCookie()
            sc.load(v)
            for name, morsel in sc.items():
                max_age = str(morsel.get("max-age") or "").strip()
                if max_age == "0" or morsel.value == "":
                    self._cookies.pop(name, None)
                else:
                    self._cookies[name] = morsel.value

    def _prepare_headers(
        self,
        headers: dict[str, str] | None,
        use_cookies: bool,
    ) -> dict[str, str]:
        req_headers = dict(headers or {})
        has_cookie_hdr = any(k.lower() == "cookie" for k in req_headers)
        if use_cookies and self._cookies and not has_cookie_hdr:
            req_headers["Cookie"] = "; ".join(f"{k}={v}" for k, v in self._cookies.items())
        return req_headers

    # ------------------------------------------------------------------
    # HTTP & JSON client
    # ------------------------------------------------------------------

    def request(
        self,
        method: str,
        path: str,
        headers: dict[str, str] | None = None,
        body: bytes | str | None = None,
        use_cookies: bool = True,
        timeout: float = 30.0,
    ) -> HttpResponse:
        req_headers = self._prepare_headers(headers, use_cookies=use_cookies)
        payload: bytes | None
        if isinstance(body, str):
            payload = body.encode("utf-8")
        else:
            payload = body

        conn = http.client.HTTPConnection("127.0.0.1", self._port, timeout=timeout)
        try:
            conn.request(method.upper(), path, body=payload, headers=req_headers)
            res = conn.getresponse()
            raw_headers = list(res.getheaders())
            data = res.read()
        finally:
            conn.close()

        if use_cookies:
            self._update_cookies_from_headers(raw_headers)

        hdr_dict: dict[str, str] = {}
        for k, v in raw_headers:
            hdr_dict[k] = v

        return HttpResponse(
            status=res.status,
            headers=hdr_dict,
            raw_headers=raw_headers,
            body=data,
        )

    @staticmethod
    def _parse_json_or_text(resp: HttpResponse) -> Any:
        if not resp.body:
            return None
        try:
            return resp.json()
        except (json.JSONDecodeError, UnicodeDecodeError):
            return resp.text()

    def _json_request(
        self,
        method: str,
        path: str,
        payload: Any = None,
        headers: dict[str, str] | None = None,
        use_cookies: bool = True,
        timeout: float = 30.0,
    ) -> tuple[int, Any]:
        req_headers = dict(headers or {})
        body: bytes | None = None
        if payload is not None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            if not any(k.lower() == "content-type" for k in req_headers):
                req_headers["Content-Type"] = "application/json"
        resp = self.request(method, path, headers=req_headers, body=body, use_cookies=use_cookies, timeout=timeout)
        return resp.status, self._parse_json_or_text(resp)

    def get_json(
        self,
        path: str,
        headers: dict[str, str] | None = None,
        use_cookies: bool = True,
        timeout: float = 30.0,
    ) -> tuple[int, Any]:
        return self._json_request("GET", path, None, headers=headers, use_cookies=use_cookies, timeout=timeout)

    def post_json(
        self,
        path: str,
        payload: Any = None,
        headers: dict[str, str] | None = None,
        use_cookies: bool = True,
        timeout: float = 30.0,
    ) -> tuple[int, Any]:
        return self._json_request("POST", path, payload, headers=headers, use_cookies=use_cookies, timeout=timeout)

    def put_json(
        self,
        path: str,
        payload: Any = None,
        headers: dict[str, str] | None = None,
        use_cookies: bool = True,
        timeout: float = 30.0,
    ) -> tuple[int, Any]:
        return self._json_request("PUT", path, payload, headers=headers, use_cookies=use_cookies, timeout=timeout)

    def patch_json(
        self,
        path: str,
        payload: Any = None,
        headers: dict[str, str] | None = None,
        use_cookies: bool = True,
        timeout: float = 30.0,
    ) -> tuple[int, Any]:
        return self._json_request("PATCH", path, payload, headers=headers, use_cookies=use_cookies, timeout=timeout)

    def delete_json(
        self,
        path: str,
        payload: Any = None,
        headers: dict[str, str] | None = None,
        use_cookies: bool = True,
        timeout: float = 30.0,
    ) -> tuple[int, Any]:
        return self._json_request("DELETE", path, payload, headers=headers, use_cookies=use_cookies, timeout=timeout)

    def post_multipart(
        self,
        path: str,
        fields: dict[str, Any] | Sequence[tuple[str, Any]] | None = None,
        files: Sequence[tuple[Any, ...]] | None = None,
        headers: dict[str, str] | None = None,
        use_cookies: bool = True,
        timeout: float = 60.0,
    ) -> HttpResponse:
        boundary = f"----TeoBoundary{uuid.uuid4().hex}"
        chunks: list[bytes] = []

        field_items: list[tuple[str, str]] = []
        if isinstance(fields, dict):
            for k, v in fields.items():
                if isinstance(v, (list, tuple)):
                    for sub in v:
                        field_items.append((str(k), str(sub)))
                elif v is not None:
                    field_items.append((str(k), str(v)))
        elif fields is not None:
            for k, v in fields:
                if v is not None:
                    field_items.append((str(k), str(v)))

        for name, value in field_items:
            chunks.append(f"--{boundary}\r\n".encode("utf-8"))
            chunks.append(f'Content-Disposition: form-data; name="{name}"\r\n\r\n'.encode("utf-8"))
            chunks.append(value.encode("utf-8"))
            chunks.append(b"\r\n")

        for item in files or []:
            if len(item) == 3:
                field_name, filename, content = item
                ctype, _ = mimetypes.guess_type(str(filename))
                content_type = ctype or "application/octet-stream"
            elif len(item) == 4:
                field_name, filename, content, content_type = item
            else:
                raise ValueError(f"Unsupported file tuple length: {len(item)}")

            if isinstance(content, Path):
                raw_bytes = content.read_bytes()
            elif isinstance(content, str):
                raw_bytes = content.encode("utf-8")
            else:
                raw_bytes = bytes(content)

            chunks.append(f"--{boundary}\r\n".encode("utf-8"))
            chunks.append(
                f'Content-Disposition: form-data; name="{field_name}"; filename="{filename}"\r\n'.encode("utf-8")
            )
            chunks.append(f"Content-Type: {content_type}\r\n\r\n".encode("utf-8"))
            chunks.append(raw_bytes)
            chunks.append(b"\r\n")

        chunks.append(f"--{boundary}--\r\n".encode("utf-8"))
        body = b"".join(chunks)

        req_headers = dict(headers or {})
        req_headers["Content-Type"] = f"multipart/form-data; boundary={boundary}"
        return self.request("POST", path, headers=req_headers, body=body, use_cookies=use_cookies, timeout=timeout)

    # ------------------------------------------------------------------
    # Basic Auth & WebDAV helpers
    # ------------------------------------------------------------------

    @staticmethod
    def basic_auth_header(username: str, password: str) -> dict[str, str]:
        token = base64.b64encode(f"{username}:{password}".encode("utf-8")).decode("ascii")
        return {"Authorization": f"Basic {token}"}

    def _webdav_path(self, rel_path: str) -> str:
        if rel_path.startswith("/webdav"):
            raw = rel_path
        else:
            clean = rel_path.lstrip("/")
            raw = f"/webdav/{clean}" if clean else "/webdav"
        return urllib.parse.quote(raw, safe="/%")

    def _webdav_headers(
        self,
        username: str | None,
        password: str | None,
        headers: dict[str, str] | None,
    ) -> dict[str, str]:
        req_headers = dict(headers or {})
        if username is not None and password is not None:
            if not any(k.lower() == "authorization" for k in req_headers):
                req_headers.update(self.basic_auth_header(username, password))
        return req_headers

    def webdav_options(
        self,
        rel_path: str = "",
        username: str | None = None,
        password: str | None = None,
        headers: dict[str, str] | None = None,
    ) -> HttpResponse:
        hdrs = self._webdav_headers(username, password, headers)
        return self.request("OPTIONS", self._webdav_path(rel_path), headers=hdrs, use_cookies=False)

    def propfind(
        self,
        rel_path: str = "",
        depth: str = "1",
        body: bytes | str | None = None,
        username: str | None = None,
        password: str | None = None,
        headers: dict[str, str] | None = None,
    ) -> HttpResponse:
        hdrs = self._webdav_headers(username, password, headers)
        hdrs.setdefault("Depth", str(depth))
        if body is not None:
            hdrs.setdefault("Content-Type", "application/xml; charset=utf-8")
        return self.request("PROPFIND", self._webdav_path(rel_path), headers=hdrs, body=body, use_cookies=False)

    webdav_propfind = propfind

    def proppatch(
        self,
        rel_path: str = "",
        body: bytes | str | None = None,
        username: str | None = None,
        password: str | None = None,
        headers: dict[str, str] | None = None,
    ) -> HttpResponse:
        hdrs = self._webdav_headers(username, password, headers)
        if body is not None:
            hdrs.setdefault("Content-Type", "application/xml; charset=utf-8")
        return self.request("PROPPATCH", self._webdav_path(rel_path), headers=hdrs, body=body, use_cookies=False)

    webdav_proppatch = proppatch

    def mkcol(
        self,
        rel_path: str,
        username: str | None = None,
        password: str | None = None,
        headers: dict[str, str] | None = None,
    ) -> HttpResponse:
        hdrs = self._webdav_headers(username, password, headers)
        return self.request("MKCOL", self._webdav_path(rel_path), headers=hdrs, use_cookies=False)

    webdav_mkcol = mkcol

    def webdav_put(
        self,
        rel_path: str,
        data: bytes | str,
        content_type: str = "application/octet-stream",
        username: str | None = None,
        password: str | None = None,
        headers: dict[str, str] | None = None,
    ) -> HttpResponse:
        hdrs = self._webdav_headers(username, password, headers)
        hdrs.setdefault("Content-Type", content_type)
        return self.request("PUT", self._webdav_path(rel_path), headers=hdrs, body=data, use_cookies=False)

    def webdav_get(
        self,
        rel_path: str,
        username: str | None = None,
        password: str | None = None,
        headers: dict[str, str] | None = None,
    ) -> HttpResponse:
        hdrs = self._webdav_headers(username, password, headers)
        return self.request("GET", self._webdav_path(rel_path), headers=hdrs, use_cookies=False)

    def webdav_head(
        self,
        rel_path: str,
        username: str | None = None,
        password: str | None = None,
        headers: dict[str, str] | None = None,
    ) -> HttpResponse:
        hdrs = self._webdav_headers(username, password, headers)
        return self.request("HEAD", self._webdav_path(rel_path), headers=hdrs, use_cookies=False)

    def webdav_delete(
        self,
        rel_path: str,
        username: str | None = None,
        password: str | None = None,
        headers: dict[str, str] | None = None,
    ) -> HttpResponse:
        hdrs = self._webdav_headers(username, password, headers)
        return self.request("DELETE", self._webdav_path(rel_path), headers=hdrs, use_cookies=False)

    def webdav_move(
        self,
        src_rel: str,
        dst_rel: str,
        overwrite: bool = True,
        username: str | None = None,
        password: str | None = None,
        headers: dict[str, str] | None = None,
    ) -> HttpResponse:
        hdrs = self._webdav_headers(username, password, headers)
        hdrs["Destination"] = f"{self.base_url}{self._webdav_path(dst_rel)}"
        hdrs["Overwrite"] = "T" if overwrite else "F"
        return self.request("MOVE", self._webdav_path(src_rel), headers=hdrs, use_cookies=False)

    def webdav_copy(
        self,
        src_rel: str,
        dst_rel: str,
        overwrite: bool = True,
        username: str | None = None,
        password: str | None = None,
        headers: dict[str, str] | None = None,
    ) -> HttpResponse:
        hdrs = self._webdav_headers(username, password, headers)
        hdrs["Destination"] = f"{self.base_url}{self._webdav_path(dst_rel)}"
        hdrs["Overwrite"] = "T" if overwrite else "F"
        return self.request("COPY", self._webdav_path(src_rel), headers=hdrs, use_cookies=False)

    # ------------------------------------------------------------------
    # SSE helper
    # ------------------------------------------------------------------

    def read_sse(
        self,
        path: str,
        method: str = "POST",
        payload: Any = None,
        headers: dict[str, str] | None = None,
        use_cookies: bool = True,
        timeout: float = 60.0,
    ) -> tuple[int, list[dict[str, Any]]]:
        req_headers = self._prepare_headers(headers, use_cookies=use_cookies)
        req_headers.setdefault("Accept", "text/event-stream")
        body: bytes | None = None
        if payload is not None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            if not any(k.lower() == "content-type" for k in req_headers):
                req_headers["Content-Type"] = "application/json"

        conn = http.client.HTTPConnection("127.0.0.1", self._port, timeout=timeout)
        events: list[dict[str, Any]] = []
        try:
            conn.request(method.upper(), path, body=body, headers=req_headers)
            res = conn.getresponse()
            raw_headers = list(res.getheaders())
            if use_cookies:
                self._update_cookies_from_headers(raw_headers)
            status = res.status

            if status >= 400:
                res.read()
                return status, events

            data_lines: list[str] = []
            while True:
                raw_line = res.readline()
                if not raw_line:
                    if data_lines:
                        joined = "\n".join(data_lines).strip()
                        if joined and joined != "[DONE]":
                            try:
                                ev = json.loads(joined)
                                if isinstance(ev, dict):
                                    events.append(ev)
                            except json.JSONDecodeError:
                                pass
                    break
                line = raw_line.decode("utf-8", errors="replace").rstrip("\r\n")
                if line == "":
                    if data_lines:
                        joined = "\n".join(data_lines).strip()
                        data_lines.clear()
                        if joined and joined != "[DONE]":
                            try:
                                ev = json.loads(joined)
                                if isinstance(ev, dict):
                                    events.append(ev)
                            except json.JSONDecodeError:
                                pass
                elif line.startswith("data:"):
                    data_lines.append(line[5:].lstrip())
            return status, events
        finally:
            conn.close()

    # ------------------------------------------------------------------
    # SQLite & Log helpers
    # ------------------------------------------------------------------

    def connect_db(self) -> sqlite3.Connection:
        resolved_db = self.db_path.resolve()
        resolved_root = self.root_dir.resolve()
        if not resolved_db.is_relative_to(resolved_root):
            raise RuntimeError(f"Refusing to connect to non-isolated DB: {resolved_db}")
        conn = sqlite3.connect(resolved_db, timeout=10.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        return conn

    def query_db(self, sql: str, params: Sequence[Any] = ()) -> list[dict[str, Any]]:
        conn = self.connect_db()
        try:
            rows = conn.execute(sql, tuple(params)).fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()

    def read_agy_log(self) -> list[dict[str, Any]]:
        p = self.agy_log_path
        if not p.is_file():
            return []
        records: list[dict[str, Any]] = []
        for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
                if isinstance(obj, dict):
                    records.append(obj)
            except json.JSONDecodeError:
                continue
        return records

    def read_agy_prompt_calls(self) -> list[dict[str, Any]]:
        """Return `read_agy_log()` entries excluding `--settings`-only quota probes."""
        return [
            rec
            for rec in self.read_agy_log()
            if not (rec.get("prompt_len", 0) == 0 and rec.get("subcommand") is None)
        ]

    def read_server_log(self) -> str:
        p = self.server_log_path
        if not p.is_file():
            return ""
        return p.read_text(encoding="utf-8", errors="replace")
