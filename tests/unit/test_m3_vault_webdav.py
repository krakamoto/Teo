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

import yaml
from unittest import mock

import app.config as app_config  # noqa: E402
import app.db as app_db  # noqa: E402
import app.main as app_main  # noqa: E402
import app.obsidian as obsidian  # noqa: E402
import app.prompts as app_prompts  # noqa: E402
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

    def test_sanitize_obsidian_title_and_filename(self) -> None:
        self.assertEqual(
            obsidian.sanitize_obsidian_title("Tensori: prodotto diadico"),
            "Tensori - prodotto diadico",
        )
        self.assertEqual(
            obsidian.sanitize_obsidian_title("A: B: C"),
            "A - B - C",
        )
        self.assertEqual(
            obsidian.sanitize_obsidian_title(": Titolo iniziale :"),
            "Titolo iniziale",
        )
        self.assertEqual(
            obsidian.sanitize_obsidian_title("Capitolo 1 - : Introduzione"),
            "Capitolo 1 - Introduzione",
        )
        self.assertEqual(
            obsidian.sanitize_obsidian_title('Test \\/*?"<>|#^[x]'),
            "Test x",
        )
        self.assertEqual(
            obsidian.sanitize_obsidian_title("Sistema massa-molla-smorzatore: analisi"),
            "Sistema massa-molla-smorzatore - analisi",
        )
        self.assertEqual(
            obsidian.sanitize_obsidian_title('::/*?"<>|#'),
            "Lezione",
        )
        self.assertEqual(
            obsidian.sanitize_filename("Titolo: parte"),
            "Titolo - parte",
        )

    def test_save_lesson_to_vault_sanitizes_and_updates_in_place_without_duplicates(self) -> None:
        course_dir = self.vault_dir / "Uni" / "Scienza"
        course_dir.mkdir(parents=True, exist_ok=True)

        # 1. Creating a new note with ':' produces clean filename, YAML title, and YAML aliases
        res_new = obsidian.save_lesson_to_vault(
            vault_root=self.vault_dir,
            course_name="Scienza",
            course_folder="Uni/Scienza",
            obsidian_rel_path="",
            number_prefix="001",
            title="Tensori: prodotto diadico",
            status="da_fare",
            content_md="# Contenuto\nTesto.",
        )
        self.assertFalse(res_new["updated_existing"])
        self.assertEqual(res_new["rel_path"], "Uni/Scienza/001 Tensori - prodotto diadico.md")
        raw_new = (self.vault_dir / res_new["rel_path"]).read_text(encoding="utf-8")
        meta_new, _ = obsidian.parse_frontmatter(raw_new)
        self.assertEqual(meta_new["title"], "Tensori - prodotto diadico")
        self.assertEqual(meta_new["aliases"], ["Tensori - prodotto diadico"])

        # 2. Existing legacy note saved previously without '-' matches in-place instead of duplicating
        legacy_path = course_dir / "002 Deformazioni infinitesime significato fisico.md"
        legacy_path.write_text("---\ntitle: 'Deformazioni infinitesime: significato fisico'\n---\n\nVecchio\n", encoding="utf-8")
        res_legacy = obsidian.save_lesson_to_vault(
            vault_root=self.vault_dir,
            course_name="Scienza",
            course_folder="Uni/Scienza",
            obsidian_rel_path="",
            number_prefix="002",
            title="Deformazioni infinitesime: significato fisico",
            status="in_corso",
            content_md="Aggiornato",
        )
        self.assertTrue(res_legacy["updated_existing"])
        self.assertEqual(res_legacy["rel_path"], "Uni/Scienza/002 Deformazioni infinitesime significato fisico.md")
        self.assertFalse((course_dir / "002 Deformazioni infinitesime - significato fisico.md").exists())
        meta_legacy, _ = obsidian.parse_frontmatter(legacy_path.read_text(encoding="utf-8"))
        self.assertEqual(meta_legacy["title"], "Deformazioni infinitesime - significato fisico")

        # 3. Existing note on Linux with ':' in filename gets renamed safely and updated
        colon_path = course_dir / "003 Equilibrio: Cauchy.md"
        colon_path.write_text("---\ntitle: 'Equilibrio: Cauchy'\n---\n\nVecchio\n", encoding="utf-8")
        res_colon = obsidian.save_lesson_to_vault(
            vault_root=self.vault_dir,
            course_name="Scienza",
            course_folder="Uni/Scienza",
            obsidian_rel_path="Uni/Scienza/003 Equilibrio: Cauchy.md",
            number_prefix="003",
            title="Equilibrio: Cauchy",
            status="completata",
            content_md="Nuovo contenuto",
        )
        self.assertTrue(res_colon["updated_existing"])
        self.assertEqual(res_colon["rel_path"], "Uni/Scienza/003 Equilibrio - Cauchy.md")
        self.assertFalse(colon_path.exists())
        renamed = self.vault_dir / res_colon["rel_path"]
        self.assertTrue(renamed.is_file())
        meta_renamed, _ = obsidian.parse_frontmatter(renamed.read_text(encoding="utf-8"))
        self.assertEqual(meta_renamed["title"], "Equilibrio - Cauchy")

    def test_api_lessons_and_syllabus_sanitize_titles_and_reject_invalid(self) -> None:
        course_folder = "Uni/Analisi"
        (self.vault_dir / course_folder).mkdir(parents=True, exist_ok=True)
        c_res = self.client.post(
            "/api/courses",
            json_body={"name": "Analisi", "obsidian_folder": course_folder, "description": ""},
        )
        self.assertEqual(c_res.status_code, 200)
        cid = c_res.json()["course"]["id"]

        # POST /api/courses/{cid}/lessons sanitizes ':'
        l_res = self.client.post(
            f"/api/courses/{cid}/lessons",
            json_body={"title": "Limiti: forme indeterminate?", "number_prefix": "001"},
        )
        self.assertEqual(l_res.status_code, 200)
        lesson = l_res.json()["lesson"]
        self.assertEqual(lesson["title"], "Limiti - forme indeterminate")
        lid = lesson["id"]

        # POST with only forbidden characters returns 400
        bad_res = self.client.post(
            f"/api/courses/{cid}/lessons",
            json_body={"title": "::/*?#", "number_prefix": "002"},
        )
        self.assertEqual(bad_res.status_code, 400)

        # PATCH /api/lessons/{lid} sanitizes ':' and rejects empty/invalid
        p_res = self.client.request(
            "PATCH",
            f"/api/lessons/{lid}",
            json_body={"title": "Derivate: regole [base]"},
        )
        self.assertEqual(p_res.status_code, 200)
        self.assertEqual(p_res.json()["lesson"]["title"], "Derivate - regole base")

        bad_patch = self.client.request(
            "PATCH",
            f"/api/lessons/{lid}",
            json_body={"title": ":::**"},
        )
        self.assertEqual(bad_patch.status_code, 400)

        # POST /api/courses/{cid}/propose-syllabus sanitizes returned & saved lessons
        async def fake_syllabus(*args, **kwargs):
            return (
                {
                    "lessons": [
                        {
                            "number_prefix": "002",
                            "title": "Integrali: definizione di Riemann",
                            "summary": "Sommario",
                        }
                    ]
                },
                {"input_tokens": 1, "output_tokens": 1},
            )

        with mock.patch("app.agy_client.run_prompt_json", side_effect=fake_syllabus):
            syl_res = self.client.post(
                f"/api/courses/{cid}/propose-syllabus",
                json_body={"source_type": "raw_text", "raw_text": "Lezione 2: Integrali", "create_lessons": True},
            )
        self.assertEqual(syl_res.status_code, 200)
        self.assertEqual(syl_res.json()["lessons"][0]["title"], "Integrali - definizione di Riemann")
        with app_db.get_db() as conn:
            titles = [r["title"] for r in conn.execute("SELECT title FROM lessons WHERE course_id = ? ORDER BY position", (cid,)).fetchall()]
        self.assertIn("Integrali - definizione di Riemann", titles)

    def test_vault_maintenance_renumber_and_realign_clean_unsafe_filenames(self) -> None:
        subj = self.vault_dir / "Uni" / "Meccanica"
        subj.mkdir(parents=True, exist_ok=True)
        bad_file = subj / "002 Statica: corpi rigidi.md"
        bad_file.write_text("# Statica\n", encoding="utf-8")

        ren_res = vault_maintenance.renumber_notes(self.vault_dir, folder="Uni/Meccanica", dry_run=False)
        self.assertEqual(ren_res["renamed_count"], 1)
        self.assertFalse(bad_file.exists())
        cleaned_ren = subj / "001 Statica - corpi rigidi.md"
        self.assertTrue(cleaned_ren.is_file())

        # realign_course_lessons also cleans unsafe filenames on disk
        bad_file2 = subj / "004 Dinamica: equazioni cardinali.md"
        bad_file2.write_text("# Dinamica\n", encoding="utf-8")
        with app_db.get_db() as conn:
            cid = app_db.new_id()
            lid = app_db.new_id()
            ts = app_db.now_iso()
            conn.execute(
                "INSERT INTO courses (id, name, obsidian_folder, description, created_at) VALUES (?, ?, ?, '', ?)",
                (cid, "Meccanica", "Uni/Meccanica", ts),
            )
            conn.execute(
                "INSERT INTO lessons (id, course_id, position, number_prefix, title, status, obsidian_rel_path, created_at, updated_at) "
                "VALUES (?, ?, 1, '004', 'Dinamica: equazioni cardinali', 'da_fare', 'Uni/Meccanica/004 Dinamica: equazioni cardinali.md', ?, ?)",
                (lid, cid, ts, ts),
            )
            course = dict(conn.execute("SELECT * FROM courses WHERE id = ?", (cid,)).fetchone())
            realign_res = vault_maintenance.realign_course_lessons(
                conn,
                vault_root=self.vault_dir,
                course=course,
                dry_run=False,
                remove_missing=False,
                rename_obsidian=True,
            )
            updated_row = conn.execute("SELECT number_prefix, obsidian_rel_path FROM lessons WHERE id = ?", (lid,)).fetchone()
        self.assertEqual(realign_res["renamed_files_count"], 1)
        self.assertFalse(bad_file2.exists())
        self.assertEqual(updated_row["number_prefix"], "001")
        self.assertEqual(updated_row["obsidian_rel_path"], "Uni/Meccanica/001 Dinamica - equazioni cardinali.md")
        self.assertTrue((self.vault_dir / updated_row["obsidian_rel_path"]).is_file())

    def test_normalize_wikilinks_text_code_safe_and_course_scoped(self) -> None:
        corso_a = self.vault_dir / "Uni" / "Scienza"
        corso_b = self.vault_dir / "Uni" / "Analisi"
        corso_a.mkdir(parents=True, exist_ok=True)
        corso_b.mkdir(parents=True, exist_ok=True)

        (corso_a / "002 Introduzione ai tensori.md").write_text("---\ntitle: 'Introduzione'\n---\n", encoding="utf-8")
        (corso_b / "001 Introduzione ai limiti.md").write_text("---\ntitle: 'Introduzione'\n---\n", encoding="utf-8")
        (corso_a / "011 Deformazioni - infinitesime.md").write_text("---\ntitle: 'Deformazioni - infinitesime'\n---\n", encoding="utf-8")
        (corso_a / "026 Il problema elastico formulazione forte.md").write_text("---\ntitle: 'Il problema elastico - formulazione forte'\n---\n", encoding="utf-8")

        md = (
            "Vedi [[011 Deformazioni: infinitesime#Caso 1|deformazioni]], "
            "[[026 Il problema elastico - formulazione forte]], "
            "[[Introduzione]] e ![[011 Deformazioni: infinitesime]].\n"
            "Inline `[[011 Deformazioni: infinitesime]]` non va toccato.\n"
            "```\n[[026 Il problema elastico - formulazione forte]]\n```\n"
        )
        normalized, updates = vault_maintenance.normalize_wikilinks_text(
            md, self.vault_dir, course_folder="Uni/Scienza"
        )
        self.assertEqual(len(updates), 3)
        self.assertIn("[[011 Deformazioni - infinitesime#Caso 1|deformazioni]]", normalized)
        self.assertIn("[[026 Il problema elastico formulazione forte]]", normalized)
        # Course folder takes precedence over another course with the same YAML title 'Introduzione'
        self.assertIn("[[002 Introduzione ai tensori]]", normalized)
        # Embed and code blocks remain untouched
        self.assertIn("![[011 Deformazioni: infinitesime]]", normalized)
        self.assertIn("`[[011 Deformazioni: infinitesime]]`", normalized)
        self.assertIn("```\n[[026 Il problema elastico - formulazione forte]]\n```", normalized)

    def test_get_prior_lessons_and_prompt_use_real_obsidian_stem(self) -> None:
        subj = self.vault_dir / "Uni" / "Scienza"
        subj.mkdir(parents=True, exist_ok=True)
        # Disk file has no '-' while DB title has '-'
        (subj / "001 Tensori prodotto diadico.md").write_text(
            "---\ntitle: 'Tensori - prodotto diadico'\n---\n", encoding="utf-8"
        )
        with app_db.get_db() as conn:
            cid = app_db.new_id()
            l1 = app_db.new_id()
            l2 = app_db.new_id()
            ts = app_db.now_iso()
            conn.execute(
                "INSERT INTO courses (id, name, obsidian_folder, description, created_at) VALUES (?, ?, ?, '', ?)",
                (cid, "Scienza", "Uni/Scienza", ts),
            )
            conn.execute(
                "INSERT INTO lessons (id, course_id, position, number_prefix, title, status, obsidian_rel_path, created_at, updated_at) "
                "VALUES (?, ?, 1, '001', 'Tensori - prodotto diadico', 'completata', 'Uni/Scienza/001 Tensori prodotto diadico.md', ?, ?)",
                (l1, cid, ts, ts),
            )
            conn.execute(
                "INSERT INTO lessons (id, course_id, position, number_prefix, title, status, obsidian_rel_path, created_at, updated_at) "
                "VALUES (?, ?, 2, '002', 'Seconda lezione', 'da_fare', '', ?, ?)",
                (l2, cid, ts, ts),
            )
            prior = app_main._get_prior_lessons(
                conn, cid, 2, vault_root=self.vault_dir, course_folder="Uni/Scienza"
            )
        self.assertEqual(len(prior), 1)
        self.assertEqual(prior[0]["obsidian_stem"], "001 Tensori prodotto diadico")
        formatted = app_prompts._format_prior_lessons(prior)
        self.assertEqual(formatted, "- [[001 Tensori prodotto diadico]] (stato: completata)")
