"""Unit tests for Milestone M2 (Vision pipeline, image optimization, hybrid PDF, figures, capture jobs)."""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image, ImageDraw

TEO_ROOT = Path(__file__).resolve().parent.parent.parent
if str(TEO_ROOT) not in sys.path:
    sys.path.insert(0, str(TEO_ROOT))

_BOOT_TMP_DIR = Path(tempfile.mkdtemp(dir="/tmp", prefix="teo_m2_boot_"))
os.environ["TEO_DB_PATH"] = str(_BOOT_TMP_DIR / "boot.db")

import app.capture_routes as capture_routes  # noqa: E402
import app.config as app_config  # noqa: E402
import app.db as app_db  # noqa: E402
import app.figures as figures  # noqa: E402
import app.image_optimizer as image_optimizer  # noqa: E402
import app.main as app_main  # noqa: E402
import app.pdf_utils as pdf_utils  # noqa: E402
import app.vision_pipeline as vision_pipeline  # noqa: E402
from test_m1_foundation import ASGITestClient  # noqa: E402


def _build_multipart_body(
    fields: dict[str, str],
    files: list[tuple[str, str, bytes, str]],
) -> tuple[bytes, str]:
    boundary = "----TeoTestBoundary7d9f2a"
    chunks: list[bytes] = []
    for k, v in fields.items():
        chunks.append(
            (
                f"--{boundary}\r\n"
                f'Content-Disposition: form-data; name="{k}"\r\n\r\n'
                f"{v}\r\n"
            ).encode("utf-8")
        )
    for field_name, filename, data, content_type in files:
        chunks.append(
            (
                f"--{boundary}\r\n"
                f'Content-Disposition: form-data; name="{field_name}"; filename="{filename}"\r\n'
                f"Content-Type: {content_type}\r\n\r\n"
            ).encode("utf-8")
            + data
            + b"\r\n"
        )
    chunks.append(f"--{boundary}--\r\n".encode("utf-8"))
    return b"".join(chunks), f"multipart/form-data; boundary={boundary}"


async def _raw_asgi_request(
    asgi_app,
    method: str,
    path: str,
    *,
    body: bytes = b"",
    headers: dict[str, str] | None = None,
) -> tuple[int, bytes]:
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
        "client": ("127.0.0.1", 12345),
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
    parts: list[bytes] = []

    async def send(message):
        nonlocal status_code
        if message["type"] == "http.response.start":
            status_code = message["status"]
        elif message["type"] == "http.response.body":
            parts.append(message.get("body", b""))

    await asgi_app(scope, receive, send)
    return status_code, b"".join(parts)


