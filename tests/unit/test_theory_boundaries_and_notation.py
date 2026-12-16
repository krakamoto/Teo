"""Unit tests for theory boundary context, prompt hardening, and notation filtering."""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

TEO_ROOT = Path(__file__).resolve().parent.parent.parent
if str(TEO_ROOT) not in sys.path:
    sys.path.insert(0, str(TEO_ROOT))

_BOOT_TMP_DIR = Path(tempfile.mkdtemp(dir="/tmp", prefix="teo_bounds_boot_"))
os.environ.setdefault("TEO_DB_PATH", str(_BOOT_TMP_DIR / "boot.db"))

import app.config as app_config  # noqa: E402
import app.db as app_db  # noqa: E402
import app.main as app_main  # noqa: E402
import app.notation as notation  # noqa: E402
import app.prompts as prompts  # noqa: E402


class PromptBoundariesTests(unittest.TestCase):
    def test_extract_lesson_outline_strips_frontmatter_and_extracts_checkpoint(self) -> None:
        md = (
            "---\n"
            "title: Criteri di resistenza\n"
            "updated: '2026-12-16T20:00:00Z'\n"
            "---\n\n"
            "# Criteri di resistenza\n\n"
            "## Verifica monoassiale\n"
            "Testo intermedio.\n\n"
            "## Criterio di Von Mises\n"
            "### Derivazione isotropa\n"
            "$$\n"
            "\\Phi(\\sigma_{\\mathrm{amm}}\\,\\mathbf{e}_1 \\otimes \\mathbf{e}_1) = 0\n"
            "$$\n\n"
            "Questa condizione imposta il calcolo di $K$ nella lezione successiva.\n"
            "<teo-notation-delta>\n"
            "| `$\\Phi$` | funzione | | 029 |\n"
            "</teo-notation-delta>\n"
        )
        outline = prompts.extract_lesson_outline(md, max_chars=1600)
        self.assertNotIn("updated:", outline)
        self.assertNotIn("teo-notation-delta", outline)
        self.assertIn("- ## Verifica monoassiale", outline)
        self.assertIn("- ## Criterio di Von Mises", outline)
        self.assertIn("  - ### Derivazione isotropa", outline)
        self.assertIn("Punto di arrivo:", outline)
        self.assertIn("\\Phi(\\sigma_{\\mathrm{amm}}", outline)

        clipped = prompts.extract_lesson_outline(md, max_chars=90)
        self.assertLessEqual(len(clipped), 90)

    def test_build_theory_prompt_boundaries_and_existing_note_perimeter(self) -> None:
        prior = [
            {
                "number_prefix": "028",
                "title": "Teoremi energetici",
                "status": "completata",
                "obsidian_stem": "028 Teoremi energetici",
            },
            {
                "number_prefix": "029",
                "title": "Criterio di Von Mises",
                "status": "in_corso",
                "obsidian_stem": "029 Criterio di Von Mises",
            },
        ]
        recent_prior = [
            {
                "number_prefix": "029",
                "title": "Criterio di Von Mises",
                "obsidian_stem": "029 Criterio di Von Mises",
                "content_md": "## Scomposizione\nTesto.\n### Impostazione\n$$\\Phi(\\mathbf{T}_0) = 0$$\nFine 029.",
            }
        ]
        upcoming = [
            {"number_prefix": "031", "title": "Introduzione a De Saint-Venant"},
            {"number_prefix": "032", "title": "Formulazione in tensioni"},
        ]

        prompt = prompts.build_theory_prompt(
            course_name="Scienza delle costruzioni",
            lesson_title="Taratura monoassiale e formula per le travi",
            lesson_number="030",
            prior_lessons=prior,
            sources_text="",
            existing_md="# Taratura monoassiale\n## Calcolo di K\nContenuto bozza.",
            user_instructions="",
            mode="improve",
            expansion_level="bilanciato",
            recent_prior_outlines=recent_prior,
            upcoming_lessons=upcoming,
        )

        self.assertIn("CONTENUTO GIÀ SVOLTO NELLE ULTIME LEZIONI PRECEDENTI", prompt)
        self.assertIn("[[029 Criterio di Von Mises]]", prompt)
        self.assertIn("- ## Scomposizione", prompt)
        self.assertIn("CONFINE SUPERIORE — PROSSIME LEZIONI DEL CORSO", prompt)
        self.assertIn("- 031 Introduzione a De Saint-Venant", prompt)
        self.assertIn("usa il CONTENUTO ATTUALE DELLA NOTA qui sotto come fonte e perimetro vincolante", prompt)
        self.assertNotIn("sviluppa rigorosamente l'argomento indicato nel titolo", prompt)
        self.assertIn("NON** riderivare né rispiegare per esteso concetti o teoremi già svolti", prompt)

    def test_build_theory_prompt_without_sources_or_existing_uses_title_with_upcoming_guard(self) -> None:
        prompt = prompts.build_theory_prompt(
            course_name="Corso",
            lesson_title="Lezione nuova",
            lesson_number="001",
            prior_lessons=[],
            sources_text="",
            existing_md="",
            user_instructions="",
            mode="generate",
            expansion_level="fedele",
        )
        self.assertIn("sviluppa rigorosamente l'argomento indicato nel titolo", prompt)
        self.assertIn("Non riderivare concetti o dimostrazioni già svolti nelle lezioni precedenti", prompt)


