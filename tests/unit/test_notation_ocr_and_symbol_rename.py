from __future__ import annotations

import sqlite3
import tempfile
import unittest
from pathlib import Path

from app import notation, obsidian, prompts, vault_maintenance, vision_pipeline


class TestNotationSelectionAndOcrPrompts(unittest.TestCase):
    def _build_large_notation(self, num_old_rows: int = 120) -> str:
        lines = [
            "# Notazione ufficiale — scienza delle costruzioni",
            "",
            "## Convenzioni generali",
            "- Vettori in grassetto `\\mathbf{v}` o `\\boldsymbol{\\eta}`.",
            "",
            "## Tabella simboli",
            "| Simbolo | Significato | Note / convenzioni | Lezione |",
            "| --- | --- | --- | --- |",
            "| `$\\mathbf{x}$` | Vettore posizione | Globale nel corso | globale |",
        ]
        for i in range(1, num_old_rows + 1):
            lesson_tag = f"{(i // 4) + 1:03d}"
            lines.append(
                f"| `$s_{{{i}}}$` | Grandezza ausiliaria numero {i} con descrizione lunga per riempire il buffer di notazione del corso | Formula di riferimento numero {i} | {lesson_tag} |"
            )
        lines.append(
            "| `$\\boldsymbol{\\eta}^t$` | Campo vettoriale geometrico della torsione | $\\boldsymbol{\\tau}^t = \\mu \\alpha_3' \\boldsymbol{\\eta}^t$ | 041 |"
        )
        return "\n".join(lines) + "\n"

    def test_select_notation_for_capture_keeps_global_and_recent_symbols(self):
        big_md = self._build_large_notation()
        self.assertGreater(len(big_md), 12000)

        selected = notation.select_notation_for_capture(big_md, max_chars=4500)
        self.assertLessEqual(len(selected), 4500)
        self.assertIn("Vettori in grassetto", selected)
        self.assertIn("\\mathbf{x}", selected)
        self.assertIn("\\boldsymbol{\\eta}^t", selected)
        self.assertNotIn("s_{1}", selected)

    def test_capture_vision_prompt_preserves_recent_notation_and_disambiguation_rules(self):
        big_md = self._build_large_notation()
        prompt = vision_pipeline.build_capture_vision_prompt(
            course_name="scienza delle costruzioni",
            image_entries=[{"imageIndex": 0, "path": "/tmp/p1.jpg", "sourceName": "p1.jpg", "mode": "photo"}],
            digital_text_blocks=[],
            existing_titles=["041 Terzo caso di De Saint-Venant"],
            notation_md=big_md,
            requested_title="Torsione semplice",
        )
        self.assertIn("\\boldsymbol{\\eta}^t", prompt)
        self.assertIn("Disambiguazione calligrafica senza sovra-correzione", prompt)
        self.assertIn("Coerenza simboli intra-batch", prompt)
        self.assertIn("notationDelta", prompt)

    def test_propose_patch_prompt_does_not_head_truncate_recent_symbols(self):
        big_md = self._build_large_notation()
        prompt = prompts.build_propose_patch_prompt(
            course_name="scienza delle costruzioni",
            lesson_title="Torsione semplice",
            lesson_md="# Torsione semplice\n$\\boldsymbol{\\tau}^t = \\mu \\alpha_3' \\boldsymbol{\\eta}^t$",
            focus_text="Chiarire la funzione di ingobbamento",
            doubts=[],
            chat_excerpt="",
            prior_lessons=[],
            course_notation=big_md,
        )
        self.assertIn("\\boldsymbol{\\eta}^t", prompt)

    def test_merge_chunk_results_preserves_notation_delta(self):
        merged = vision_pipeline._merge_chunk_results(
            [
                {
                    "title": "Parte 1",
                    "notes": [{"title": "Nota 1", "markdown": "Testo 1"}],
                    "warnings": [],
                    "analyzedImageIndexes": [0],
                    "notationDelta": "| `$\\psi$` | Funzione di ingobbamento | $u_3 = \\psi \\alpha_3'$ |",
                },
                {
                    "title": "Parte 2",
                    "notes": [{"title": "Nota 2", "markdown": "Testo 2"}],
                    "warnings": [],
                    "analyzedImageIndexes": [1],
                    "notationDelta": "| `$J_t$` | Modulo d'inerzia torsionale | $M_t = \\mu J_t \\alpha_3'$ |",
                },
            ],
            "scienza delle costruzioni",
        )
        self.assertIn("\\psi", merged["notationDelta"])
        self.assertIn("J_t", merged["notationDelta"])


