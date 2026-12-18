"""Real Google AI plan quota for Teo, read from the Antigravity CLI.

`agy` pipes its session state (including `quota`: remaining fraction + reset time
per pool/window) as JSON to a user-configured `statusLine` command. That command
only runs in the interactive TUI, so we start a short-lived TUI session inside a
pseudo-terminal with a per-session `--settings` override (never saved), capture
the payload, then close the session. Nothing is sent to the model, so this does
not consume quota.
"""

import asyncio
import json
import os
import pty
import re
import select
import shlex
import signal
import time
from datetime import datetime, timedelta, timezone
from typing import Any

from .config import DATA_DIR
from .db import get_db, now_iso

POOL_LABELS = {"gemini": "Gemini", "3p": "Claude / terze parti"}
WINDOW_LABELS = {"5h": "Finestra 5 ore", "weekly": "Settimanale"}
WINDOW_HOURS = {"5h": 5.0, "weekly": 168.0}

MIN_REFRESH_INTERVAL = 90.0  # seconds between automatic refreshes
BACKGROUND_INTERVAL = 600.0  # periodic refresh

_cache: dict[str, Any] = {"ts": 0.0, "payload": None, "error": None}
_lock = asyncio.Lock()
_pending_task: asyncio.Task | None = None

_ANSI_ESCAPE_RE = re.compile(r"\x1B(?:[@-Z\\-_]|\[[0-?]*[ -/]*[@-~])")
_AUTH_ERROR_MARKERS = (
    "please sign in",
    "launch the cli without arguments to sign in",
    "not authenticated",
    "login required",
)


def _strip_ansi(raw: bytes) -> str:
    text = raw.decode("utf-8", errors="replace")
    text = _ANSI_ESCAPE_RE.sub("", text)
    return re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", text)


def _is_auth_or_missing_error(err: str | None) -> bool:
    low = (err or "").lower()
    return (
        "non autenticata" in low
        or "non trovata" in low
        or any(m in low for m in _AUTH_ERROR_MARKERS)
    )


def _load_cached_statusline() -> None:
    """Populate in-memory quota cache from disk snapshot at startup if available."""
    if _cache["payload"] is not None:
        return
    out_file = DATA_DIR / "quota_statusline.json"
    if not out_file.is_file():
        return
    try:
        data = json.loads(out_file.read_text(encoding="utf-8"))
        if isinstance(data, dict) and data.get("quota"):
            _cache["payload"] = data
            _cache["ts"] = out_file.stat().st_mtime
    except Exception:
        pass


def _agy_bin() -> str:
    from .agy_client import get_agy_bin

    return get_agy_bin()