class NotationFixTests(unittest.TestCase):
    def test_split_table_row_preserves_pipes_inside_math(self) -> None:
        line = r"| `$\sigma_{\mathrm{id}}$` | tensione ideale | $\sigma_{\mathrm{id}} = \sqrt{\frac{3}{2}}\,|\mathbf{T}^{\mathrm{dev}}|$ | 030 |"
        cells = notation._split_table_row(line)
        self.assertEqual(len(cells), 4)
        self.assertEqual(cells[0], r"`$\sigma_{\mathrm{id}}$`")
        self.assertEqual(cells[1], "tensione ideale")
        self.assertEqual(cells[2], r"$\sigma_{\mathrm{id}} = \sqrt{\frac{3}{2}}\,|\mathbf{T}^{\mathrm{dev}}|$")
        self.assertEqual(cells[3], "030")

        merged, added_sym, _ = notation.merge_notation_delta(
            existing_md="",
            delta_text=line,
            lesson_tag="030",
            course_name="Test",
        )
        self.assertEqual(added_sym, 1)
        self.assertIn(r"\|\mathbf{T}^{\mathrm{dev}}\|", merged)

    def test_filter_notation_prioritizes_recent_global_and_focus_symbols(self) -> None:
        rows = [
            "| `$\\mathbb{R}^3$` | Spazio euclideo tridimensionale | glob | globale |",
        ]
        for i in range(1, 35):
            pref = f"{i:03d}"
            rows.append(
                f"| `$s_{{{i}}}$` | Simbolo della lezione numero {pref} molto descrittivo | Nota estesa per occupare spazio {pref} | {pref} |"
            )
        rows[5] = "| `$\\mathbf{E}_{\\mathrm{special}}$` | Deformazione speciale citata nella nota | Nota speciale | 005 |"
        not_md = (
            "# Notazione — Test\n\n"
            "## Convenzioni tipografiche\n\n"
            "- Regola 1.\n\n"
            "## Registro simboli\n\n"
            "| Simbolo | Significato | Note / Convenzione | Lezione |\n"
            "| :--- | :--- | :--- | :--- |\n"
            + "\n".join(rows)
            + "\n"
        )
        prior = {f"{i:03d}" for i in range(1, 30)}
        filtered = notation.filter_notation_for_lesson(
            not_md,
            lesson_prefix="030",
            prior_prefixes=prior,
            lesson_position=30,
            max_chars=1800,
            focus_text=r"Usiamo $\mathbf{E}_{\mathrm{special}}$ dalla lezione 5.",
        )
        self.assertLessEqual(len(filtered), 1800)
        self.assertIn(r"\mathbb{R}^3", filtered)
        self.assertIn(r"\mathbf{E}_{\mathrm{special}}", filtered)
        self.assertIn("| 029 |", filtered)
        self.assertIn("| 028 |", filtered)
        # Very old unreferenced symbols should have been pruned before recent ones
        self.assertNotIn("| 001 |", filtered)
        self.assertNotIn("| 031 |", filtered)


class DbBoundaryHelpersTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp_dir = Path(tempfile.mkdtemp(dir="/tmp", prefix="teo_bounds_db_"))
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
            conn.execute(
                "INSERT INTO courses (id, name, description, obsidian_folder, notation_md, created_at) "
                "VALUES ('c1', 'Corso', '', 'Uni/Corso', ?, '2026-12-01T00:00:00Z')",
                (
                    "# Notazione — Corso\n\n## Convenzioni tipografiche\n\n## Registro simboli\n\n"
                    "| Simbolo | Significato | Note / Convenzione | Lezione |\n"
                    "| :--- | :--- | :--- | :--- |\n"
                    "| `$\\Phi$` | snervamento | | 002 |\n"
                    "| `$\\Psi$` | futuro | | 004 |\n",
                ),
            )
            lessons_data = [
                ("l1", 1, "001", "Introduzione", "## Parte 1\nTesto 1"),
                ("l2", 2, "002", "Snervamento", "## Parte 2\nTesto 2"),
                ("l3", 3, "003", "Taratura", ""),  # empty content: should be skipped by recent content helper
                ("l4", 4, "004", "Target", "## Parte 4\nUsiamo $\\Phi$"),
                ("l5", 5, "005", "Futura 1", "## Parte 5\nSegreto"),
                ("l6", 6, "006", "Futura 2", ""),
            ]
            for lid, pos, pref, title, body in lessons_data:
                conn.execute(
                    "INSERT INTO lessons (id, course_id, position, number_prefix, title, status, content_md, created_at, updated_at) "
                    "VALUES (?, 'c1', ?, ?, ?, 'in_corso', ?, '2026-12-01T00:00:00Z', '2026-12-01T00:00:00Z')",
                    (lid, pos, pref, title, body),
                )

    def tearDown(self) -> None:
        app_config.DB_PATH = self._orig_config_db
        app_db.DB_PATH = self._orig_db_db
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def test_recent_prior_and_upcoming_helpers_and_filtered_notation(self) -> None:
        with app_db.get_db() as conn:
            recent = app_main._get_recent_prior_lessons_content(conn, "c1", 4, limit=2)
            self.assertEqual([r["number_prefix"] for r in recent], ["001", "002"])

            upcoming = app_main._get_upcoming_lessons(conn, "c1", 4, limit=3)
            self.assertEqual([u["number_prefix"] for u in upcoming], ["005", "006"])
            self.assertNotIn("content_md", upcoming[0])

            course = app_main._get_course_or_404(conn, "c1")
            lesson = app_main._get_lesson_or_404(conn, "l4")
            prior = app_main._get_prior_lessons(conn, "c1", 4)
            not_txt = app_main._get_filtered_notation_for_lesson(
                conn, course, lesson, prior, root=self.vault_dir, focus_text=lesson["content_md"]
            )
            self.assertIn(r"\Phi", not_txt)
            self.assertIn(r"\Psi", not_txt)  # lesson 004 itself is allowed

            lesson3 = app_main._get_lesson_or_404(conn, "l3")
            prior3 = app_main._get_prior_lessons(conn, "c1", 3)
            not_txt3 = app_main._get_filtered_notation_for_lesson(
                conn, course, lesson3, prior3, root=self.vault_dir, focus_text=""
            )
            self.assertIn(r"\Phi", not_txt3)
            self.assertNotIn(r"\Psi", not_txt3)


if __name__ == "__main__":
    unittest.main()
