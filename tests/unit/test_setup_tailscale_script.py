"""Unit tests for setup-tailscale.sh and install-cachyos.sh integration."""

from __future__ import annotations

import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

TEO_ROOT = Path(__file__).resolve().parent.parent.parent
if str(TEO_ROOT) not in sys.path:
    sys.path.insert(0, str(TEO_ROOT))

SETUP_SCRIPT = TEO_ROOT / "setup-tailscale.sh"
INSTALL_SCRIPT = TEO_ROOT / "install-cachyos.sh"


class SetupTailscaleScriptTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp_dir = Path(tempfile.mkdtemp(dir="/tmp", prefix="teo_setup_ts_"))

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def test_bash_syntax_valid(self) -> None:
        for script in (SETUP_SCRIPT, INSTALL_SCRIPT):
            self.assertTrue(script.is_file(), f"Missing script: {script}")
            res = subprocess.run(
                ["bash", "-n", str(script)],
                capture_output=True,
                text=True,
                timeout=10,
            )
            self.assertEqual(res.returncode, 0, f"bash -n failed for {script}: {res.stderr}")

    def test_help_flag_exits_zero(self) -> None:
        res = subprocess.run(
            [str(SETUP_SCRIPT), "--help"],
            capture_output=True,
            text=True,
            timeout=10,
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        for flag in ("--role", "--check", "--rclone-remote", "--materials-path"):
            self.assertIn(flag, res.stdout)

    def test_invalid_role_fails_cleanly(self) -> None:
        res = subprocess.run(
            [str(SETUP_SCRIPT), "--role", "invalid"],
            capture_output=True,
            text=True,
            timeout=10,
        )
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("Ruolo non valido", res.stderr)

    def test_check_mode_with_isolated_temp_db(self) -> None:
        db_path = self.tmp_dir / "isolated.db"
        secret_tok = "super-secret-token-value-12345"

        conn = sqlite3.connect(db_path)
        conn.execute(
            "CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT NOT NULL, updated_at TEXT NOT NULL DEFAULT '')"
        )
        conn.executemany(
            "INSERT INTO settings (key, value, updated_at) VALUES (?, ?, ?)",
            [
                ("sync_enabled", "false", ""),
                ("sync_server_url", "", ""),
                ("sync_token", secret_tok, ""),
                ("sync_device_id", "porta-test", ""),
                ("sync_fallback_rclone", "gdrive:TeoSync", ""),
                ("materials_path", "/tmp/mat", ""),
                ("vault_path", "/tmp/vault", ""),
            ],
        )
        conn.commit()
        conn.close()

        before_bytes = db_path.read_bytes()
        before_mtime_ns = db_path.stat().st_mtime_ns

        env = os.environ.copy()
        env["TEO_DB_PATH"] = str(db_path)
        res = subprocess.run(
            [str(SETUP_SCRIPT), "--check"],
            capture_output=True,
            text=True,
            env=env,
            timeout=20,
        )

        combined = res.stdout + "\n" + res.stderr
        self.assertIn("Diagnostica (sola lettura)", res.stdout)
        self.assertIn("porta-test", res.stdout)
        self.assertIn("gdrive:TeoSync", res.stdout)
        self.assertIn("/tmp/mat", res.stdout)
        self.assertNotIn(secret_tok, combined)
        self.assertEqual(db_path.read_bytes(), before_bytes)
        self.assertEqual(db_path.stat().st_mtime_ns, before_mtime_ns)

    def test_check_mode_detects_empty_rclone_token_as_error(self) -> None:
        db_path = self.tmp_dir / "isolated_rclone.db"
        conn = sqlite3.connect(db_path)
        conn.execute(
            "CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT NOT NULL, updated_at TEXT NOT NULL DEFAULT '')"
        )
        conn.executemany(
            "INSERT INTO settings (key, value, updated_at) VALUES (?, ?, ?)",
            [
                ("sync_enabled", "false", ""),
                ("sync_server_url", "", ""),
                ("sync_token", "", ""),
                ("sync_device_id", "fisso", ""),
                ("sync_fallback_rclone", "gdrive:TeoSync", ""),
            ],
        )
        conn.commit()
        conn.close()

        rclone_conf = self.tmp_dir / "rclone.conf"
        rclone_conf.write_text("[gdrive]\ntype = drive\n", encoding="utf-8")
        before_rclone = rclone_conf.read_text(encoding="utf-8")

        env = os.environ.copy()
        env["TEO_DB_PATH"] = str(db_path)
        env["RCLONE_CONFIG"] = str(rclone_conf)
        res = subprocess.run(
            [str(SETUP_SCRIPT), "--check"],
            capture_output=True,
            text=True,
            env=env,
            timeout=20,
        )

        self.assertNotEqual(res.returncode, 0)
        self.assertIn("token OAuth mancante o scaduto", res.stderr)
        self.assertEqual(rclone_conf.read_text(encoding="utf-8"), before_rclone)

        script_text = SETUP_SCRIPT.read_text(encoding="utf-8")
        self.assertIn("rclone config update", script_text)
        self.assertIn("rclone config reconnect", script_text)

    def test_install_cachyos_references_setup_tailscale(self) -> None:
        content = INSTALL_SCRIPT.read_text(encoding="utf-8")
        self.assertIn('chmod +x', content)
        self.assertIn('setup-tailscale.sh', content)
        self.assertIn('--role client', content)


if __name__ == "__main__":
    unittest.main()
