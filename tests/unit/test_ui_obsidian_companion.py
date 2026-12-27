"""Unit tests for Obsidian-First UI Companion features (Phases 1, 2 & 3)."""

from __future__ import annotations

import asyncio
import os
import sys
import tempfile
import time
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest import mock

TEO_ROOT = Path(__file__).resolve().parent.parent.parent
if str(TEO_ROOT) not in sys.path:
    sys.path.insert(0, str(TEO_ROOT))

_BOOT_TMP = Path(tempfile.mkdtemp(dir="/tmp", prefix="teo_obs_comp_boot_"))
os.environ["TEO_DB_PATH"] = str(_BOOT_TMP / "boot.db")

from fastapi.exceptions import HTTPException  # noqa: E402

import app.agy_client as agy_client  # noqa: E402
import app.config as app_config  # noqa: E402
import app.db as app_db  # noqa: E402
import app.main as app_main  # noqa: E402
import app.obsidian as obsidian  # noqa: E402


class TestObsidianCompanionHelpers(unittest.TestCase):
    def test_build_obsidian_uri(self) -> None:
        root = Path("/tmp/Mio Vault")
        uri = obsidian.build_obsidian_uri(root, "Uni/Scienza delle costruzioni/042 Torsione e Prandtl.md")
        self.assertTrue(uri.startswith("obsidian://open?vault=Mio%20Vault&file="))
        self.assertTrue(uri.endswith("042%20Torsione%20e%20Prandtl"))
        self.assertNotIn(".md", uri)

        override_uri = obsidian.build_obsidian_uri(root, "Corso/001 Introtà.md", vault_name_override="ObsidianUni")
        self.assertIn("vault=ObsidianUni", override_uri)
        self.assertIn("001%20Introt%C3%A0", override_uri)

        self.assertEqual(obsidian.build_obsidian_uri(root, ""), "")

    def test_is_syncable_setting_flags(self) -> None:
        self.assertFalse(app_db.is_syncable_setting("obsidian_vault_name"))
        self.assertFalse(app_db.is_syncable_setting("vault_path"))
        self.assertTrue(app_db.is_syncable_setting("ui_theme"))

    def test_extract_lesson_links_outgoing_and_backlinks(self) -> None:
        with tempfile.TemporaryDirectory(dir="/tmp") as tmp:
            vault = Path(tmp) / "uni"
            course_dir = vault / "Scienza"
            course_dir.mkdir(parents=True)
            (course_dir / "NotaExtra.md").write_text("# Extra\n", encoding="utf-8")

            lessons = [
                {
                    "id": "l1",
                    "number_prefix": "001",
                    "title": "Introduzione ai vettori",
                    "obsidian_rel_path": "Scienza/001 Introduzione ai vettori.md",
                    "content_md": "# Intro\nTesto base senza link.\n",
                },
                {
                    "id": "l2",
                    "number_prefix": "002",
                    "title": "Torsione e Prandtl",
                    "obsidian_rel_path": "Scienza/002 Torsione e Prandtl.md",
                    "content_md": (
                        "Richiamo a [[001 Introduzione ai vettori|vettori]] e [[NotaExtra]].\n"
                        "Ignora embed ![[figura.svg]] e `[[001 Finto]]`.\n"
                        "```\n[[001 Blocco codice]]\n```\n"
                        "Link non risolto [[ConcettoFuturo]].\n"
                    ),
                },
                {
                    "id": "l3",
                    "number_prefix": "003",
                    "title": "Formula di Bredt",
                    "obsidian_rel_path": "Scienza/003 Formula di Bredt.md",
                    "content_md": "Usiamo l'analogia di [[002 Torsione e Prandtl]] per le sezioni chiuse.\n",
                },
            ]

            res = obsidian.extract_lesson_links(
                lessons[1]["content_md"],
                "l2",
                lessons,
                vault,
                course_folder="Scienza",
                vault_name_override="TestVault",
            )
            targets = [o["target"] for o in res["outgoing"]]
            self.assertEqual(targets, ["001 Introduzione ai vettori", "NotaExtra", "ConcettoFuturo"])

            l1_link = res["outgoing"][0]
            self.assertTrue(l1_link["resolved"])
            self.assertEqual(l1_link["lesson_id"], "l1")
            self.assertEqual(l1_link["label"], "vettori")
            self.assertIn("vault=TestVault", l1_link["obsidian_uri"])

            extra_link = res["outgoing"][1]
            self.assertTrue(extra_link["resolved"])
            self.assertEqual(extra_link["lesson_id"], "")
            self.assertEqual(extra_link["obsidian_rel_path"], "Scienza/NotaExtra.md")

            unresolved = res["outgoing"][2]
            self.assertFalse(unresolved["resolved"])

            self.assertEqual(len(res["backlinks"]), 1)
            self.assertEqual(res["backlinks"][0]["lesson_id"], "l3")
            self.assertIn("sezioni chiuse", res["backlinks"][0]["snippet"])

    def test_apply_markdown_patch_modes_and_frontmatter(self) -> None:
        raw = (
            "---\n"
            "title: Torsione\n"
            "status: in_corso\n"
            "---\n\n"
            "# Torsione\n\n"
            "## 1. Equazioni\n"
            "Riga ancora unica della sezione.\n\n"
            "## 2. Esempi\n"
            "Esempio finale.\n"
        )
        # end_of_section
        r1 = obsidian.apply_markdown_patch(
            raw,
            target_heading="1. Equazioni",
            insert_mode="end_of_section",
            patch_md="> [!tip] Chiarimento\n> Formula chiave.",
        )
        self.assertIn("title: Torsione", r1["patched_raw"])
        self.assertIn("status: in_corso", r1["patched_raw"])
        self.assertIn("1. Equazioni", r1["applied_location"])
        self.assertLess(
            r1["patched_body"].index("Chiarimento"),
            r1["patched_body"].index("## 2. Esempi"),
        )
        self.assertEqual(r1["added_lines"], 2)
        self.assertTrue(any(h["type"] == "add" for h in r1["diff_hunks"]))

        # after_anchor
        r2 = obsidian.apply_markdown_patch(
            raw,
            insert_mode="after_anchor",
            anchor_text="Riga ancora unica",
            patch_md="Nota inserita dopo l'ancora.",
        )
        self.assertEqual(r2["applied_location"], "Subito dopo il punto indicato")
        self.assertIn("Riga ancora unica della sezione.\n\nNota inserita dopo l'ancora.", r2["patched_body"])

        # end_of_note fallback
        r3 = obsidian.apply_markdown_patch(
            raw,
            target_heading="Sezione inesistente",
            insert_mode="end_of_section",
            patch_md="Riga in coda.",
        )
        self.assertEqual(r3["applied_location"], "In fondo alla nota")
        self.assertTrue(r3["patched_body"].strip().endswith("Riga in coda."))

        with self.assertRaises(ValueError):
            obsidian.apply_markdown_patch(raw, patch_md="   ")


