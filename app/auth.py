"""Authentication, localhost bypass, rate limiting, and security headers for Teo."""

import hmac
import ipaddress
import math
import os
import posixpath
import secrets
import threading
import time
from typing import Any

from fastapi import APIRouter, Body, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from . import config

SESSION_COOKIE_NAME = "teo_session"
SESSION_TTL_SECONDS = 7 * 24 * 3600  # 7 days
LOCALHOST_HOSTS = frozenset({"127.0.0.1", "::1", "::ffff:127.0.0.1"})

_EXACT_EXEMPT_PATHS = frozenset({
    "/",
    "/favicon.ico",
    "/api/health",
    "/api/auth/status",
    "/api/login",
    "/api/logout",
})
_PREFIX_EXEMPT_PATHS = ("/static", "/sync", "/webdav")

_SESSIONS: dict[str, float] = {}
_SESSIONS_LOCK = threading.Lock()


def get_app_password() -> str:
    """Return configured APP_PASSWORD (reading os.environ dynamically if set)."""
    if "APP_PASSWORD" in os.environ:
        return os.environ["APP_PASSWORD"]
    return config.APP_PASSWORD


def is_cookie_secure() -> bool:
    """Return whether session cookies must carry the Secure flag."""
    if "COOKIE_SECURE" in os.environ:
        return os.environ["COOKIE_SECURE"].strip().lower() in {"1", "true", "yes", "on"}
    return bool(config.COOKIE_SECURE)


def is_trust_proxy() -> bool:
    """Return whether reverse-proxy forwarding headers are trusted (disables localhost bypass)."""
    if "TRUST_PROXY" in os.environ:
        return os.environ["TRUST_PROXY"].strip().lower() in {"1", "true", "yes", "on"}
    return bool(config.TRUST_PROXY)


def _get_header_from_scope(scope: Scope, name: bytes) -> str:
    target = name.lower()
    for k, v in scope.get("headers") or ():
        if k.lower() == target:
            return v.decode("latin-1")
    return ""


def _parse_cookies(cookie_header: str) -> dict[str, str]:
    cookies: dict[str, str] = {}
    if not cookie_header:
        return cookies
    for part in cookie_header.split(";"):
        chunk = part.strip()
        if not chunk or "=" not in chunk:
            continue
        k, v = chunk.split("=", 1)
        key = k.strip()
        val = v.strip()
        if len(val) >= 2 and val.startswith('"') and val.endswith('"'):
            val = val[1:-1]
        if key:
            cookies[key] = val
    return cookies


def get_client_ip_from_scope(scope: Scope) -> str:
    """Extract client IP from ASGI scope, respecting TRUST_PROXY and X-Forwarded-For."""
    if is_trust_proxy():
        xff = _get_header_from_scope(scope, b"x-forwarded-for")
        if xff:
            parts = [p.strip() for p in xff.split(",") if p.strip()]
            if parts:
                return parts[-1]
    client = scope.get("client")
    if client and len(client) >= 1 and client[0]:
        return str(client[0])
    return ""


def get_client_ip(request: Request) -> str:
    """Extract client IP from FastAPI Request."""
    return get_client_ip_from_scope(request.scope)


def is_localhost_ip(host: str) -> bool:
    """Return True if host is local loopback (127.0.0.1 / ::1 / ::ffff:127.0.0.1) and TRUST_PROXY is False."""
    if is_trust_proxy():
        return False
    raw = (host or "").strip()
    if not raw:
        return False
    if raw in LOCALHOST_HOSTS:
        return True
    try:
        addr = ipaddress.ip_address(raw)
    except ValueError:
        return False
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        addr = addr.ipv4_mapped
    return str(addr) in {"127.0.0.1", "::1"}


def is_localhost_request(request: Request) -> bool:
    """Return True if the request comes directly from localhost without TRUST_PROXY."""
    return is_localhost_ip(get_client_ip(request))


def _prune_expired_sessions(now: float) -> None:
    # Caller must hold _SESSIONS_LOCK
    expired = [tok for tok, exp in _SESSIONS.items() if exp <= now]
    for tok in expired:
        _SESSIONS.pop(tok, None)