def _capture_statusline_blocking(timeout: float = 30.0) -> dict[str, Any]:
    out_file = DATA_DIR / "quota_statusline.json"
    tmp_file = DATA_DIR / "quota_statusline.tmp.json"
    try:
        tmp_file.unlink()
    except FileNotFoundError:
        pass
    cmd = f"cat > {shlex.quote(str(tmp_file))}; echo Teo"
    settings = json.dumps({"statusLine": {"type": "command", "command": cmd}})
    agy_bin = _agy_bin()
    data_dir_str = str(DATA_DIR)

    pid, fd = pty.fork()
    if pid == 0:  # child: minimal pre-resolved exec
        os.environ["TERM"] = "xterm-256color"
        os.environ.setdefault("COLUMNS", "100")
        os.environ.setdefault("LINES", "30")
        try:
            os.chdir(data_dir_str)
            os.execvp(agy_bin, [agy_bin, "--settings", settings])
        finally:
            os._exit(127)

    payload: dict[str, Any] | None = None
    pty_chunks: list[str] = []
    pty_buf_len = 0
    auth_error_detected = False
    exit_code: int | None = None
    deadline = time.time() + timeout
    try:
        while time.time() < deadline:
            r, _, _ = select.select([fd], [], [], 0.4)
            if r:
                try:
                    raw = os.read(fd, 65536)
                    if not raw:
                        break
                    cleaned = _strip_ansi(raw)
                    if cleaned:
                        pty_chunks.append(cleaned)
                        pty_buf_len += len(cleaned)
                        while pty_buf_len > 4096 and len(pty_chunks) > 1:
                            dropped = pty_chunks.pop(0)
                            pty_buf_len -= len(dropped)
                        combined_low = "".join(pty_chunks).lower()
                        if any(marker in combined_low for marker in _AUTH_ERROR_MARKERS):
                            auth_error_detected = True
                            break
                except OSError:
                    break
            if tmp_file.exists():
                try:
                    data = json.loads(tmp_file.read_text(encoding="utf-8"))
                    if isinstance(data, dict) and data.get("quota"):
                        payload = data
                        if data.get("plan_tier"):
                            break
                        # account info may arrive in a later status update
                        deadline = min(deadline, time.time() + 3.0)
                except (json.JSONDecodeError, OSError):
                    pass
    finally:
        for _ in range(2):
            try:
                os.write(fd, b"\x04")
                time.sleep(0.25)
            except OSError:
                break
        try:
            os.killpg(pid, signal.SIGTERM)
        except (ProcessLookupError, PermissionError):
            pass
        time.sleep(0.3)
        try:
            os.killpg(pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass
        try:
            _, status = os.waitpid(pid, 0)
            if os.WIFEXITED(status):
                exit_code = os.WEXITSTATUS(status)
        except ChildProcessError:
            pass
        try:
            os.close(fd)
        except OSError:
            pass
        if payload is not None and tmp_file.exists():
            try:
                os.replace(tmp_file, out_file)
            except OSError:
                pass
        else:
            try:
                tmp_file.unlink()
            except FileNotFoundError:
                pass

    if auth_error_detected:
        raise RuntimeError(
            "CLI agy non autenticata sul server: esegui 'agy' sul server per effettuare il login."
        )

    if not payload:
        if exit_code == 127:
            raise RuntimeError("CLI agy non trovata nel PATH del servizio.")
        excerpt = " ".join("".join(pty_chunks).split())[-160:]
        if exit_code is not None and exit_code != 0:
            detail = f": {excerpt}" if excerpt else ""
            raise RuntimeError(f"CLI agy terminata con errore (exit {exit_code}){detail}")
        if excerpt:
            raise RuntimeError(f"La CLI agy non ha restituito dati di quota (timeout): {excerpt}")
        raise RuntimeError("La CLI agy non ha restituito dati di quota (timeout).")
    return payload


def _store_snapshot(quota: dict[str, Any]) -> None:
    ts = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    with get_db() as conn:
        for key, q in quota.items():
            conn.execute(
                "INSERT INTO quota_snapshots (ts, quota_key, remaining_fraction, reset_time) VALUES (?, ?, ?, ?)",
                (ts, key, float(q.get("remaining_fraction") or 0.0), q.get("reset_time") or ""),
            )
        conn.execute(
            "DELETE FROM quota_snapshots WHERE ts < ?",
            ((datetime.now(timezone.utc) - timedelta(days=21)).isoformat(),),
        )


async def refresh_quota(force: bool = False) -> dict[str, Any]:
    async with _lock:
        if not force and _cache["payload"] and time.time() - _cache["ts"] < MIN_REFRESH_INTERVAL:
            return _cache
        try:
            payload = await asyncio.to_thread(_capture_statusline_blocking)
            if not payload.get("plan_tier") and _cache.get("payload"):
                payload["plan_tier"] = _cache["payload"].get("plan_tier")
            _cache.update(ts=time.time(), payload=payload, error=None)
            await asyncio.to_thread(_store_snapshot, payload.get("quota") or {})
        except Exception as exc:  # keep last known data
            _cache["error"] = str(exc)
        return _cache


def schedule_refresh(delay: float = 20.0) -> None:
    """Refresh shortly after an AI call (debounced)."""
    global _pending_task
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return
    if _pending_task and not _pending_task.done():
        return

    async def _later():
        await asyncio.sleep(delay)
        await refresh_quota(force=False)

    _pending_task = loop.create_task(_later())


async def background_loop() -> None:
    _load_cached_statusline()
    while True:
        try:
            await refresh_quota(force=False)
        except Exception:
            pass
        sleep_s = (
            60.0
            if _cache["payload"] is None and not _is_auth_or_missing_error(_cache.get("error"))
            else BACKGROUND_INTERVAL
        )
        await asyncio.sleep(sleep_s)


# ---------------------------------------------------------------------------
# Forecasts
# ---------------------------------------------------------------------------


def _parse_utc(s: str) -> datetime | None:
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00"))
    except Exception:
        return None


def _local(dt: datetime) -> datetime:
    return dt.astimezone().replace(tzinfo=None)


GIORNI = ["lun", "mar", "mer", "gio", "ven", "sab", "dom"]


def _when(dt: datetime, now: datetime) -> str:
    loc = _local(dt)
    if loc.date() == _local(now).date():
        return f"oggi alle {loc.strftime('%H:%M')}"
    if loc.date() == (_local(now) + timedelta(days=1)).date():
        return f"domani alle {loc.strftime('%H:%M')}"
    return f"{GIORNI[loc.weekday()]} {loc.strftime('%d/%m alle %H:%M')}"


def _recent_rate_per_hour(key: str, reset_time: str, now: datetime, lookback_min: float = 60.0) -> float | None:
    """Consumption (fraction/hour) over the last `lookback_min` from stored snapshots of the same window."""
    since = (now - timedelta(minutes=lookback_min)).isoformat()
    with get_db() as conn:
        rows = conn.execute(
            "SELECT ts, remaining_fraction, reset_time FROM quota_snapshots "
            "WHERE quota_key = ? AND ts >= ? ORDER BY ts ASC",
            (key, since),
        ).fetchall()
    target = _parse_utc(reset_time)
    pts = []
    for r in rows:
        rt = _parse_utc(r["reset_time"])
        ts_dt = _parse_utc(r["ts"])
        if target and rt and ts_dt and abs((rt - target).total_seconds()) <= 180:
            pts.append((ts_dt, float(r["remaining_fraction"])))
    if len(pts) < 2:
        return None
    span_h = (pts[-1][0] - pts[0][0]).total_seconds() / 3600.0
    if span_h < 10 / 60:
        return None
    drop = sum(max(0.0, a[1] - b[1]) for a, b in zip(pts, pts[1:]))
    return drop / span_h


def _forecast(key: str, q: dict[str, Any], now: datetime) -> dict[str, Any]:
    pool, _, window = key.rpartition("-")
    frac = max(0.0, min(1.0, float(q.get("remaining_fraction") or 0.0)))
    reset = _parse_utc(q.get("reset_time") or "") or (now + timedelta(seconds=int(q.get("reset_in_seconds") or 0)))
    hours_total = WINDOW_HOURS.get(window, 5.0)
    start = reset - timedelta(hours=hours_total)
    elapsed_h = max(0.0, (now - start).total_seconds() / 3600.0)
    to_reset_h = max(0.0, (reset - now).total_seconds() / 3600.0)
    used = 1.0 - frac

    fc: dict[str, Any] = {"status": "ok", "eta": None, "projected_at_reset_pct": None}
    if frac <= 0.001:
        fc.update(status="exhausted", message=f"Quota esaurita. Si ricarica {_when(reset, now)}.")
        return fc

    if window == "weekly":
        elapsed_days = elapsed_h / 24.0
        avg_daily = used / max(1.0, elapsed_days)  # fraction per day
        fc["avg_daily_pct"] = round(avg_daily * 100, 1)
        projected = frac - avg_daily * (to_reset_h / 24.0)
        fc["projected_at_reset_pct"] = round(max(0.0, projected) * 100, 1)
        if avg_daily <= 0.0005:
            fc["message"] = f"Uso quasi nullo in questa settimana. Reset {_when(reset, now)}."
        else:
            days_left = frac / avg_daily
            eta = now + timedelta(days=days_left)
            if eta < reset:
                fc.update(status="warning", eta=eta.isoformat())
                fc["message"] = (
                    f"Con il tuo uso medio (~{avg_daily * 100:.1f}% al giorno) esaurisci la quota "
                    f"{_when(eta, now)}, prima del reset ({_when(reset, now)})."
                )
            else:
                fc["message"] = (
                    f"Uso medio ~{avg_daily * 100:.1f}% al giorno: arrivi al reset ({_when(reset, now)}) "
                    f"con circa il {fc['projected_at_reset_pct']:.0f}% rimanente."
                )
        return fc

    # 5-hour window: prefer the recent pace, fall back to the window average
    recent = _recent_rate_per_hour(key, q.get("reset_time") or "", now)
    avg_rate = used / max(0.25, elapsed_h) if elapsed_h > 0 else 0.0
    rate, basis = (recent, "ritmo dell'ultima ora") if recent is not None else (avg_rate, "ritmo medio della finestra")
    fc["rate_pct_per_hour"] = round(rate * 100, 1)
    projected = frac - rate * to_reset_h
    fc["projected_at_reset_pct"] = round(max(0.0, projected) * 100, 1)
    if rate <= 0.0005:
        fc["message"] = f"Nessun consumo recente. Si ricarica {_when(reset, now)}."
    else:
        eta = now + timedelta(hours=frac / rate)
        if eta < reset:
            fc.update(status="warning", eta=eta.isoformat())
            fc["message"] = (
                f"Al {basis} (~{rate * 100:.0f}%/h) finisci {_when(eta, now)}; "
                f"la finestra si ricarica {_when(reset, now)}."
            )
        else:
            fc["message"] = (
                f"Al {basis} (~{rate * 100:.0f}%/h) arrivi al reset ({_when(reset, now)}) "
                f"con circa il {fc['projected_at_reset_pct']:.0f}% rimanente."
            )
    return fc


def model_pool(model_id: str) -> str:
    return "gemini" if (model_id or "").lower().startswith("gemini") else "3p"


def build_quota_report() -> dict[str, Any]:
    _load_cached_statusline()
    payload = _cache.get("payload")
    now = datetime.now(timezone.utc)
    report: dict[str, Any] = {
        "available": bool(payload),
        "error": _cache.get("error"),
        "updated_at": datetime.fromtimestamp(_cache["ts"], timezone.utc).isoformat() if _cache["ts"] else None,
        "plan_tier": (payload or {}).get("plan_tier"),
        "pools": [],
    }
    if not payload:
        return report

    quota = payload.get("quota") or {}
    pools: dict[str, dict[str, Any]] = {}
    for key, q in quota.items():
        pool, _, window = key.rpartition("-")
        p = pools.setdefault(pool, {"id": pool, "label": POOL_LABELS.get(pool, pool), "windows": []})
        reset = _parse_utc(q.get("reset_time") or "")
        p["windows"].append(
            {
                "key": key,
                "window": window,
                "label": WINDOW_LABELS.get(window, window),
                "remaining_pct": round(max(0.0, min(1.0, float(q.get("remaining_fraction") or 0))) * 100, 1),
                "reset_at": _local(reset).isoformat() if reset else None,
                "reset_in_seconds": int(max(0, (reset - now).total_seconds())) if reset else None,
                "forecast": _forecast(key, q, now),
            }
        )
    order = {"5h": 0, "weekly": 1}
    for p in pools.values():
        p["windows"].sort(key=lambda w: order.get(w["window"], 9))
    report["pools"] = sorted(pools.values(), key=lambda p: 0 if p["id"] == "gemini" else 1)
    return report
