import tempfile
import unittest
from pathlib import Path

from app import obsidian


class TestMarkdownTablePipeSanitizer(unittest.TestCase):
    def test_lesson_42_row_sanitizes_all_math_pipes(self):
        raw = (
            "| Problema della torsione (funzione di Prandtl) | Analogia della membrana elastica |\n"
            "| :--- | :--- |\n"
            r"| Modulo della tensione tangenziale $|\boldsymbol{\tau}^t| = \mu|\alpha_3'|\,|\nabla\phi|$ "
            r"| Pendenza massima locale $|\nabla w|$ (moltiplicata per $\mu|\alpha_3'|\frac{2P}{\tau}$) |"
            "\n"
        )
        got = obsidian.sanitize_markdown_table_pipes(raw)
        lines = got.splitlines()
        # Every table row keeps exactly 2 data columns (3 unescaped pipes)
        for ln in lines:
            self.assertEqual(ln.count("|"), 3, f"Unexpected pipe count in: {ln}")
        self.assertIn(r"$\vert\boldsymbol{\tau}^t\vert = \mu\vert\alpha_3'\vert\,\vert\nabla\phi\vert$", lines[2])
        self.assertIn(r"$\vert\nabla w\vert$", lines[2])
        self.assertIn(r"$\mu\vert\alpha_3'\vert\frac{2P}{\tau}$", lines[2])

    def test_preserves_norm_double_bars_and_left_right(self):
        row = r"| Norma | $\|\mathbf{v}\| = \left|\frac{a}{b}\right|$ |"
        got = obsidian.sanitize_markdown_table_pipes(row)
        self.assertEqual(got.count("|"), 3)
        self.assertIn(r"\Vert\mathbf{v}\Vert", got)
        self.assertIn(r"\left\vert\frac{a}{b}\right\vert", got)

    def test_adds_space_before_ascii_letter(self):
        row = r"| Valore assoluto | $|x|$ e $|a|b$ |"
        got = obsidian.sanitize_markdown_table_pipes(row)
        self.assertIn(r"$\vert x\vert$", got)
        self.assertIn(r"$\vert a\vert b$", got)

    def test_ignores_code_blocks_inline_code_and_prose_math(self):
        text = (
            "In prosa $|x| + |y|$ rimane invariato.\n"
            "```markdown\n"
            "| A | $|x|$ |\n"
            "```\n"
            "| Riga | `|code|` e $|z|$ |\n"
        )
        got = obsidian.sanitize_markdown_table_pipes(text)
        self.assertIn("In prosa $|x| + |y|$ rimane invariato.", got)
        self.assertIn("```markdown\n| A | $|x|$ |\n```", got)
        self.assertIn(r"| Riga | `|code|` e $\vert z\vert$ |", got)

    def test_handles_table_inside_blockquote_callout(self):
        text = "> | A | B |\n> | :--- | :--- |\n> | Mod | $|\\nabla w|$ |\n"
        got = obsidian.sanitize_markdown_table_pipes(text)
        self.assertIn(r"> | Mod | $\vert\nabla w\vert$ |", got)

    def test_skips_row_with_unbalanced_math_delimiters(self):
        row = r"| A | prezzo $5 | $|x|$ |"
        self.assertEqual(obsidian.sanitize_markdown_table_pipes(row), row)

    def test_save_lesson_to_vault_sanitizes_table_pipes(self):
        with tempfile.TemporaryDirectory() as tmp:
            vault = Path(tmp)
            md = (
                "# Lezione 42\n\n"
                "| Col A | Col B |\n"
                "| :--- | :--- |\n"
                r"| Modulo | $|\nabla\phi|$ |"
                "\n"
            )
            res = obsidian.save_lesson_to_vault(
                vault_root=vault,
                course_name="Scienza delle Costruzioni",
                course_folder="Uni/SdC",
                obsidian_rel_path="",
                number_prefix="042",
                title="Torsione",
                status="in_corso",
                content_md=md,
            )
            saved = Path(res["abs_path"]).read_text(encoding="utf-8")
            self.assertIn(r"| Modulo | $\vert\nabla\phi\vert$ |", saved)
            self.assertNotIn(r"$|\nabla\phi|$", saved)


if __name__ == "__main__":
    unittest.main()
