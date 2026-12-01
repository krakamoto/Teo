"""Smoke tests verifying E2E-M1 harness isolation, fixtures, and fake_agy CLI."""

from __future__ import annotations

import json
import os
import shutil
import struct
import subprocess
import tempfile
import unittest
import zlib
from pathlib import Path

from tests.e2e import fixtures
from tests.e2e.harness import (
    FAKE_AGY_SCRIPT,
    TEO_ROOT,
    VENV_PYTHON,
    IsolatedTeoServer,
    assert_real_data_untouched,
    snapshot_real_data,
)

PYTHON_EXE = str(VENV_PYTHON if VENV_PYTHON.is_file() else Path(os.sys.executable))


def _read_png_dimensions(path: Path) -> tuple[int, int]:
    data = path.read_bytes()
    if not data.startswith(b"\x89PNG\r\n\x1a\n"):
        raise AssertionError(f"{path} is not a PNG")
    w, h = struct.unpack(">II", data[16:24])
    return w, h


class TestE2EHarnessSmoke(unittest.TestCase):
    def setUp(self) -> None:
        self.baseline = snapshot_real_data()

    def tearDown(self) -> None:
        assert_real_data_untouched(self.baseline)

    def test_isolated_server_health_db_and_vault_subdir(self) -> None:
        with IsolatedTeoServer(vault_subdir="obsidian_sub") as srv:
            self.assertTrue(srv.db_path.is_file())
            self.assertTrue(srv.db_path.resolve().is_relative_to(srv.root_dir.resolve()))
            self.assertEqual(srv.vault_path, srv.vault_dir / "obsidian_sub")
            self.assertTrue(srv.vault_path.is_dir())

            st, health = srv.get_json("/api/health")
            self.assertEqual(st, 200)
            self.assertEqual(health["status"], "ok")

            st, settings_resp = srv.get_json("/api/settings")
            self.assertEqual(st, 200)
            settings_map = settings_resp["settings"]
            self.assertEqual(settings_map["vault_path"], str(srv.vault_path))
            self.assertNotIn("/home/giacomo/Documents", settings_map["vault_path"])

            st, course_resp = srv.post_json(
                "/api/courses",
                {"name": "Meccanica Orbitale", "obsidian_folder": "Meccanica Orbitale", "description": "Corso test"},
            )
            self.assertEqual(st, 200)
            course_id = course_resp["course"]["id"]

            st, lesson_resp = srv.post_json(
                f"/api/courses/{course_id}/lessons",
                {"title": "Problema dei due corpi", "content_md": "# Problema dei due corpi\n\nContenuto test.\n"},
            )
            self.assertEqual(st, 200)
            lesson_id = lesson_resp["lesson"]["id"]

            rows = srv.query_db("SELECT id, title FROM lessons WHERE id = ?", (lesson_id,))
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["title"], "Problema dei due corpi")

    def test_multipart_upload_and_save_obsidian_stay_in_tmp(self) -> None:
        with IsolatedTeoServer() as srv:
            st, course_resp = srv.post_json(
                "/api/courses",
                {"name": "Fisica Matematica", "obsidian_folder": "Fisica Matematica"},
            )
            self.assertEqual(st, 200)
            course_id = course_resp["course"]["id"]

            st, lesson_resp = srv.post_json(
                f"/api/courses/{course_id}/lessons",
                {"title": "Equazioni di Eulero", "content_md": "# Equazioni di Eulero\n\nTesto di prova $L = T - V$.\n"},
            )
            self.assertEqual(st, 200)
            lesson_id = lesson_resp["lesson"]["id"]

            pdf_path = srv.root_dir / "source_appunti.pdf"
            fixtures.make_text_pdf(pdf_path, num_pages=2)

            up_resp = srv.post_multipart(
                f"/api/lessons/{lesson_id}/sources/upload",
                files=[("file", "source_appunti.pdf", pdf_path, "application/pdf")],
            )
            self.assertEqual(up_resp.status, 200)
            up_data = up_resp.json()
            stored_pdf = Path(up_data["source"]["path"]).resolve()
            self.assertTrue(stored_pdf.is_file())
            self.assertTrue(stored_pdf.is_relative_to(srv.uploads_dir.resolve()))
            self.assertEqual(up_data["pages"], 2)

            st, obs_data = srv.post_json(f"/api/lessons/{lesson_id}/save-obsidian")
            self.assertEqual(st, 200)
            saved_md = (srv.vault_path / obs_data["rel_path"]).resolve()
            self.assertTrue(saved_md.is_file())
            self.assertTrue(saved_md.is_relative_to(srv.vault_path.resolve()))
            self.assertIn("Equazioni di Eulero", saved_md.read_text(encoding="utf-8"))

    def test_sync_server_target_isolation(self) -> None:
        with IsolatedTeoServer(
            app_target="sync_server.main:app",
            env_overrides={"TEO_SYNC_TOKEN": "tok-e2e-smoke"},
        ) as srv:
            st, health = srv.get_json("/sync/health", headers={"X-Teo-Token": "tok-e2e-smoke"})
            self.assertEqual(st, 200)
            self.assertEqual(health["status"], "ok")

            st_unauth, _ = srv.get_json("/sync/dump")
            self.assertEqual(st_unauth, 401)

            st_dump, dump = srv.get_json("/sync/dump", headers={"X-Teo-Token": "tok-e2e-smoke"})
            self.assertEqual(st_dump, 200)
            self.assertIn("courses", dump)

    def test_fake_agy_cli_modes_and_scenarios(self) -> None:
        with tempfile.TemporaryDirectory(prefix="teo_fake_agy_cli_") as td:
            root = Path(td)
            log_path = root / "agy_calls.jsonl"
            add_dir = root / "images"
            add_dir.mkdir()
            fixtures.make_figure_diagram_png(add_dir / "page-001.png")
            marker = root / "omit_once.marker"

            base_env = os.environ.copy()
            base_env["TEO_FAKE_AGY_LOG"] = str(log_path)

            def run_agy(cli_args: list[str], scenario: str = "default") -> subprocess.CompletedProcess[str]:
                env = dict(base_env)
                env["TEO_FAKE_AGY_SCENARIO"] = scenario
                return subprocess.run(
                    [PYTHON_EXE, str(FAKE_AGY_SCRIPT), *cli_args],
                    capture_output=True,
                    text=True,
                    env=env,
                    timeout=10,
                    check=False,
                )

            # 1. models
            p_models = run_agy(["models"])
            self.assertEqual(p_models.returncode, 0)
            lines = [ln for ln in p_models.stdout.splitlines() if "\t" in ln]
            self.assertGreaterEqual(len(lines), 15)

            # 2. --help
            p_help = run_agy(["--help"])
            self.assertEqual(p_help.returncode, 0)
            self.assertIn("--add-dir", p_help.stdout)
            self.assertIn("--json-schema", p_help.stdout)

            # 3. --settings without -p exits 0 immediately
            p_settings = run_agy(["--settings", '{"statusLine":{"type":"command","command":"cat"}}'])
            self.assertEqual(p_settings.returncode, 0)

            # 4. json mode with --add-dir & Vision schema
            vision_schema = json.dumps(
                {
                    "type": "object",
                    "properties": {"analyzedImageIndexes": {"type": "array"}, "notes": {"type": "array"}},
                    "required": ["analyzedImageIndexes", "notes"],
                }
            )
            p_json = run_agy(
                [
                    "--output-format",
                    "json",
                    "--model",
                    "gemini-4-carbon-medium",
                    "--add-dir",
                    str(add_dir),
                    "--json-schema",
                    vision_schema,
                    "-p",
                    "Trascrivi gli appunti con _Notazione `\\underline{r}` [CUE:FIGURES]",
                ]
            )
            self.assertEqual(p_json.returncode, 0, p_json.stderr)
            env_json = json.loads(p_json.stdout)
            self.assertEqual(env_json["status"], "SUCCESS")
            payload = json.loads(env_json["response"])
            self.assertEqual(payload["analyzedImageIndexes"], [0])
            self.assertEqual(len(payload["notes"]), 1)
            self.assertEqual(len(payload["notes"][0]["figures"]), 2)

            # 5. stream-json mode
            p_stream = run_agy(["--output-format", "stream-json", "--model", "gemini-4-neon-medium", "-p", "Spiega la teoria"])
            self.assertEqual(p_stream.returncode, 0)
            ndjson = [json.loads(ln) for ln in p_stream.stdout.splitlines() if ln.strip()]
            ev_types = [ev["event"] for ev in ndjson]
            self.assertEqual(ev_types[0], "init")
            self.assertEqual(ev_types[-1], "result")
            self.assertIn("step_update", ev_types)

            # 6. text mode
            p_text = run_agy(["--output-format", "text", "-p", "Risposta test"])
            self.assertEqual(p_text.returncode, 0)
            self.assertTrue(len(p_text.stdout.strip()) > 10)

            # 7. error_exit, error_result, invalid_json, omit_image_once, multi_note_split, split_8_clamped, illegible_warning
            self.assertEqual(run_agy(["-p", "x"], scenario="error_exit").returncode, 2)
            p_err_res = run_agy(["--output-format", "json", "-p", "x"], scenario="error_result")
            self.assertTrue(json.loads(p_err_res.stdout)["is_error"])

            p_inv = run_agy(["--output-format", "json", "-p", "x"], scenario="invalid_json")
            self.assertEqual(p_inv.returncode, 0)
            with self.assertRaises(json.JSONDecodeError):
                json.loads(p_inv.stdout)

            p_omit_1 = run_agy(["--output-format", "json", "--add-dir", str(add_dir), "--json-schema", vision_schema, "-p", "x"], scenario=f"omit_image_once:{marker}")
            p_omit_2 = run_agy(["--output-format", "json", "--add-dir", str(add_dir), "--json-schema", vision_schema, "-p", "x"], scenario=f"omit_image_once:{marker}")
            self.assertEqual(json.loads(json.loads(p_omit_1.stdout)["response"])["analyzedImageIndexes"], [])
            self.assertEqual(json.loads(json.loads(p_omit_2.stdout)["response"])["analyzedImageIndexes"], [0])

            p_split8 = run_agy(["--output-format", "json", "--add-dir", str(add_dir), "--json-schema", vision_schema, "-p", "x"], scenario="split_8_clamped")
            self.assertEqual(len(json.loads(json.loads(p_split8.stdout)["response"])["notes"]), 8)

            p_illeg = run_agy(["--output-format", "json", "--add-dir", str(add_dir), "--json-schema", vision_schema, "-p", "x"], scenario="illegible_warning")
            illeg_payload = json.loads(json.loads(p_illeg.stdout)["response"])
            self.assertIn("[illeggibile]", illeg_payload["notes"][0]["markdown"])

            # 8. fonti_ocr + --add-dir + extracted_md schema must return extracted_md (not Vision notes)
            fonti_schema = json.dumps(
                {
                    "type": "object",
                    "properties": {
                        "extracted_md": {"type": "string"},
                        "summary": {"type": "string"},
                    },
                    "required": ["extracted_md"],
                }
            )
            p_fonti = run_agy(
                [
                    "--output-format",
                    "json",
                    "--add-dir",
                    str(add_dir),
                    "--json-schema",
                    fonti_schema,
                    "-p",
                    "Estrai il testo dalla foto della lezione",
                ],
                scenario="fonti_ocr",
            )
            self.assertEqual(p_fonti.returncode, 0, p_fonti.stderr)
            fonti_payload = json.loads(json.loads(p_fonti.stdout)["response"])
            self.assertIn("extracted_md", fonti_payload)
            self.assertNotIn("notes", fonti_payload)
            self.assertIn("Trascrizione", fonti_payload["extracted_md"])

            # Verify log recorded every call with add_dir_files
            logged = [json.loads(ln) for ln in log_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
            self.assertGreaterEqual(len(logged), 10)
            json_log = [r for r in logged if r["output_format"] == "json" and r["add_dir_files"]]
            self.assertEqual(json_log[0]["add_dir_files"], ["page-001.png"])

    def test_server_sse_generate_uses_fake_agy_and_records_token_usage(self) -> None:
        with IsolatedTeoServer() as srv:
            st, course_resp = srv.post_json(
                "/api/courses",
                {"name": "Analisi 2", "obsidian_folder": "Analisi 2"},
            )
            self.assertEqual(st, 200)
            course_id = course_resp["course"]["id"]

            st, lesson_resp = srv.post_json(
                f"/api/courses/{course_id}/lessons",
                {"title": "Integrali multipli"},
            )
            self.assertEqual(st, 200)
            lesson_id = lesson_resp["lesson"]["id"]

            sse_status, events = srv.read_sse(
                f"/api/lessons/{lesson_id}/generate",
                method="POST",
                payload={"mode": "generate", "save_to_obsidian": True},
            )
            self.assertEqual(sse_status, 200)
            types = [ev.get("type") for ev in events]
            self.assertIn("delta", types)
            self.assertEqual(types[-1], "done")

            # Verify token_usage recorded in /tmp DB
            usage_rows = srv.query_db("SELECT purpose, total_tokens FROM token_usage")
            self.assertGreaterEqual(len(usage_rows), 1)
            self.assertGreater(usage_rows[0]["total_tokens"], 0)

            # Verify fake_agy invocation was logged inside /tmp and read_agy_prompt_calls filters --settings probes
            probe_env = os.environ.copy()
            probe_env["TEO_FAKE_AGY_LOG"] = str(srv.agy_log_path)
            subprocess.run(
                [PYTHON_EXE, str(FAKE_AGY_SCRIPT), "--settings", '{"statusLine":{}}'],
                env=probe_env,
                capture_output=True,
                text=True,
                timeout=10,
                check=True,
            )
            all_calls = srv.read_agy_log()
            self.assertTrue(
                any("--settings" in (c.get("argv") or []) and c.get("prompt_len") == 0 for c in all_calls)
            )
            prompt_calls = srv.read_agy_prompt_calls()
            self.assertTrue(any(c.get("output_format") == "stream-json" for c in prompt_calls))
            self.assertFalse(
                any(
                    "--settings" in (c.get("argv") or []) and c.get("prompt_len", 0) == 0 and c.get("subcommand") is None
                    for c in prompt_calls
                )
            )

    def test_fixtures_images_pdfs_and_vault(self) -> None:
        with tempfile.TemporaryDirectory(prefix="teo_fixtures_smoke_") as td:
            root = Path(td)

            # Images
            clean_png = fixtures.make_clean_margin_png(root / "clean.png", size=(1200, 900), margin=250)
            self.assertEqual(_read_png_dimensions(clean_png), (1200, 900))

            fig_png, figs = fixtures.make_figure_diagram_png(root / "figs.png", size=(1000, 800))
            self.assertEqual(_read_png_dimensions(fig_png), (1000, 800))
            self.assertEqual(len(figs), 2)

            blank_png = fixtures.make_blank_png(root / "blank.png", size=(800, 600))
            self.assertEqual(_read_png_dimensions(blank_png), (800, 600))

            exif_jpg = fixtures.make_exif_rotated_jpeg(root / "rot.jpg", size=(800, 600), orientation=6)
            jpg_bytes = exif_jpg.read_bytes()
            self.assertTrue(jpg_bytes.startswith(b"\xff\xd8"))
            self.assertIn(b"Exif\x00\x00", jpg_bytes[:128])

            empty_f = fixtures.make_corrupt_file(root / "empty.jpg", empty=True)
            self.assertEqual(empty_f.stat().st_size, 0)
            corrupt_f = fixtures.make_corrupt_file(root / "corrupt.jpg", empty=False)
            self.assertGreater(corrupt_f.stat().st_size, 0)

            big_f = fixtures.make_oversized_file(root / "big.png", size_mb=22)
            self.assertEqual(big_f.stat().st_size, 22 * 1024 * 1024)

            # PDFs verified with Poppler tools
            text_pdf = fixtures.make_text_pdf(root / "text.pdf", num_pages=2)
            info_txt = subprocess.run(["pdfinfo", str(text_pdf)], capture_output=True, text=True, check=True).stdout
            self.assertIn("Pages:", info_txt)
            self.assertRegex(info_txt, r"Pages:\s+2\b")
            extracted = subprocess.run(["pdftotext", str(text_pdf), "-"], capture_output=True, text=True, check=True).stdout
            self.assertGreater(len(extracted.strip()), 200)

            accent_sentence = "Cos'è l'orbita più veloce? Perciò studiamo l'equazione."
            accent_pdf = fixtures.make_text_pdf(root / "accent.pdf", pages_text=[accent_sentence])
            accent_extracted = subprocess.run(
                ["pdftotext", str(accent_pdf), "-"],
                capture_output=True,
                text=True,
                check=True,
            ).stdout
            self.assertIn(accent_sentence, " ".join(accent_extracted.split()))

            scanned_pdf = fixtures.make_scanned_pdf(root / "scanned.pdf", num_pages=3)
            info_scan = subprocess.run(["pdfinfo", str(scanned_pdf)], capture_output=True, text=True, check=True).stdout
            self.assertRegex(info_scan, r"Pages:\s+3\b")
            scan_txt = subprocess.run(["pdftotext", str(scanned_pdf), "-"], capture_output=True, text=True, check=True).stdout
            self.assertEqual(scan_txt.strip(), "")
            imgs_scan = subprocess.run(["pdfimages", "-list", str(scanned_pdf)], capture_output=True, text=True, check=True).stdout
            self.assertIn("image", imgs_scan.lower())
            ppm_prefix = root / "scan_render"
            subprocess.run(
                ["pdftoppm", "-f", "1", "-l", "1", "-singlefile", "-jpeg", str(scanned_pdf), str(ppm_prefix)],
                check=True,
                capture_output=True,
            )
            self.assertTrue((root / "scan_render.jpg").is_file())

            hybrid_pdf = fixtures.make_hybrid_pdf(root / "hybrid.pdf")
            info_hyb = subprocess.run(["pdfinfo", str(hybrid_pdf)], capture_output=True, text=True, check=True).stdout
            self.assertRegex(info_hyb, r"Pages:\s+3\b")
            hyb_txt = subprocess.run(["pdftotext", str(hybrid_pdf), "-"], capture_output=True, text=True, check=True).stdout
            self.assertIn("vedi Figura 1", hyb_txt)
            imgs_hyb = subprocess.run(["pdfimages", "-list", str(hybrid_pdf)], capture_output=True, text=True, check=True).stdout
            # Page 2 and Page 3 have embedded images
            self.assertRegex(imgs_hyb, r"(?m)^\s*2\s+")
            self.assertRegex(imgs_hyb, r"(?m)^\s*3\s+")

            large_pdf = fixtures.make_large_pdf(root / "large.pdf", num_pages=61)
            info_large = subprocess.run(["pdfinfo", str(large_pdf)], capture_output=True, text=True, check=True).stdout
            self.assertRegex(info_large, r"Pages:\s+61\b")

            enc_pdf = fixtures.make_encrypted_pdf(root / "enc.pdf", user_password="secret", owner_password="owner")
            enc_proc = subprocess.run(["pdfinfo", str(enc_pdf)], capture_output=True, text=True, check=False)
            self.assertTrue(enc_proc.returncode != 0 or "Encrypted:      yes" in enc_proc.stdout)

            # Seeded Obsidian vault
            vault_info = fixtures.seed_test_vault(root / "vault")
            self.assertTrue(vault_info["notation_path"].is_file())
            self.assertTrue(vault_info["index_path"].is_file())
            self.assertTrue(vault_info["figure_path"].is_file())
            self.assertEqual(len(vault_info["notes"]), 3)

    def test_webdav_non_ascii_italian_path_encoding(self) -> None:
        with IsolatedTeoServer() as srv:
            italian_rel = "Università/Lezione più difficile.md"
            encoded = srv._webdav_path(italian_rel)
            self.assertEqual(encoded, "/webdav/Universit%C3%A0/Lezione%20pi%C3%B9%20difficile.md")
            encoded.encode("ascii")

            put_resp = srv.webdav_put(italian_rel, "# Test\n")
            self.assertIsInstance(put_resp.status, int)
            move_resp = srv.webdav_move(italian_rel, "Università/Lezione già rivista.md")
            self.assertIsInstance(move_resp.status, int)


if __name__ == "__main__":
    unittest.main()