def create_session() -> str:
    """Create and store a new authenticated session token."""
    now = time.time()
    token = secrets.token_urlsafe(32)
    with _SESSIONS_LOCK:
        if len(_SESSIONS) > 1000:
            _prune_expired_sessions(now)
        _SESSIONS[token] = now + SESSION_TTL_SECONDS
    return token


def is_valid_session(token: str) -> bool:
    """Verify session token exists and is not expired."""
    if not token:
        return False
    now = time.time()
    with _SESSIONS_LOCK:
        exp = _SESSIONS.get(token)
        if exp is None:
            return False
        if exp <= now:
            _SESSIONS.pop(token, None)
            return False
        return True


def clear_sessions() -> None:
    """Clear all in-memory sessions (useful for testing)."""
    with _SESSIONS_LOCK:
        _SESSIONS.clear()


def is_authenticated_scope(scope: Scope) -> bool:
    """Check whether an HTTP ASGI scope is authorized under APP_PASSWORD policy."""
    if not get_app_password():
        return True
    if is_localhost_ip(get_client_ip_from_scope(scope)):
        return True
    cookies = _parse_cookies(_get_header_from_scope(scope, b"cookie"))
    return is_valid_session(cookies.get(SESSION_COOKIE_NAME, ""))


def is_authenticated_request(request: Request) -> bool:
    """Check whether a FastAPI Request is authorized under APP_PASSWORD policy."""
    return is_authenticated_scope(request.scope)


def _normalize_request_path(path: str) -> str:
    """Normalize an HTTP request path, collapsing duplicate slashes and dot-segments safely."""
    raw = path or "/"
    if not raw.startswith("/"):
        raw = "/" + raw
    while "//" in raw:
        raw = raw.replace("//", "/")
    normalized = posixpath.normpath(raw)
    while normalized.startswith("//"):
        normalized = normalized[1:]
    if not normalized.startswith("/"):
        normalized = "/" + normalized
    return normalized


def is_exempt_path(path: str) -> bool:
    """Return True if path bypasses AuthMiddleware cookie check."""
    clean = _normalize_request_path(path)
    if clean in _EXACT_EXEMPT_PATHS:
        return True
    prefixes = list(_PREFIX_EXEMPT_PATHS)
    webdav_prefix = config.get_webdav_path()
    if webdav_prefix and webdav_prefix != "/" and webdav_prefix not in prefixes:
        prefixes.append(webdav_prefix)
    for prefix in prefixes:
        if clean == prefix or clean.startswith(prefix + "/"):
            return True
    return False


class RateLimiter:
    """Fixed-window in-memory rate limiter keyed by client IP, method, and path."""

    def __init__(
        self,
        window_seconds: int = 900,
        max_requests: int = 30,
        message: str = "Troppe richieste. Riprova più tardi.",
    ) -> None:
        self.window_seconds = max(1, int(window_seconds))
        self.max_requests = max(1, int(max_requests))
        self.message = message
        self._buckets: dict[str, tuple[int, float]] = {}
        self._lock = threading.Lock()

    def _prune(self, now: float) -> None:
        # Caller must hold self._lock
        stale = [k for k, (_, reset_at) in self._buckets.items() if now >= reset_at]
        for k in stale:
            self._buckets.pop(k, None)

    def check(self, client_ip: str, method: str, path: str) -> tuple[bool, dict[str, str]]:
        now = time.time()
        key = f"{client_ip or 'unknown'}:{method.upper()}:{path}"
        with self._lock:
            if len(self._buckets) > 5000:
                self._prune(now)

            entry = self._buckets.get(key)
            if entry is None or now >= entry[1]:
                count = 1
                reset_at = now + self.window_seconds
            else:
                count = entry[0] + 1
                reset_at = entry[1]

            self._buckets[key] = (count, reset_at)
        remaining = max(0, self.max_requests - count)
        headers: dict[str, str] = {
            "X-RateLimit-Limit": str(self.max_requests),
            "X-RateLimit-Remaining": str(remaining),
            "X-RateLimit-Reset": str(int(math.ceil(reset_at))),
        }
        allowed = count <= self.max_requests
        if not allowed:
            retry_after = max(1, int(math.ceil(reset_at - now)))
            headers["Retry-After"] = str(retry_after)
        return allowed, headers

    def reset(self) -> None:
        with self._lock:
            self._buckets.clear()


