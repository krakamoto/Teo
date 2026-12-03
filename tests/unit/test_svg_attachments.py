"""Unit tests for SVG attachment extraction, normalization, missing detection, and repair."""

from __future__ import annotations

import asyncio
import os
import shutil
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest.mock import patch

TEO_ROOT = Path(__file__).resolve().parent.parent.parent
if str(TEO_ROOT) not in sys.path:
    sys.path.insert(0, str(TEO_ROOT))

_BOOT_TMP_DIR = Path(tempfile.mkdtemp(dir="/tmp", prefix="teo_svg_boot_"))
os.environ.setdefault("TEO_DB_PATH", str(_BOOT_TMP_DIR / "boot.db"))

import app.config as app_config  # noqa: E402
import app.db as app_db  # noqa: E402
import app.main as app_main  # noqa: E402
import app.obsidian as obsidian  # noqa: E402


class SvgAttachmentTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp_dir = Path(tempfile.mkdtemp(dir="/tmp", prefix="teo_svg_test_"))
        self.db_path = self.tmp_dir / "test.db"
        self.vault_dir = self.tmp_dir / "vault"
        self.vault_dir.mkdir(parents=True, exist_ok=True)
        self._orig_config_db = app_config.DB_PATH
        self._orig_db_db = app_db.DB_PATH
        app_config.DB_PATH = self.db_path
        app_db.DB_PATH = self.db_path
        app_db.init_db()
        with app_db.get_db() as conn:
            app_db.set_setting(conn, "vault_path", str(self.vault_dir))

    def tearDown(self) -> None:
        app_config.DB_PATH = self._orig_config_db
        app_db.DB_PATH = self._orig_db_db
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def test_extract_handles_single_quotes_and_code_fences(self) -> None:
        md = (
            "Testo prima.\n"
            "```xml\n"
            "<teo-file name='fig-prova-singoli.svg'>\n"
            "```svg\n"
            '<svg viewBox="0 0 100 60"><text x="10" y="20">A & B</text></svg>\n'
            "```\n"
            "</teo-file>\n"
            "```\n"
            "Testo dopo."
        )
        cleaned, saved = obsidian.extract_and_save_vault_attachments(
            vault_root=self.vault_dir,
            course_folder="Uni/Corso",
            course_name="Corso",
            markdown_text=md,
        )
        self.assertEqual(saved, ["Uni/Corso/Allegati/fig-prova-singoli.svg"])
        self.assertIn("![[fig-prova-singoli.svg]]", cleaned)
        self.assertNotIn("```", cleaned)
        out_path = self.vault_dir / "Uni/Corso/Allegati/fig-prova-singoli.svg"
        self.assertTrue(out_path.is_file())
        svg_text = out_path.read_text(encoding="utf-8")
        self.assertIn('xmlns="http://www.w3.org/2000/svg"', svg_text)
        self.assertIn("A &amp; B", svg_text)
        el = ET.fromstring(svg_text)
        self.assertEqual(el.tag, "{http://www.w3.org/2000/svg}svg")

    def test_normalize_and_validate_svg_rejects_malformed_xml(self) -> None:
        self.assertIsNone(obsidian.normalize_and_validate_svg("<svg><rect></svg>"))
        self.assertIsNone(obsidian.normalize_and_validate_svg("non è un svg"))

        md = '<teo-file name="fig-rotta.svg"><svg><rect></svg></teo-file>'
        cleaned, saved = obsidian.extract_and_save_vault_attachments(
            vault_root=self.vault_dir,
            course_folder="Uni/Corso",
            course_name="Corso",
            markdown_text=md,
        )
        self.assertEqual(saved, [])
        self.assertEqual(cleaned, md)
        self.assertFalse((self.vault_dir / "Uni/Corso/Allegati/fig-rotta.svg").exists())

    def test_find_missing_attachments_filters_code_and_existing(self) -> None:
        allegati = self.vault_dir / "Uni/Corso/Allegati"
        allegati.mkdir(parents=True, exist_ok=True)
        (allegati / "presente.svg").write_text(
            '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10"/>', encoding="utf-8"
        )
        root_allegati = self.vault_dir / "Allegati"
        root_allegati.mkdir(parents=True, exist_ok=True)
        (root_allegati / "radice.png").write_bytes(b"png")

        md = (
            "```\n![[ignorato-in-fence.svg]]\n```\n"
            "Esempio inline `![[ignorato-inline.svg]]`.\n"
            "Nota inclusa: ![[001 Introduzione]]\n"
            "Presente: ![[presente.svg|300]]\n"
            "In root: ![[radice.png]]\n"
            "Mancante SVG: ![[mancante-uno.svg]]\n"
            "Mancante duplicato: ![[mancante-uno.svg|400]]\n"
            "Mancante PNG: ![[mancante-due.png]]\n"
        )
        all_missing = obsidian.find_missing_attachments(self.vault_dir, "Uni/Corso", md)
        self.assertEqual(all_missing, ["mancante-uno.svg", "mancante-due.png"])

        svg_only = obsidian.find_missing_attachments(
            self.vault_dir, "Uni/Corso", md, only_exts={".svg"}
        )
        self.assertEqual(svg_only, ["mancante-uno.svg"])

    def test_lesson_detail_and_repair_svgs_endpoint(self) -> None:
        cid = app_db.new_id()
        lid = app_db.new_id()
        now = app_db.now_iso()
        with app_db.get_db() as conn:
            conn.execute(
                "INSERT INTO courses (id, name, obsidian_folder, description, created_at) VALUES (?, ?, ?, ?, ?)",
                (cid, "Spaceflight", "Uni/Spaceflight", "", now),
            )
            conn.execute(
                "INSERT INTO lessons (id, course_id, position, number_prefix, title, status, obsidian_rel_path, content_md, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    lid,
                    cid,
                    1,
                    "001",
                    "Vettore di eccentricità",
                    "in_corso",
                    "",
                    "# Vettore\n\n![[fig-eccentricita.svg]]\n",
                    now,
                    now,
                ),
            )

        detail_before = app_main.api_get_lesson_detail(lid)
        self.assertEqual(detail_before["missing_attachments"], ["fig-eccentricita.svg"])

        async def _fake_stream_prompt(*args, **kwargs):
            yield {
                "type": "done",
                "response": (
                    '<teo-file name="fig-eccentricita.svg">\n'
                    '<svg viewBox="0 0 200 100"><circle cx="50" cy="50" r="20"/></svg>\n'
                    "</teo-file>"
                ),
                "usage": {"total_tokens": 42},
            }

        with patch.object(app_main.agy_client, "stream_prompt", side_effect=_fake_stream_prompt):
            res = asyncio.run(
                app_main.api_repair_lesson_svgs(lid, app_main.RepairSvgsRequest(model="test-model"))
            )

        self.assertEqual(res["saved"], ["Uni/Spaceflight/Allegati/fig-eccentricita.svg"])
        self.assertEqual(res["missing_attachments"], [])
        detail_after = app_main.api_get_lesson_detail(lid)
        self.assertEqual(detail_after["missing_attachments"], [])


if __name__ == "__main__":
    unittest.main()
