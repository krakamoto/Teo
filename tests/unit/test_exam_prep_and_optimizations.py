"""Unit tests for critical optimizations/security fixes and the Exam Preparation feature."""

from __future__ import annotations

import asyncio
import base64
import io
import json
import os
import shutil
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image

TEO_ROOT = Path(__file__).resolve().parent.parent.parent
if str(TEO_ROOT) not in sys.path:
    sys.path.insert(0, str(TEO_ROOT))

_BOOT_TMP_DIR = Path(tempfile.mkdtemp(dir="/tmp", prefix="teo_exam_boot_"))
os.environ["TEO_DB_PATH"] = str(_BOOT_TMP_DIR / "boot.db")

import app.agy_client as agy_client  # noqa: E402
import app.auth as auth  # noqa: E402
import app.config as app_config  # noqa: E402
import app.db as app_db  # noqa: E402
import app.exam_prompts as exam_prompts  # noqa: E402
import app.exam_routes as exam_routes  # noqa: E402
import app.exam_service as exam_service  # noqa: E402
import app.main as app_main  # noqa: E402
import app.notation as notation  # noqa: E402
import app.obsidian as obsidian  # noqa: E402
import app.sync_client as sync_client  # noqa: E402
import app.vault_maintenance as vault_maintenance  # noqa: E402
from test_m1_foundation import ASGITestClient  # noqa: E402
from test_m3_vault_webdav import _raw_webdav  # noqa: E402


def _make_png_bytes(color=(255, 255, 255), size=(120, 90)) -> bytes:
    im = Image.new("RGB", size, color)
    buf = io.BytesIO()
    im.save(buf, format="PNG")
    return buf.getvalue()


class _FakeUploadFile:
    def __init__(self, filename: str, payload: bytes, content_type: str = "image/png") -> None:
        self.filename = filename
        self._payload = payload
        self.content_type = content_type
        self._offset = 0

    async def read(self, size: int = -1) -> bytes:
        if self._offset >= len(self._payload):
            return b""
        if size is None or size < 0:
            chunk = self._payload[self._offset :]
        else:
            chunk = self._payload[self._offset : self._offset + size]
        self._offset += len(chunk)
        return chunk

    async def close(self) -> None:
        return None


class ExamPrepAndOptimizationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(dir="/tmp", prefix="teo_exam_test_"))
        self.db_path = self.tmp / "study.db"
        self.vault_dir = self.tmp / "vault"
        self.uploads_dir = self.tmp / "uploads"
        self.backups_dir = self.tmp / "backups"
        self.vault_dir.mkdir(parents=True, exist_ok=True)
        self.uploads_dir.mkdir(parents=True, exist_ok=True)
        self.backups_dir.mkdir(parents=True, exist_ok=True)

        self._orig_paths = (
            app_config.DB_PATH,
            app_db.DB_PATH,
            app_config.UPLOADS_DIR,
            app_main.UPLOADS_DIR,
            app_config.BACKUPS_DIR,
            obsidian.BACKUPS_DIR,
        )
        app_config.DB_PATH = self.db_path
        app_db.DB_PATH = self.db_path
        app_config.UPLOADS_DIR = self.uploads_dir
        app_main.UPLOADS_DIR = self.uploads_dir
        app_config.BACKUPS_DIR = self.backups_dir
        obsidian.BACKUPS_DIR = self.backups_dir

        app_db.init_db()
        with app_db.get_db() as conn:
            app_db.set_setting(conn, "vault_path", str(self.vault_dir))

        self.client = ASGITestClient(app_main.app)
        self._orig_env = {
            k: os.environ.get(k)
            for k in ("WEBDAV_ENABLED", "WEBDAV_USERNAME", "WEBDAV_PASSWORD", "TRUST_PROXY", "APP_PASSWORD")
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
            app_config.UPLOADS_DIR,
            app_main.UPLOADS_DIR,
            app_config.BACKUPS_DIR,
            obsidian.BACKUPS_DIR,
        ) = self._orig_paths
        sync_client.set_event_loop(None)
        shutil.rmtree(self.tmp, ignore_errors=True)

    # ------------------------------------------------------------------
    # 1. Core Security, Sync & Performance Fixes
    # ------------------------------------------------------------------

    def test_notation_handles_backticked_lesson_tags(self) -> None:
        md = (
            "# Notazione — SdC\n\n"
            "## Convenzioni tipografiche\n\n- Vettori in grassetto.\n\n"
            "## Registro simboli\n\n"
            "| Simbolo | Significato | Note / Convenzione | Lezione |\n"
            "| :--- | :--- | :--- | :--- |\n"
            "| `$\\sigma$` | Sforzo normale | | `001` |\n"
            "| `$\\varepsilon$` | Deformazione | | `globale` |\n"
            "| `$\\tau$` | Taglio | | `005` |\n"
        )
        filtered = notation.filter_notation_for_lesson(
            md,
            lesson_prefix="002",
            prior_prefixes={"001"},
        )
        self.assertIn(r"\sigma", filtered)
        self.assertIn(r"\varepsilon", filtered)
        self.assertNotIn(r"\tau", filtered)

    def test_schedule_push_from_worker_thread_and_rclone_preserves_primary_cursor(self) -> None:
        called = threading.Event()

        async def fake_sync_now(direction="both"):
            called.set()
            return {"ok": True, "via": "server", "synced_at": app_db.now_iso()}

        async def run_test():
            sync_client.set_event_loop(asyncio.get_running_loop())
            with app_db.get_db() as conn:
                app_db.set_setting(conn, "sync_enabled", "true")
                app_db.set_setting(conn, "sync_server_url", "http://127.0.0.1:9999")
                app_db.set_setting(conn, "sync_last_at", "2026-12-01T00:00:00Z")

            with mock.patch.object(sync_client, "sync_now", side_effect=fake_sync_now):
                t = threading.Thread(target=lambda: sync_client.schedule_push(delay=0.02))
                t.start()
                t.join()
                await asyncio.sleep(0.08)
                self.assertTrue(called.is_set())

            # Rclone fallback when primary server is configured must NOT advance sync_last_at
            with mock.patch("app.sync_fallback.sync_via_rclone", return_value={"ok": True, "via": "rclone_fallback"}):
                await sync_client._run_rclone_fallback(
                    "gdrive:TeoSync",
                    "dev1",
                    "push",
                    "2026-12-10T00:00:00Z",
                    server_err="unreachable",
                    has_primary_server=True,
                )
            with app_db.get_db() as conn:
                self.assertEqual(app_db.get_setting(conn, "sync_last_at"), "2026-12-01T00:00:00Z")
                self.assertEqual(app_db.get_setting(conn, "sync_fallback_last_at"), "2026-12-10T00:00:00Z")

        asyncio.run(run_test())

    def test_webdav_blocks_root_overwrite_and_oversized_put(self) -> None:
        os.environ["WEBDAV_ENABLED"] = "true"
        os.environ["WEBDAV_USERNAME"] = "teo"
        os.environ["WEBDAV_PASSWORD"] = "pass123"
        auth_h = {"authorization": "Basic " + base64.b64encode(b"teo:pass123").decode("ascii")}

        (self.vault_dir / "Corso").mkdir(parents=True, exist_ok=True)
        (self.vault_dir / "Corso" / "Nota.md").write_text("# Keep me", encoding="utf-8")

        # MOVE into /webdav/ must return 403 and NEVER wipe vault_root
        st, _, _ = asyncio.run(
            _raw_webdav("MOVE", "/webdav/Corso/Nota.md", headers={**auth_h, "destination": "/webdav/"})
        )
        self.assertEqual(st, 403)
        self.assertTrue((self.vault_dir / "Corso" / "Nota.md").is_file())

        # COPY folder into its own descendant must return 403
        st_sub, _, _ = asyncio.run(
            _raw_webdav("COPY", "/webdav/Corso", headers={**auth_h, "destination": "/webdav/Corso/sub"})
        )
        self.assertEqual(st_sub, 403)

        # PUT exceeding WEBDAV_MAX_UPLOAD_MB returns 413 cleanly
        with mock.patch.object(app_config, "WEBDAV_MAX_UPLOAD_MB", 0):
            st_big, _, _ = asyncio.run(
                _raw_webdav("PUT", "/webdav/Corso/big.md", headers=auth_h, body=b"abc")
            )
            self.assertEqual(st_big, 413)

    def test_clean_broken_wikilinks_preserves_code_blocks_and_svg_sanitization(self) -> None:
        note = self.vault_dir / "Script.md"
        note.write_text(
            "Testo con [[LinkMorto]] fuori.\n\n"
            "```bash\nif [[ -f foo ]]; then echo ok; fi\n```\n\n"
            "Inline `[[InCode]]` deve restare.\n",
            encoding="utf-8",
        )
        res = vault_maintenance.clean_broken_wikilinks(self.vault_dir, dry_run=False, rebuild_indexes=False)
        self.assertEqual(res["removed_links"], 1)
        cleaned = note.read_text(encoding="utf-8")
        self.assertNotIn("[[LinkMorto]]", cleaned)
        self.assertIn("[[ -f foo ]]", cleaned)
        self.assertIn("[[InCode]]", cleaned)

        bad_svg = '<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script><rect width="10" height="10"/></svg>'
        self.assertIsNone(obsidian.normalize_and_validate_svg(bad_svg))
        bad_onload = '<svg xmlns="http://www.w3.org/2000/svg" onload="alert(1)"><rect width="10" height="10"/></svg>'
        self.assertIsNone(obsidian.normalize_and_validate_svg(bad_onload))
        b64_evil = base64.b64encode(bad_svg.encode("utf-8")).decode("ascii")
        md_in = f'<teo-file name="evil.svg" encoding="base64">{b64_evil}</teo-file>'
        out_md, saved = obsidian.extract_and_save_vault_attachments(self.vault_dir, "Mat", "Mat", md_in)
        self.assertEqual(saved, [])
        self.assertIn("<teo-file", out_md)

    def test_agy_client_structured_output_and_middle_truncation(self) -> None:
        long_prompt = "HEAD_ANCHOR\n" + ("X" * 5000) + "\nTAIL_QUESTION"
        clipped = agy_client.truncate_prompt_bytes(long_prompt, max_bytes=1200)
        self.assertIn("HEAD_ANCHOR", clipped)
        self.assertIn("TAIL_QUESTION", clipped)

        class FakeStructuredProc:
            returncode = 0

            async def communicate(self):
                payload = json.dumps(
                    {
                        "status": "SUCCESS",
                        "response": "Ecco il risultato:",
                        "structured_output": {"title": "OK", "items": [1]},
                        "usage": {"total_tokens": 10},
                    }
                ).encode("utf-8")
                return payload, b""

            def terminate(self):
                pass

            def kill(self):
                pass

            async def wait(self):
                return 0

        async def fake_exec(*cmd, **kwargs):
            return FakeStructuredProc()

        async def run_it():
            with mock.patch("asyncio.create_subprocess_exec", side_effect=fake_exec):
                data, _ = await agy_client.run_prompt_json("Test", {"type": "object"}, "gemini-4-neon-medium")
            self.assertEqual(data["title"], "OK")

        asyncio.run(run_it())

    def test_trust_proxy_uses_rightmost_xff_and_lessons_list_omits_blob(self) -> None:
        os.environ["TRUST_PROXY"] = "true"
        ip = auth.get_client_ip_from_scope(
            {"headers": [(b"x-forwarded-for", b"1.2.3.4, 198.51.100.7")], "client": ("127.0.0.1", 1111)}
        )
        self.assertEqual(ip, "198.51.100.7")

        # Create course + lesson + upload and verify GET lessons omits content_md & DELETE cleans upload
        c_res = self.client.post("/api/courses", json_body={"name": "SdC"}).json()
        cid = c_res["course"]["id"]
        l_res = self.client.post(
            f"/api/courses/{cid}/lessons",
            json_body={"title": "Trave", "content_md": "Contenuto molto lungo"},
        ).json()
        lid = l_res["lesson"]["id"]

        up_file = self.uploads_dir / f"lesson_{lid[:8]}_x.pdf"
        up_file.write_bytes(b"%PDF-1.4")
        with app_db.get_db() as conn:
            conn.execute(
                "INSERT INTO lesson_sources (id, lesson_id, source_type, label, path, created_at) VALUES (?,?,?,?,?,?)",
                ("src1", lid, "pdf_upload", "x.pdf", up_file.name, app_db.now_iso()),
            )

        list_res = self.client.get(f"/api/courses/{cid}/lessons")
        self.assertEqual(list_res.status_code, 200)
        lesson_item = list_res.json()["lessons"][0]
        self.assertTrue(lesson_item["has_content"])
        self.assertNotIn("content_md", lesson_item)

        del_res = self.client.delete(f"/api/courses/{cid}")
        self.assertEqual(del_res.status_code, 200)
        self.assertFalse(up_file.exists())

    # ------------------------------------------------------------------
    # 2. Exam Prep End-to-End Feature Tests
    # ------------------------------------------------------------------

    def _seed_course_with_lessons(self):
        c_res = self.client.post(
            "/api/courses",
            json_body={"name": "Scienza delle Costruzioni", "obsidian_folder": "Uni/SdC"},
        ).json()
        cid = c_res["course"]["id"]
        (self.vault_dir / "Uni" / "SdC").mkdir(parents=True, exist_ok=True)

        l1 = self.client.post(
            f"/api/courses/{cid}/lessons",
            json_body={"title": "Cinematica dei continui", "status": "completata", "content_md": "# Cinematica\nTensore $\\mathbf{E}$."},
        ).json()["lesson"]
        l2 = self.client.post(
            f"/api/courses/{cid}/lessons",
            json_body={"title": "Teorema di Von Mises", "status": "in_corso", "content_md": "# Von Mises\nCriterio energetico $\\sigma_{eq}$."},
        ).json()["lesson"]
        l3 = self.client.post(
            f"/api/courses/{cid}/lessons",
            json_body={"title": "Instabilità Euleriana", "status": "da_fare", "content_md": "# Carico critico\n$P_{cr} = \\pi^2 EI / L^2$."},
        ).json()["lesson"]

        # Add a doubt on l1 and a failed quiz attempt on l1
        self.client.post(
            f"/api/lessons/{l1['id']}/doubts",
            json_body={"topic": "Deformazioni principali", "detail": "Segno degli autovalori"},
        )
        with app_db.get_db() as conn:
            conn.execute(
                "UPDATE courses SET notation_md = ?, notation_updated_at = ? WHERE id = ?",
                (
                    "# Notazione\n\n## Registro simboli\n\n| Simbolo | Significato | Note | Lezione |\n| :--- | :--- | :--- | :--- |\n"
                    "| `$\\mathbf{E}$` | Tensore deformazione | | `001` |\n| `$P_{cr}$` | Carico critico | | `003` |\n",
                    app_db.now_iso(),
                    cid,
                ),
            )
            conn.execute(
                "INSERT INTO quizzes (id, lesson_id, title, questions_json, model, created_at) VALUES (?,?,?,?,?,?)",
                (
                    "qz1",
                    l1["id"],
                    "Quiz Cinematica",
                    json.dumps(
                        [
                            {
                                "question": "Cos'è la parte emisimmetrica?",
                                "options": ["Rotazione rigida", "Deformazione", "Taglio", "Dilatazione"],
                                "correct_index": 0,
                                "explanation": "Rotazione infinitesima.",
                                "topic": "Rotazione rigida",
                            }
                        ]
                    ),
                    "fast",
                    app_db.now_iso(),
                ),
            )
            conn.execute(
                "INSERT INTO quiz_attempts (id, quiz_id, lesson_id, score, total, answers_json, created_at) VALUES (?,?,?,?,?,?,?)",
                ("att1", "qz1", l1["id"], 0, 1, "[1]", app_db.now_iso()),
            )
        return cid, l1, l2, l3

    def test_scope_readiness_and_prompt_isolation(self) -> None:
        cid, l1, l2, l3 = self._seed_course_with_lessons()
        with app_db.get_db() as conn:
            course = dict(conn.execute("SELECT * FROM courses WHERE id = ?", (cid,)).fetchone())
            lessons = [dict(r) for r in conn.execute("SELECT * FROM lessons WHERE course_id = ? ORDER BY position", (cid,)).fetchall()]

            allowed, excluded, lmap = exam_service.resolve_course_scope(lessons, scope_mode="completed")
            self.assertEqual([l["id"] for l in allowed], [l1["id"]])
            self.assertEqual([l["id"] for l in excluded], [l2["id"], l3["id"]])

            allowed2, _, _ = exam_service.resolve_course_scope(lessons, scope_mode="completed_and_in_progress")
            self.assertEqual([l["id"] for l in allowed2], [l1["id"], l2["id"]])

            allowed_rng, _, _ = exam_service.resolve_course_scope(lessons, scope_mode="range", range_end_position=2)
            self.assertEqual([l["id"] for l in allowed_rng], [l1["id"], l2["id"]])

            allowed_man, _, _ = exam_service.resolve_course_scope(lessons, scope_mode="manual", manual_lesson_ids=[l2["id"]])
            self.assertEqual([l["id"] for l in allowed_man], [l2["id"]])

            allowed_all, excluded_all, _ = exam_service.resolve_course_scope(lessons, scope_mode="all")
            self.assertEqual(len(allowed_all), 3)
            self.assertEqual(len(excluded_all), 0)

            allowed_ids = {l1["id"]}
            self.assertEqual(
                exam_service.compute_item_readiness({"lesson_ids": [l1["id"]]}, allowed_ids, lmap)["readiness"],
                "pronto",
            )
            self.assertEqual(
                exam_service.compute_item_readiness({"lesson_ids": [l1["id"], l3["id"]]}, allowed_ids, lmap)["readiness"],
                "parziale",
            )
            self.assertEqual(
                exam_service.compute_item_readiness({"lesson_ids": [l3["id"]]}, allowed_ids, lmap)["readiness"],
                "futuro",
            )
            self.assertEqual(
                exam_service.compute_item_readiness({"lesson_ids": []}, allowed_ids, lmap)["readiness"],
                "da_mappare",
            )

            ctx = exam_service.build_course_context_bundle(conn, course, allowed, prioritize_weak=True)
            prompt = exam_prompts.build_written_generate_prompt(
                course_name=course["name"],
                mode="written_single",
                num_exercises=1,
                difficulty="esame",
                allowed_lessons_context=ctx["allowed_context"],
                excluded_lessons=excluded,
                course_notation=ctx["filtered_notation"],
                weak_signals_text=ctx["weak_text"],
                reference_items=[],
                adapt_mixed=True,
            )
            self.assertIn("Cinematica dei continui", prompt)
            self.assertIn("Deformazioni principali", prompt)
            self.assertIn("Rotazione rigida", prompt)
            self.assertIn(r"\mathbf{E}", prompt)
            self.assertNotIn("P_{cr}", prompt)
            self.assertIn("Instabilità Euleriana", prompt)

    def test_exam_archive_generation_grading_oral_doubts_obsidian_and_sync(self) -> None:
        cid, l1, l2, l3 = self._seed_course_with_lessons()

        # 1. Create text material and run mocked extraction
        async def fake_run_json(prompt, schema, model, **kwargs):
            purpose = kwargs.get("purpose", "")
            if purpose == "esame_estrazione":
                return (
                    {
                        "items": [
                            {
                                "item_type": "scritto",
                                "title": "Analisi deformazione piana",
                                "prompt_md": "Calcola gli autovalori di $\\mathbf{E}$.",
                                "solution_md": "Risolvi $\\det(\\mathbf{E}-\\lambda\\mathbf{I})=0$.",
                                "points": "10 pt",
                                "difficulty": "esame",
                                "topics": ["Cinematica"],
                                "matched_lesson_ids": [l1["id"]],
                            },
                            {
                                "item_type": "orale",
                                "title": "Domanda su Von Mises e Instabilità",
                                "prompt_md": "Confronta Von Mises con il carico critico euleriano.",
                                "solution_md": "",
                                "points": "",
                                "difficulty": "esame",
                                "topics": ["Resistenza", "Instabilità"],
                                "matched_lesson_ids": [l2["id"], l3["id"]],
                            },
                        ]
                    },
                    {"total_tokens": 100},
                )
            if purpose == "esame_scritto_genera":
                return (
                    {
                        "title": "Simulazione Analisi Tensore",
                        "exercises": [
                            {
                                "title": "Deformazioni principali",
                                "statement_md": (
                                    "Determina le direzioni principali.\n\n"
                                    '<teo-file name="fig-esame-1.svg">'
                                    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100"><rect x="10" y="10" width="80" height="80" fill="#fff" stroke="#000"/></svg>'
                                    "</teo-file>"
                                ),
                                "points": "15 pt",
                                "difficulty": "esame",
                                "lesson_ids": [l1["id"]],
                                "topics": ["Autovalori"],
                                "hints": ["Hint 1", "Hint 2", "Hint 3"],
                                "solution_md": "Soluzione passo-passo.",
                            }
                        ],
                    },
                    {"total_tokens": 200},
                )
            if purpose == "esame_correzione":
                return (
                    {
                        "score": 12.0,
                        "max_score": 15.0,
                        "verdict": "parziale",
                        "summary": "Impostazione corretta, errore di segno finale.",
                        "feedback_md": "Buona matrice iniziale, rivedi il segno della traccia.",
                        "errors": [
                            {
                                "topic": "Segno invariante I1",
                                "detail": "Hai invertito il segno nel polinomio caratteristico.",
                                "lesson_id": l1["id"],
                            }
                        ],
                    },
                    {"total_tokens": 150},
                )
            if purpose == "esame_orale_schede":
                return (
                    {
                        "title": "Schede Cinematica",
                        "cards": [
                            {
                                "title": "Tensore delle piccole deformazioni",
                                "question_md": "Definisca il tensore $\\mathbf{E}$ e il suo significato.",
                                "key_points": ["Parte simmetrica gradiente", "Allungamenti e scorrimenti"],
                                "common_traps": ["Dimenticare ipotesi piccoli spostamenti"],
                                "model_answer_md": "Risposta completa.",
                                "lesson_ids": [l1["id"]],
                                "topics": ["Cinematica"],
                            }
                        ],
                    },
                    {"total_tokens": 120},
                )
            if purpose == "esame_orale_valuta":
                return (
                    {
                        "score_30": 27,
                        "verdict": "Buona preparazione",
                        "summary": "Esposizione chiara sulle ipotesi.",
                        "strengths": ["Linearizzazione corretta"],
                        "gaps": [
                            {
                                "topic": "Scorrimento angolare",
                                "detail": "Confusione fattore 1/2 su gamma_xy.",
                                "lesson_id": l1["id"],
                            }
                        ],
                        "study_plan_md": "Rivedi la lezione 001.",
                    },
                    {"total_tokens": 140},
                )
            raise AssertionError(f"Unexpected purpose: {purpose}")

        async def fake_stream_prompt(prompt, model, **kwargs):
            yield {"type": "delta", "text": "Domanda di prova: "}
            yield {"type": "delta", "text": "spiega $\\mathbf{E}$."}
            yield {"type": "done", "response": "Domanda di prova: spiega $\\mathbf{E}$.", "usage": {"total_tokens": 80}}

        with mock.patch.object(agy_client, "run_prompt_json", side_effect=fake_run_json), \
             mock.patch.object(agy_client, "stream_prompt", side_effect=fake_stream_prompt):

            async def run_flow():
                # A. Create text material with auto_split and wait for background extraction task
                res_mat = await exam_routes.api_create_exam_text_material(
                    cid,
                    exam_routes.ExamTextMaterialCreate(
                        title="Appello Luglio",
                        exam_type="misto",
                        has_solution=True,
                        raw_text="Esercizio 1: Autovalori...\nDomanda 2: Von Mises vs Eulero",
                        auto_split=True,
                    ),
                )
                mid = res_mat["material"]["id"]
                task = exam_service._ACTIVE_EXTRACTION_TASKS.get(mid)
                if task:
                    await task

                # Verify overview shows readiness badges (item 1 pronto, item 2 futuro under completed scope)
                ov_resp = await self.client._request_async(
                    "GET",
                    f"/api/courses/{cid}/exam/overview?scope_mode=completed",
                    client=("127.0.0.1", 12345),
                    headers=None,
                    json_body=None,
                    use_cookies=True,
                )
                self.assertEqual(ov_resp.status_code, 200)
                ov = ov_resp.json()
                self.assertEqual(len(ov["items"]), 2)
                by_title = {it["title"]: it for it in ov["items"]}
                self.assertEqual(by_title["Analisi deformazione piana"]["readiness"], "pronto")
                self.assertEqual(by_title["Domanda su Von Mises e Instabilità"]["readiness"], "futuro")

                # Update item manually
                item1_id = by_title["Analisi deformazione piana"]["id"]
                upd = exam_routes.api_update_exam_item(
                    item1_id, exam_routes.ExamBankItemUpdate(points="12 pt")
                )
                self.assertEqual(upd["item"]["points"], "12 pt")

                # B. Generate verbatim session (0 tokens)
                verb_res = await exam_routes.api_generate_exam_session(
                    cid,
                    exam_routes.ExamSessionGenerateRequest(
                        mode="written_single",
                        scope_mode="completed",
                        source_item_ids=[item1_id],
                        use_verbatim=True,
                    ),
                )
                self.assertEqual(verb_res["session"]["exercises"][0]["points"], "12 pt")

                # C. Generate AI written session + SVG asset serving
                wr_res = await exam_routes.api_generate_exam_session(
                    cid,
                    exam_routes.ExamSessionGenerateRequest(
                        mode="written_mock",
                        scope_mode="completed",
                        num_items=1,
                        timer_minutes=60,
                    ),
                )
                sid = wr_res["session"]["id"]
                stmt_md = wr_res["session"]["exercises"][0]["statement_md"]
                self.assertIn(f"/api/exams/session-assets/{cid}/{sid}/", stmt_md)
                svg_name = stmt_md.split(f"/api/exams/session-assets/{cid}/{sid}/")[1].split(")")[0]
                asset_resp = await exam_routes.api_get_exam_session_asset(cid, sid, svg_name)
                self.assertIn(b"<svg", asset_resp.body)

                # D. Grade written exercise with text + uploaded handwritten PNG
                fake_photo = _FakeUploadFile("foglio.png", _make_png_bytes((245, 245, 245)))
                grade_res = await exam_routes.api_grade_exam_exercise(
                    sid,
                    0,
                    answer_text="Calcolo $\\det(E - \\lambda I)$",
                    model="",
                    files=[fake_photo],
                )
                self.assertEqual(grade_res["grading"]["score"], 12.0)
                self.assertEqual(len(grade_res["exercise"]["answer_attachments"]), 1)

                # E. Send error to lesson_doubts
                doubt_res = exam_routes.api_exam_send_doubt(
                    sid,
                    exam_routes.ExamSendDoubtRequest(
                        lesson_id=l1["id"],
                        topic="Segno invariante I1",
                        detail="Rivedere segno nel polinomio",
                    ),
                )
                self.assertEqual(doubt_res["doubt"]["source"], "exam")

                # F. Q&A SSE on written exercise
                qa_resp = await exam_routes.api_ask_exam_exercise(
                    sid, 0, exam_routes.ExamAskRequest(question="Perché cambia segno?")
                )
                qa_chunks = []
                async for ch in qa_resp.body_iterator:
                    qa_chunks.append(ch if isinstance(ch, str) else ch.decode("utf-8"))
                self.assertIn('"type": "done"', "".join(qa_chunks))

                # G. Export written session to Obsidian in Esami/ and verify lesson isolation
                exp_res = exam_routes.api_export_exam_session_obsidian(sid)
                self.assertIn("/Esami/", exp_res["rel_path"])
                self.assertTrue((self.vault_dir / exp_res["rel_path"]).is_file())
                top_notes = obsidian.list_vault_notes(self.vault_dir, folder="Uni/SdC", recursive=False)
                self.assertFalse(any("Esami" in n["rel_path"] for n in top_notes))

                # H. Oral cards + self rating
                cards_res = await exam_routes.api_generate_exam_session(
                    cid,
                    exam_routes.ExamSessionGenerateRequest(mode="oral_cards", scope_mode="completed", num_items=1),
                )
                csid = cards_res["session"]["id"]
                rated = exam_routes.api_update_exam_exercise(
                    csid, 0, exam_routes.ExamExerciseDraftUpdate(self_rating="incerto")
                )
                self.assertEqual(rated["exercise"]["self_rating"], "incerto")

                # I. Oral interview: opening + SSE turn with photo + /30 evaluation
                oral_res = await exam_routes.api_generate_exam_session(
                    cid,
                    exam_routes.ExamSessionGenerateRequest(mode="oral_interview", scope_mode="completed"),
                )
                osid = oral_res["session"]["id"]
                self.assertEqual(len(oral_res["messages"]), 1)

                turn_resp = await exam_routes.api_oral_interview_turn(
                    osid,
                    message="È la parte simmetrica del gradiente di spostamento.",
                    model="",
                    files=[_FakeUploadFile("schema.png", _make_png_bytes((250, 250, 250)))],
                )
                turn_chunks = []
                async for ch in turn_resp.body_iterator:
                    turn_chunks.append(ch if isinstance(ch, str) else ch.decode("utf-8"))
                self.assertIn('"type": "done"', "".join(turn_chunks))

                eval_res = await exam_routes.api_evaluate_oral_interview(osid)
                self.assertEqual(eval_res["evaluation"]["score_30"], 27)
                self.assertEqual(eval_res["session"]["status"], "completata")

                # J. Sync dump + merge round-trip + tombstone cascade on second temp DB
                with app_db.get_db() as conn:
                    dump = app_db.get_sync_dump_payload(conn)
                self.assertGreaterEqual(len(dump["exam_materials"]), 1)
                self.assertGreaterEqual(len(dump["exam_bank_items"]), 2)
                self.assertGreaterEqual(len(dump["exam_sessions"]), 3)
                self.assertGreaterEqual(len(dump["exam_session_messages"]), 3)

                peer_db = self.tmp / "peer.db"
                orig_db = (app_config.DB_PATH, app_db.DB_PATH)
                try:
                    app_config.DB_PATH = peer_db
                    app_db.DB_PATH = peer_db
                    app_db.init_db()
                    with app_db.get_db() as pconn:
                        app_db.merge_sync_payload(pconn, dump)
                        self.assertEqual(
                            pconn.execute("SELECT COUNT(*) FROM exam_bank_items").fetchone()[0],
                            len(dump["exam_bank_items"]),
                        )
                finally:
                    app_config.DB_PATH, app_db.DB_PATH = orig_db

                # Delete course records tombstones for exam tables and cleans uploads dir
                del_c = await self.client._request_async(
                    "DELETE",
                    f"/api/courses/{cid}",
                    client=("127.0.0.1", 12345),
                    headers=None,
                    json_body=None,
                    use_cookies=True,
                )
                self.assertEqual(del_c.status_code, 200)
                with app_db.get_db() as conn:
                    t_names = {r[0] for r in conn.execute("SELECT DISTINCT table_name FROM sync_deletions").fetchall()}
                self.assertIn("exam_materials", t_names)
                self.assertIn("exam_bank_items", t_names)
                self.assertIn("exam_sessions", t_names)
                self.assertFalse((self.uploads_dir / "exams" / cid).exists())

            asyncio.run(run_flow())

    def test_exam_v2_bulk_upload_duration_profile_playbook_strategies_and_sync(self):
        cid = app_db.new_id()
        l1 = {"id": app_db.new_id()}
        l2 = {"id": app_db.new_id()}
        ts = app_db.now_iso()
        with app_db.get_db() as conn:
            conn.execute(
                "INSERT INTO courses (id, name, obsidian_folder, description, notation_md, notation_updated_at, created_at) "
                "VALUES (?, ?, ?, '', '', '', ?)",
                (cid, "Meccanica Orbitale", "Uni/MO", ts),
            )
            conn.execute(
                "INSERT INTO lessons (id, course_id, position, number_prefix, title, status, obsidian_rel_path, content_md, created_at, updated_at) "
                "VALUES (?, ?, 1, '001', 'Problema dei due corpi', 'completata', 'Uni/MO/001.md', ?, ?, ?)",
                (l1["id"], cid, "Equazione delle orbite: $r = \\frac{p}{1 + e\\cos\\theta}$. Vis-viva: $v^2 = \\mu(2/r - 1/a)$.", ts, ts),
            )
            conn.execute(
                "INSERT INTO lessons (id, course_id, position, number_prefix, title, status, obsidian_rel_path, content_md, created_at, updated_at) "
                "VALUES (?, ?, 2, '002', 'Perturbazioni J2', 'da_fare', 'Uni/MO/002.md', ?, ?, ?)",
                (l2["id"], cid, "Precessione nodale dovuta a $J_2$.", ts, ts),
            )

        # Two Obsidian exam notes
        mo_dir = self.vault_dir / "Uni" / "MO"
        mo_dir.mkdir(parents=True, exist_ok=True)
        (mo_dir / "Appello_2025-06-15.md").write_text(
            "Tempo: 90 minuti.\nCalcolare semiasse maggiore $a$ e velocità al pericentro.", encoding="utf-8"
        )
        (mo_dir / "Appello_2025-07-20.md").write_text(
            "Discutere effetto di $J_2$ sulla precessione del nodo ascendente.", encoding="utf-8"
        )

        captured_prompts: list[tuple[str, str]] = []

        async def fake_run_json(prompt, schema, model, cwd=None, purpose="", add_dirs=None, timeout=None):
            captured_prompts.append((purpose, prompt))
            if purpose == "esame_estrazione":
                return (
                    {
                        "detected_duration_minutes": 90 if "Tempo: 90 minuti" in prompt else 0,
                        "warnings": [],
                        "items": [
                            {
                                "item_type": "scritto",
                                "title": "Orbita ellittica" if "semiasse" in prompt else "Precessione J2",
                                "prompt_md": "Calcola $a$ e $v_p$." if "semiasse" in prompt else "Calcola $\\dot{\\Omega}$ da $J_2$.",
                                "solution_md": "Usa vis-viva." if "semiasse" in prompt else "Usa formula $J_2$.",
                                "points": "15 pt",
                                "difficulty": "esame",
                                "topics": ["orbite"],
                                "matched_lesson_ids": [l1["id"]] if "semiasse" in prompt else [l2["id"]],
                                "figures": [],
                            }
                        ],
                    },
                    {"total_tokens": 80},
                )
            if purpose == "esame_profilo":
                return (
                    {
                        "typical_duration_minutes": 90,
                        "typical_exercise_count": 2,
                        "summary_md": "Scritto tipico da 90 min su due corpi e $J_2$.",
                        "typical_structure_md": "Due problemi da 15 pt.",
                        "recurring_archetypes": [
                            {
                                "name": "Caratterizzazione orbita kepleriana",
                                "frequency": "molto_alta",
                                "item_type": "scritto",
                                "typical_points": "15 pt",
                                "typical_minutes": 40,
                                "description_md": "Ricavare $a, e, v_p$ da dati al pericentro/apocentro.",
                                "lesson_ids": [l1["id"], "non-existent-id"],
                                "common_pitfalls": ["Confondere raggio e quota"],
                            }
                        ],
                        "topic_weights": [
                            {"topic": "Due corpi", "weight_pct": 60, "lesson_ids": [l1["id"]], "notes": "Frequente"},
                            {"topic": "Perturbazioni J2", "weight_pct": 40, "lesson_ids": [l2["id"]], "notes": "Secondo esercizio"},
                        ],
                        "professor_style_traps": ["Attenzione a km vs m"],
                    },
                    {"total_tokens": 120},
                )
            if purpose == "esame_strategia_corso":
                return (
                    {
                        "title": "Playbook Scritto — 90 min",
                        "overview_md": "Inizia dai calcoli simbolici sulla vis-viva.",
                        "attack_order": [
                            {"step": 1, "target_archetype": "Caratterizzazione orbita kepleriana", "recommended_minutes": 40, "why_md": "Alta resa."},
                        ],
                        "archetype_strategies": [
                            {
                                "archetype_name": "Caratterizzazione orbita kepleriana",
                                "lesson_ids": [l1["id"], l2["id"]],  # l2 should be filtered out
                                "recommended_method": "Equazione vis-viva simbolica",
                                "why_best_for_constraints_md": "Riduce al minimo gli errori aritmetici.",
                                "step_by_step_plan_md": "1. Isola $a$ da $r_p, r_a$. 2. Applica vis-viva.",
                                "shortcuts_and_checks": ["Controlla $v_p > v_a$"],
                                "avoid_mistakes": ["Non inserire numeri troppo presto"],
                            }
                        ],
                        "anti_error_checklist": ["Verifica unità SI (m, s)"],
                        "out_of_scope_warnings": ["Perturbazioni J2 richiede la lezione 002 (da fare)."],
                    },
                    {"total_tokens": 150},
                )
            if purpose == "esame_scritto_genera":
                return (
                    {
                        "title": "Simulazione 60 min",
                        "exercises": [
                            {
                                "title": "Orbita ellittica terrestre",
                                "statement_md": "Determina $a$ e $v_p$.",
                                "points": "15 pt",
                                "estimated_minutes": 25,
                                "difficulty": "esame",
                                "lesson_ids": [l1["id"]],
                                "topics": ["vis-viva"],
                                "hints": ["h1", "h2", "h3"],
                                "solution_md": "Soluzione passo-passo.",
                            },
                            {
                                "title": "Velocità di fuga",
                                "statement_md": "Calcola $v_{esc}$.",
                                "points": "15 pt",
                                "estimated_minutes": 25,
                                "difficulty": "esame",
                                "lesson_ids": [l1["id"]],
                                "topics": ["energia"],
                                "hints": ["h1", "h2", "h3"],
                                "solution_md": "Soluzione fuga.",
                            },
                        ],
                    },
                    {"total_tokens": 180},
                )
            if purpose == "esame_strategia_esercizio":
                return (
                    {
                        "recommended_method": "Conservazione energia + vis-viva",
                        "estimated_minutes": 22,
                        "why_best_md": "Evita algebra pesante.",
                        "alternative_methods_md": "Integrazione diretta troppo lunga.",
                        "step_by_step_strategy_md": "1. Converti quota in raggio $r = R_T + h$.",
                        "anti_error_checks": ["Controlla $\\mu$ in $\\mathrm{m^3/s^2}$"],
                        "time_allocation": [
                            {"phase": "Lettura e setup", "minutes": 5, "focus": "Unità SI"},
                            {"phase": "Calcolo simbolico", "minutes": 17, "focus": "Vis-viva"},
                        ],
                        "out_of_scope_warning": "",
                    },
                    {"total_tokens": 100},
                )
            raise AssertionError(f"Unexpected purpose: {purpose}")

        async def run_flow():
            with mock.patch("app.agy_client.run_prompt_json", side_effect=fake_run_json):
                # 1. Bulk upload files: separate (2 files -> 2 materials) vs single (2 files -> 1 material)
                sep_res = await exam_routes.api_upload_exam_material(
                    cid,
                    files=[
                        _FakeUploadFile("2025-01-10_appelloA.png", _make_png_bytes((240, 240, 240))),
                        _FakeUploadFile("2025-02-10_appelloB.png", _make_png_bytes((230, 230, 230))),
                    ],
                    title="",
                    exam_type="scritto",
                    exam_date="",
                    duration_minutes="120",
                    upload_mode="separate",
                    has_solution="false",
                    model="mock-vision",
                )
                self.assertEqual(sep_res["count"], 2)
                self.assertEqual(sep_res["materials"][0]["exam_date"], "2025-01-10")
                self.assertEqual(sep_res["materials"][0]["duration_minutes"], 120)

                sng_res = await exam_routes.api_upload_exam_material(
                    cid,
                    files=[
                        _FakeUploadFile("pag1.png", _make_png_bytes((240, 240, 240))),
                        _FakeUploadFile("pag2.png", _make_png_bytes((230, 230, 230))),
                    ],
                    title="Compito multipagina",
                    exam_type="scritto",
                    exam_date="",
                    duration_minutes="",
                    upload_mode="single",
                    has_solution="false",
                    model="mock-vision",
                )
                self.assertEqual(sng_res["count"], 1)
                self.assertEqual(len(sng_res["material"]["source_files"]), 2)

                # Wait or delete file materials before testing obsidian bulk + duration auto-detect
                for m in list(sep_res["materials"]) + [sng_res["material"]]:
                    task = exam_service._ACTIVE_EXTRACTION_TASKS.get(m["id"])
                    if task:
                        task.cancel()
                        try:
                            await task
                        except (asyncio.CancelledError, Exception):
                            pass
                    exam_routes.api_delete_exam_material(m["id"])

                # 2. Bulk Obsidian import + detected_duration_minutes auto-fill
                bulk_obs = await exam_routes.api_bulk_import_obsidian_exam_materials(
                    cid,
                    exam_routes.ExamObsidianBulkCreate(
                        rel_paths=["Uni/MO/Appello_2025-06-15.md", "Uni/MO/Appello_2025-07-20.md"],
                        exam_type="scritto",
                        auto_split=True,
                    ),
                )
                self.assertEqual(bulk_obs["count"], 2)
                for m in bulk_obs["materials"]:
                    task = exam_service._ACTIVE_EXTRACTION_TASKS.get(m["id"])
                    if task:
                        await task
                m1 = exam_routes.api_get_exam_material(bulk_obs["materials"][0]["id"])["material"]
                m2 = exam_routes.api_get_exam_material(bulk_obs["materials"][1]["id"])["material"]
                self.assertEqual(m1["duration_minutes"], 90)
                self.assertIsNone(m2["duration_minutes"])

                # 3. PATCH material metadata
                patched = exam_routes.api_update_exam_material(
                    m2["id"], exam_routes.ExamMaterialUpdate(duration_minutes=105, title="Appello Luglio 2025")
                )
                self.assertEqual(patched["material"]["duration_minutes"], 105)
                self.assertEqual(patched["material"]["title"], "Appello Luglio 2025")

                # 4. Overview shows profile_stale=True before first analysis
                ov_before = exam_routes.api_exam_overview(cid, scope_mode="completed", range_end=None, lesson_ids="")
                self.assertTrue(ov_before["exam_profile"]["profile_stale"])
                self.assertEqual(len(ov_before["strategy_presets"]), 6)

                # 5. Save course defaults & analyze profile
                exam_routes.api_update_exam_profile_settings(
                    cid,
                    exam_routes.ExamProfileSettingsUpdate(
                        default_written_duration_minutes=90,
                        default_strategy_prefs=["minimize_calc_errors", "maximize_speed"],
                        default_strategy_notes="Pochi conti numerici",
                    ),
                )
                prof_res = await exam_routes.api_analyze_exam_profile(cid)
                self.assertFalse(prof_res["exam_profile"]["profile_stale"])
                self.assertEqual(prof_res["exam_profile"]["profile"]["typical_duration_minutes"], 90)
                # Unknown lesson_id must be filtered out
                self.assertEqual(
                    prof_res["exam_profile"]["profile"]["recurring_archetypes"][0]["lesson_ids"],
                    [l1["id"]],
                )

                # 6. Generate global Playbook strictly inside completed lessons + Obsidian export
                pb_res = await exam_routes.api_generate_exam_playbook(
                    cid,
                    exam_routes.ExamPlaybookGenerateRequest(
                        scope_mode="completed",
                        duration_minutes=90,
                        strategy_prefs=["minimize_calc_errors"],
                        custom_notes="Voglio essere rapido",
                    ),
                )
                pb_prompt = [p for purp, p in captured_prompts if purp == "esame_strategia_corso"][-1]
                self.assertIn("Perturbazioni J2", pb_prompt)  # listed in excluded ban block
                self.assertIn("Minimizza errori di calcolo", pb_prompt)
                self.assertIn("Voglio essere rapido", pb_prompt)
                # l2 must be stripped from archetype_strategies[].lesson_ids
                self.assertEqual(pb_res["playbook"]["archetype_strategies"][0]["lesson_ids"], [l1["id"]])

                exp_pb = exam_routes.api_export_exam_playbook_obsidian(cid)
                self.assertIn("/Esami/", exp_pb["rel_path"])
                self.assertTrue((self.vault_dir / exp_pb["rel_path"]).is_file())
                top_notes = obsidian.list_vault_notes(self.vault_dir, folder="Uni/MO", recursive=False)
                self.assertFalse(any("Esami" in n["rel_path"] for n in top_notes))

                # 7. Written mock generation with duration calibration + auto_num_items + profile + prefs
                wr_res = await exam_routes.api_generate_exam_session(
                    cid,
                    exam_routes.ExamSessionGenerateRequest(
                        mode="written_mock",
                        scope_mode="completed",
                        auto_num_items=True,
                        timer_minutes=60,
                        strategy_prefs=["minimize_calc_errors"],
                    ),
                )
                gen_prompt = [p for purp, p in captured_prompts if purp == "esame_scritto_genera"][-1]
                self.assertIn("60 minuti", gen_prompt)
                self.assertIn("PROFILO ESAME DEL CORSO", gen_prompt)
                self.assertIn("Minimizza errori di calcolo", gen_prompt)
                self.assertEqual(wr_res["session"]["strategy_prefs"], ["minimize_calc_errors"])
                self.assertEqual(wr_res["session"]["exercises"][0]["estimated_minutes"], 25)

                # 8. Per-exercise strategy on archive item & session exercise
                item_id = ov_before["items"][0]["id"]
                it_strat = await exam_routes.api_generate_bank_item_strategy(
                    item_id,
                    exam_routes.ExamItemStrategyRequest(
                        scope_mode="completed",
                        target_minutes=20,
                        strategy_prefs=["maximize_speed"],
                    ),
                )
                self.assertEqual(it_strat["item"]["strategy"]["recommended_method"], "Conservazione energia + vis-viva")

                sid = wr_res["session"]["id"]
                ex_strat = await exam_routes.api_generate_session_exercise_strategy(
                    sid,
                    0,
                    exam_routes.ExamExerciseStrategyRequest(strategy_prefs=["dimensional_sanity_checks"]),
                )
                self.assertEqual(ex_strat["exercise"]["strategy"]["estimated_minutes"], 22)

                # 9. Sync dump/merge round-trip & tombstone cascade for course_exam_profiles
                with app_db.get_db() as conn:
                    dump = app_db.get_sync_dump_payload(conn)
                self.assertEqual(len(dump["course_exam_profiles"]), 1)

                peer_db = self.tmp / "peer_v2.db"
                orig_db = (app_config.DB_PATH, app_db.DB_PATH)
                try:
                    app_config.DB_PATH = peer_db
                    app_db.DB_PATH = peer_db
                    app_db.init_db()
                    with app_db.get_db() as pconn:
                        app_db.merge_sync_payload(pconn, dump)
                        prof_row = pconn.execute(
                            "SELECT default_written_duration_minutes FROM course_exam_profiles WHERE course_id = ?",
                            (cid,),
                        ).fetchone()
                        self.assertEqual(prof_row["default_written_duration_minutes"], 90)
                        mat_durs = {
                            r["duration_minutes"]
                            for r in pconn.execute("SELECT duration_minutes FROM exam_materials WHERE course_id = ?", (cid,)).fetchall()
                        }
                        self.assertIn(90, mat_durs)
                        self.assertIn(105, mat_durs)
                finally:
                    app_config.DB_PATH, app_db.DB_PATH = orig_db

                del_c = await self.client._request_async(
                    "DELETE",
                    f"/api/courses/{cid}",
                    client=("127.0.0.1", 12345),
                    headers=None,
                    json_body=None,
                    use_cookies=True,
                )
                self.assertEqual(del_c.status_code, 200)
                with app_db.get_db() as conn:
                    t_names = {r[0] for r in conn.execute("SELECT DISTINCT table_name FROM sync_deletions").fetchall()}
                self.assertIn("course_exam_profiles", t_names)

        asyncio.run(run_flow())

    def test_context_bundle_lists_all_90_lessons_without_truncation(self):
        cid = app_db.new_id()
        ts = app_db.now_iso()
        lids: list[str] = []
        with app_db.get_db() as conn:
            conn.execute(
                "INSERT INTO courses (id, name, obsidian_folder, description, notation_md, notation_updated_at, created_at) "
                "VALUES (?, 'Corso Lungo 90', 'Uni/CL90', '', '', '', ?)",
                (cid, ts),
            )
            for i in range(1, 91):
                lid = app_db.new_id()
                lids.append(lid)
                pref = f"{i:03d}"
                body = (
                    f"# Lezione {pref}\n## Concetti chiave\n"
                    + ("Teoria dettagliata e formule importanti per la preparazione d'esame. " * 120)
                )
                conn.execute(
                    "INSERT INTO lessons (id, course_id, position, number_prefix, title, status, obsidian_rel_path, content_md, created_at, updated_at) "
                    "VALUES (?, ?, ?, ?, ?, 'completata', ?, ?, ?, ?)",
                    (lid, cid, i, pref, f"Argomento avanzato numero {pref} della materia", f"Uni/CL90/{pref}.md", body, ts, ts),
                )
            # Mark an early lesson with a doubt to verify exam priority still gets excerpts
            conn.execute(
                "INSERT INTO lesson_doubts (id, lesson_id, topic, detail, source, integrated, created_at, updated_at) "
                "VALUES (?, ?, 'Dubbio iniziale', 'Dettaglio dubbio', 'chat', 0, ?, ?)",
                (app_db.new_id(), lids[0], ts, ts),
            )
            course = dict(conn.execute("SELECT * FROM courses WHERE id = ?", (cid,)).fetchone())
            lessons = [
                dict(r)
                for r in conn.execute(
                    "SELECT * FROM lessons WHERE course_id = ? ORDER BY position ASC", (cid,)
                ).fetchall()
            ]
            # Prioritize late lessons (078..083)
            prio = lids[77:83]
            bundle = exam_service.build_course_context_bundle(
                conn, course, lessons, priority_lesson_ids=prio, prioritize_weak=True
            )
        ctx = bundle["allowed_context"]
        list_part, _, excerpt_part = ctx.partition("#### ESTRATTI DI TEORIA")
        for i in range(1, 91):
            self.assertIn(f"[{i:03d}]", list_part, f"Missing lesson {i:03d} in ELENCO LEZIONI AUTORIZZATE")
        self.assertEqual(len(bundle["catalog"]), 90)
        # Verify prioritized late lessons appear in theory excerpts alongside weak lesson 001
        for num in ("078", "079", "080", "081", "082", "083", "001"):
            self.assertIn(f"#### [{num}]", excerpt_part, f"Expected [{num}] in theory excerpts")


