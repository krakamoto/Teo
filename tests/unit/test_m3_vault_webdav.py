"""Unit tests for Milestone M3 (Vault maintenance tools & integrated WebDAV server)."""

from __future__ import annotations

import asyncio
import base64
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

TEO_ROOT = Path(__file__).resolve().parent.parent.parent
if str(TEO_ROOT) not in sys.path:
    sys.path.insert(0, str(TEO_ROOT))

_BOOT_TMP_DIR = Path(tempfile.mkdtemp(dir="/tmp", prefix="teo_m3_boot_"))
os.environ["TEO_DB_PATH"] = str(_BOOT_TMP_DIR / "boot.db")

import app.config as app_config  # noqa: E402
import app.db as app_db  # noqa: E402
import app.main as app_main  # noqa: E402
import app.obsidian as obsidian  # noqa: E402
import app.vault_maintenance as vault_maintenance  # noqa: E402
from test_m1_foundation import ASGITestClient  # noqa: E402


async def _raw_webdav(
    method: str,
    path: str,
    *,
    headers: dict[str, str] | None = None,
    body: bytes = b"",
) -> tuple[int, dict[str, str], bytes]:
    raw_headers = [(k.lower().encode("latin-1"), v.encode("latin-1")) for k, v in (headers or {}).items()]
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": method.upper(),
        "scheme": "http",
        "path": path,
        "raw_path": path.encode("latin-1"),
        "query_string": b"",
        "headers": raw_headers,
        "client": ("192.168.1.50", 54321),
        "server": ("127.0.0.1", 8765),
    }
    sent = False

    async def receive():
        nonlocal sent
        if not sent:
            sent = True
            return {"type": "http.request", "body": body, "more_body": False}
        return {"type": "http.disconnect"}

    status_code = 500
    resp_headers: dict[str, str] = {}
    parts: list[bytes] = []

    async def send(message):
        nonlocal status_code
        if message["type"] == "http.response.start":
            status_code = message["status"]
            resp_headers.update(
                {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in message.get("headers", [])}
            )
        elif message["type"] == "http.response.body":
            parts.append(message.get("body", b""))

    await app_main.app(scope, receive, send)
    return status_code, resp_headers, b"".join(parts)