class M2VisionCaptureTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(dir="/tmp", prefix="teo_m2_test_"))
        self.db_path = self.tmp / "study.db"
        self.vault_dir = self.tmp / "vault"
        self.vault_dir.mkdir(parents=True, exist_ok=True)
        self.capture_dir = self.tmp / "capture"
        self.uploads_dir = self.tmp / "uploads"
        self.backups_dir = self.tmp / "backups"

        self._orig_paths = (
            app_config.DB_PATH,
            app_db.DB_PATH,
            app_config.CAPTURE_DIR,
            app_config.UPLOADS_DIR,
            app_main.UPLOADS_DIR,
            app_config.BACKUPS_DIR,
        )
        app_config.DB_PATH = self.db_path
        app_db.DB_PATH = self.db_path
        app_config.CAPTURE_DIR = self.capture_dir
        app_config.UPLOADS_DIR = self.uploads_dir
        app_main.UPLOADS_DIR = self.uploads_dir
        app_config.BACKUPS_DIR = self.backups_dir

        app_db.init_db()
        with app_db.get_db() as conn:
            app_db.set_setting(conn, "vault_path", str(self.vault_dir))
            app_db.set_setting(conn, "auto_save_capture", "false")

        self.client = ASGITestClient(app_main.app)

    def tearDown(self) -> None:
        (
            app_config.DB_PATH,
            app_db.DB_PATH,
            app_config.CAPTURE_DIR,
            app_config.UPLOADS_DIR,
            app_main.UPLOADS_DIR,
            app_config.BACKUPS_DIR,
        ) = self._orig_paths
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _make_sample_note_image(self, path: Path, size=(800, 600)) -> Path:
        w, h = size
        img = Image.new("RGB", size, (255, 255, 255))
        draw = ImageDraw.Draw(img)
        # Draw content in the center leaving generous white margins
        x0, y0 = int(w * 0.22), int(h * 0.22)
        x1, y1 = int(w * 0.78), int(h * 0.78)
        draw.rectangle([x0, y0, x1, y1], outline=(20, 20, 20), width=max(4, w // 150))
        draw.line([x0 + 20, y0 + 20, x1 - 20, y1 - 20], fill=(0, 80, 180), width=max(5, w // 120))
        img.save(path, format="PNG")
        return path

    def test_image_optimizer_exif_crop_and_resize(self) -> None:
        src = self.tmp / "note.png"
        out = self.tmp / "opt.jpg"
        self._make_sample_note_image(src, size=(2400, 1800))

        meta = image_optimizer.prepare_image_for_vision(src, out, max_side=1200)
        self.assertTrue(out.is_file())
        self.assertTrue(meta["cropApplied"])
        self.assertLessEqual(max(meta["finalWidth"], meta["finalHeight"]), 1200)
        self.assertEqual(meta["originalWidth"], 2400)

    def test_pdf_hybrid_scanned_pdf_rasterization(self) -> None:
        img_path = self._make_sample_note_image(self.tmp / "page1.png", size=(900, 700))
        pdf_path = self.tmp / "scanned.pdf"
        with Image.open(img_path) as im:
            im.convert("RGB").save(pdf_path, "PDF")

        res = pdf_utils.prepare_pdf_hybrid(pdf_path, self.tmp / "pdf_work")
        self.assertEqual(res["stats"]["totalPages"], 1)
        self.assertEqual(res["stats"]["renderedPages"], 1)
        self.assertEqual(len(res["images"]), 1)
        self.assertTrue(Path(res["images"][0]["path"]).is_file())

    def test_figures_crop_and_markdown_injection(self) -> None:
        img_path = self._make_sample_note_image(self.tmp / "src.png", size=(800, 600))
        subj_dir = self.vault_dir / "Uni" / "Meccanica"
        subj_dir.mkdir(parents=True, exist_ok=True)

        saved = figures.extract_and_save_figures(
            [
                {
                    "imageIndex": 0,
                    "caption": "Diagramma delle forze",
                    "type": "diagramma",
                    "bbox": {"x": 0.2, "y": 0.2, "width": 0.5, "height": 0.5},
                }
            ],
            [img_path],
            subj_dir,
            "job12345",
            note_index=1,
        )
        self.assertEqual(len(saved), 1)
        self.assertTrue(Path(saved[0]["absPath"]).is_file())
        md = figures.inject_figures_into_markdown("Testo iniziale.\n\n[FIGURA 1]", saved)
        self.assertIn("![Diagramma delle forze](Allegati/fig-job12345-n1-f1-diagramma.png)", md)

    def test_full_capture_flow_multinote_notation_and_cleanup(self) -> None:
        course_dir = self.vault_dir / "Uni" / "Analisi"
        course_dir.mkdir(parents=True, exist_ok=True)
        (course_dir / "_notazione.md").write_text(
            "# Notazione — Analisi\n\n| Simbolo | Significato | Note / Convenzione | Lezione |\n"
            "| :--- | :--- | :--- | :--- |\n"
            "| $\\varepsilon$ | Errore | Positivo | globale |\n",
            encoding="utf-8",
        )
        (course_dir / "001 Limiti.md").write_text("---\ntitle: Limiti\n---\nContenuto.", encoding="utf-8")

        with app_db.get_db() as conn:
            cid = app_db.new_id()
            conn.execute(
                "INSERT INTO courses (id, name, obsidian_folder, description, notation_md, created_at) "
                "VALUES (?, ?, ?, '', ?, ?)",
                (cid, "Analisi", "Uni/Analisi", "$\\varepsilon$ positivo", app_db.now_iso()),
            )

        img_path = self._make_sample_note_image(self.tmp / "appunti.png", size=(800, 600))
        body, ctype = _build_multipart_body(
            {
                "course_id": cid,
                "lesson_date": "2026-12-01",
                "title": "Derivate e Integrali",
                "tags": "analisi, lezione",
                "user_notes": "Evidenziare i teoremi",
            },
            [("files", "appunti.png", img_path.read_bytes(), "image/png")],
        )
        status, resp_bytes = asyncio.run(
            _raw_asgi_request(
                app_main.app,
                "POST",
                "/api/uploads",
                body=body,
                headers={"content-type": ctype},
            )
        )
        self.assertEqual(status, 200)
        job_id = json.loads(resp_bytes)["job"]["id"]

        captured_prompts: list[str] = []

        async def fake_run_prompt_json(prompt, schema, model, cwd=None, purpose="", add_dirs=None, timeout=None):
            captured_prompts.append(prompt)
            return (
                {
                    "title": "Derivate e Integrali",
                    "summary": "Due argomenti distinti",
                    "subject": "Analisi",
                    "confidence": 0.92,
                    "warnings": [],
                    "analyzedImageIndexes": [0],
                    "notes": [
                        {
                            "title": "Derivate",
                            "summary": "Definizione di derivata",
                            "markdown": "Vedi [[001 Limiti]].\n\n[FIGURA 1]",
                            "tags": ["derivate"],
                            "aliases": ["Derivate"],
                            "figures": [
                                {
                                    "imageIndex": 0,
                                    "caption": "Tangente al grafico",
                                    "type": "grafico",
                                    "bbox": {"x": 0.2, "y": 0.2, "width": 0.4, "height": 0.4},
                                }
                            ],
                        },
                        {
                            "title": "Integrali",
                            "summary": "Integrale definito",
                            "markdown": "Area sotto la curva con $\\varepsilon > 0$.",
                            "tags": ["integrali"],
                            "aliases": ["Integrali"],
                            "figures": [],
                        },
                    ],
                },
                {"input_tokens": 100, "output_tokens": 50, "cache_read_tokens": 0},
            )

        with mock.patch("app.agy_client.run_prompt_json", side_effect=fake_run_prompt_json):
            asyncio.run(vision_pipeline.capture_worker.process_job(job_id))

        self.assertEqual(len(captured_prompts), 1)
        self.assertIn("$\\varepsilon$ positivo", captured_prompts[0])

        detail = self.client.request("GET", f"/api/jobs/{job_id}")
        self.assertEqual(detail.status_code, 200)
        jdata = detail.json()["job"]
        self.assertEqual(jdata["status"], "completed")
        self.assertEqual(jdata["note_count"], 2)
        self.assertTrue(any(lk["target"] == "001 Limiti" and lk["exists"] for lk in jdata["links"]))

        # Edit markdown before saving
        upd = self.client.request(
            "PUT",
            f"/api/jobs/{job_id}/markdown",
            json_body={
                "notes": [
                    {"title": "Derivate", "markdown": "Testo modificato derivata.\n\n[FIGURA 1]"},
                    {"title": "Integrali", "markdown": "Testo modificato integrale."},
                ]
            },
        )
        self.assertEqual(upd.status_code, 200)

        # Save to vault
        save_resp = self.client.request("POST", f"/api/jobs/{job_id}/save-to-vault", json_body={})
        self.assertEqual(save_resp.status_code, 200)
        sdata = save_resp.json()
        self.assertEqual(len(sdata["vault_paths"]), 2)
        self.assertTrue((course_dir / "002 Derivate.md").is_file())
        self.assertTrue((course_dir / "003 Integrali.md").is_file())
        self.assertIn("Testo modificato derivata.", (course_dir / "002 Derivate.md").read_text(encoding="utf-8"))
        self.assertTrue(any(p.name.endswith("-grafico.png") for p in (course_dir / "Allegati").iterdir()))
        self.assertFalse((self.capture_dir / job_id).exists())

    def test_attach_to_target_lesson_and_auto_save(self) -> None:
        course_dir = self.vault_dir / "Uni" / "Fisica"
        course_dir.mkdir(parents=True, exist_ok=True)
        with app_db.get_db() as conn:
            cid = app_db.new_id()
            lid = app_db.new_id()
            ts = app_db.now_iso()
            conn.execute(
                "INSERT INTO courses (id, name, obsidian_folder, description, created_at) VALUES (?, ?, ?, '', ?)",
                (cid, "Fisica", "Uni/Fisica", ts),
            )
            conn.execute(
                "INSERT INTO lessons (id, course_id, position, number_prefix, title, status, created_at, updated_at) "
                "VALUES (?, ?, 1, '001', 'Cinematica', 'da_fare', ?, ?)",
                (lid, cid, ts, ts),
            )
            app_db.set_setting(conn, "auto_save_capture", "true")

        img_path = self._make_sample_note_image(self.tmp / "cinematica.png")
        body, ctype = _build_multipart_body(
            {"course_id": cid, "lesson_id": lid, "title": "Moto rettilineo"},
            [("files", "cinematica.png", img_path.read_bytes(), "image/png")],
        )
        status, resp_bytes = asyncio.run(
            _raw_asgi_request(app_main.app, "POST", "/api/uploads", body=body, headers={"content-type": ctype})
        )
        self.assertEqual(status, 200)
        job_id = json.loads(resp_bytes)["job"]["id"]

        async def fake_run(*args, **kwargs):
            return (
                {
                    "title": "Moto rettilineo",
                    "analyzedImageIndexes": [0],
                    "notes": [{"title": "Moto rettilineo", "markdown": "Equazione $x(t) = x_0 + v t$."}],
                },
                {"input_tokens": 10, "output_tokens": 10},
            )

        with mock.patch("app.agy_client.run_prompt_json", side_effect=fake_run):
            asyncio.run(vision_pipeline.capture_worker.process_job(job_id))

        detail = self.client.request("GET", f"/api/jobs/{job_id}").json()["job"]
        self.assertEqual(detail["status"], "saved")
        self.assertEqual(detail["saved_lesson_ids"], [lid])
        with app_db.get_db() as conn:
            src = conn.execute("SELECT * FROM lesson_sources WHERE lesson_id = ?", (lid,)).fetchone()
            self.assertIsNotNone(src)
            self.assertEqual(src["source_type"], "capture_note")
            self.assertIn("x(t) = x_0 + v t", src["extracted_md"])

    def test_lesson_source_image_upload_and_vision_extract(self) -> None:
        with app_db.get_db() as conn:
            cid = app_db.new_id()
            lid = app_db.new_id()
            ts = app_db.now_iso()
            conn.execute(
                "INSERT INTO courses (id, name, obsidian_folder, description, created_at) VALUES (?, ?, ?, '', ?)",
                (cid, "Chimica", "Uni/Chimica", ts),
            )
            conn.execute(
                "INSERT INTO lessons (id, course_id, position, number_prefix, title, status, created_at, updated_at) "
                "VALUES (?, ?, 1, '001', 'Stechiometria', 'da_fare', ?, ?)",
                (lid, cid, ts, ts),
            )

        img_path = self._make_sample_note_image(self.tmp / "lavagna.png")
        body, ctype = _build_multipart_body(
            {},
            [("file", "lavagna.png", img_path.read_bytes(), "image/png")],
        )
        status, resp_bytes = asyncio.run(
            _raw_asgi_request(
                app_main.app,
                "POST",
                f"/api/lessons/{lid}/sources/upload",
                body=body,
                headers={"content-type": ctype},
            )
        )
        self.assertEqual(status, 200)
        src_id = json.loads(resp_bytes)["source"]["id"]

        async def fake_run(*args, **kwargs):
            return (
                {
                    "title": "Lavagna",
                    "analyzedImageIndexes": [0],
                    "notes": [{"title": "Lavagna", "markdown": "Bilanciamento $2H_2 + O_2 \\to 2H_2O$."}],
                },
                {"input_tokens": 5, "output_tokens": 5},
            )

        with mock.patch("app.agy_client.run_prompt_json", side_effect=fake_run):
            ext_resp = self.client.request("POST", f"/api/lessons/{lid}/sources/{src_id}/extract")

        self.assertEqual(ext_resp.status_code, 200)
        with app_db.get_db() as conn:
            collected = app_main._collect_sources_text(conn, lid, self.vault_dir)
        self.assertIn("2H_2 + O_2", collected)

    def test_upload_per_job_model_override(self) -> None:
        img_path = self._make_sample_note_image(self.tmp / "override.png")
        body, ctype = _build_multipart_body(
            {"course": "Fisica", "model": "gemini-4-neon-medium"},
            [("files", "override.png", img_path.read_bytes(), "image/png")],
        )
        status, resp_bytes = asyncio.run(
            _raw_asgi_request(app_main.app, "POST", "/api/uploads", body=body, headers={"content-type": ctype})
        )
        self.assertEqual(status, 200)
        job = json.loads(resp_bytes)["job"]
        self.assertEqual(job["model"], "gemini-4-neon-medium")
        job_id = job["id"]

        used_models: list[str] = []

        async def fake_run(prompt, schema, model, **kwargs):
            used_models.append(model)
            return (
                {"title": "Nota", "analyzedImageIndexes": [0], "notes": [{"title": "Nota", "markdown": "Testo."}]},
                {"input_tokens": 5, "output_tokens": 5},
            )

        with mock.patch("app.agy_client.run_prompt_json", side_effect=fake_run):
            asyncio.run(vision_pipeline.capture_worker.process_job(job_id))

        self.assertEqual(used_models, ["gemini-4-neon-medium"])

    def test_capture_save_uses_local_vault_files_for_numbering(self) -> None:
        course_folder = "Uni/Scienza delle Costruzioni"
        subject_dir = self.vault_dir / course_folder
        subject_dir.mkdir(parents=True, exist_ok=True)

        with app_db.get_db() as conn:
            cid = app_db.new_id()
            ts = app_db.now_iso()
            conn.execute(
                "INSERT INTO courses (id, name, obsidian_folder, description, created_at) VALUES (?, ?, ?, '', ?)",
                (cid, "Scienza delle Costruzioni", course_folder, ts),
            )
            # DB has stale/higher lesson number (009), while vault folder on disk is initially empty
            conn.execute(
                "INSERT INTO lessons (id, course_id, position, number_prefix, title, status, obsidian_rel_path, created_at, updated_at) "
                "VALUES (?, ?, 1, '009', 'Lezione DB', 'completata', ?, ?, ?)",
                (app_db.new_id(), cid, f"{course_folder}/009 Lezione DB.md", ts, ts),
            )

            job1_id = app_db.new_id()
            result1 = {
                "title": "Compatibilità",
                "notes": [{"title": "De Saint-Venant", "markdown": "Contenuto 1"}],
            }
            conn.execute(
                "INSERT INTO capture_jobs ("
                "id, status, course_id, course_name, result_json, markdown, created_at, updated_at"
                ") VALUES (?, 'completed', ?, ?, ?, '', ?, ?)",
                (job1_id, cid, "Scienza delle Costruzioni", json.dumps(result1), ts, ts),
            )

        # Empty local vault folder -> starts at 001 regardless of DB
        res1 = vision_pipeline.save_capture_job_to_vault(job1_id)
        self.assertTrue(res1["ok"])
        self.assertTrue(Path(res1["vault_paths"][0]).name.startswith("001 "))

        # Populate local vault folder with 001..007 plus ignored files (_Indice.md, _notazione.md, .bak)
        for idx in range(2, 8):
            (subject_dir / f"{idx:03d} Nota locale {idx}.md").write_text(f"# Nota {idx}\n", encoding="utf-8")
        (subject_dir / "_Indice.md").write_text("# Indice\n", encoding="utf-8")
        (subject_dir / "_notazione.md").write_text("# Notazione\n", encoding="utf-8")
        (subject_dir / "099 Backup.md.bak").write_text("# Backup\n", encoding="utf-8")

        with app_db.get_db() as conn:
            ts2 = app_db.now_iso()
            job2_id = app_db.new_id()
            result2 = {
                "title": "Cinematica",
                "notes": [
                    {"title": "Trave di Timoshenko", "markdown": "Contenuto 8"},
                    {"title": "Bernoulli-Navier", "markdown": "Contenuto 9"},
                ],
            }
            conn.execute(
                "INSERT INTO capture_jobs ("
                "id, status, course_id, course_name, result_json, markdown, created_at, updated_at"
                ") VALUES (?, 'completed', ?, ?, ?, '', ?, ?)",
                (job2_id, cid, "Scienza delle Costruzioni", json.dumps(result2), ts2, ts2),
            )

        res2 = vision_pipeline.save_capture_job_to_vault(job2_id)
        self.assertTrue(res2["ok"])
        self.assertEqual(len(res2["vault_paths"]), 2)
        self.assertTrue(Path(res2["vault_paths"][0]).name.startswith("008 "))
        self.assertTrue(Path(res2["vault_paths"][1]).name.startswith("009 "))

        with app_db.get_db() as conn:
            rows2 = conn.execute(
                "SELECT number_prefix, status FROM lessons WHERE id IN (?, ?) ORDER BY position ASC",
                tuple(res2["saved_lesson_ids"]),
            ).fetchall()
        self.assertEqual([r["number_prefix"] for r in rows2], ["008", "009"])
        self.assertEqual([r["status"] for r in rows2], ["da_fare", "da_fare"])
        written_note = (self.vault_dir / res2["vault_paths"][0]).read_text(encoding="utf-8")
        self.assertIn("status: da_fare", written_note)

    def test_clean_note_title_and_merge_strips_part_labels(self) -> None:
        self.assertEqual(
            vision_pipeline._clean_note_title("Spostamento rigido infinitesimo (Lezione 3 - Parte 1)"),
            "Spostamento rigido infinitesimo",
        )
        self.assertEqual(
            vision_pipeline._clean_note_title("Deformazioni infinitesime (Parte 1/2)"),
            "Deformazioni infinitesime",
        )
        self.assertEqual(
            vision_pipeline._clean_note_title("Cinematica della trave - Parte 1/2"),
            "Cinematica della trave",
        )
        self.assertEqual(
            vision_pipeline._clean_note_title("Cinematica della trave Parte 1/2"),
            "Cinematica della trave",
        )
        self.assertEqual(
            vision_pipeline._clean_note_title("Parte 1: Equazioni di compatibilità"),
            "Equazioni di compatibilità",
        )
        self.assertEqual(
            vision_pipeline._clean_note_title("Teorema di Cauchy"),
            "Teorema di Cauchy",
        )

        merged = vision_pipeline._merge_chunk_results(
            [
                {
                    "title": "Deformazioni (Parte 1/2)",
                    "notes": [{"title": "Tensore di deformazione (Parte 1/2)", "markdown": "Testo 1"}],
                },
                {
                    "title": "Deformazioni (Parte 2/2)",
                    "notes": [{"title": "Compatibilità - Parte 2/2", "markdown": "Testo 2"}],
                },
            ],
            "Scienza",
        )
        self.assertEqual(merged["title"], "Deformazioni")
        self.assertEqual([n["title"] for n in merged["notes"]], ["Tensore di deformazione", "Compatibilità"])

        prompt = vision_pipeline.build_capture_vision_prompt(
            course_name="Scienza delle Costruzioni",
            image_entries=[],
            digital_text_blocks=["Testo"],
            existing_titles=[],
            part_label="1/2",
        )
        self.assertNotIn("PARTE CORRENTE: 1/2", prompt)
        self.assertIn("NON inserire nel titolo delle note", prompt)
        self.assertIn("Titoli puliti", prompt)
        self.assertIn("Obsidian", prompt)

    def test_vision_pipeline_sanitizes_colons_and_unsafe_chars_in_titles(self) -> None:
        self.assertEqual(
            vision_pipeline._clean_note_title("Tensori: prodotto diadico"),
            "Tensori - prodotto diadico",
        )
        self.assertEqual(
            vision_pipeline._clean_note_title("Parte 1: Analisi [a|b] #1?"),
            "Analisi a b 1",
        )
        merged = vision_pipeline._merge_chunk_results(
            [
                {
                    "title": "Dinamica: parte 1/2",
                    "notes": [
                        {
                            "title": "Sistema massa-molla-smorzatore: caso critico",
                            "markdown": "Contenuto",
                        }
                    ],
                }
            ],
            "Dinamica",
        )
        self.assertEqual(merged["title"], "Dinamica")
        self.assertEqual(
            merged["notes"][0]["title"],
            "Sistema massa-molla-smorzatore - caso critico",
        )

        course_folder = "Uni/Meccanica"
        (self.vault_dir / course_folder).mkdir(parents=True, exist_ok=True)
        with app_db.get_db() as conn:
            cid = app_db.new_id()
            ts = app_db.now_iso()
            conn.execute(
                "INSERT INTO courses (id, name, obsidian_folder, description, created_at) VALUES (?, ?, ?, '', ?)",
                (cid, "Meccanica", course_folder, ts),
            )
            job_id = app_db.new_id()
            result_obj = {
                "title": "Statica: principi",
                "notes": [
                    {
                        "title": "Equilibrio: condizioni di Cauchy",
                        "markdown": "Corpo nota",
                        "aliases": ["Equilibrio: Cauchy", "Statica/Equilibrio"],
                    }
                ],
            }
            conn.execute(
                "INSERT INTO capture_jobs ("
                "id, status, course_id, course_name, requested_title, result_json, markdown, created_at, updated_at"
                ") VALUES (?, 'completed', ?, ?, ?, ?, '', ?, ?)",
                (job_id, cid, "Meccanica", "Statica: principi", json.dumps(result_obj), ts, ts),
            )

        res = vision_pipeline.save_capture_job_to_vault(job_id)
        self.assertTrue(res["ok"])
        rel = res["vault_paths"][0]
        self.assertNotIn(":", rel)
        self.assertEqual(Path(rel).name, "001 Equilibrio - condizioni di Cauchy.md")
        written = (self.vault_dir / rel).read_text(encoding="utf-8")
        self.assertIn("title: Equilibrio - condizioni di Cauchy", written)
        self.assertIn("- Equilibrio - Cauchy", written)
        self.assertIn("- Statica Equilibrio", written)
        with app_db.get_db() as conn:
            lrow = conn.execute("SELECT title, obsidian_rel_path FROM lessons WHERE id = ?", (res["saved_lesson_ids"][0],)).fetchone()
        self.assertEqual(lrow["title"], "Equilibrio - condizioni di Cauchy")
        self.assertEqual(lrow["obsidian_rel_path"], rel)

        # PUT /api/jobs/{job_id}/markdown also sanitizes note titles
        with app_db.get_db() as conn:
            job2_id = app_db.new_id()
            conn.execute(
                "INSERT INTO capture_jobs (id, status, course_id, course_name, result_json, markdown, created_at, updated_at) "
                "VALUES (?, 'completed', ?, ?, ?, '', ?, ?)",
                (job2_id, cid, "Meccanica", json.dumps({"notes": [{"title": "Init", "markdown": "A"}]}), ts, ts),
            )
        put_res = self.client.put(
            f"/api/jobs/{job2_id}/markdown",
            json_body={"notes": [{"title": "Titolo: con due punti?", "markdown": "Nuovo md"}]},
        )
        self.assertEqual(put_res.status_code, 200)
        self.assertEqual(put_res.json()["job"]["notes"][0]["title"], "Titolo - con due punti")

    def test_save_capture_job_normalizes_wikilinks_against_real_vault_files(self) -> None:
        course_folder = "Uni/Scienza"
        subj = self.vault_dir / course_folder
        subj.mkdir(parents=True, exist_ok=True)
        (subj / "001 Tensori prodotto diadico.md").write_text("---\ntitle: 'Tensori - prodotto diadico'\n---\n", encoding="utf-8")
        (subj / "011 Deformazioni - infinitesime.md").write_text("---\ntitle: 'Deformazioni - infinitesime'\n---\n", encoding="utf-8")

        with app_db.get_db() as conn:
            cid = app_db.new_id()
            ts = app_db.now_iso()
            conn.execute(
                "INSERT INTO courses (id, name, obsidian_folder, description, created_at) VALUES (?, ?, ?, '', ?)",
                (cid, "Scienza", course_folder, ts),
            )
            job_id = app_db.new_id()
            result_obj = {
                "title": "Problema elastico",
                "notes": [
                    {
                        "title": "Problema elastico",
                        "markdown": (
                            "Richiamo [[001 Tensori - prodotto diadico|tensori]] e "
                            "[[011 Deformazioni: infinitesime#Sezione 1]]."
                        ),
                    }
                ],
            }
            conn.execute(
                "INSERT INTO capture_jobs ("
                "id, status, course_id, course_name, result_json, markdown, created_at, updated_at"
                ") VALUES (?, 'completed', ?, ?, ?, '', ?, ?)",
                (job_id, cid, "Scienza", json.dumps(result_obj), ts, ts),
            )

        res = vision_pipeline.save_capture_job_to_vault(job_id)
        self.assertTrue(res["ok"])
        saved_md = (self.vault_dir / res["vault_paths"][0]).read_text(encoding="utf-8")
        self.assertIn("[[001 Tensori prodotto diadico|tensori]]", saved_md)
        self.assertIn("[[011 Deformazioni - infinitesime#Sezione 1]]", saved_md)
        with app_db.get_db() as conn:
            db_md = conn.execute(
                "SELECT content_md FROM lessons WHERE id = ?",
                (res["saved_lesson_ids"][0],),
            ).fetchone()["content_md"]
        self.assertIn("[[001 Tensori prodotto diadico|tensori]]", db_md)
        self.assertIn("[[011 Deformazioni - infinitesime#Sezione 1]]", db_md)

    def test_capture_upload_allows_over_20mb_and_respects_capture_limit(self) -> None:
        self.assertEqual(app_config.MAX_UPLOAD_MB, 500)
        self.assertEqual(app_config.CAPTURE_MAX_UPLOAD_MB, 500)

        class FakeStreamingUpload:
            def __init__(self, filename: str, total_bytes: int, content_type: str = "application/pdf") -> None:
                self.filename = filename
                self.content_type = content_type
                self._remaining = total_bytes
                self.closed = False

            async def read(self, size: int = -1) -> bytes:
                if self._remaining <= 0:
                    return b""
                n = self._remaining if size < 0 else min(size, self._remaining)
                self._remaining -= n
                return b"x" * n

            async def close(self) -> None:
                self.closed = True

        async def _call_upload(upload_files: list[FakeStreamingUpload]) -> dict:
            return await capture_routes.api_upload_capture(
                files=upload_files,
                course_id="",
                course="Fisica",
                lesson_id="",
                lesson_date="",
                title="",
                tags="",
                user_notes="",
                model="",
            )

        big_size = 21 * 1024 * 1024
        big_up = FakeStreamingUpload("appunti_grandi.pdf", big_size)
        res = asyncio.run(_call_upload([big_up]))
        self.assertTrue(res["ok"])
        self.assertTrue(big_up.closed)
        job = res["job"]
        self.assertEqual(job["files"][0]["size"], big_size)
        orig_files = list((self.capture_dir / job["id"] / "originals").iterdir())
        self.assertEqual(len(orig_files), 1)
        self.assertEqual(orig_files[0].stat().st_size, big_size)
        with app_db.get_db() as conn:
            row = conn.execute("SELECT status FROM capture_jobs WHERE id = ?", (job["id"],)).fetchone()
            self.assertIsNotNone(row)
            self.assertEqual(row["status"], "uploaded")

        # Cleanup the 21 MB file before the next checks
        shutil.rmtree(self.capture_dir / job["id"], ignore_errors=True)

        # Enforce CAPTURE_MAX_UPLOAD_MB when set to 1 MB and clean up job directory on 413
        with mock.patch.object(app_config, "CAPTURE_MAX_UPLOAD_MB", 1):
            oversize_up = FakeStreamingUpload("troppo_grande.pdf", 1024 * 1024 + 10)
            with self.assertRaises(capture_routes.HTTPException) as ctx:
                asyncio.run(_call_upload([oversize_up]))
            self.assertEqual(ctx.exception.status_code, 413)
            self.assertTrue(oversize_up.closed)
            leftovers = list(self.capture_dir.iterdir()) if self.capture_dir.exists() else []
            self.assertEqual(leftovers, [])

        # Setting CAPTURE_MAX_UPLOAD_MB = 0 disables the per-file size limit
        with mock.patch.object(app_config, "CAPTURE_MAX_UPLOAD_MB", 0):
            unlimited_up = FakeStreamingUpload("illimitato.pdf", 2 * 1024 * 1024)
            res_unlim = asyncio.run(_call_upload([unlimited_up]))
            self.assertTrue(res_unlim["ok"])
            self.assertEqual(res_unlim["job"]["files"][0]["size"], 2 * 1024 * 1024)
            self.assertTrue(unlimited_up.closed)