class ExamAsyncGenerationAndTimeoutTests(unittest.TestCase):
    def _setup_isolated_db(self):
        from contextlib import ExitStack
        from pathlib import Path
        from unittest.mock import patch
        from app import config, db, exam_service, sync_client

        stack = ExitStack()
        tmp = stack.enter_context(tempfile.TemporaryDirectory())
        tmp_root = Path(tmp)
        db_path = tmp_root / "study.db"
        stack.enter_context(patch.object(config, "DB_PATH", db_path))
        stack.enter_context(patch.object(db, "DB_PATH", db_path))
        stack.enter_context(patch.object(sync_client, "schedule_push", lambda *a, **k: None))
        db.init_db()
        exam_service._ACTIVE_GENERATION_TASKS.clear()
        exam_service._GENERATION_PROGRESS.clear()
        self.addCleanup(stack.close)
        self.addCleanup(exam_service._ACTIVE_GENERATION_TASKS.clear)
        self.addCleanup(exam_service._GENERATION_PROGRESS.clear)
        return tmp_root, db_path

    def _seed_course_and_lesson(self, course_id="course-async-1", lesson_id="lesson-1"):
        from app import db

        ts = "2026-12-24T00:00:00+00:00"
        with db.get_db() as conn:
            conn.execute(
                """
                INSERT INTO courses (id, name, obsidian_folder, description, notation_md, notation_updated_at, created_at)
                VALUES (?, ?, ?, '', '', '', ?)
                """,
                (course_id, "Scienza delle Costruzioni", "Scienza", ts),
            )
            conn.execute(
                """
                INSERT INTO lessons (id, course_id, position, number_prefix, title, status, obsidian_rel_path, content_md, created_at, updated_at)
                VALUES (?, ?, 1, '001', 'Flessione retta', 'completata', '001.md', ?, ?, ?)
                """,
                (
                    lesson_id,
                    course_id,
                    "## Flessione\nEquazione della linea elastica $EI v''(x) = -M(x)$.",
                    ts,
                    ts,
                ),
            )
            conn.commit()
        return course_id, lesson_id

    @staticmethod
    def _make_fake_proc(steps, stderr_bytes=b""):
        class _FakeStdout:
            def __init__(self, script):
                self._script = list(script)
                self._idx = 0
                self.closed = False

            async def readline(self):
                if self.closed or self._idx >= len(self._script):
                    return b""
                delay, payload = self._script[self._idx]
                self._idx += 1
                if delay:
                    await asyncio.sleep(delay)
                if self.closed:
                    return b""
                return payload

        class _FakeStderr:
            def __init__(self, data):
                self._data = data

            async def read(self):
                return self._data

        class _FakeProc:
            def __init__(self, script, err):
                self.stdout = _FakeStdout(script)
                self.stderr = _FakeStderr(err)
                self.returncode = None
                self.terminated = False
                self.killed = False

            def terminate(self):
                self.terminated = True
                self.stdout.closed = True
                if self.returncode is None:
                    self.returncode = -15

            def kill(self):
                self.killed = True
                self.stdout.closed = True
                if self.returncode is None:
                    self.returncode = -9

            async def wait(self):
                if self.returncode is None:
                    self.returncode = 0
                return self.returncode

            async def communicate(self):
                lines = []
                while True:
                    line = await self.stdout.readline()
                    if not line:
                        break
                    lines.append(line)
                err = await self.stderr.read()
                if self.returncode is None:
                    self.returncode = 0
                return b"".join(lines), err

        return _FakeProc(steps, stderr_bytes)

    def test_run_prompt_json_streaming_flags_progress_stall_and_total_timeout(self):
        from unittest.mock import patch
        from app import agy_client, db

        tmp_root, _ = self._setup_isolated_db()
        schema = {
            "type": "object",
            "properties": {"title": {"type": "string"}, "exercises": {"type": "array"}},
            "required": ["title", "exercises"],
        }

        async def _run():
            # 1. Success path with structured_output and progress callbacks
            seen_cmds = []
            progress_events = []
            ok_lines = [
                (0, (json.dumps({"event": "init", "conversation_id": "s1"}) + "\n").encode()),
                (
                    0,
                    (
                        json.dumps(
                            {
                                "event": "step_update",
                                "step_update": {
                                    "step_type": "agent_response",
                                    "text_delta": '{"title": "Sim"}',
                                    "usage": {"thinking_tokens": 300},
                                },
                            }
                        )
                        + "\n"
                    ).encode(),
                ),
                (
                    0,
                    (
                        json.dumps(
                            {
                                "event": "result",
                                "result": {
                                    "status": "SUCCESS",
                                    "structured_output": {"title": "Sim", "exercises": []},
                                    "usage": {
                                        "input_tokens": 120,
                                        "output_tokens": 45,
                                        "thinking_tokens": 300,
                                        "total_tokens": 465,
                                    },
                                },
                            }
                        )
                        + "\n"
                    ).encode(),
                ),
            ]

            async def _fake_exec(*cmd, **kwargs):
                seen_cmds.append(list(cmd))
                return self._make_fake_proc(ok_lines)

            with patch.object(asyncio, "create_subprocess_exec", side_effect=_fake_exec):
                parsed, usage = await agy_client.run_prompt_json_streaming(
                    "Genera esercizio",
                    schema,
                    "gemini-4-neon-high",
                    cwd=str(tmp_root),
                    purpose="exam_gen_stream",
                    timeout=10.0,
                    stall_timeout=5.0,
                    on_progress=lambda ev: progress_events.append(dict(ev)),
                )

            self.assertEqual(parsed, {"title": "Sim", "exercises": []})
            self.assertEqual(usage["input_tokens"], 120)
            self.assertTrue(progress_events)
            self.assertIn("phase", progress_events[-1])
            cmd = seen_cmds[0]
            self.assertIn("--output-format", cmd)
            self.assertEqual(cmd[cmd.index("--output-format") + 1], "stream-json")
            self.assertIn("--json-schema", cmd)
            self.assertEqual(cmd[cmd.index("--json-schema") + 1], json.dumps(schema))

            with db.get_db() as conn:
                rows = conn.execute("SELECT purpose, total_tokens FROM token_usage").fetchall()
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["purpose"], "exam_gen_stream")
            self.assertEqual(rows[0]["total_tokens"], 465)

            # 2. Fallback parsing from `response` field when structured_output is absent
            fallback_lines = [
                (0, (json.dumps({"event": "init", "conversation_id": "s2"}) + "\n").encode()),
                (
                    0,
                    (
                        json.dumps(
                            {
                                "event": "result",
                                "result": {
                                    "status": "SUCCESS",
                                    "response": json.dumps({"title": "Fallback", "exercises": []}),
                                    "usage": {"input_tokens": 10, "output_tokens": 5, "total_tokens": 15},
                                },
                            }
                        )
                        + "\n"
                    ).encode(),
                ),
            ]
            with patch.object(
                asyncio,
                "create_subprocess_exec",
                side_effect=lambda *cmd, **kw: self._make_fake_proc(fallback_lines),
            ):
                parsed_fb, _ = await agy_client.run_prompt_json_streaming(
                    "Genera fallback",
                    schema,
                    "gemini-4-neon-high",
                    cwd=str(tmp_root),
                    purpose="exam_gen_fb",
                    timeout=10.0,
                    stall_timeout=5.0,
                )
            self.assertEqual(parsed_fb, {"title": "Fallback", "exercises": []})

            # 3. Stall timeout when stdout hangs after initial event
            stall_proc = self._make_fake_proc(
                [
                    (0, (json.dumps({"event": "init", "conversation_id": "s3"}) + "\n").encode()),
                    (1.0, b'{"event":"step_update","step_update":{"step_type":"agent_response","text_delta":"late"}}\n'),
                ]
            )
            with patch.object(asyncio, "create_subprocess_exec", return_value=stall_proc):
                with self.assertRaises(asyncio.TimeoutError) as stall_ctx:
                    await agy_client.run_prompt_json_streaming(
                        "Stall test",
                        schema,
                        "gemini-4-neon-high",
                        cwd=str(tmp_root),
                        timeout=5.0,
                        stall_timeout=0.05,
                    )
            self.assertTrue(str(stall_ctx.exception).strip())
            self.assertTrue(stall_proc.terminated or stall_proc.killed)

            # 4. Total timeout ceiling even while deltas keep trickling
            trickle_steps = [
                (
                    0.025,
                    (
                        json.dumps(
                            {
                                "event": "step_update",
                                "step_update": {"step_type": "agent_response", "text_delta": f"c{i}"},
                            }
                        )
                        + "\n"
                    ).encode(),
                )
                for i in range(12)
            ]
            total_proc = self._make_fake_proc(trickle_steps)
            with patch.object(asyncio, "create_subprocess_exec", return_value=total_proc):
                with self.assertRaises(asyncio.TimeoutError) as total_ctx:
                    await agy_client.run_prompt_json_streaming(
                        "Total timeout test",
                        schema,
                        "gemini-4-neon-high",
                        cwd=str(tmp_root),
                        timeout=0.07,
                        stall_timeout=5.0,
                    )
            self.assertTrue(str(total_ctx.exception).strip())
            self.assertTrue(total_proc.terminated or total_proc.killed)

        asyncio.run(_run())

    def test_run_prompt_json_descriptive_timeout_and_nonzero_usage_recording(self):
        from unittest.mock import patch
        from app import agy_client, db

        tmp_root, _ = self._setup_isolated_db()
        schema = {"type": "object", "properties": {"ok": {"type": "boolean"}}}

        async def _run():
            # 1. Timeout raises asyncio.TimeoutError with non-empty message
            hang_proc = self._make_fake_proc([(1.0, b'{"status":"SUCCESS"}\n')])
            with patch.object(asyncio, "create_subprocess_exec", return_value=hang_proc):
                with self.assertRaises(asyncio.TimeoutError) as ctx:
                    await agy_client.run_prompt_json(
                        "Test timeout",
                        schema,
                        "gemini-4-neon-high",
                        cwd=str(tmp_root),
                        purpose="test_timeout",
                        timeout=0.04,
                    )
            self.assertTrue(str(ctx.exception).strip())
            self.assertTrue(hang_proc.terminated or hang_proc.killed)

            # 2. returncode != 0 still records usage stats before raising RuntimeError
            err_payload = {
                "status": "ERROR",
                "error": "Errore simulato",
                "usage": {"input_tokens": 400, "output_tokens": 20, "thought_tokens": 90, "total_tokens": 510},
            }
            err_proc = self._make_fake_proc([(0, json.dumps(err_payload).encode())])

            async def _communicate_err():
                return json.dumps(err_payload).encode(), b"stderr fail"

            err_proc.returncode = 1
            err_proc.communicate = _communicate_err
            with patch.object(asyncio, "create_subprocess_exec", return_value=err_proc):
                with self.assertRaises(RuntimeError):
                    await agy_client.run_prompt_json(
                        "Test rc nonzero",
                        schema,
                        "gemini-4-neon-high",
                        cwd=str(tmp_root),
                        purpose="test_nonzero",
                        timeout=5.0,
                    )

            with db.get_db() as conn:
                row = conn.execute(
                    "SELECT purpose, total_tokens FROM token_usage WHERE purpose = 'test_nonzero'"
                ).fetchone()
            self.assertIsNotNone(row)
            self.assertEqual(row["total_tokens"], 510)

        asyncio.run(_run())

    def test_select_reference_items_ranking_and_compact_partial_solutions(self):
        from app import exam_prompts, exam_service

        bank = [
            {
                "id": "parz-low",
                "title": "Parziale Media Copertura",
                "readiness": "parziale",
                "covered_count": 2,
                "total_mapped": 5,
                "solution_md": "SOLUZIONE_PARZIALE_LUNGA_DA_OMETTERE",
            },
            {
                "id": "parz-high",
                "title": "Parziale Alta Copertura",
                "readiness": "parziale",
                "covered_count": 4,
                "total_mapped": 5,
                "solution_md": "SOLUZIONE_PARZIALE_ALTA_DA_OMETTERE",
            },
            {
                "id": "da-map",
                "title": "Da Mappare",
                "readiness": "da_mappare",
                "covered_count": 0,
                "total_mapped": 0,
                "solution_md": "SOLUZIONE_DAMAPPARE",
            },
            {
                "id": "pronto-1",
                "title": "Pronto Uno",
                "readiness": "pronto",
                "covered_count": 3,
                "total_mapped": 3,
                "solution_md": "SOLUZIONE_PRONTO_UNO",
            },
            {
                "id": "parz-extra-1",
                "title": "Extra Uno",
                "readiness": "parziale",
                "covered_count": 1,
                "total_mapped": 8,
                "solution_md": "SOLUZIONE_EXTRA",
            },
            {
                "id": "parz-extra-2",
                "title": "Extra Due",
                "readiness": "parziale",
                "covered_count": 1,
                "total_mapped": 9,
                "solution_md": "SOLUZIONE_EXTRA_DUE",
            },
        ]

        ranked = exam_service.select_reference_items(bank, has_explicit_ids=False, adapt_mixed=True)
        self.assertEqual(
            [item["id"] for item in ranked],
            ["pronto-1", "da-map", "parz-high", "parz-low", "parz-extra-1", "parz-extra-2"],
        )

        # With exam_profile_text and user_selected_items=False: cap to 4 items and drop partial solutions
        compact_prompt = exam_prompts.build_written_generate_prompt(
            course_name="Scienza delle Costruzioni",
            mode="written_single",
            num_exercises=2,
            difficulty="esame",
            allowed_lessons_context="[001] Flessione",
            excluded_lessons=[],
            course_notation="",
            weak_signals_text="",
            reference_items=ranked,
            adapt_mixed=True,
            exam_profile_text="Struttura esame: due esercizi di telai e travi.",
            user_selected_items=False,
        )
        self.assertIn("SOLUZIONE_PRONTO_UNO", compact_prompt)
        self.assertIn("SOLUZIONE_DAMAPPARE", compact_prompt)
        self.assertNotIn("SOLUZIONE_PARZIALE_LUNGA_DA_OMETTERE", compact_prompt)
        self.assertNotIn("SOLUZIONE_PARZIALE_ALTA_DA_OMETTERE", compact_prompt)
        self.assertNotIn("Extra Uno", compact_prompt)
        self.assertNotIn("Extra Due", compact_prompt)

        # When user explicitly selected items, full solutions stay even with profile present
        explicit_prompt = exam_prompts.build_written_generate_prompt(
            course_name="Scienza delle Costruzioni",
            mode="written_single",
            num_exercises=2,
            difficulty="esame",
            allowed_lessons_context="[001] Flessione",
            excluded_lessons=[],
            course_notation="",
            weak_signals_text="",
            reference_items=ranked[:4],
            adapt_mixed=True,
            exam_profile_text="Struttura esame: due esercizi.",
            user_selected_items=True,
        )
        self.assertIn("SOLUZIONE_PARZIALE_ALTA_DA_OMETTERE", explicit_prompt)
        self.assertIn("SOLUZIONE_PARZIALE_LUNGA_DA_OMETTERE", explicit_prompt)

    def test_async_session_generation_lifecycle_progress_completion_and_guards(self):
        from unittest.mock import patch
        from fastapi import HTTPException
        from app import agy_client, db, exam_routes, exam_service

        self._setup_isolated_db()
        course_id, _ = self._seed_course_and_lesson()

        async def _run():
            started_ev = asyncio.Event()
            release_ev = asyncio.Event()

            async def _fake_stream_json(prompt, schema, model, cwd=None, purpose="", add_dirs=None, timeout=600.0, stall_timeout=240.0, on_progress=None, priority=None):
                if on_progress:
                    on_progress({"phase": "thinking", "thinking_tokens": 1400, "chars": 55, "elapsed_seconds": 4.5})
                started_ev.set()
                await release_ev.wait()
                return (
                    {
                        "title": "Scritto Async Generato",
                        "exercises": [
                            {
                                "title": "Trave appoggiata",
                                "statement_md": "Calcolare $M_{max}$.",
                                "points": 15,
                                "estimated_minutes": 20,
                                "difficulty": "esame",
                                "lesson_ids": ["lesson-1"],
                                "topics": ["Flessione"],
                                "hints": ["Reazioni simmetriche"],
                                "solution_md": "$M_{max} = qL^2/8$.",
                            }
                        ],
                    },
                    {"input_tokens": 800, "output_tokens": 300, "total_tokens": 1100},
                )

            with patch.object(agy_client, "run_prompt_json_streaming", side_effect=_fake_stream_json):
                payload = exam_routes.ExamSessionGenerateRequest(
                    mode="written_single",
                    scope_mode="completed",
                    num_items=1,
                    timer_minutes=30,
                    async_mode=True,
                )
                created = await exam_routes.api_generate_exam_session(course_id, payload)
                self.assertTrue(created.get("async"))
                session = created["session"]
                sid = session["id"]
                self.assertEqual(session["status"], "generating")
                self.assertTrue(session["title"])

                await asyncio.wait_for(started_ev.wait(), timeout=2.0)

                # While generating: progress exposed and mutations/export blocked
                live = exam_routes.api_get_exam_session(sid)
                self.assertEqual(live["session"]["status"], "generating")
                self.assertIsNotNone(live["session"]["generation_progress"])
                self.assertEqual(live["session"]["generation_progress"]["phase"], "thinking")
                self.assertEqual(live["session"]["generation_progress"]["thinking_tokens"], 1400)

                with self.assertRaises(HTTPException) as upd_ctx:
                    exam_routes.api_update_exam_exercise(
                        sid, 0, exam_routes.ExamExerciseDraftUpdate(user_answer_md="bozza")
                    )
                self.assertEqual(upd_ctx.exception.status_code, 400)
                self.assertIn("non ancora pronta", upd_ctx.exception.detail)

                with db.get_db() as conn:
                    with self.assertRaises((ValueError, HTTPException)):
                        exam_service.export_session_to_obsidian(conn, sid)

                task = exam_service._ACTIVE_GENERATION_TASKS.get(sid)
                self.assertIsNotNone(task)
                release_ev.set()
                await asyncio.wait_for(task, timeout=2.0)

            finished = exam_routes.api_get_exam_session(sid)
            self.assertEqual(finished["session"]["status"], "in_corso")
            self.assertEqual(finished["session"]["title"], "Scritto Async Generato")
            self.assertEqual(finished["session"]["generation_error"], "")
            self.assertIsNone(finished["session"]["generation_progress"])
            self.assertEqual(len(finished["session"]["exercises"]), 1)

        asyncio.run(_run())

    def test_async_session_generation_failure_persistence_recovery_and_sync_compat(self):
        from unittest.mock import patch
        from fastapi import HTTPException
        from app import agy_client, db, exam_routes, exam_service

        self._setup_isolated_db()
        course_id, _ = self._seed_course_and_lesson()

        async def _run():
            async def _failing_stream(*args, **kwargs):
                raise asyncio.TimeoutError("Inattivita stream agy (240s)")

            with patch.object(agy_client, "run_prompt_json_streaming", side_effect=_failing_stream):
                payload = exam_routes.ExamSessionGenerateRequest(
                    mode="written_single",
                    scope_mode="completed",
                    num_items=1,
                    async_mode=True,
                )
                created = await exam_routes.api_generate_exam_session(course_id, payload)
                sid = created["session"]["id"]
                task = exam_service._ACTIVE_GENERATION_TASKS.get(sid)
                if task is not None:
                    await asyncio.wait_for(task, timeout=2.0)

            failed = exam_routes.api_get_exam_session(sid)
            self.assertEqual(failed["session"]["status"], "failed")
            self.assertIn("240s", failed["session"]["generation_error"])
            self.assertIsNone(failed["session"]["generation_progress"])

            with self.assertRaises(HTTPException) as upd_ctx:
                exam_routes.api_update_exam_exercise(
                    sid, 0, exam_routes.ExamExerciseDraftUpdate(user_answer_md="bozza")
                )
            self.assertEqual(upd_ctx.exception.status_code, 400)
            self.assertIn("non ancora pronta", upd_ctx.exception.detail)

            with db.get_db() as conn:
                with self.assertRaises((ValueError, HTTPException)):
                    exam_service.export_session_to_obsidian(conn, sid)

            # Sync dump/merge backward compatibility (older peer missing `generation_error`)
            with db.get_db() as conn:
                dump = db.get_sync_dump_payload(conn)
            self.assertTrue(any(s["id"] == sid and "240s" in s.get("generation_error", "") for s in dump["exam_sessions"]))

            legacy_session_row = dict(dump["exam_sessions"][0])
            legacy_session_row["id"] = "legacy-peer-session"
            legacy_session_row["status"] = "in_corso"
            legacy_session_row.pop("generation_error", None)
            with db.get_db() as conn:
                db.merge_sync_payload(conn, {"exam_sessions": [legacy_session_row]})
                conn.commit()
                merged = conn.execute(
                    "SELECT status, generation_error FROM exam_sessions WHERE id = 'legacy-peer-session'"
                ).fetchone()
            self.assertEqual(merged["status"], "in_corso")
            self.assertEqual(merged["generation_error"], "")

            # Startup recovery marks orphaned 'generating' sessions as 'failed'
            with db.get_db() as conn:
                conn.execute(
                    """
                    INSERT INTO exam_sessions (id, course_id, mode, title, status, created_at, updated_at)
                    VALUES ('orphan-gen-1', ?, 'written_single', 'Orfana', 'generating', '2026-12-24T00:00:00Z', '2026-12-24T00:00:00Z')
                    """,
                    (course_id,),
                )
                conn.commit()
            recovered = exam_service.recover_interrupted_sessions()
            self.assertGreaterEqual(recovered, 1)
            with db.get_db() as conn:
                orphan = conn.execute(
                    "SELECT status, generation_error FROM exam_sessions WHERE id = 'orphan-gen-1'"
                ).fetchone()
            self.assertEqual(orphan["status"], "failed")
            self.assertTrue(orphan["generation_error"].strip())

        asyncio.run(_run())

    def test_cancel_async_session_generation_terminates_task_and_cleans_up(self):
        from unittest.mock import patch
        from fastapi import HTTPException
        from app import agy_client, exam_routes, exam_service

        self._setup_isolated_db()
        course_id, _ = self._seed_course_and_lesson()

        async def _run():
            started_ev = asyncio.Event()
            cancelled_flag = False

            async def _slow_stream(*args, **kwargs):
                nonlocal cancelled_flag
                started_ev.set()
                try:
                    await asyncio.sleep(60.0)
                except asyncio.CancelledError:
                    cancelled_flag = True
                    raise

            with patch.object(agy_client, "run_prompt_json_streaming", side_effect=_slow_stream):
                payload = exam_routes.ExamSessionGenerateRequest(
                    mode="written_single",
                    scope_mode="completed",
                    num_items=1,
                    async_mode=True,
                )
                created = await exam_routes.api_generate_exam_session(course_id, payload)
                sid = created["session"]["id"]
                await asyncio.wait_for(started_ev.wait(), timeout=2.0)

                cancel_res = await exam_routes.api_cancel_exam_session(sid)
                self.assertTrue(cancel_res["cancelled"])
                self.assertNotIn(sid, exam_service._ACTIVE_GENERATION_TASKS)
                self.assertNotIn(sid, exam_service._GENERATION_PROGRESS)
                # Let event loop finish handling cancellation
                await asyncio.sleep(0)
                self.assertTrue(cancelled_flag)

                if cancel_res.get("deleted"):
                    with self.assertRaises(HTTPException) as get_ctx:
                        exam_routes.api_get_exam_session(sid)
                    self.assertEqual(get_ctx.exception.status_code, 404)
                else:
                    self.assertNotEqual((cancel_res.get("session") or {}).get("status"), "generating")

        asyncio.run(_run())

    def test_high_density_lesson_excerpt_strips_frontmatter_and_keeps_formulas_and_checkpoint(self):
        from app import prompts

        short_md = "## Breve\nSolo due righe con $a = b$."
        self.assertEqual(prompts.extract_high_density_lesson_excerpt(short_md, max_chars=2600), short_md)

        filler = "Premessa discorsiva introduttiva senza equazioni rilevanti. " * 45
        long_md = (
            "---\ntitle: Teoria delle travi\ntags: [sdc]\n---\n\n"
            "# Introduzione\n\n"
            f"{filler}\n\n"
            '<teo-file name="fig-1.svg"><svg xmlns="http://www.w3.org/2000/svg"><rect width="10" height="10"/></svg></teo-file>\n\n'
            "## Equazione della linea elastica\n\n"
            f"{filler}\n\n"
            "Teorema fondamentale: sotto ipotesi di piccoli spostamenti vale la formula seguente.\n\n"
            "$$\nEI v''''(x) = q(x)\n$$\n\n"
            "## Riepilogo e Checkpoint\n\n"
            "Condizione al contorno finale: all'incastro si impone $v(0) = 0$ e $v'(0) = 0$.\n"
        )
        self.assertGreater(len(long_md), 4000)
        excerpt = prompts.extract_high_density_lesson_excerpt(long_md, max_chars=1800)
        self.assertLessEqual(len(excerpt), 1800)
        self.assertNotIn("tags: [sdc]", excerpt)
        self.assertNotIn("<svg", excerpt)
        self.assertIn("EI v''''(x) = q(x)", excerpt)
        self.assertIn("v'(0) = 0", excerpt)

    def test_weak_signals_includes_past_exam_errors_and_focus_matching_prioritizes_instructions(self):
        from app import db, exam_routes, exam_service

        self._setup_isolated_db()
        course_id, _ = self._seed_course_and_lesson()
        ts = "2026-12-24T00:00:00+00:00"
        target_lid = "lesson-euler"
        with db.get_db() as conn:
            # Add 14 extra lessons so target_lid would NOT fit in the top-12 excerpts unless prioritized
            for i in range(2, 16):
                lid = target_lid if i == 3 else f"lesson-{i}"
                title = "Instabilità Euleriana" if i == 3 else f"Argomento generico {i}"
                body = (
                    "## Carico critico\nFormula di Eulero: $$P_{cr} = \\frac{\\pi^2 EI}{L^2}$$."
                    if i == 3
                    else f"## Sezione {i}\nTesto di teoria generica numero {i} " * 40
                )
                conn.execute(
                    """
                    INSERT INTO lessons (id, course_id, position, number_prefix, title, status, obsidian_rel_path, content_md, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, 'completata', ?, ?, ?, ?)
                    """,
                    (lid, course_id, i, f"{i:03d}", title, f"{i:03d}.md", body, ts, ts),
                )
            # Past completed exam session containing a grading error and an oral gap
            past_exs = [
                {
                    "title": "Verifica flessione",
                    "lesson_ids": ["lesson-1"],
                    "grading": {
                        "verdict": "parziale",
                        "errors": [
                            {
                                "topic": "Segno del momento flettente",
                                "detail": "Convenzione oraria invertita al nodo B.",
                                "lesson_id": "lesson-1",
                            }
                        ],
                    },
                    "self_rating": "rivedere",
                }
            ]
            past_eval = {
                "score_30": 24,
                "gaps": [
                    {
                        "topic": "Snellezza critica",
                        "detail": "Manca il legame tra lunghezza libera e vincoli.",
                        "lesson_id": target_lid,
                    }
                ],
            }
            conn.execute(
                """
                INSERT INTO exam_sessions (id, course_id, mode, title, status, exercises_json, evaluation_json, created_at, updated_at)
                VALUES ('past-sess-1', ?, 'written_single', 'Vecchia prova', 'completata', ?, ?, ?, ?)
                """,
                (course_id, json.dumps(past_exs, ensure_ascii=False), json.dumps(past_eval, ensure_ascii=False), ts, ts),
            )
            conn.commit()

            all_lessons = exam_routes._load_course_lessons(conn, course_id)
            lesson_map = {str(l["id"]): l for l in all_lessons}
            weak_text, weak_summary = exam_service.collect_weak_signals(
                conn, course_id, set(lesson_map.keys()), lesson_map
            )
            self.assertGreaterEqual(weak_summary["exam_errors"], 2)
            self.assertIn("[Errore esame", weak_text)
            self.assertIn("Segno del momento flettente", weak_text)
            self.assertIn("[Lacuna orale", weak_text)

            instr_lids, _ = exam_service.match_lessons_to_focus_text(
                all_lessons,
                instructions="Fammi un esercizio su instabilità euleriana",
            )
            self.assertTrue(instr_lids)
            self.assertEqual(instr_lids[0], target_lid)

        req = exam_routes.ExamSessionGenerateRequest(
            mode="written_single",
            scope_mode="completed",
            instructions="Fammi un esercizio su instabilità euleriana",
            prioritize_weak=False,
        )
        prep = exam_routes._prepare_session_generation_sync(course_id, req)
        _, _, excerpt_part = prep["ctx_bundle"]["allowed_context"].partition("#### ESTRATTI DI TEORIA")
        first_header = excerpt_part.splitlines()[1] if len(excerpt_part.splitlines()) > 1 else ""
        self.assertIn("Instabilità Euleriana", first_header)

    def test_prompt_prefix_cache_ordering_anti_repetition_and_oral_alignment(self):
        from app import exam_prompts

        written_prompt = exam_prompts.build_written_generate_prompt(
            course_name="Scienza delle Costruzioni",
            mode="written_mock",
            num_exercises=3,
            difficulty="esame",
            allowed_lessons_context="[001] Flessione",
            excluded_lessons=[],
            course_notation="$M$ momento flettente",
            weak_signals_text="Nessuno",
            reference_items=[],
            adapt_mixed=True,
            target_duration_minutes=90,
            exam_profile_text="Profilo appelli",
            recent_sessions_text="- Simulazione 1: Trave incastrata (Flessione)",
            include_solutions=False,
        )
        idx_perim = written_prompt.index("### PERIMETRO AUTORIZZATO")
        idx_recent = written_prompt.index("### SESSIONI GIÀ GENERATE DI RECENTE")
        idx_params = written_prompt.index("### PARAMETRI DI QUESTA PROVA")
        idx_timing = written_prompt.index("### CALIBRAZIONE TEMPI")
        self.assertLess(idx_perim, idx_recent)
        self.assertLess(idx_recent, idx_params)
        self.assertLess(idx_params, idx_timing)
        self.assertIn("NON includerlo nel JSON", written_prompt)

        oral_bank = [
            {"id": "p1", "title": "Pronto", "readiness": "pronto", "prompt_md": "Domanda pronta", "solution_md": "SOL_PRONTA"},
            {"id": "z1", "title": "Parz1", "readiness": "parziale", "prompt_md": "Domanda parz 1", "solution_md": "SOL_PARZ_OMESSA"},
            {"id": "p2", "title": "Pronto2", "readiness": "pronto", "prompt_md": "Domanda pronta 2", "solution_md": "SOL_PRONTA_2"},
            {"id": "p3", "title": "Pronto3", "readiness": "pronto", "prompt_md": "Domanda pronta 3", "solution_md": "SOL_PRONTA_3"},
            {"id": "p4", "title": "Extra5", "readiness": "pronto", "prompt_md": "Domanda extra 5", "solution_md": "SOL_EXTRA_5"},
        ]
        oral_prompt = exam_prompts.build_oral_interview_turn_prompt(
            course_name="Scienza delle Costruzioni",
            difficulty="esame",
            allowed_lessons_context="[001] Flessione",
            excluded_lessons=[],
            course_notation="",
            weak_signals_text="Nessuno",
            reference_items=oral_bank,
            adapt_mixed=True,
            history=[],
            current_user_message="",
            exam_profile_text="Profilo orale: domande su teoremi energetici.",
            user_selected_items=False,
            recent_sessions_text="- Colloquio 1: Cinematica",
        )
        self.assertLess(oral_prompt.index("### LEZIONI AUTORIZZATE"), oral_prompt.index("### REGOLE DEL COLLOQUIO"))
        self.assertIn("SESSIONI GIÀ GENERATE DI RECENTE", oral_prompt)
        self.assertIn("SOL_PRONTA", oral_prompt)
        self.assertNotIn("SOL_PARZ_OMESSA", oral_prompt)
        self.assertNotIn("Extra5", oral_prompt)

    def test_agy_priority_limiter_queues_background_and_prioritizes_interactive_without_consuming_timeout(self):
        from unittest.mock import patch
        from app import agy_client, config

        tmp_root, _ = self._setup_isolated_db()

        async def _run():
            order = []
            first_started = asyncio.Event()
            release_first = asyncio.Event()
            queued_events = []
            spawn_count = 0

            async def _fake_exec(*cmd, **kwargs):
                nonlocal spawn_count
                spawn_count += 1
                prompt_arg = cmd[cmd.index("-p") + 1]
                order.append(prompt_arg)
                if prompt_arg == "FIRST_BG":
                    first_started.set()
                    await release_first.wait()
                lines = [
                    (0, (json.dumps({"event": "init", "conversation_id": f"c-{prompt_arg}"}) + "\n").encode()),
                    (
                        0,
                        (
                            json.dumps(
                                {
                                    "event": "result",
                                    "result": {"status": "SUCCESS", "response": prompt_arg, "usage": {}},
                                }
                            )
                            + "\n"
                        ).encode(),
                    ),
                ]
                return self._make_fake_proc(lines)

            async def _consume(prompt_txt, purpose, timeout=0.5, capture_queue=False):
                out = ""
                async for ev in agy_client.stream_prompt(
                    prompt_txt,
                    model="gemini-4-neon-medium",
                    cwd=str(tmp_root),
                    purpose=purpose,
                    timeout=timeout,
                    heartbeat_interval=0.05,
                ):
                    if capture_queue and ev.get("phase") == "queued":
                        queued_events.append(ev)
                    if ev.get("type") == "done":
                        out = ev.get("response") or ""
                return out

            with patch.object(config, "MAX_CONCURRENT_AGY", 1), patch.object(
                asyncio, "create_subprocess_exec", side_effect=_fake_exec
            ):
                t1 = asyncio.create_task(_consume("FIRST_BG", "teoria", timeout=5.0))
                await asyncio.wait_for(first_started.wait(), timeout=2.0)

                t_cancel = asyncio.create_task(_consume("CANCEL_ME", "teoria", timeout=5.0))
                t2_bg = asyncio.create_task(_consume("SECOND_BG", "teoria", timeout=0.5, capture_queue=True))
                t3_qa = asyncio.create_task(_consume("URGENT_QA", "esame_scritto_qa", timeout=0.5, capture_queue=True))
                # Let tasks enqueue and emit queued events; hold slot longer than 0.12s
                await asyncio.sleep(0.12)
                self.assertTrue(queued_events)
                self.assertTrue(any((ev.get("queue_position") or 0) >= 1 for ev in queued_events))

                # Cancel one queued task before slot releases — must NOT spawn subprocess or leak slot
                t_cancel.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await t_cancel

                release_first.set()
                res1, res2, res3 = await asyncio.gather(t1, t2_bg, t3_qa)
                self.assertEqual((res1, res2, res3), ("FIRST_BG", "SECOND_BG", "URGENT_QA"))
                self.assertEqual(order, ["FIRST_BG", "URGENT_QA", "SECOND_BG"])
                self.assertEqual(spawn_count, 3)
                self.assertEqual(agy_client.get_agy_concurrency_stats()["active"], 0)

        asyncio.run(_run())

    def test_two_phase_written_mock_fast_statements_bg_solutions_and_ondemand_preserves_drafts(self):
        from unittest.mock import patch
        from app import agy_client, exam_prompts, exam_routes, exam_service

        self._setup_isolated_db()
        self.addCleanup(exam_service._ACTIVE_SOLUTION_TASKS.clear)
        self.addCleanup(exam_service._SOLUTION_PROGRESS.clear)
        course_id, _ = self._seed_course_and_lesson()

        async def _run():
            sol_started = asyncio.Event()
            sol_release = asyncio.Event()
            seen_schemas = []

            async def _fake_stream_json(prompt, schema, model, cwd=None, purpose="", add_dirs=None, timeout=600.0, stall_timeout=240.0, on_progress=None, priority=None):
                seen_schemas.append((purpose, schema))
                if purpose == "esame_scritto_tracce":
                    return (
                        {
                            "title": "Simulazione Due Fasi",
                            "exercises": [
                                {
                                    "title": "Trave 1",
                                    "statement_md": "Calcolare $M(x)$.",
                                    "points": "15/30",
                                    "estimated_minutes": 30,
                                    "difficulty": "esame",
                                    "lesson_ids": ["lesson-1"],
                                    "topics": ["Flessione"],
                                    "hints": ["h1", "h2", "h3"],
                                },
                                {
                                    "title": "Trave 2",
                                    "statement_md": "Calcolare $T(x)$.",
                                    "points": "15/30",
                                    "estimated_minutes": 30,
                                    "difficulty": "esame",
                                    "lesson_ids": ["lesson-1"],
                                    "topics": ["Taglio"],
                                    "hints": ["h1", "h2", "h3"],
                                },
                            ],
                        },
                        {"total_tokens": 500},
                    )
                if purpose == "esame_scritto_soluzioni_bg":
                    sol_started.set()
                    await sol_release.wait()
                    return (
                        {
                            "solutions": [
                                {"exercise_index": 0, "solution_md": "Soluzione BG 0"},
                                {"exercise_index": 1, "solution_md": "Soluzione BG 1"},
                            ]
                        },
                        {"total_tokens": 700},
                    )
                if purpose == "esame_soluzione_singola":
                    return (
                        {"solutions": [{"exercise_index": 1, "solution_md": "Soluzione OnDemand 1"}]},
                        {"total_tokens": 250},
                    )
                raise AssertionError(f"Unexpected purpose: {purpose}")

            with patch.object(agy_client, "run_prompt_json_streaming", side_effect=_fake_stream_json):
                payload = exam_routes.ExamSessionGenerateRequest(
                    mode="written_mock",
                    scope_mode="completed",
                    num_items=2,
                    timer_minutes=60,
                    async_mode=True,
                    fast_two_phase=True,
                )
                created = await exam_routes.api_generate_exam_session(course_id, payload)
                sid = created["session"]["id"]
                gen_task = exam_service._ACTIVE_GENERATION_TASKS[sid]
                await asyncio.wait_for(gen_task, timeout=2.0)

                # Phase-1 complete: session ready immediately while Phase-2 runs in background
                await asyncio.wait_for(sol_started.wait(), timeout=2.0)
                mid = exam_routes.api_get_exam_session(sid)["session"]
                self.assertEqual(mid["status"], "in_corso")
                self.assertEqual(mid["exercises"][0]["solution_md"], "")
                self.assertIn(mid["exercises"][0]["solution_status"], ("pending", "generating"))
                self.assertEqual(seen_schemas[0][1], exam_prompts.WRITTEN_STATEMENTS_SCHEMA)

                # Student saves a draft while Phase-2 is still running
                exam_routes.api_update_exam_exercise(
                    sid, 0, exam_routes.ExamExerciseDraftUpdate(user_answer_md="Mio svolgimento prezioso")
                )

                sol_release.set()
                sol_task = exam_service._ACTIVE_SOLUTION_TASKS.get(sid)
                if sol_task is not None:
                    await asyncio.wait_for(sol_task, timeout=2.0)

                done_sess = exam_routes.api_get_exam_session(sid)["session"]
                self.assertEqual(done_sess["exercises"][0]["solution_md"], "Soluzione BG 0")
                self.assertEqual(done_sess["exercises"][0]["solution_status"], "ready")
                self.assertEqual(done_sess["exercises"][0]["user_answer_md"], "Mio svolgimento prezioso")
                self.assertEqual(done_sess["exercises"][1]["solution_md"], "Soluzione BG 1")

                # On-demand single solution generation
                od_res = await exam_routes.api_generate_exam_exercise_solution(sid, 1)
                self.assertEqual(od_res["exercise"]["solution_md"], "Soluzione OnDemand 1")
                self.assertEqual(od_res["exercise"]["solution_status"], "ready")

        asyncio.run(_run())

    def test_retry_failed_session_in_place_and_sync_generation_params_compat(self):
        from unittest.mock import patch
        from app import agy_client, db, exam_routes, exam_service

        self._setup_isolated_db()
        self.addCleanup(exam_service._ACTIVE_SOLUTION_TASKS.clear)
        self.addCleanup(exam_service._SOLUTION_PROGRESS.clear)
        course_id, _ = self._seed_course_and_lesson()

        async def _run():
            async def _fail_once(*args, **kwargs):
                raise asyncio.TimeoutError("Timeout simulato (240s)")

            with patch.object(agy_client, "run_prompt_json_streaming", side_effect=_fail_once):
                payload = exam_routes.ExamSessionGenerateRequest(
                    mode="written_mock",
                    scope_mode="completed",
                    num_items=2,
                    timer_minutes=90,
                    instructions="Insisti su equilibrio globale",
                    async_mode=True,
                    fast_two_phase=True,
                )
                created = await exam_routes.api_generate_exam_session(course_id, payload)
                sid = created["session"]["id"]
                await asyncio.wait_for(exam_service._ACTIVE_GENERATION_TASKS[sid], timeout=2.0)

            failed = exam_routes.api_get_exam_session(sid)["session"]
            self.assertEqual(failed["status"], "failed")
            self.assertEqual(failed["generation_params"]["instructions"], "Insisti su equilibrio globale")
            self.assertEqual(failed["generation_params"]["num_items"], 2)
            self.assertTrue(failed["generation_params"]["fast_two_phase"])

            # Verify sync merge compatibility when peer omits generation_params_json
            with db.get_db() as conn:
                dump = db.get_sync_dump_payload(conn)
            legacy_row = dict(dump["exam_sessions"][0])
            legacy_row["id"] = "legacy-no-params"
            legacy_row["status"] = "in_corso"
            legacy_row.pop("generation_params_json", None)
            with db.get_db() as conn:
                db.merge_sync_payload(conn, {"exam_sessions": [legacy_row]})
                merged = conn.execute(
                    "SELECT generation_params_json FROM exam_sessions WHERE id = 'legacy-no-params'"
                ).fetchone()
            self.assertEqual(merged["generation_params_json"], "{}")

            seen_prompts = []

            async def _succeed_retry(prompt, schema, model, cwd=None, purpose="", add_dirs=None, timeout=600.0, stall_timeout=240.0, on_progress=None, priority=None):
                seen_prompts.append((purpose, prompt))
                if purpose == "esame_scritto_tracce":
                    return (
                        {
                            "title": "Retry Riuscito",
                            "exercises": [
                                {
                                    "title": "Equilibrio",
                                    "statement_md": "Calcolare reazioni.",
                                    "points": "15/30",
                                    "estimated_minutes": 40,
                                    "difficulty": "esame",
                                    "lesson_ids": ["lesson-1"],
                                    "topics": ["Equilibrio"],
                                    "hints": ["a", "b", "c"],
                                }
                            ],
                        },
                        {"total_tokens": 300},
                    )
                return ({"solutions": [{"exercise_index": 0, "solution_md": "Soluzione retry"}]}, {"total_tokens": 200})

            with patch.object(agy_client, "run_prompt_json_streaming", side_effect=_succeed_retry):
                retried = await exam_routes.api_retry_exam_session(sid)
                self.assertEqual(retried["session"]["id"], sid)
                self.assertEqual(retried["session"]["status"], "generating")
                await asyncio.wait_for(exam_service._ACTIVE_GENERATION_TASKS[sid], timeout=2.0)
                sol_task = exam_service._ACTIVE_SOLUTION_TASKS.get(sid)
                if sol_task is not None:
                    await asyncio.wait_for(sol_task, timeout=2.0)

            self.assertTrue(any("Insisti su equilibrio globale" in p for purp, p in seen_prompts if purp == "esame_scritto_tracce"))
            final_sess = exam_routes.api_get_exam_session(sid)["session"]
            self.assertEqual(final_sess["status"], "in_corso")
            self.assertEqual(final_sess["title"], "Retry Riuscito")
            self.assertEqual(final_sess["exercises"][0]["solution_md"], "Soluzione retry")

        asyncio.run(_run())

    def test_cheatsheet_sanitize_notes_suggestions_and_obsidian_export(self):
        from datetime import date, timedelta
        from pathlib import Path
        from app import db, exam_routes, exam_service

        self._setup_isolated_db()
        vault_tmp = tempfile.TemporaryDirectory()
        self.addCleanup(vault_tmp.cleanup)
        vault_path = Path(vault_tmp.name)
        with db.get_db() as conn:
            db.set_setting(conn, "vault_path", str(vault_path))
            db.set_setting(conn, "auto_save_obsidian", "true")
            conn.execute(
                "INSERT INTO courses (id, name, obsidian_folder, description, created_at) "
                "VALUES ('course-1', 'Scienza delle Costruzioni', 'Uni/SdC', '', '2026-01-01T00:00:00Z')"
            )
            conn.execute(
                "INSERT INTO lessons (id, course_id, position, number_prefix, title, status, content_md, created_at, updated_at) "
                "VALUES ('lesson-1', 'course-1', 1, '001', 'Torsione', 'completata', 'Testo', '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z')"
            )

        # 1. SVG sanitization: keep valid schematic SVG, strip dangerous <script> SVG
        valid_svg = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 120 40"><line x1="10" y1="20" x2="110" y2="20" stroke="#1e2024"/></svg>'
        unsafe_svg = '<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>'
        cs_clean = exam_service.sanitize_cheatsheet_obj(
            {
                "title": "Formulario SdC",
                "sections": [
                    {
                        "id": "Torsione!",
                        "title": "Torsione",
                        "rows": [{"label": "Chiusa", "formula_md": "$\\tau_t = M_t/(2A_0 s)$", "note_md": "$(10^3)$", "warning_highlight": True}],
                        "svg_diagram": valid_svg,
                        "svg_caption": "Profilo costante",
                        "lesson_ids": ["lesson-1", "invalid-lesson"],
                    },
                    {
                        "id": "Unsafe",
                        "title": "Test",
                        "svg_diagram": unsafe_svg,
                        "lesson_ids": [],
                    },
                ],
                "margin_notes": [
                    {"id": "n1", "section_id": "torsione", "kind": "warning", "title": "ATTENZIONE!!!", "body_md": "$A_0$ linea media", "source": "manual", "source_label": "Manuale"}
                ],
                "pending_suggestions": [
                    {"id": "sg1", "section_id": "torsione", "kind": "unit", "title": "Unità MPa", "body_md": "Usa $(10^3)$", "source": "error", "source_label": "Errore Es. #1", "reason": "Errore unità"}
                ],
            },
            valid_lesson_ids={"lesson-1"},
        )
        self.assertIsNotNone(cs_clean)
        self.assertEqual(cs_clean["sections"][0]["id"], "torsione")
        self.assertEqual(cs_clean["sections"][0]["lesson_ids"], ["lesson-1"])
        self.assertIn("<svg", cs_clean["sections"][0]["svg_diagram"])
        self.assertEqual(cs_clean["sections"][1]["svg_diagram"], "")

        # 2. Save cheatsheet + CRUD notes + apply/dismiss suggestion + export to Obsidian with SVG
        with db.get_db() as conn:
            exam_service.save_course_cheatsheet(conn, "course-1", cs_clean)

        add_res = exam_routes.api_add_exam_cheatsheet_note(
            "course-1",
            exam_routes.ExamCheatsheetNoteCreate(
                section_id="torsione",
                kind="sign",
                title="Segni",
                body_md="Antiorario $M_t > 0$",
            ),
        )
        self.assertTrue(add_res["ok"])
        new_nid = add_res["note"]["id"]
        self.assertEqual(len(add_res["cheatsheet"]["margin_notes"]), 2)

        upd_res = exam_routes.api_update_exam_cheatsheet_note(
            "course-1",
            new_nid,
            exam_routes.ExamCheatsheetNoteUpdate(body_md="Antiorario $M_t > 0$, orario $< 0$"),
        )
        self.assertIn("orario", upd_res["note"]["body_md"])

        apply_res = exam_routes.api_apply_exam_cheatsheet_suggestion("course-1", "sg1")
        self.assertEqual(len(apply_res["cheatsheet"]["pending_suggestions"]), 0)
        self.assertEqual(len(apply_res["cheatsheet"]["margin_notes"]), 3)

        del_res = exam_routes.api_delete_exam_cheatsheet_note("course-1", new_nid)
        self.assertEqual(len(del_res["cheatsheet"]["margin_notes"]), 2)

        # 3. Export cheatsheet writes Markdown note + Allegati SVG and overview exposes cheatsheet & next_exam
        exp_res = exam_routes.api_export_exam_cheatsheet_obsidian("course-1")
        self.assertTrue(exp_res["ok"])
        self.assertEqual(exp_res["svg_count"], 1)
        md_file = vault_path / exp_res["rel_path"]
        self.assertTrue(md_file.is_file())
        md_text = md_file.read_text(encoding="utf-8")
        self.assertIn("ATTENZIONE!!!", md_text)
        self.assertIn("![[cheatsheet-", md_text)
        svg_files = list(vault_path.rglob("cheatsheet-*.svg"))
        self.assertEqual(len(svg_files), 1)

        # Insert an upcoming calendar_exam and confirm api_exam_overview returns next_exam & cheatsheet
        upcoming = (date.today() + timedelta(days=10)).isoformat()
        with db.get_db() as conn:
            conn.execute(
                """INSERT INTO calendar_exams
                   (id, course_id, title, exam_date, start_time, exam_type, status, created_at, updated_at)
                   VALUES ('ex-next', 'course-1', 'Scritto Appello', ?, '09:00', 'scritto', 'programmato', '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z')""",
                (upcoming,),
            )
        ov = exam_routes.api_exam_overview("course-1", scope_mode="completed", range_end=None, lesson_ids="")
        self.assertIsNotNone(ov["next_exam"])
        self.assertEqual(ov["next_exam"]["days_left"], 10)
        self.assertIsNotNone(ov["exam_profile"]["cheatsheet"])
        self.assertEqual(ov["exam_profile"]["cheatsheet"]["obsidian_rel_path"], exp_res["rel_path"])

    def test_cheatsheet_full_course_includes_uncompleted_lessons(self):
        from pathlib import Path
        from unittest.mock import patch
        from app import db, exam_routes, exam_service

        self._setup_isolated_db()
        vault_tmp = tempfile.TemporaryDirectory()
        self.addCleanup(vault_tmp.cleanup)
        vault_path = Path(vault_tmp.name)

        with db.get_db() as conn:
            db.set_setting(conn, "vault_path", str(vault_path))
            db.set_setting(conn, "auto_save_obsidian", "true")
            conn.execute(
                "INSERT INTO courses (id, name, obsidian_folder, description, notation_md, created_at) "
                "VALUES ('c-full', 'Scienza delle Costruzioni', 'Uni/SdC', '', '$$\\sigma = N/A$$', '2026-01-01T00:00:00Z')"
            )
            # 60 lessons: 1..20 completata, 21..25 in_corso, 26..60 da_fare (with #59 empty)
            for i in range(1, 61):
                st = "completata" if i <= 20 else ("in_corso" if i <= 25 else "da_fare")
                pref = f"{i:03d}"
                title = f"Argomento {pref}"
                content = "" if i == 59 else f"## Sezione {pref}\nFormula chiave: $$F_{{{i}}} = {i} x$$"
                conn.execute(
                    "INSERT INTO lessons (id, course_id, position, number_prefix, title, status, content_md, created_at, updated_at) "
                    "VALUES (?, 'c-full', ?, ?, ?, ?, ?, '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z')",
                    (f"l-{i}", i, pref, title, st, content),
                )

            # Verify build_cheatsheet_context_digest covers #1, #30, #59 (empty), and #60
            course = dict(conn.execute("SELECT * FROM courses WHERE id = 'c-full'").fetchone())
            lessons = [
                dict(r)
                for r in conn.execute(
                    "SELECT * FROM lessons WHERE course_id = 'c-full' ORDER BY position ASC"
                ).fetchall()
            ]
            digest_res = exam_service.build_cheatsheet_context_digest(
                conn, course, lessons, full_course=True
            )
            self.assertIn("[001] Argomento 001", digest_res["digest"])
            self.assertIn("[030] Argomento 030", digest_res["digest"])
            self.assertIn("[060] Argomento 060", digest_res["digest"])
            self.assertEqual(digest_res["empty_lessons_count"], 1)
            self.assertIn("appunti non ancora redatti", digest_res["digest"])
            self.assertIn("l-1", digest_res["catalog"])
            self.assertIn("l-60", digest_res["catalog"])

        captured: list[str] = []

        async def _fake_structured_json(prompt, schema, model, **kwargs):
            captured.append(prompt)
            return (
                {
                    "title": "Formulario SdC",
                    "sections": [
                        {
                            "id": "sez-1",
                            "title": "Fondamenti",
                            "rows": [{"label": "Base", "formula_md": "$F = kx$", "note_md": "", "warning_highlight": False}],
                            "formulas_md": "",
                            "rule_md": "",
                            "svg_diagram": "",
                            "svg_caption": "",
                            "lesson_ids": ["l-1", "l-60"],
                        }
                    ],
                    "margin_notes": [
                        {
                            "id": "bb-1",
                            "section_id": "sez-1",
                            "kind": "unit",
                            "title": "Unità",
                            "body_md": "$(10^3)$",
                            "source": "barebones",
                            "source_label": "Essenziale",
                        }
                    ],
                },
                {"total_tokens": 100},
            )

        async def _run():
            with patch.object(exam_service, "call_structured_json", side_effect=_fake_structured_json):
                # 1. Perimeter-only generation (completed -> 20 lessons)
                res_per = await exam_routes.api_generate_exam_cheatsheet(
                    "c-full",
                    exam_routes.ExamCheatsheetGenerateRequest(scope_mode="completed"),
                )
                self.assertFalse(res_per["cheatsheet"]["meta"]["full_course"])
                self.assertEqual(res_per["cheatsheet"]["meta"]["allowed_count"], 20)
                self.assertEqual(res_per["cheatsheet"]["meta"]["total_count"], 60)
                per_prompt = captured[-1]
                self.assertIn("ISOLAMENTO CRONOLOGICO INDEROGABILE", per_prompt)
                self.assertIn("LEZIONI ESCLUSE", per_prompt)
                self.assertIn("060 Argomento 060", per_prompt)
                # l-60 is out of completed scope so must be stripped from lesson_ids
                self.assertEqual(res_per["cheatsheet"]["sections"][0]["lesson_ids"], ["l-1"])

                # 2. Add a manual margin note to confirm it is preserved across regeneration
                exam_routes.api_add_exam_cheatsheet_note(
                    "c-full",
                    exam_routes.ExamCheatsheetNoteCreate(
                        section_id="sez-1",
                        kind="warning",
                        title="ATTENZIONE!!!",
                        body_md="Controlla segno $M_t$",
                    ),
                )

                # 3. Full-course generation (include_uncompleted=True -> all 60 lessons)
                res_full = await exam_routes.api_generate_exam_cheatsheet(
                    "c-full",
                    exam_routes.ExamCheatsheetGenerateRequest(
                        scope_mode="completed",
                        include_uncompleted=True,
                        preserve_user_notes=True,
                    ),
                )
                self.assertTrue(res_full["cheatsheet"]["meta"]["full_course"])
                self.assertEqual(res_full["cheatsheet"]["meta"]["scope_mode"], "all")
                self.assertEqual(res_full["cheatsheet"]["meta"]["allowed_count"], 60)
                self.assertEqual(res_full["cheatsheet"]["meta"]["total_count"], 60)
                full_prompt = captured[-1]
                self.assertIn("COPERTURA COMPLETA DEL CORSO", full_prompt)
                self.assertIn("6–12 sezioni", full_prompt)
                self.assertNotIn("ISOLAMENTO CRONOLOGICO INDEROGABILE", full_prompt)
                self.assertIn("[001] Argomento 001", full_prompt)
                self.assertIn("[025] Argomento 025", full_prompt)
                self.assertIn("[060] Argomento 060", full_prompt)
                self.assertEqual(res_full["cheatsheet"]["sections"][0]["lesson_ids"], ["l-1", "l-60"])
                note_titles = [n["title"] for n in res_full["cheatsheet"]["margin_notes"]]
                self.assertIn("ATTENZIONE!!!", note_titles)

                # 4. Obsidian export includes full-course coverage line
                exp = exam_routes.api_export_exam_cheatsheet_obsidian("c-full")
                md_text = (vault_path / exp["rel_path"]).read_text(encoding="utf-8")
                self.assertIn("Corso completo (60/60 lezioni, incluse non completate)", md_text)

        asyncio.run(_run())


if __name__ == "__main__":
    unittest.main()