class TestObsidianCompanionEndpoints(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(dir="/tmp", prefix="teo_obs_ep_")
        self.tmp_dir = Path(self._tmp.name)
        self.vault_dir = self.tmp_dir / "MyVault"
        self.course_dir = self.vault_dir / "Scienza"
        self.course_dir.mkdir(parents=True)
        self.backups_dir = self.tmp_dir / "backups"
        self.backups_dir.mkdir(parents=True)
        self.db_path = self.tmp_dir / "test.db"

        self._orig_cfg_db = app_config.DB_PATH
        self._orig_db_path = app_db.DB_PATH
        self._orig_obs_backups = obsidian.BACKUPS_DIR
        self._orig_cfg_backups = app_config.BACKUPS_DIR

        app_config.DB_PATH = self.db_path
        app_db.DB_PATH = self.db_path
        obsidian.BACKUPS_DIR = self.backups_dir
        app_config.BACKUPS_DIR = self.backups_dir

        app_db.init_db()
        with app_db.get_db() as conn:
            app_db.set_setting(conn, "vault_path", str(self.vault_dir))
            app_db.set_setting(conn, "obsidian_vault_name", "")

        self.note_path = self.course_dir / "001 Torsione.md"
        self.note_path.write_text(
            "---\ntitle: Torsione\nstatus: in_corso\n---\n\n# Torsione\n\n## 1. Teoria\nContenuto iniziale.\n",
            encoding="utf-8",
        )

        with app_db.get_db() as conn:
            self.cid = app_db.new_id()
            self.l1 = app_db.new_id()
            self.l2 = app_db.new_id()
            self.d1 = app_db.new_id()
            now = app_db.now_iso()
            conn.execute(
                "INSERT INTO courses (id, name, obsidian_folder, description, created_at) VALUES (?, ?, ?, ?, ?)",
                (self.cid, "scienza delle costruzioni", "Scienza", "", now),
            )
            conn.execute(
                "INSERT INTO lessons (id, course_id, position, number_prefix, title, status, obsidian_rel_path, content_md, created_at, updated_at) "
                "VALUES (?, ?, 1, '001', 'Torsione', 'in_corso', 'Scienza/001 Torsione.md', '# Torsione\n\n## 1. Teoria\nContenuto iniziale.\n', ?, ?)",
                (self.l1, self.cid, now, now),
            )
            conn.execute(
                "INSERT INTO lessons (id, course_id, position, number_prefix, title, status, obsidian_rel_path, content_md, created_at, updated_at) "
                "VALUES (?, ?, 2, '002', 'Bredt', 'da_fare', '', 'Richiama [[001 Torsione]] nel calcolo.\n', ?, ?)",
                (self.l2, self.cid, now, now),
            )
            conn.execute(
                "INSERT INTO lesson_doubts (id, lesson_id, topic, detail, source, integrated, created_at, updated_at) "
                "VALUES (?, ?, 'Membrana', 'Pendenza vs altezza', 'chat', 0, ?, ?)",
                (self.d1, self.l1, now, now),
            )
            tomorrow = (date.today() + timedelta(days=5)).isoformat()
            conn.execute(
                "INSERT INTO calendar_exams (id, course_id, course_label, title, exam_type, exam_date, status, created_at, updated_at) "
                "VALUES (?, ?, 'Scienza', '1° Appello', 'scritto', ?, 'pianificato', ?, ?)",
                (app_db.new_id(), self.cid, tomorrow, now, now),
            )
            today_iso = date.today().isoformat()
            conn.execute(
                "INSERT INTO study_goals (id, granularity, target_date, course_id, title, status, created_at, updated_at) "
                "VALUES (?, 'daily', ?, ?, 'Rivedere Prandtl', 'todo', ?, ?)",
                (app_db.new_id(), today_iso, self.cid, now, now),
            )

    def tearDown(self) -> None:
        app_config.DB_PATH = self._orig_cfg_db
        app_db.DB_PATH = self._orig_db_path
        obsidian.BACKUPS_DIR = self._orig_obs_backups
        app_config.BACKUPS_DIR = self._orig_cfg_backups
        self._tmp.cleanup()

    def test_serve_index_cache_busts_new_assets(self) -> None:
        resp = app_main.serve_index()
        html = resp.body.decode("utf-8")
        self.assertIn('/static/theme-carta.css?v=', html)
        self.assertIn('/static/today.js?v=', html)
        self.assertIn('/static/companion.js?v=', html)
        self.assertIn('/static/app.js?v=', html)

    def test_settings_theme_and_vault_name_validation(self) -> None:
        res = asyncio.run(
            app_main.api_update_settings(
                app_main.SettingsUpdate(obsidian_vault_name="VaultCustom", ui_theme="carta")
            )
        )
        self.assertEqual(res["resolved_vault_name"], "VaultCustom")
        self.assertEqual(res["settings"]["ui_theme"], "carta")

        with self.assertRaises(HTTPException) as ctx:
            asyncio.run(app_main.api_update_settings(app_main.SettingsUpdate(ui_theme="neon")))
        self.assertEqual(ctx.exception.status_code, 400)

    def test_obsidian_state_and_lesson_detail_links(self) -> None:
        detail = app_main.api_get_lesson_detail(self.l1)
        self.assertTrue(detail["lesson"]["obsidian_uri"].startswith("obsidian://open?vault=MyVault"))
        self.assertEqual(len(detail["obsidian_links"]["backlinks"]), 1)
        self.assertEqual(detail["obsidian_links"]["backlinks"][0]["lesson_id"], self.l2)
        self.assertTrue(detail["obsidian_file_state"]["exists"])

        st1 = app_main.api_get_lesson_obsidian_state(self.l1)
        m1 = st1["file_state"]["mtime_ns"]
        time.sleep(0.02)
        self.note_path.write_text(self.note_path.read_text(encoding="utf-8") + "\nEdit!\n", encoding="utf-8")
        st2 = app_main.api_get_lesson_obsidian_state(self.l1)
        self.assertNotEqual(st2["file_state"]["mtime_ns"], m1)

    def test_dashboard_today_endpoint(self) -> None:
        data = app_main.api_dashboard_today()
        self.assertEqual(len(data["courses"]), 1)
        self.assertIsNotNone(data["resume_lesson"])
        self.assertEqual(data["resume_lesson"]["id"], self.l1)
        self.assertTrue(data["resume_lesson"]["obsidian_uri"].startswith("obsidian://open?"))
        self.assertEqual(len(data["upcoming_exams"]), 1)
        self.assertEqual(data["upcoming_exams"][0]["days_left"], 5)
        self.assertEqual(len(data["today_goals"]), 1)
        self.assertEqual(data["activity"]["pending_doubts_total"], 1)

    def test_propose_and_apply_patch_with_conflict_and_backup(self) -> None:
        fake_resp = {
            "target_heading": "1. Teoria",
            "insert_mode": "end_of_section",
            "anchor_text": "",
            "patch_md": "> [!tip] Pendenza vs altezza\n> Il modulo è $|\\nabla \\phi|$.",
            "summary": "Chiarisce la relazione tra pendenza e tensione.",
        }
        with mock.patch.object(
            agy_client,
            "run_prompt_json",
            new=mock.AsyncMock(return_value=(fake_resp, {"total_tokens": 120})),
        ):
            prop = asyncio.run(
                app_main.api_propose_lesson_patch(
                    self.l1,
                    app_main.ProposePatchRequest(doubt_ids=[self.d1]),
                )
            )
        self.assertEqual(prop["added_lines"], 2)
        self.assertIn("1. Teoria", prop["applied_location"])
        self.assertIsNotNone(prop["base_mtime_ns"])

        # Simulate external modification in Obsidian -> expect 409 Conflict
        time.sleep(0.02)
        self.note_path.write_text(
            self.note_path.read_text(encoding="utf-8") + "\nModifica esterna.\n",
            encoding="utf-8",
        )
        with self.assertRaises(HTTPException) as ctx:
            app_main.api_apply_lesson_patch(
                self.l1,
                app_main.ApplyPatchRequest(
                    base_mtime_ns=prop["base_mtime_ns"],
                    target_heading=prop["target_heading"],
                    insert_mode=prop["insert_mode"],
                    anchor_text=prop["anchor_text"],
                    patch_md=prop["patch_md"],
                    doubt_ids=[self.d1],
                    force=False,
                ),
            )
        self.assertEqual(ctx.exception.status_code, 409)

        # Retry with force=True -> creates backup, writes note, marks doubt integrated
        applied = app_main.api_apply_lesson_patch(
            self.l1,
            app_main.ApplyPatchRequest(
                base_mtime_ns=prop["base_mtime_ns"],
                target_heading=prop["target_heading"],
                insert_mode=prop["insert_mode"],
                anchor_text=prop["anchor_text"],
                patch_md=prop["patch_md"],
                doubt_ids=[self.d1],
                force=True,
            ),
        )
        self.assertTrue(applied["obsidian_uri"].startswith("obsidian://open?"))
        updated_disk = self.note_path.read_text(encoding="utf-8")
        self.assertIn("title: Torsione", updated_disk)
        self.assertIn("Pendenza vs altezza", updated_disk)
        self.assertIn("Modifica esterna.", updated_disk)
        self.assertGreaterEqual(len(list(self.backups_dir.iterdir())), 1)

        with app_db.get_db() as conn:
            integ = conn.execute("SELECT integrated FROM lesson_doubts WHERE id = ?", (self.d1,)).fetchone()[0]
            self.assertEqual(integ, 1)

    def test_propose_patch_full_conversation_analyzes_all_turns_and_sanitizes_table(self) -> None:
        with app_db.get_db() as conn:
            for idx in range(1, 5):
                ts_u = f"2026-12-27T11:0{idx}:00Z"
                ts_a = f"2026-12-27T11:0{idx}:30Z"
                conn.execute(
                    "INSERT INTO chat_messages (id, lesson_id, role, content, is_doubt, model, tokens, created_at) "
                    "VALUES (?, ?, 'user', ?, 0, '', 0, ?)",
                    (app_db.new_id(), self.l1, f"Domanda turno {idx} sul tubo aperto/chiuso", ts_u),
                )
                conn.execute(
                    "INSERT INTO chat_messages (id, lesson_id, role, content, is_doubt, model, tokens, created_at) "
                    "VALUES (?, ?, 'assistant', ?, 0, 'test', 50, ?)",
                    (app_db.new_id(), self.l1, f"Risposta turno {idx} con rigidezza k_t", ts_a),
                )

        captured_prompts: list[str] = []

        async def _fake_run(prompt: str, **kwargs):
            captured_prompts.append(prompt)
            return (
                {
                    "target_heading": "1. Teoria",
                    "insert_mode": "end_of_section",
                    "anchor_text": "",
                    "patch_md": (
                        "> [!tip] Tubo chiuso vs aperto\n"
                        "> Risposta chiave immediata.\n"
                        ">\n"
                        "> | Caso | Modulo |\n"
                        "> | :--- | :--- |\n"
                        r"> | Aperto | $|\nabla w|$ |"
                    ),
                    "summary": "Confronto chiaro tra tubo chiuso e aperto.",
                },
                {"total_tokens": 90},
            )

        with mock.patch.object(agy_client, "run_prompt_json", side_effect=_fake_run):
            prop = asyncio.run(
                app_main.api_propose_lesson_patch(
                    self.l1,
                    app_main.ProposePatchRequest(scope="conversation"),
                )
            )

        self.assertEqual(prop["source_scope"], "conversation")
        self.assertEqual(len(captured_prompts), 1)
        prompt_text = captured_prompts[0]
        self.assertIn("INTERA CONVERSAZIONE SUL DUBBIO", prompt_text)
        self.assertIn("Domanda turno 1 sul tubo aperto/chiuso", prompt_text)
        self.assertIn("Domanda turno 4 sul tubo aperto/chiuso", prompt_text)
        self.assertIn("punto d'arrivo finale", prompt_text)
        # Table pipes inside callout math must be sanitized
        self.assertIn(r"> | Aperto | $\vert\nabla w\vert$ |", prop["patch_md"])
        self.assertNotIn(r"$|\nabla w|$", prop["patch_md"])

    def test_propose_patch_refine_passes_previous_patch_and_instruction(self) -> None:
        with app_db.get_db() as conn:
            conn.execute(
                "INSERT INTO chat_messages (id, lesson_id, role, content, is_doubt, model, tokens, created_at) "
                "VALUES (?, ?, 'user', 'Perché il tubo chiuso è più rigido?', 0, '', 0, '2026-12-27T12:00:00Z')",
                (app_db.new_id(), self.l1),
            )
            conn.execute(
                "INSERT INTO chat_messages (id, lesson_id, role, content, is_doubt, model, tokens, created_at) "
                "VALUES (?, ?, 'assistant', 'Pensa a due molle diverse.', 0, 'test', 20, '2026-12-27T12:00:10Z')",
                (app_db.new_id(), self.l1),
            )

        captured_prompts: list[str] = []

        async def _fake_run(prompt: str, **kwargs):
            captured_prompts.append(prompt)
            return (
                {
                    "target_heading": "1. Teoria",
                    "insert_mode": "end_of_section",
                    "anchor_text": "",
                    "patch_md": "> [!tip] Due molle\n> Versione più breve e chiara.",
                    "summary": "Versione affinata.",
                },
                {"total_tokens": 50},
            )

        with mock.patch.object(agy_client, "run_prompt_json", side_effect=_fake_run):
            prop = asyncio.run(
                app_main.api_propose_lesson_patch(
                    self.l1,
                    app_main.ProposePatchRequest(
                        scope="conversation",
                        previous_patch_md="> [!tip] Bozza lunga\n> Molto testo denso.",
                        instruction="rendila più breve con analogia delle molle",
                    ),
                )
            )

        self.assertEqual(prop["source_scope"], "conversation")
        prompt_text = captured_prompts[0]
        self.assertIn("BOZZA PATCH PRECEDENTE DA AFFINARE", prompt_text)
        self.assertIn("Bozza lunga", prompt_text)
        self.assertIn("rendila più breve con analogia delle molle", prompt_text)
        self.assertIn("Pensa a due molle diverse.", prompt_text)

    def test_apply_patch_clear_chat_deletes_messages_and_records_tombstones(self) -> None:
        m1 = app_db.new_id()
        m2 = app_db.new_id()
        with app_db.get_db() as conn:
            conn.execute(
                "INSERT INTO chat_messages (id, lesson_id, role, content, is_doubt, model, tokens, created_at) "
                "VALUES (?, ?, 'user', 'Dubbio 1', 0, '', 0, '2026-12-27T12:00:00Z')",
                (m1, self.l1),
            )
            conn.execute(
                "INSERT INTO chat_messages (id, lesson_id, role, content, is_doubt, model, tokens, created_at) "
                "VALUES (?, ?, 'assistant', 'Risposta 1', 0, 'test', 10, '2026-12-27T12:00:05Z')",
                (m2, self.l1),
            )

        # First apply with clear_chat=False -> messages remain
        r_keep = app_main.api_apply_lesson_patch(
            self.l1,
            app_main.ApplyPatchRequest(
                target_heading="1. Teoria",
                insert_mode="end_of_section",
                patch_md="> [!tip] Chiarimento 1\n> Breve.",
                clear_chat=False,
                force=True,
            ),
        )
        self.assertFalse(r_keep["chat_cleared"])
        with app_db.get_db() as conn:
            cnt = conn.execute("SELECT COUNT(*) FROM chat_messages WHERE lesson_id = ?", (self.l1,)).fetchone()[0]
            self.assertEqual(cnt, 2)

        # Then apply with clear_chat=True -> messages deleted & tombstoned
        r_clear = app_main.api_apply_lesson_patch(
            self.l1,
            app_main.ApplyPatchRequest(
                target_heading="1. Teoria",
                insert_mode="end_of_section",
                patch_md="> [!tip] Chiarimento 2\n> Breve.",
                clear_chat=True,
                force=True,
            ),
        )
        self.assertTrue(r_clear["chat_cleared"])
        with app_db.get_db() as conn:
            cnt = conn.execute("SELECT COUNT(*) FROM chat_messages WHERE lesson_id = ?", (self.l1,)).fetchone()[0]
            self.assertEqual(cnt, 0)
            tombstones = {
                r["record_id"]
                for r in conn.execute(
                    "SELECT record_id FROM sync_deletions WHERE table_name = 'chat_messages'"
                ).fetchall()
            }
            self.assertIn(m1, tombstones)
            self.assertIn(m2, tombstones)


if __name__ == "__main__":
    unittest.main()