login_limiter = RateLimiter(
    window_seconds=15 * 60,
    max_requests=20,
    message="Troppi tentativi di accesso. Attendi qualche minuto.",
)
upload_limiter = RateLimiter(
    window_seconds=15 * 60,
    max_requests=60,
    message="Troppi upload. Attendi qualche minuto.",
)


def require_upload_rate_limit(request: Request, response: Response) -> None:
    """FastAPI dependency enforcing upload rate limiting (60 requests / 15 min)."""
    route = request.scope.get("route")
    route_key = getattr(route, "path", None) or request.url.path
    allowed, headers = upload_limiter.check(
        get_client_ip(request), request.method, route_key
    )
    for k, v in headers.items():
        response.headers[k] = v
    if not allowed:
        raise HTTPException(
            status_code=429,
            detail=upload_limiter.message,
            headers=headers,
        )


class AuthMiddleware:
    """Pure ASGI authentication middleware (SSE-safe; exempts localhost, static, /sync/*, /webdav/*)."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return

        method = (scope.get("method") or "GET").upper()
        path = scope.get("path") or "/"
        if method == "OPTIONS" or is_exempt_path(path) or is_authenticated_scope(scope):
            await self.app(scope, receive, send)
            return

        resp = JSONResponse(
            {"detail": "Autenticazione richiesta.", "error": "Autenticazione richiesta."},
            status_code=401,
        )
        await resp(scope, receive, send)


class SecurityHeadersMiddleware:
    """Pure ASGI security headers middleware (SSE-safe)."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return

        path = _normalize_request_path(scope.get("path") or "/")
        is_api = path == "/api" or path.startswith("/api/")

        async def send_wrapper(message: Message) -> None:
            if message.get("type") == "http.response.start":
                headers = MutableHeaders(scope=message)
                headers["X-Content-Type-Options"] = "nosniff"
                headers["X-Frame-Options"] = "DENY"
                headers["Referrer-Policy"] = "no-referrer"
                headers["Permissions-Policy"] = "geolocation=(), microphone=(), camera=()"
                if is_api:
                    headers["Content-Security-Policy"] = (
                        "default-src 'none'; frame-ancestors 'none'"
                    )
            await send(message)

        await self.app(scope, receive, send_wrapper)


router = APIRouter()


class LoginRequest(BaseModel):
    password: str = ""


@router.get("/api/auth/status")
def auth_status(request: Request) -> dict[str, Any]:
    pw_req = bool(get_app_password())
    local = is_localhost_request(request)
    authed = is_authenticated_request(request)
    return {
        "password_required": pw_req,
        "authenticated": authed,
        "is_localhost": local,
        "passwordRequired": pw_req,
        "isLocalhost": local,
    }


@router.post("/api/login")
def login(
    request: Request,
    payload: LoginRequest = Body(default_factory=LoginRequest),
) -> JSONResponse:
    allowed, rl_headers = login_limiter.check(
        get_client_ip(request), "POST", "/api/login"
    )
    if not allowed:
        return JSONResponse(
            {"detail": login_limiter.message, "error": login_limiter.message},
            status_code=429,
            headers=rl_headers,
        )

    expected = get_app_password()
    if not expected:
        return JSONResponse({"ok": True, "authenticated": True}, headers=rl_headers)

    if not hmac.compare_digest(
        payload.password.encode("utf-8"), expected.encode("utf-8")
    ):
        return JSONResponse(
            {"detail": "Password non corretta.", "error": "Password non corretta."},
            status_code=401,
            headers=rl_headers,
        )

    token = create_session()
    resp = JSONResponse({"ok": True, "authenticated": True}, headers=rl_headers)
    resp.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=token,
        httponly=True,
        samesite="lax",
        path="/",
        max_age=SESSION_TTL_SECONDS,
        secure=is_cookie_secure(),
    )
    return resp


@router.post("/api/logout")
def logout(request: Request) -> JSONResponse:
    token = request.cookies.get(SESSION_COOKIE_NAME)
    if token:
        with _SESSIONS_LOCK:
            _SESSIONS.pop(token, None)
    resp = JSONResponse({"ok": True})
    resp.delete_cookie(
        key=SESSION_COOKIE_NAME,
        path="/",
        httponly=True,
        samesite="lax",
        secure=is_cookie_secure(),
    )
    return resp
