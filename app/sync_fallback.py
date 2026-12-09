"""On-demand Google Drive DB sync fallback via rclone for Teo.

Used only when the primary HTTP sync server is unreachable (e.g., Debian server off).
Each device pushes its own compressed full snapshot (`devices/<device_id>.json.gz`)
and pulls + merges all peer snapshots using `merge_sync_payload()`.
"""

import gzip
import json
import logging
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from .db import get_db, get_sync_dump_payload, merge_sync_payload, now_iso

logger = logging.getLogger("teo.sync.fallback")

RCLONE_TIMEOUT = 25.0
DEVICES_SUBDIR = "devices"
_CONTROL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f]")
_SAFE_DEVICE_RE = re.compile(r"[^A-Za-z0-9_-]+")


def is_rclone_available() -> bool:
    """Return True if the `rclone` binary is available on PATH."""
    return shutil.which("rclone") is not None


def sanitize_device_id(device_id: str) -> str:
    """Normalize a device identifier to a safe filename stem."""
    cleaned = _SAFE_DEVICE_RE.sub("-", (device_id or "").strip()).strip("-")
    return cleaned or "device"


def validate_remote(remote: str) -> str:
    """Validate an rclone remote path (e.g. `gdrive:TeoSync`) against flag injection."""
    val = (remote or "").strip().rstrip("/")
    if not val:
        raise ValueError("Remote rclone non configurato")
    if val.startswith("-"):
        raise ValueError("Remote rclone non valido (non può iniziare con '-')")
    if _CONTROL_CHARS_RE.search(val):
        raise ValueError("Remote rclone contiene caratteri non validi")
    if ":" not in val:
        raise ValueError("Remote rclone non valido (formato atteso: remote:percorso)")
    remote_name = val.split(":", 1)[0].strip()
    if not remote_name:
        raise ValueError("Nome remote rclone mancante")
    return val


def _run_rclone(args: list[str], timeout: float) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["rclone", *args],
        capture_output=True,
        text=True,
        timeout=timeout,
        shell=False,
    )


def sync_via_rclone(
    remote: str,
    device_id: str,
    direction: str = "both",
    timeout: float = RCLONE_TIMEOUT,
) -> dict[str, Any]:
    """Run an on-demand pull/push DB sync against an rclone remote directory."""
    if direction not in ("pull", "push", "both"):
        return {
            "ok": False,
            "error": "direction non valida",
            "auth_error": False,
            "synced_at": None,
            "via": "rclone_fallback",
        }

    try:
        clean_remote = validate_remote(remote)
    except ValueError as exc:
        return {
            "ok": False,
            "error": str(exc),
            "auth_error": False,
            "synced_at": None,
            "via": "rclone_fallback",
        }

    if not is_rclone_available():
        return {
            "ok": False,
            "error": "rclone non installato su questa macchina",
            "auth_error": False,
            "synced_at": None,
            "via": "rclone_fallback",
        }

    safe_dev = sanitize_device_id(device_id)
    remote_devices = f"{clean_remote}/{DEVICES_SUBDIR}"
    merged_peers = 0

    try:
        with tempfile.TemporaryDirectory(prefix="teo-rclone-sync-") as tmp_dir:
            tmp_root = Path(tmp_dir)

            if direction in ("pull", "both"):
                pull_dir = tmp_root / "pull"
                pull_dir.mkdir(parents=True, exist_ok=True)
                res = _run_rclone(
                    [
                        "copy",
                        remote_devices,
                        str(pull_dir),
                        "--include",
                        "*.json.gz",
                        "--contimeout",
                        "8s",
                        "--timeout",
                        "15s",
                        "--retries",
                        "1",
                        "--low-level-retries",
                        "1",
                    ],
                    timeout=timeout,
                )
                if res.returncode != 0:
                    err_msg = (res.stderr or res.stdout or "").strip() or f"rclone exit {res.returncode}"
                    # If the remote folder doesn't exist yet and we are pushing, allow creating it on push.
                    is_missing_dir = "directory not found" in err_msg.lower() or "not found" in err_msg.lower()
                    if not (direction == "both" and is_missing_dir):
                        return {
                            "ok": False,
                            "error": f"rclone pull fallito: {err_msg}",
                            "auth_error": False,
                            "synced_at": None,
                            "via": "rclone_fallback",
                        }

                own_filename = f"{safe_dev}.json.gz"
                for snap_path in sorted(pull_dir.glob("*.json.gz")):
                    if snap_path.name == own_filename:
                        continue
                    try:
                        with gzip.open(snap_path, "rt", encoding="utf-8") as gz:
                            payload = json.load(gz)
                        if isinstance(payload, dict):
                            with get_db() as conn:
                                merge_sync_payload(conn, payload)
                            merged_peers += 1
                    except Exception as exc:
                        logger.warning(f"[sync-fallback] Snapshot ignorato ({snap_path.name}): {exc}")

            if direction in ("push", "both"):
                push_dir = tmp_root / "push"
                push_dir.mkdir(parents=True, exist_ok=True)
                snap_file = push_dir / f"{safe_dev}.json.gz"
                with get_db() as conn:
                    payload = get_sync_dump_payload(conn)
                payload["device_id"] = safe_dev
                payload["exported_at"] = now_iso()
                with gzip.open(snap_file, "wt", encoding="utf-8") as gz:
                    json.dump(payload, gz, ensure_ascii=False)

                res = _run_rclone(
                    [
                        "copyto",
                        str(snap_file),
                        f"{remote_devices}/{safe_dev}.json.gz",
                        "--contimeout",
                        "8s",
                        "--timeout",
                        "15s",
                        "--retries",
                        "1",
                        "--low-level-retries",
                        "1",
                    ],
                    timeout=timeout,
                )
                if res.returncode != 0:
                    err_msg = (res.stderr or res.stdout or "").strip() or f"rclone exit {res.returncode}"
                    return {
                        "ok": False,
                        "error": f"rclone push fallito: {err_msg}",
                        "auth_error": False,
                        "synced_at": None,
                        "via": "rclone_fallback",
                    }

        synced_at = now_iso()
        logger.info(f"[sync-fallback] Completata ({direction}, peers={merged_peers}) @ {synced_at}")
        return {
            "ok": True,
            "error": None,
            "auth_error": False,
            "synced_at": synced_at,
            "via": "rclone_fallback",
            "merged_peers": merged_peers,
        }
    except subprocess.TimeoutExpired:
        return {
            "ok": False,
            "error": "Timeout connessione Google Drive (rclone)",
            "auth_error": False,
            "synced_at": None,
            "via": "rclone_fallback",
        }
    except Exception as exc:
        return {
            "ok": False,
            "error": str(exc),
            "auth_error": False,
            "synced_at": None,
            "via": "rclone_fallback",
        }