class TestRenameSymbolInCourse(unittest.TestCase):
    def _setup_course(self, tmp: Path):
        vault = tmp / "vault"
        course_dir = vault / "Uni" / "sdc"
        course_dir.mkdir(parents=True)

        n42 = course_dir / "042 Torsione.md"
        n42.write_text(
            "---\ntitle: Torsione\nstatus: in_corso\n---\n\n"
            "# Torsione\n"
            "$$\\boldsymbol{\\tau}^t = \\mu \\alpha_3' \\mathbf{r}^t$$\n"
            "Raggi $r_i < r_e$ e vettore $\\mathbf{r}^{tot}$ restano intatti.\n"
            "Componenti $\\partial_1 r_2^t - \\partial_2 r_1^t = 2$, ma $bar_1^t$ resta.\n",
            encoding="utf-8",
        )
        n45 = course_dir / "045 Sezioni sottili.md"
        n45.write_text(
            "---\ntitle: Sezioni sottili\nstatus: da_fare\n---\n\n"
            "# Sezioni sottili\n"
            "Ancora $\\mathbf{r}^t$ qui.\n",
            encoding="utf-8",
        )
        not_file = course_dir / obsidian.NOTATION_FILENAME
        not_file.write_text(
            "---\ntitle: Notazione\n---\n\n"
            "| `$\\phi$` | Prandtl | $\\mathbf{r}^t = -\\nabla^\\perp\\phi$ | 043 |\n",
            encoding="utf-8",
        )

        conn = sqlite3.connect(":memory:")
        conn.row_factory = sqlite3.Row
        conn.execute(
            "CREATE TABLE courses (id TEXT PRIMARY KEY, name TEXT, obsidian_folder TEXT, notation_md TEXT, notation_updated_at TEXT)"
        )
        conn.execute(
            "CREATE TABLE lessons (id TEXT PRIMARY KEY, course_id TEXT, number_prefix TEXT, title TEXT, status TEXT, obsidian_rel_path TEXT, content_md TEXT, updated_at TEXT)"
        )
        conn.execute(
            "INSERT INTO courses VALUES ('c1', 'SdC', 'Uni/sdc', ?, '')",
            ("| `$\\phi$` | Prandtl | $\\mathbf{r}^t = -\\nabla^\\perp\\phi$ | 043 |",),
        )
        conn.execute(
            "INSERT INTO lessons VALUES ('l42', 'c1', '042', 'Torsione', 'in_corso', 'Uni/sdc/042 Torsione.md', ?, '')",
            (n42.read_text(encoding="utf-8"),),
        )
        conn.execute(
            "INSERT INTO lessons VALUES ('l45', 'c1', '045', 'Sezioni sottili', 'da_fare', 'Uni/sdc/045 Sezioni sottili.md', ?, '')",
            (n45.read_text(encoding="utf-8"),),
        )
        conn.commit()
        return vault, course_dir, n42, n45, not_file, conn

    def test_dry_run_and_apply_with_status_filter_and_latex_boundaries(self):
        with tempfile.TemporaryDirectory() as td:
            vault, _, n42, n45, not_file, conn = self._setup_course(Path(td))
            try:
                # Dry-run on in_corso only
                dry = vault_maintenance.rename_symbol_in_course(
                    vault,
                    folder="Uni/sdc",
                    old_symbol=r"\mathbf{r}^t",
                    new_symbol=r"\boldsymbol{\eta}^t",
                    status_filter="in_corso",
                    include_notation=True,
                    dry_run=True,
                    conn=conn,
                )
                self.assertTrue(dry["dry_run"])
                self.assertEqual(dry["matched_files_count"], 2)  # 042 + _notazione.md (not 045 da_fare)
                self.assertEqual(dry["total_replacements"], 2)
                self.assertIn(r"\mathbf{r}^t", n42.read_text(encoding="utf-8"))

                # Apply on in_corso only
                applied = vault_maintenance.rename_symbol_in_course(
                    vault,
                    folder="Uni/sdc",
                    old_symbol=r"\mathbf{r}^t",
                    new_symbol=r"\boldsymbol{\eta}^t",
                    status_filter="in_corso",
                    include_notation=True,
                    dry_run=False,
                    conn=conn,
                )
                self.assertFalse(applied["dry_run"])
                self.assertEqual(applied["updated_db_lessons"], 1)
                self.assertTrue(applied["updated_db_notation"])

                n42_after = n42.read_text(encoding="utf-8")
                self.assertIn(r"\boldsymbol{\eta}^t", n42_after)
                self.assertNotIn(r"\mathbf{r}^t", n42_after)
                self.assertIn(r"\mathbf{r}^{tot}", n42_after)
                self.assertIn("r_i < r_e", n42_after)

                # da_fare lesson untouched
                self.assertIn(r"\mathbf{r}^t", n45.read_text(encoding="utf-8"))

                # _notazione.md + DB updated
                self.assertIn(r"\boldsymbol{\eta}^t", not_file.read_text(encoding="utf-8"))
                db_not = conn.execute("SELECT notation_md FROM courses WHERE id='c1'").fetchone()["notation_md"]
                self.assertIn(r"\boldsymbol{\eta}^t", db_not)

                # Component replacement r_1^t -> \eta_1^t must not touch bar_1^t
                comp = vault_maintenance.rename_symbol_in_course(
                    vault,
                    folder="Uni/sdc",
                    old_symbol="r_1^t",
                    new_symbol=r"\eta_1^t",
                    status_filter="in_corso",
                    include_notation=False,
                    dry_run=False,
                    conn=conn,
                )
                self.assertEqual(comp["total_replacements"], 1)
                n42_comp = n42.read_text(encoding="utf-8")
                self.assertIn(r"\partial_2 \eta_1^t", n42_comp)
                self.assertIn("bar_1^t", n42_comp)
            finally:
                conn.close()

    def test_chat_notation_audit_detection_prompt_and_batch_dedupe(self):
        self.assertTrue(
            prompts.is_notation_audit_request(
                "controlla la notazione, se ci sono dissonanze con lezioni precedenti o file notazione.md; risolvi"
            )
        )
        self.assertFalse(prompts.is_notation_audit_request("Spiegami il teorema di Stokes"))
        self.assertTrue(
            prompts.is_notation_audit_request(
                "ok risolvi",
                chat_history=[{"role": "user", "content": "Ci sono dissonanze nella notazione?"}],
            )
        )

        chat_prompt = prompts.build_chat_prompt(
            course_name="scienza delle costruzioni",
            lesson_title="Torsione semplice",
            prior_lessons=[{"number_prefix": "041", "title": "Terzo caso di De Saint-Venant"}],
            lesson_md="$$\\boldsymbol{\\tau}^t = \\mu \\alpha_3' \\mathbf{r}^t$$",
            sources_text="",
            chat_history=[],
            user_message="controlla la notazione e risolvi eventuali dissonanze",
            course_notation="| `$\\boldsymbol{\\eta}^t$` | Campo torsionale | ... | 041 |",
            recent_prior_lessons=[
                {
                    "number_prefix": "041",
                    "title": "Terzo caso di De Saint-Venant",
                    "content_md": "Usiamo sempre $\\boldsymbol{\\eta}^t$.",
                }
            ],
            notation_audit_mode=True,
        )
        self.assertIn("<teo-symbol-fix>", chat_prompt)
        self.assertIn("ESTRATTI DELLE LEZIONI PRECEDENTI RECENTI", chat_prompt)
        self.assertIn("Usiamo sempre $\\boldsymbol{\\eta}^t$.", chat_prompt)

        # Test batch multi-pair fix with scope='lesson' + duplicate row removal in _notazione.md
        with tempfile.TemporaryDirectory() as td:
            vault, course_dir, n42, n45, not_file, conn = self._setup_course(Path(td))
            try:
                not_file.write_text(
                    "---\ntitle: Notazione\n---\n\n"
                    "| Simbolo | Significato | Note | Lezione |\n"
                    "| --- | --- | --- | --- |\n"
                    "| `$\\mathbf{r}^t$` | Campo torsionale errato | $\\mathbf{r}^t = -\\nabla^\\perp\\phi$ | 043 |\n"
                    "| `$\\phi$` | Prandtl | $\\mathbf{r}^t = -\\nabla^\\perp\\phi$ | 043 |\n"
                    "| `$\\boldsymbol{\\eta}^t$` | Campo geometrico torsione | $\\boldsymbol{\\tau}^t = \\mu \\alpha_3' \\boldsymbol{\\eta}^t$ | 041 |\n",
                    encoding="utf-8",
                )
                res = vault_maintenance.apply_symbol_fixes_batch(
                    vault,
                    folder="Uni/sdc",
                    replacements=[
                        {"old": r"\mathbf{r}^t", "new": r"\boldsymbol{\eta}^t", "reason": "Coerenza 041"},
                        {"old": "r_1^t", "new": r"\eta_1^t", "reason": "Comp 1"},
                        {"old": "r_2^t", "new": r"\eta_2^t", "reason": "Comp 2"},
                    ],
                    scope="lesson",
                    lesson_rel_path="Uni/sdc/042 Torsione.md",
                    include_notation=True,
                    dry_run=False,
                    conn=conn,
                )
                self.assertEqual(res["updated_db_lessons"], 1)
                self.assertTrue(res["updated_db_notation"])
                self.assertEqual(res["notation_deduped_rows"], 1)
                n42_after = n42.read_text(encoding="utf-8")
                self.assertIn(r"\boldsymbol{\eta}^t", n42_after)
                self.assertIn(r"\partial_1 \eta_2^t - \partial_2 \eta_1^t", n42_after)
                self.assertIn(r"\mathbf{r}^t", n45.read_text(encoding="utf-8"))
                not_after = not_file.read_text(encoding="utf-8")
                self.assertEqual(not_after.count(r"| `$\boldsymbol{\eta}^t$` |"), 1)
                self.assertNotIn(r"\mathbf{r}^t", not_after)
            finally:
                conn.close()


if __name__ == "__main__":
    unittest.main()