class M3VaultAndWebdavTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(dir="/tmp", prefix="teo_m3_test_"))
        self.db_path = self.tmp / "study.db"
        self.vault_dir = self.tmp / "vault"
        self.vault_dir.mkdir(parents=True, exist_ok=True)
        self.backups_dir = self.tmp / "backups"

        self._orig_paths = (
            app_config.DB_PATH,
            app_db.DB_PATH,
            app_config.BACKUPS_DIR,
            obsidian.BACKUPS_DIR,
        )
        app_config.DB_PATH = self.db_path
        app_db.DB_PATH = self.db_path
        app_config.BACKUPS_DIR = self.backups_dir
        obsidian.BACKUPS_DIR = self.backups_dir

        app_db.init_db()
        with app_db.get_db() as conn:
            app_db.set_setting(conn, "vault_path", str(self.vault_dir))

        self.client = ASGITestClient(app_main.app)
        self._orig_env = {
            k: os.environ.get(k) for k in ("WEBDAV_ENABLED", "WEBDAV_USERNAME", "WEBDAV_PASSWORD")
        }

    def tearDown(self) -> None:
        for k, v in self._orig_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        (
            app_config.DB_PATH,
            app_db.DB_PATH,
            app_config.BACKUPS_DIR,
            obsidian.BACKUPS_DIR,
        ) = self._orig_paths
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_index_canonical_dedup_and_auto_update(self) -> None:
        subj = self.vault_dir / "Uni" / "Analisi"
        subj.mkdir(parents=True, exist_ok=True)
        (subj / "Limiti.md").write_text("---\ntitle: Limiti\n---\nVecchio duplicato.", encoding="utf-8")
        (subj / "001 Limiti.md").write_text(
            "---\ntitle: Limiti\ntags: [limiti]\n---\n# Limiti\n\nDefinizione rigorosa.\n",
            encoding="utf-8",
        )

        res = vault_maintenance.rebuild_subject_index(self.vault_dir, "Uni/Analisi", "Analisi")
        self.assertEqual(res["note_count"], 1)
        idx_text = (subj / "_Indice.md").read_text(encoding="utf-8")
        self.assertIn("[[001 Limiti]]", idx_text)
        self.assertNotIn("[[Limiti]]", idx_text)

        # Auto-rebuild on save_lesson_to_vault
        obsidian.save_lesson_to_vault(
            vault_root=self.vault_dir,
            course_name="Analisi",
            course_folder="Uni/Analisi",
            obsidian_rel_path="",
            number_prefix="002",
            title="Derivate",
            status="completata",
            content_md="Rapporto incrementale.",
        )
        idx_text2 = (subj / "_Indice.md").read_text(encoding="utf-8")
        self.assertIn("[[002 Derivate]]", idx_text2)

    def test_clean_and_normalize_wikilinks_dry_run_and_apply(self) -> None:
        subj = self.vault_dir / "Uni" / "Fisica"
        att = subj / "Allegati"
        att.mkdir(parents=True, exist_ok=True)
        (att / "schema.png").write_bytes(b"PNGDATA")
        (subj / "001 Cinematica.md").write_text("---\ntitle: Cinematica\n---\nMoto.", encoding="utf-8")
        note2 = subj / "002 Dinamica.md"
        note2.write_text(
            "Vedi [[Cinematica|moto]], [[Nota Inesistente|concetto]], [[Altra Mancante]] e ![[schema.png]].\n",
            encoding="utf-8",
        )

        # Normalize dry-run -> no change
        norm_dry = self.client.request(
            "POST",
            "/api/vault/normalize-links",
            json_body={"folder": "Uni/Fisica", "dry_run": True},
        ).json()
        self.assertEqual(norm_dry["updated_links"], 1)
        self.assertIn("[[Cinematica|moto]]", note2.read_text(encoding="utf-8"))

        # Normalize apply
        self.client.request(
            "POST",
            "/api/vault/normalize-links",
            json_body={"folder": "Uni/Fisica", "dry_run": False, "rebuild_indexes": True},
        )
        self.assertIn("[[001 Cinematica|moto]]", note2.read_text(encoding="utf-8"))

        # Clean dry-run -> 2 broken links detected, file untouched
        clean_dry = self.client.request(
            "POST",
            "/api/vault/clean-links",
            json_body={"folder": "Uni/Fisica", "dry_run": True},
        ).json()
        self.assertEqual(clean_dry["removed_links"], 2)
        self.assertIn("[[Altra Mancante]]", note2.read_text(encoding="utf-8"))

        # Clean apply -> orphans converted to text, valid wikilink & embed preserved
        self.client.request(
            "POST",
            "/api/vault/clean-links",
            json_body={"folder": "Uni/Fisica", "dry_run": False},
        )
        cleaned = note2.read_text(encoding="utf-8")
        self.assertIn("[[001 Cinematica|moto]]", cleaned)
        self.assertIn("![[schema.png]]", cleaned)
        self.assertIn("concetto", cleaned)
        self.assertIn("Altra Mancante", cleaned)
        self.assertNotIn("[[Nota Inesistente", cleaned)
        self.assertNotIn("[[Altra Mancante]]", cleaned)

    def test_renumber_notes_dry_run_and_apply_updates_db_and_links(self) -> None:
        subj = self.vault_dir / "Uni" / "Algebra"
        subj.mkdir(parents=True, exist_ok=True)
        (subj / "002 Gruppi.md").write_text("---\ntitle: Gruppi\n---\nDefinizione.", encoding="utf-8")
        (subj / "005 Anelli.md").write_text(
            "---\ntitle: Anelli\n---\nEstende [[002 Gruppi]].", encoding="utf-8"
        )

        with app_db.get_db() as conn:
            cid = app_db.new_id()
            lid = app_db.new_id()
            ts = app_db.now_iso()
            conn.execute(
                "INSERT INTO courses (id, name, obsidian_folder, created_at) VALUES (?, 'Algebra', 'Uni/Algebra', ?)",
                (cid, ts),
            )
            conn.execute(
                "INSERT INTO lessons (id, course_id, position, number_prefix, title, status, obsidian_rel_path, created_at, updated_at) "
                "VALUES (?, ?, 1, '005', 'Anelli', 'completata', 'Uni/Algebra/005 Anelli.md', ?, ?)",
                (lid, cid, ts, ts),
            )

        dry = self.client.request(
            "POST",
            "/api/vault/renumber",
            json_body={"folder": "Uni/Algebra", "dry_run": True},
        ).json()
        self.assertEqual(dry["renamed_count"], 2)
        self.assertTrue((subj / "005 Anelli.md").is_file())

        applied = self.client.request(
            "POST",
            "/api/vault/renumber",
            json_body={"folder": "Uni/Algebra", "dry_run": False},
        ).json()
        self.assertEqual(applied["renamed_count"], 2)
        self.assertTrue((subj / "001 Gruppi.md").is_file())
        self.assertTrue((subj / "002 Anelli.md").is_file())
        self.assertIn("[[001 Gruppi]]", (subj / "002 Anelli.md").read_text(encoding="utf-8"))

        with app_db.get_db() as conn:
            lrow = conn.execute("SELECT number_prefix, obsidian_rel_path FROM lessons WHERE id = ?", (lid,)).fetchone()
            self.assertEqual(lrow["number_prefix"], "002")
            self.assertEqual(lrow["obsidian_rel_path"], "Uni/Algebra/002 Anelli.md")

    def test_webdav_disabled_auth_crud_and_auto_clean_links(self) -> None:
        os.environ["WEBDAV_ENABLED"] = "false"
        st, _, _ = asyncio.run(_raw_webdav("OPTIONS", "/webdav"))
        self.assertEqual(st, 404)

        os.environ["WEBDAV_ENABLED"] = "true"
        os.environ["WEBDAV_USERNAME"] = "teo"
        os.environ["WEBDAV_PASSWORD"] = "segreto123"

        # 401 without Basic auth
        st, hdrs, _ = asyncio.run(_raw_webdav("PROPFIND", "/webdav"))
        self.assertEqual(st, 401)
        self.assertIn("Basic", hdrs.get("www-authenticate", ""))

        auth_val = "Basic " + base64.b64encode(b"teo:segreto123").decode("ascii")
        h_auth = {"authorization": auth_val}

        # OPTIONS
        st, hdrs, _ = asyncio.run(_raw_webdav("OPTIONS", "/webdav", headers=h_auth))
        self.assertEqual(st, 200)
        self.assertIn("PROPFIND", hdrs.get("allow", ""))

        # Path traversal blocked
        st, _, _ = asyncio.run(_raw_webdav("GET", "/webdav/../etc/passwd", headers=h_auth))
        self.assertIn(st, (400, 403, 404))

        # MKCOL + PUT + GET + HEAD + PROPFIND
        st, _, _ = asyncio.run(_raw_webdav("MKCOL", "/webdav/Materia", headers=h_auth))
        self.assertEqual(st, 201)

        st, _, _ = asyncio.run(
            _raw_webdav("PUT", "/webdav/Materia/NotaA.md", headers=h_auth, body=b"# Nota A\nVedi [[NotaB]].")
        )
        self.assertEqual(st, 201)
        st, _, _ = asyncio.run(
            _raw_webdav("PUT", "/webdav/Materia/NotaB.md", headers=h_auth, body=b"# Nota B")
        )
        self.assertEqual(st, 201)

        st, _, body = asyncio.run(_raw_webdav("GET", "/webdav/Materia/NotaA.md", headers=h_auth))
        self.assertEqual(st, 200)
        self.assertIn(b"[[NotaB]]", body)

        st, _, xml_bytes = asyncio.run(
            _raw_webdav("PROPFIND", "/webdav/Materia", headers={**h_auth, "depth": "1"})
        )
        self.assertEqual(st, 207)
        self.assertIn(b"NotaA.md", xml_bytes)
        self.assertIn(b"NotaB.md", xml_bytes)

        # COPY + MOVE + DELETE triggers auto-clean of orphan wikilink [[NotaB]]
        st, _, _ = asyncio.run(
            _raw_webdav(
                "COPY",
                "/webdav/Materia/NotaB.md",
                headers={**h_auth, "destination": "/webdav/Materia/NotaB_copia.md"},
            )
        )
        self.assertEqual(st, 201)

        st, _, _ = asyncio.run(_raw_webdav("DELETE", "/webdav/Materia/NotaB.md", headers=h_auth))
        self.assertEqual(st, 204)

        nota_a = (self.vault_dir / "Materia" / "NotaA.md").read_text(encoding="utf-8")
        self.assertNotIn("[[NotaB]]", nota_a)
        self.assertIn("NotaB", nota_a)

    def test_webdav_root_override_serves_parent_while_vault_path_points_to_subdir(self) -> None:
        parent_root = self.tmp / "obsidian-vault"
        uni_dir = parent_root / "uni"
        uni_dir.mkdir(parents=True, exist_ok=True)
        (uni_dir / "test.md").write_text("# Test WebDAV Root\n", encoding="utf-8")

        with app_db.get_db() as conn:
            app_db.set_setting(conn, "vault_path", str(uni_dir))

        prev_env = {k: os.environ.get(k) for k in ("WEBDAV_ENABLED", "WEBDAV_USERNAME", "WEBDAV_PASSWORD", "WEBDAV_ROOT")}
        try:
            os.environ["WEBDAV_ENABLED"] = "true"
            os.environ["WEBDAV_USERNAME"] = "uniai"
            os.environ["WEBDAV_PASSWORD"] = "segreto123"
            os.environ["WEBDAV_ROOT"] = str(parent_root)

            auth_val = "Basic " + base64.b64encode(b"uniai:segreto123").decode("ascii")
            st, _, body = asyncio.run(
                _raw_webdav("GET", "/webdav/uni/test.md", headers={"authorization": auth_val})
            )
            self.assertEqual(st, 200)
            self.assertIn(b"Test WebDAV Root", body)
        finally:
            for k, v in prev_env.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v
