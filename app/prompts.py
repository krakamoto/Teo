import re
from typing import Any

from .notation import filter_notation_for_lesson, select_notation_for_capture

DEFAULT_THEORY_EXPANSION = "bilanciato"

THEORY_EXPANSION_LEVELS: dict[str, dict[str, str]] = {
    "fedele": {
        "label": "Fedele",
        "rule": (
            "**FEDELE ALLA NOTA E ALLE FONTI**: Rimani molto vicino alla struttura, al perimetro e alla lunghezza "
            "della nota esistente o delle fonti originali (al massimo +20–30%). Migliora chiarezza, fluidità e "
            "formattazione LaTeX, e aggiungi brevi spiegazioni o piccoli esempi concreti *solo dove mancano o un "
            "passaggio risulta oscuro*. **VIETATO** aggiungere nuove dimostrazioni, nuovi teoremi, nuove sezioni "
            "teoriche o digressioni non presenti nelle fonti/nota originale. Non riderivare concetti o dimostrazioni "
            "già svolti nelle lezioni precedenti (limita eventuali richiami a 2–3 righe con `[[wikilink]]`)."
        ),
    },
    "bilanciato": {
        "label": "Bilanciata",
        "rule": (
            "**ESPANSIONE BILANCIATA (SPIEGAZIONI ED ESEMPI)**: Sviluppa in modo chiaro il significato "
            "fisico/geometrico, esplicita i passaggi algebrici intermedi saltati nelle fonti e inserisci esempi "
            "concreti chiarificatori. Mantieni però rigorosamente il perimetro degli argomenti della nota esistente "
            "o delle fonti: **NON** introdurre lunghe dimostrazioni formali o approfondimenti estranei non presenti "
            "nelle fonti/nota (ammesse solo brevi verifiche dirette di 2–4 passaggi), e **NON** riderivare né "
            "rispiegare per esteso concetti o teoremi già svolti nelle lezioni precedenti (richiama solo il risultato "
            "necessario in 2–4 righe con `[[wikilink]]`)."
        ),
    },
    "esteso": {
        "label": "Estesa",
        "rule": (
            "**NIENTE RIASSUNTI STRIMINZITI (TRATTAZIONE ESTESA E COMPLETA)**: Sviluppa la teoria in modo ESTESO, "
            "completo e autosufficiente. Non limitarti a elenchi puntati telegrafici: spiega il significato "
            "fisico/geometrico, tutte le ipotesi, i passaggi algebrici/matematici intermedi, le dimostrazioni "
            "rigorose e le conseguenze."
        ),
    },
}


def normalize_expansion_level(level: str | None) -> str:
    """Return a valid expansion level key, defaulting safely to 'bilanciato'."""
    key = (level or "").strip().lower()
    return key if key in THEORY_EXPANSION_LEVELS else DEFAULT_THEORY_EXPANSION


QUIZ_JSON_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "title": {"type": "string"},
        "questions": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "question": {"type": "string"},
                    "options": {
                        "type": "array",
                        "items": {"type": "string"},
                        "minItems": 4,
                        "maxItems": 4,
                    },
                    "correct_index": {"type": "integer", "minimum": 0, "maximum": 3},
                    "explanation": {"type": "string"},
                    "topic": {"type": "string"},
                },
                "required": ["question", "options", "correct_index", "explanation", "topic"],
            },
        },
    },
    "required": ["title", "questions"],
}

SYLLABUS_JSON_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "lessons": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "number_prefix": {"type": "string"},
                    "title": {"type": "string"},
                    "summary": {"type": "string"},
                },
                "required": ["number_prefix", "title", "summary"],
            },
        }
    },
    "required": ["lessons"],
}


_FRONTMATTER_RE = re.compile(r"^---\s*\n.*?\n---\s*\n?", re.DOTALL)
_HEADING_RE = re.compile(r"^(#{1,4})\s+(.+?)\s*$")
_DISPLAY_MATH_RE = re.compile(r"\$\$([\s\S]*?)\$\$")
_DELTA_BLOCK_RE = re.compile(r"<teo-notation-delta>[\s\S]*?</teo-notation-delta>", re.IGNORECASE)


def _strip_frontmatter_and_deltas(content_md: str) -> str:
    text = (content_md or "").lstrip("\ufeff")
    text = _FRONTMATTER_RE.sub("", text, count=1)
    text = _DELTA_BLOCK_RE.sub("", text)
    return text.strip()


_TEO_FILE_BLOCK_RE = re.compile(r"<teo-file\b[^>]*>[\s\S]*?</teo-file>", re.IGNORECASE)
_SVG_BLOCK_RE = re.compile(r"<svg\b[^>]*>[\s\S]*?</svg>", re.IGNORECASE)
_IMG_EMBED_RE = re.compile(r"!\[\[[^\]]+\]\]|!\[[^\]]*\]\([^)]*\)")
_ACADEMIC_KW_RE = re.compile(
    r"\b(?:teorema|lemma|corollario|definizione|ipotesi|propriet[aà]|metodo|procedura|"
    r"algoritmo|esempio|esercizio|condizion[ei]|equazion[ei]|formula|riepilogo|"
    r"checkpoint|attenzione|criterio)\b",
    re.IGNORECASE,
)
_INLINE_MATH_OP_RE = re.compile(r"\$[^$\n]*[=<>≤≥\\][^$\n]*\$")


def _split_markdown_blocks(lines: list[str]) -> list[str]:
    """Group consecutive lines into paragraph/math/code blocks while keeping multi-line $$...$$ together."""
    blocks: list[str] = []
    cur: list[str] = []
    in_math = False
    in_code = False

    for line in lines:
        s = line.strip()
        if s.startswith("```"):
            in_code = not in_code
            cur.append(line)
            continue
        if in_code:
            cur.append(line)
            continue

        # Track multi-line display math fences (odd count of $$ toggles state)
        dd_count = line.count("$$")
        if dd_count % 2 == 1:
            in_math = not in_math
            cur.append(line)
            continue
        if in_math:
            cur.append(line)
            continue

        if not s:
            if cur:
                blocks.append("\n".join(cur).strip())
                cur = []
        else:
            cur.append(line)

    if cur:
        blocks.append("\n".join(cur).strip())
    return [b for b in blocks if b]


def _score_lesson_block(block: str, is_first_after_heading: bool) -> int:
    score = 0
    if "$$" in block:
        score += 5
    if _ACADEMIC_KW_RE.search(block):
        score += 3
    if _INLINE_MATH_OP_RE.search(block):
        score += 2
    first_ln = block.lstrip()
    if (
        first_ln.startswith(("- ", "* ", "> [!"))
        or re.match(r"^\d+\.\s", first_ln) is not None
    ):
        score += 1
    if is_first_after_heading:
        score += 1
    return score


def extract_high_density_lesson_excerpt(content_md: str, max_chars: int = 2600) -> str:
    """Return a high-density excerpt preserving formulas, theorems, procedures, and closing checkpoint."""
    cleaned = _strip_frontmatter_and_deltas(content_md)
    if not cleaned:
        return ""
    cleaned = _TEO_FILE_BLOCK_RE.sub("[schema]", cleaned)
    cleaned = _SVG_BLOCK_RE.sub("[schema]", cleaned)
    cleaned = _IMG_EMBED_RE.sub("", cleaned)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned).strip()
    if max_chars <= 0 or len(cleaned) <= max_chars:
        return cleaned

    # Split into sections by Markdown heading (respecting fenced code blocks)
    sections: list[tuple[str, list[str]]] = []
    cur_heading = ""
    cur_lines: list[str] = []
    in_code = False
    for line in cleaned.splitlines():
        s = line.strip()
        if s.startswith("```"):
            in_code = not in_code
            cur_lines.append(line)
            continue
        if not in_code and _HEADING_RE.match(s):
            if cur_heading or any(ln.strip() for ln in cur_lines):
                sections.append((cur_heading, cur_lines))
            cur_heading = s
            cur_lines = []
        else:
            cur_lines.append(line)
    if cur_heading or any(ln.strip() for ln in cur_lines):
        sections.append((cur_heading, cur_lines))

    if not sections:
        return cleaned[: max(0, max_chars - 3)].rstrip() + "..." if max_chars >= 4 else cleaned[:max_chars]

    # Parse blocks inside each section
    parsed_sections: list[tuple[str, list[tuple[int, int, str]]]] = []
    for heading, lines in sections:
        blocks = _split_markdown_blocks(lines)
        scored = [
            (idx, _score_lesson_block(blk, idx == 0 and bool(heading)), blk)
            for idx, blk in enumerate(blocks)
        ]
        parsed_sections.append((heading, scored))

    # Reserve tail budget (~18%, min 280 chars when max_chars >= 1000) for closing section / checkpoint
    tail_idx = len(parsed_sections) - 1 if len(parsed_sections) >= 2 else -1
    tail_budget = 0
    if tail_idx >= 0:
        tail_budget = int(round(max_chars * 0.18))
        if max_chars >= 1000:
            tail_budget = max(280, tail_budget)
        tail_budget = min(tail_budget, max_chars // 2)

    def _render_section(heading: str, scored_blocks: list[tuple[int, int, str]], budget: int) -> str:
        if budget <= 0:
            return ""
        if not heading and not scored_blocks:
            return ""
        h_cost = len(heading) + (1 if heading and scored_blocks else 0)
        if heading and len(heading) >= budget:
            return heading[: max(0, budget - 3)].rstrip() + "..." if budget >= 4 else heading[:budget]

        rem = budget - h_cost
        chosen: list[tuple[int, str]] = []
        # Pick highest-scoring blocks first (tie-break by earlier position), then restore original order
        ranked = sorted(scored_blocks, key=lambda item: (-item[1], item[0]))
        for idx, _score, blk in ranked:
            if rem <= 0:
                break
            sep = 2 if chosen else 0
            if len(blk) + sep <= rem:
                chosen.append((idx, blk))
                rem -= len(blk) + sep
            elif not chosen and rem >= 80:
                avail = rem - sep
                trunc = blk[: max(0, avail - 3)].rstrip() + "..."
                chosen.append((idx, trunc))
                rem = 0
                break
        chosen.sort(key=lambda item: item[0])
        parts: list[str] = []
        if heading:
            parts.append(heading)
        if chosen:
            parts.append("\n\n".join(b for _, b in chosen))
        return "\n".join(parts)

    # First pass: select blocks globally by section priority while reserving tail
    main_budget = max_chars - tail_budget
    rendered_map: dict[int, str] = {}
    used_main = 0

    main_indices = [i for i in range(len(parsed_sections)) if i != tail_idx]
    if tail_idx >= 0:
        t_head, t_blocks = parsed_sections[tail_idx]
        tail_text = _render_section(t_head, t_blocks, max(0, tail_budget - 2))
    else:
        tail_text = ""

    # Distribute main_budget across main sections, ensuring headings + top-scoring blocks fit
    if main_indices:
        # Compute minimum ideal budget per section and greedily fill in original order
        # giving unused space forward and preserving formulas/high-score blocks.
        sec_caps: dict[int, int] = {}
        # Guarantee each section can show at least its heading + 1 high-value block
        per_share = max(120, main_budget // len(main_indices))
        for si in main_indices:
            sec_caps[si] = per_share

        # Allocate budgets while carrying over slack
        carry = 0
        for pos_i, si in enumerate(main_indices):
            s_head, s_blocks = parsed_sections[si]
            # Reserve separator between sections
            sep = 2 if used_main > 0 else 0
            avail_total = max(0, main_budget - used_main - sep)
            if avail_total <= 0:
                break
            rem_sections = len(main_indices) - pos_i
            fair = max(120, avail_total // rem_sections)
            raw_len = len(s_head) + (1 if s_head and s_blocks else 0) + sum(len(b) + 2 for _, _, b in s_blocks)
            target_cap = min(avail_total, max(fair, min(raw_len, fair + carry)))
            rendered = _render_section(s_head, s_blocks, target_cap)
            if rendered:
                rendered_map[si] = rendered
                used_main += sep + len(rendered)
                carry = max(0, target_cap - len(rendered))
            else:
                carry += fair

    if tail_idx >= 0 and tail_text:
        sep = 2 if rendered_map else 0
        leftover = max_chars - used_main - sep
        if leftover > len(tail_text):
            t_head, t_blocks = parsed_sections[tail_idx]
            expanded_tail = _render_section(t_head, t_blocks, leftover)
            if expanded_tail:
                tail_text = expanded_tail
        if sep + len(tail_text) <= max_chars - used_main:
            rendered_map[tail_idx] = tail_text

    out_parts = [rendered_map[i] for i in sorted(rendered_map.keys()) if rendered_map[i]]
    out = "\n\n".join(out_parts).strip()
    if len(out) > max_chars:
        out = out[: max(0, max_chars - 3)].rstrip() + "..."
    return out


def extract_lesson_outline(content_md: str, max_chars: int = 1600) -> str:
    """Extract a compact deterministic outline (headings + closing checkpoint) from lesson Markdown."""
    body = _strip_frontmatter_and_deltas(content_md)
    if not body:
        return ""

    headings: list[tuple[int, str]] = []
    in_code = False
    for raw in body.splitlines():
        s = raw.strip()
        if s.startswith("```"):
            in_code = not in_code
            continue
        if in_code:
            continue
        m = _HEADING_RE.match(s)
        if m:
            headings.append((len(m.group(1)), m.group(2).strip()))

    if len(headings) > 1 and headings[0][0] == 1 and any(lvl >= 2 for lvl, _ in headings[1:]):
        headings = headings[1:]

    last_formula = ""
    for m in _DISPLAY_MATH_RE.finditer(body):
        eq = re.sub(r"\s+", " ", m.group(1)).strip()
        if eq and len(eq) <= 260:
            last_formula = f"$${eq}$$"

    closing_lines: list[str] = []
    in_code = False
    for raw in body.splitlines():
        s = raw.strip()
        if s.startswith("```"):
            in_code = not in_code
            continue
        if in_code or not s:
            continue
        if s == "---" or s.startswith("#") or s.startswith("![[") or s.startswith("!["):
            continue
        if s in ("$$", r"\[", r"\]"):
            continue
        cleaned = s.lstrip("> ").strip()
        if cleaned.startswith("[!") and "]" in cleaned:
            cleaned = cleaned.split("]", 1)[1].strip()
        if cleaned:
            closing_lines.append(cleaned)

    closing_text = ""
    if closing_lines:
        tail = " ".join(closing_lines[-2:])
        tail = re.sub(r"\s+", " ", tail).strip()
        if len(tail) > 320:
            tail = tail[:317].rstrip() + "..."
        closing_text = tail

    parts: list[str] = []
    if headings:
        parts.append("Sezioni:")
        for lvl, title in headings:
            indent = "  " * max(0, lvl - 2)
            parts.append(f"{indent}- {'#' * lvl} {title}")
    if last_formula or closing_text:
        checkpoint_bits: list[str] = []
        if closing_text:
            checkpoint_bits.append(closing_text)
        if last_formula and last_formula not in closing_text:
            checkpoint_bits.append(f"Formula finale: {last_formula}")
        parts.append("Punto di arrivo: " + " | ".join(checkpoint_bits))

    if not parts:
        snippet = re.sub(r"\s+", " ", body).strip()
        if len(snippet) > max_chars:
            return snippet[: max(0, max_chars - 3)].rstrip() + "..."
        return snippet

    out_lines: list[str] = []
    used = 0
    for idx, line in enumerate(parts):
        add_len = len(line) + (1 if out_lines else 0)
        has_more = idx < len(parts) - 1
        reserve = 4 if has_more else 0
        if used + add_len + reserve > max_chars:
            if not out_lines:
                return line[: max(0, max_chars - 3)].rstrip() + "..."
            out_lines.append("...")
            break
        out_lines.append(line)
        used += add_len
    return "\n".join(out_lines)


def _format_recent_prior_outlines(
    recent_prior: list[dict[str, Any]] | None,
    max_total_chars: int = 2400,
) -> str:
    if not recent_prior:
        return ""
    non_empty = [item for item in recent_prior if (item.get("content_md") or "").strip()]
    if not non_empty:
        return ""

    selected = non_empty[-2:]
    budgets = [min(1600, max_total_chars)] if len(selected) == 1 else [
        min(800, max_total_chars // 3),
        min(1600, max_total_chars - min(800, max_total_chars // 3)),
    ]

    blocks: list[str] = []
    for item, cap in zip(selected, budgets):
        outline = extract_lesson_outline(item.get("content_md") or "", max_chars=max(300, cap - 80))
        if not outline:
            continue
        stem = (item.get("obsidian_stem") or "").strip()
        if stem:
            hdr = f"#### [[{stem}]]"
        else:
            pref = f"{item['number_prefix']} " if item.get("number_prefix") else ""
            hdr = f"#### {pref}{item.get('title', '')}".strip()
        blocks.append(f"{hdr}\n{outline}")

    if not blocks:
        return ""
    return (
        "\n### CONTENUTO GIÀ SVOLTO NELLE ULTIME LEZIONI PRECEDENTI (NON RIPETERE)\n"
        "Gli scheletri seguenti mostrano esattamente ciò che è già stato trattato nelle lezioni immediatamente "
        "precedenti. Considera questi risultati acquisiti: usa al più un richiamo sintetico di 2–4 righe con "
        "`[[wikilink]]`, SENZA riderivare passaggi né duplicare sezioni, esempi o figure già presenti.\n"
        + "\n\n".join(blocks)
        + "\n"
    )


def _format_upcoming_lessons(upcoming_lessons: list[dict[str, Any]] | None) -> str:
    if not upcoming_lessons:
        return ""
    lines: list[str] = []
    for item in upcoming_lessons:
        pref = f"{item['number_prefix']} " if item.get("number_prefix") else ""
        title = (item.get("title") or "").strip()
        if title:
            lines.append(f"- {pref}{title}")
    if not lines:
        return ""
    return (
        "\n### CONFINE SUPERIORE — PROSSIME LEZIONI DEL CORSO (NON SVILUPPARE QUI)\n"
        "Gli argomenti seguenti saranno trattati nelle lezioni immediatamente successive:\n"
        + "\n".join(lines)
        + "\nNON dimostrare, sviluppare o assorbire questi argomenti nella nota corrente; fermati prima di questo "
        "confine (se utile motivare il collegamento, usa al massimo un breve callout `> [!info] Anticipazione:` di 1–2 righe).\n"
    )


def _format_prior_lessons(prior_lessons: list[dict[str, Any]]) -> str:
    if not prior_lessons:
        return "Nessuna lezione precedente: questa è la prima lezione del corso, parti dai fondamentali."
    lines = []
    for item in prior_lessons:
        stem = (item.get("obsidian_stem") or "").strip()
        if stem:
            lines.append(f"- [[{stem}]] (stato: {item.get('status', 'da_fare')})")
        else:
            prefix = f"{item['number_prefix']} " if item.get("number_prefix") else ""
            lines.append(f"- {prefix}{item['title']} (stato: {item.get('status', 'da_fare')})")
    return "\n".join(lines)


def _format_notation_block(course_notation: str) -> str:
    if not (course_notation or "").strip():
        return ""
    return (
        "\n### NOTAZIONE UFFICIALE DEL CORSO (DA RISPETTARE RIGOROSAMENTE)\n"
        "Usa esattamente i simboli e le convenzioni tipografiche LaTeX indicati qui sotto. "
        "Non cambiare simboli già definiti.\n"
        f"{course_notation.strip()}\n"
    )


def build_theory_prompt(
    course_name: str,
    lesson_title: str,
    lesson_number: str,
    prior_lessons: list[dict[str, Any]],
    sources_text: str,
    existing_md: str,
    user_instructions: str,
    mode: str = "generate",
    course_notation: str = "",
    expansion_level: str = DEFAULT_THEORY_EXPANSION,
    missing_svgs: list[str] | None = None,
    recent_prior_outlines: list[dict[str, Any]] | None = None,
    upcoming_lessons: list[dict[str, Any]] | None = None,
) -> str:
    prior_block = _format_prior_lessons(prior_lessons)
    notation_block = _format_notation_block(course_notation)
    recent_prior_block = _format_recent_prior_outlines(recent_prior_outlines)
    upcoming_block = _format_upcoming_lessons(upcoming_lessons)
    norm_expansion = normalize_expansion_level(expansion_level)
    expansion_rule = THEORY_EXPANSION_LEVELS[norm_expansion]["rule"]
    prefix_label = f"{lesson_number} " if lesson_number else ""

    existing_block = ""
    if existing_md.strip():
        existing_block = (
            "\n### CONTENUTO ATTUALE DELLA NOTA (da aggiornare/migliorare, NON duplicare file)\n"
            f"```markdown\n{existing_md[:24000]}\n```\n"
        )

    missing_svg_block = ""
    if missing_svgs:
        missing_list = ", ".join(f"`{name}`" for name in missing_svgs)
        missing_svg_block = (
            "\n### FIGURE SVG ATTUALMENTE MANCANTI NEL VAULT\n"
            f"Nella nota attuale compaiono link a file `.svg` non presenti in `Allegati/`: {missing_list}.\n"
            "Se mantieni questi riferimenti nella nota, DEVI rigenerare ciascun file mancante emettendo il "
            "corrispondente blocco `<teo-file name=\"...\">...</teo-file>` con codice SVG valido.\n"
        )

    extra_block = f"\n### ISTRUZIONI SPECIFICHE DELLO STUDENTE\n{user_instructions.strip()}\n" if user_instructions.strip() else ""

    mode_desc = (
        "Migliora, espandi e chiarisci la nota esistente mantenendo i contenuti validi e la sezione "
        "`## Chiarimenti e punti critici` se già presente."
        if mode == "improve" and existing_md.strip()
        else "Scrivi o rigenera la nota completa di teoria per questa lezione."
    )

    if sources_text.strip():
        authorized_sources_body = sources_text
    elif existing_md.strip():
        authorized_sources_body = (
            "(Nessuna fonte esterna allegata: usa il CONTENUTO ATTUALE DELLA NOTA qui sotto come fonte e perimetro "
            "vincolante; migliora chiarezza, passaggi intermedi ed esempi SENZA sforare negli argomenti già svolti "
            "nelle lezioni precedenti o riservati alle lezioni successive.)"
        )
    else:
        authorized_sources_body = (
            "(Nessuna fonte esterna allegata: sviluppa rigorosamente l'argomento indicato nel titolo rispettando "
            "i prerequisiti sopra e fermandoti prima degli argomenti delle lezioni successive.)"
        )

    return f"""Sei un docente universitario di Ingegneria Spaziale paziente, rigoroso e didattico.
Corso: {course_name}
Lezione corrente: {prefix_label}{lesson_title}
Compito: {mode_desc}

### REGOLE PEDAGOGICHE INDEROGABILI
1. {expansion_rule}
2. **ORDINE CRONOLOGICO, PREREQUISITI STRETTI E ANTI-RIDONDANZA**:
   Le UNICI lezioni già affrontate dallo studente finora sono queste:
{prior_block}

   NON dare MAI per scontati concetti, definizioni, teoremi o oggetti matematici/fisici appartenenti a lezioni future che non compaiono nell'elenco sopra o nelle fonti di questa lezione.
   Allo stesso modo, NON rispiegare né riderivare per esteso concetti, formule o esempi già svolti nelle lezioni precedenti: richiama il risultato necessario in 2–4 righe con `[[wikilink]]`.
3. **ANTICIPAZIONI ESPLICITE**: Se ha senso collegare l'argomento corrente a un'applicazione futura per motivare lo studio (es. citare il tensore degli sforzi mentre si spiegano le basi di algebra lineare), NON usarlo nei passaggi formali e inseriscilo solo come breve callout Obsidian:
   > [!info] Anticipazione: <nome concetto>
   > <spiegazione intuitiva di 1-2 righe su cos'è e perché servirà più avanti>
4. **FORMATTAZIONE OBSIDIAN**:
   - Restituisci SOLO il corpo Markdown della nota (SENZA frontmatter YAML `---`, perché lo gestisce l'app).
   - Inizia con `# {lesson_title}` e organizza in sezioni chiare (`## ...`).
   - Usa LaTeX standard (`$...$` inline e `$$...$$` in blocco su riga separata).
   - **Tabelle Markdown/Obsidian**: dentro le celle di una tabella NON usare MAI la barra verticale nuda `|` né `\\|` dentro `$...$` (il parser Markdown/Obsidian la interpreta come separatore di colonna e rompe la tabella). Per moduli, norme o barre verticali dentro le tabelle usa sempre `\\lvert ... \\rvert`, `\\lVert ... \\rVert`, `\\vert` o `\\Vert` (es. `$\\lvert\\boldsymbol{{\\tau}}^t\\rvert$`, `$\\lVert\\nabla w\\rVert$`), e per gli alias nei wikilink dentro tabella usa `[[nome\\|alias]]`.
   - Se inserisci `[[wikilink]]` a lezioni precedenti, usa ESATTAMENTE il nome file indicato tra `[[...]]` nell'elenco dei prerequisiti (con eventuale alias dopo `|`, es. `[[nome esatto|testo]]`), senza inventare varianti o usare `:` nel target.
   - Se nella nota esistente è presente la sezione `## Chiarimenti e punti critici` o link `![[...]]` ad allegati già esistenti, PRESERVALI fedelmente.
   - **GRAFICI, FIGURE E ALLEGATI NEL VAULT**:
     - NON usare MAI blocchi ```` ```tikz ```` o `\begin{{tikzpicture}}` (non vengono compilati in Obsidian/Teo).
     - **NON scrivere MAI `![[fig-...svg]]` direttamente nel testo per una figura nuova o inesistente**: Obsidian mostrerebbe un allegato rotto! Ogni figura SVG nuova o mancante DEVE essere emessa nel punto esatto del testo come blocco completo:
       `<teo-file name="fig-nome-descrittivo.svg">`
       `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 460 280" width="460" height="280">...</svg>`
       `</teo-file>`
     - Per gli SVG usa sempre `xmlns="http://www.w3.org/2000/svg"`, XML rigorosamente valido (`&amp;` al posto di `&`, evita `<` e `>` nudi dentro `<text>`), sfondo bianco arrotondato (`<rect x="2" y="2" width="..." height="..." rx="10" fill="#ffffff" stroke="#e2e8f0" stroke-width="1.5"/>`), frecce definite con `<marker>`, colori ad alto contrasto (`#2563eb`, `#dc2626`, `#0d9488`, `#ea580c`, `#0f172a`) e testo ben spaziato senza sovrapposizioni.
     - NON racchiudere `<teo-file>...</teo-file>` dentro blocchi di codice Markdown (```` ``` ````).
     - Puoi anche creare altri allegati utili (`.csv`, `.txt`, `.json`, `.html`) con `<teo-file name="nome.ext">...</teo-file>`. Teo salverà automaticamente il file in `Allegati/` e sostituirà il blocco con `![[nome.svg]]` (o `[[nome.ext]]`).
   - Se sono presenti fonti qui sotto, attieniti fedelmente al loro contenuto e al loro ordine.
5. **AGGIORNAMENTO INCREMENTALE DELLA NOTAZIONE DEL CORSO**:
   - Se nella lezione corrente compaiono **nuovi simboli** o **nuove convenzioni tipografiche** non ancora presenti nella notazione ufficiale sopra, aggiungi **in fondo alla risposta** (dopo tutta la nota) questo blocco opzionale:
     ```
     <teo-notation-delta>
     | `$simbolo$` | significato sintetico | eventuale nota o convenzione |
     </teo-notation-delta>
     ```
   - Puoi inserire anche brevi regole generali (`- ...`) dentro `<teo-notation-delta>` solo se la notazione ufficiale è vuota o manca una regola tipografica essenziale.
   - NON ripetere simboli già presenti nella notazione ufficiale e NON includere simboli di lezioni future. Se non ci sono novità, NON emettere `<teo-notation-delta>`.
{notation_block}{recent_prior_block}{upcoming_block}
### FONTI AUTORIZZATE PER QUESTA LEZIONE
{authorized_sources_body}
{existing_block}{missing_svg_block}{extra_block}"""


_NOTATION_AUDIT_RE = re.compile(
    r"\b("
    r"notazion\w*|simbol\w*|dissonanz\w*|incoerenz\w*|coerenz\w*|"
    r"calligraf\w*|confus\w*|uniform\w*|rinomin\w*|sostitu\w*|notazione\.md"
    r")\b",
    re.IGNORECASE,
)


def is_notation_audit_request(message: str, chat_history: list[dict[str, Any]] | None = None) -> bool:
    """Detect whether the user is asking the Tutor AI to audit or fix notation discrepancies."""
    text = (message or "").strip()
    if not text:
        return False
    if _NOTATION_AUDIT_RE.search(text):
        return True
    # Also activate on short follow-ups ("risolvi", "correggi", "applica") when previous turn discussed notation
    if re.search(r"\b(risolv\w*|corregg\w*|sistem\w*|aggiorn\w*)\b", text, re.IGNORECASE):
        for msg in (chat_history or [])[-4:]:
            if _NOTATION_AUDIT_RE.search(msg.get("content") or ""):
                return True
    return False


def _format_recent_prior_excerpts(recent_prior_lessons: list[dict[str, Any]] | None) -> str:
    """Format compact excerpts of the most recent prior lessons for notation cross-checking."""
    if not recent_prior_lessons:
        return ""
    blocks: list[str] = []
    for item in recent_prior_lessons[-3:]:
        pref = (item.get("number_prefix") or "").strip()
        title = (item.get("title") or "").strip()
        label = f"{pref} {title}".strip() or "Lezione precedente"
        body = _strip_frontmatter_and_deltas(item.get("content_md") or "").strip()
        if not body:
            continue
        blocks.append(f"#### {label}\n{body[:3800]}")
    if not blocks:
        return ""
    return (
        "\n### ESTRATTI DELLE LEZIONI PRECEDENTI RECENTI (riferimento per coerenza notazione)\n"
        + "\n\n".join(blocks)
        + "\n"
    )


def build_chat_prompt(
    course_name: str,
    lesson_title: str,
    prior_lessons: list[dict[str, Any]],
    lesson_md: str,
    sources_text: str,
    chat_history: list[dict[str, Any]],
    user_message: str,
    course_notation: str = "",
    recent_prior_lessons: list[dict[str, Any]] | None = None,
    notation_audit_mode: bool = False,
) -> str:
    prior_block = _format_prior_lessons(prior_lessons)
    notation_block = _format_notation_block(course_notation)
    recent_prior_block = _format_recent_prior_excerpts(recent_prior_lessons) if notation_audit_mode else ""
    history_lines = []
    for msg in chat_history[-12:]:
        role_lbl = "Studente" if msg["role"] == "user" else "Docente"
        history_lines.append(f"{role_lbl}: {msg['content']}")
    history_block = "\n\n".join(history_lines) if history_lines else "(inizio conversazione)"

    symbol_fix_instructions = ""
    if notation_audit_mode:
        symbol_fix_instructions = """
### CONTROLLO E CORREZIONE NOTAZIONE (PROTOCOLLO CON CONFERMA UTENTE)
Lo studente ti sta chiedendo di verificare o risolvere dissonanze di notazione rispetto a `_notazione.md` e alle lezioni precedenti:
1. Confronta con attenzione i simboli nella **nota della lezione corrente** con la **notazione ufficiale del corso** (`_notazione.md`) e con gli **estratti delle lezioni precedenti recenti**.
2. Elenca in modo chiaro e verificabile **ogni errore o dissonanza trovata**: indica esattamente quale simbolo errato compare, quale simbolo corretto è usato nelle lezioni precedenti / `_notazione.md`, e includi anche eventuali componenti o varianti correlate (es. `r_1^t` → `\\eta_1^t`, `r_2^t` → `\\eta_2^t`) facendo attenzione a NON confonderli con simboli legittimi diversi (es. raggi `r_i, r_e`).
3. NON dire che hai già modificato i file: Teo mostrerà allo studente una card di conferma con anteprima delle righe prima di scrivere su Obsidian.
4. Se hai trovato almeno una sostituzione reale e presente nella nota, aggiungi **in fondo alla risposta** (dopo la spiegazione) un solo blocco JSON valido racchiuso esattamente nei tag `<teo-symbol-fix>` e `</teo-symbol-fix>`:
<teo-symbol-fix>
{
  "scope": "lesson",
  "include_notation": true,
  "summary": "Breve titolo della correzione proposta",
  "replacements": [
    {"old": "\\\\mathbf{r}^t", "new": "\\\\boldsymbol{\\\\eta}^t", "reason": "Spiegazione breve del perché era errato e qual è il riferimento"}
  ]
}
</teo-symbol-fix>
   - `scope`: usa `"lesson"` se la richiesta riguarda la lezione corrente, `"in_corso"` se lo studente chiede di controllare/sistemare le lezioni in corso, `"all"` se chiede tutto il corso.
   - `old` deve essere la stringa LaTeX **esatta** presente nella nota (non inventare varianti assenti). Nel JSON ricorda di fare l'escape dei backslash (`\\\\`).
   - Se NON ci sono dissonanze reali, dillo chiaramente e NON emettere il tag `<teo-symbol-fix>`.
"""

    return f"""Sei il tutor personale dello studente di Ingegneria Spaziale per la lezione corrente.
Corso: {course_name}
Lezione corrente: {lesson_title}

### VINCOLI DIDATTICI
- Rispondi in italiano in modo chiaro, esteso e mai sbrigativo, usando LaTeX (`$...$` e `$$...$$`) per le formule.
- Rispetta rigorosamente l'ordine cronologico del corso. Lezioni già fatte finora:
{prior_block}
- Non dare per scontato alcun concetto di lezioni future non ancora spiegate. Se fai un cenno al futuro, segnalalo esplicitamente come **Anticipazione** e definiscilo in 1-2 righe.
- Quando lo studente mostra di non aver capito un passaggio, individua la radice del dubbio e spiegala con un esempio concreto o un'analogia geometrica/fisica.
{notation_block}{recent_prior_block}{symbol_fix_instructions}
### NOTA DELLA LEZIONE CORRENTE
{lesson_md[:24000] if lesson_md.strip() else "(Nota ancora vuota)"}

### ESTRATTI DALLE FONTI DI QUESTA LEZIONE
{sources_text[:28000] if sources_text.strip() else "(Nessuna fonte allegata)"}

### CRONOLOGIA CHAT RECENTE
{history_block}

### DOMANDA DELLO STUDENTE
{user_message}"""


def build_integrate_doubts_prompt(
    course_name: str,
    lesson_title: str,
    lesson_md: str,
    doubts: list[dict[str, Any]],
    chat_history: list[dict[str, Any]],
    course_notation: str = "",
) -> str:
    notation_block = _format_notation_block(course_notation)
    doubt_lines = []
    for d in doubts:
        doubt_lines.append(f"- [{d.get('source', 'chat')}] **{d['topic']}**: {d['detail']}")
    doubts_block = "\n".join(doubt_lines) if doubt_lines else "(Nessun dubbio esplicito in elenco; analizza la chat qui sotto.)"

    chat_lines = []
    for msg in chat_history[-20:]:
        role_lbl = "Studente" if msg["role"] == "user" else "Docente"
        mark = " [SEGNATO COME DIFFICOLTÀ]" if msg.get("is_doubt") else ""
        chat_lines.append(f"{role_lbl}{mark}: {msg['content']}")
    chat_block = "\n\n".join(chat_lines) if chat_lines else "(Nessun messaggio chat)"

    return f"""Devi aggiornare la nota Obsidian della lezione integrando i chiarimenti sui punti in cui lo studente ha avuto difficoltà, in modo che rileggendo la nota questi concetti risultino cristallini.

Corso: {course_name}
Lezione: {lesson_title}

### REGOLE DI AGGIORNAMENTO IN-PLACE
1. Mantieni INTATTA tutta la teoria, le formule e eventuali immagini `![[...]]` già presenti nella nota attuale (non cancellare né accorciare spiegazioni esistenti).
2. Aggiungi o aggiorna alla fine della nota (prima di eventuali appendici) una sezione intitolata esattamente:
   `## Chiarimenti e punti critici`
3. Dentro `## Chiarimenti e punti critici`, per ogni difficoltà emersa dalla chat o dai quiz, crea un blocco strutturato e ben spiegato usando i callout Obsidian:
   > [!question] Dubbio: <titolo chiaro del punto critico>
   > <spiegazione breve di dove nasce la confusione o l'errore comune>

   > [!tip] Chiarimento passo-passo
   > <spiegazione estesa, intuitiva e rigorosa con formule LaTeX che risolve definitivamente il dubbio>
4. Se esisteva già una sezione `## Chiarimenti e punti critici`, UNISCI i nuovi chiarimenti a quelli già presenti senza perderli ed evitando duplicati.
5. Se un chiarimento beneficia di un diagramma o grafico esplicativo, NON usare ```` ```tikz ```` e **NON scrivere MAI `![[fig-...svg]]` senza codice**: genera sempre il file SVG completo tramite `<teo-file name="fig-chiarimento-breve.svg"><svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 460 280" width="460" height="280">...</svg></teo-file>` (sfondo bianco `#ffffff`, XML valido con `&amp;` al posto di `&`, frecce `<marker>` e label ad alto contrasto, non racchiuso in blocchi di codice ```` ``` ````); Teo lo salverà automaticamente in `Allegati/` collegandolo con `![[...]]`.
6. Restituisci SOLO il corpo Markdown completo e aggiornato della nota (SENZA frontmatter YAML `---`).
7. Se inserisci `[[wikilink]]` ad altre note del corso, usa ESATTAMENTE i nomi file canonici già presenti nella nota o nell'elenco dei prerequisiti senza inventare varianti o usare `:` nel target.
{notation_block}
### NOTA ATTUALE
```markdown
{lesson_md[:32000] if lesson_md.strip() else f"# {lesson_title}"}
```

### DIFFICOLTÀ E ERRORI REGISTRATI
{doubts_block}

### ESTRATTO CHAT DELLA LEZIONE
{chat_block[:24000]}"""


def build_missing_svgs_prompt(
    course_name: str,
    lesson_title: str,
    lesson_md: str,
    missing_svgs: list[str],
    course_notation: str = "",
) -> str:
    notation_block = _format_notation_block(course_notation)
    files_list = "\n".join(f"- `{name}`" for name in missing_svgs)

    return f"""Nella nota della lezione seguente sono presenti riferimenti `![[...]]` a file `.svg` mancanti nella cartella `Allegati/` del vault Obsidian.
Corso: {course_name}
Lezione: {lesson_title}

### FILE SVG DA GENERARE (NOMI ESATTI)
{files_list}

### ISTRUZIONI RIGOROSE
1. Genera **ESCLUSIVAMENTE** i blocchi `<teo-file name="NOME_ESATTO.svg">...</teo-file>` per ciascuno dei file elencati sopra, senza alcun testo introduttivo, commento o spiegazione fuori dai tag `<teo-file>`.
2. Ogni blocco deve contenere un `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 540 320" width="540" height="320">...</svg>` completo, didattico, geometricamente coerente con il contesto della nota attorno al relativo `![[...]]` e con la notazione del corso.
3. Usa sfondo bianco arrotondato (`<rect x="2" y="2" width="536" height="316" rx="10" fill="#ffffff" stroke="#e2e8f0" stroke-width="1.5"/>`), frecce definite con `<marker>`, colori ad alto contrasto (`#0f172a`, `#2563eb`, `#dc2626`, `#0d9488`, `#ea580c`, `#64748b`) e testo ben spaziato senza sovrapposizioni.
4. Produci XML rigorosamente valido (`&amp;` invece di `&`, evita `<` e `>` nudi dentro `<text>`). NON racchiudere i tag `<teo-file>` in blocchi di codice Markdown ```` ``` ````.
{notation_block}
### CONTESTO DELLA NOTA
```markdown
{lesson_md[:28000]}
```"""


def build_quiz_prompt(
    course_name: str,
    lesson_title: str,
    prior_lessons: list[dict[str, Any]],
    lesson_md: str,
    sources_text: str,
    num_questions: int = 5,
    include_prior: bool = False,
    course_notation: str = "",
) -> str:
    prior_block = _format_prior_lessons(prior_lessons)
    notation_block = _format_notation_block(course_notation)
    scope_rule = (
        "Puoi includere anche richiami alle lezioni precedenti elencate sopra, oltre alla lezione corrente."
        if include_prior
        else "Concentrati ESCLUSIVAMENTE sugli argomenti della lezione corrente (usando le lezioni precedenti solo come linguaggio di base)."
    )

    return f"""Genera un quiz universitario a risposta multipla in italiano per verificare la comprensione profonda (non solo mnemonica) della lezione.
Corso: {course_name}
Lezione corrente: {lesson_title}
Numero esatto di domande: {num_questions}

### REGOLE RIGOROSE
1. {scope_rule}
2. Lezioni precedenti già svolte:
{prior_block}
   VIETATO inserire domande o opzioni che richiedano concetti di lezioni future non ancora spiegate.
3. Ogni domanda deve avere esattamente 4 opzioni plausibili (`options`), un `correct_index` (0..3), un campo `topic` sintetico (2-5 parole) e una `explanation` didattica dettagliata che spieghi perché la risposta corretta è giusta e perché le altre sono sbagliate.
4. Usa LaTeX (`$...$`) dentro testi e spiegazioni quando ci sono formule o simboli matematici.
{notation_block}
### CONTENUTO DELLA LEZIONE CORRENTE
{lesson_md[:26000] if lesson_md.strip() else "(Nota lezione non ancora scritta: usa le fonti qui sotto)"}

### FONTI DELLA LEZIONE CORRENTE
{sources_text[:26000] if sources_text.strip() else "(Nessuna fonte aggiuntiva)"}"""


def build_quiz_followup_prompt(
    course_name: str,
    lesson_title: str,
    prior_lessons: list[dict[str, Any]],
    lesson_md: str,
    quiz_title: str,
    questions: list[dict[str, Any]],
    user_answers: list[int],
    user_question: str,
    focus_index: int | None = None,
    course_notation: str = "",
) -> str:
    prior_block = _format_prior_lessons(prior_lessons)
    notation_block = _format_notation_block(course_notation)
    quiz_lines: list[str] = []
    for idx, q in enumerate(questions):
        chosen = user_answers[idx] if idx < len(user_answers) else -1
        correct = int(q["correct_index"])
        status_tag = "CORRETTA" if chosen == correct else "SBAGLIATA"
        options = q.get("options") or []
        chosen_txt = options[chosen] if 0 <= chosen < len(options) else "Nessuna"
        correct_txt = options[correct] if 0 <= correct < len(options) else ""
        opts_formatted = "\n".join(f"  {i + 1}) {opt}" for i, opt in enumerate(options))
        quiz_lines.append(
            f"Domanda {idx + 1} [{status_tag}] (Argomento: {q.get('topic', '')}):\n"
            f"{q.get('question', '')}\n"
            f"{opts_formatted}\n"
            f"- Risposta scelta dallo studente: {chosen + 1}) {chosen_txt}\n"
            f"- Risposta corretta: {correct + 1}) {correct_txt}\n"
            f"- Spiegazione sintetica del quiz: {q.get('explanation', '')}"
        )

    focus_note = (
        f"Concentrati in particolare sulla Domanda {focus_index + 1}, spiegando passo-passo la soluzione."
        if focus_index is not None and 0 <= focus_index < len(questions)
        else "Rispondi riferendoti alle domande e alle risposte effettivamente date dallo studente nel quiz qui sotto."
    )

    return f"""Sei il tutor universitario dello studente di Ingegneria Spaziale. Lo studente ha appena completato un quiz e chiede chiarimenti sulle domande e sulle risposte (in particolare quelle sbagliate).
Corso: {course_name}
Lezione corrente: {lesson_title}
Quiz: {quiz_title}

### REGOLE DIDATTICHE
1. {focus_note}
2. Spiega in modo esteso, chiaro e passo-passo: mostra i passaggi matematici/fisici in LaTeX (`$...$` e `$$...$$`), chiarisci **perché la risposta scelta dallo studente è errata** (quale trappola concettuale o errore di segno/ipotesi contiene) e **come si ricava la risposta corretta**.
3. Rispetta rigorosamente l'ordine cronologico del corso. Lezioni già note:
{prior_block}
   Non dare per scontato alcun concetto di lezioni future non ancora spiegate.
{notation_block}
### CONTENUTO DELLA LEZIONE DI RIFERIMENTO
{lesson_md[:20000] if lesson_md.strip() else "(Nota della lezione non ancora generata)"}

### RIEPILOGO COMPLETO DEL QUIZ COMPLETATO
{chr(10).join(quiz_lines)}

### RICHIESTA DELLO STUDENTE
{user_question}"""


def build_syllabus_prompt(course_name: str, source_text: str) -> str:
    return f"""Analizza il materiale o il registro lezioni del corso universitario "{course_name}" e proponi una scaletta cronologica ordinata di lezioni, dalla prima all'ultima, evitando salti logici in modo che ogni lezione usi solo concetti già introdotti nelle lezioni precedenti.

Regole:
- Se il testo è un **registro lezioni** (con date, ore o elenco cronologico degli argomenti svolti a lezione), rispetta fedelmente l'ordine cronologico del registro; raggruppa eventualmente più date consecutive solo quando trattano lo stesso identico argomento continuo, oppure mantieni una lezione per ciascuna unità didattica chiara, ignorando note amministrative (es. presentazione esame, ricevimento, assenze).
- Se il testo è un indice di dispensa o programma, organizzalo in lezioni progressive autoconsistenti.

Restituisci un JSON con una lista `lessons`, ciascuna con:
- `number_prefix`: stringa a 3 cifre progressiva ("001", "002", ...)
- `title`: titolo chiaro e conciso della lezione in italiano, compatibile con i nomi file di Obsidian (NON usare mai `:` né `\\ / * ? " < > | # ^ [ ]`; usa ` - ` o una virgola al posto di `:`)
- `summary`: breve descrizione di 1-2 righe degli argomenti trattati e dei prerequisiti

### REGISTRO LEZIONI / MATERIALE DEL CORSO
{source_text[:65000]}"""


def build_notation_generate_prompt(
    course_name: str,
    course_description: str,
    existing_notation: str,
    lessons_data: list[dict[str, Any]],
    user_instructions: str = "",
) -> str:
    non_empty = [l for l in lessons_data if (l.get("content_md") or "").strip()]
    total_budget = 65000
    per_lesson_cap = max(4500, total_budget // max(1, len(non_empty)))

    lessons_blocks: list[str] = []
    remaining = total_budget
    for lesson in non_empty:
        if remaining <= 400:
            break
        prefix = lesson.get("number_prefix") or f"{int(lesson.get('position') or 0):03d}"
        title = lesson.get("title") or ""
        body = (lesson.get("content_md") or "").strip()
        snippet = body[: min(remaining, per_lesson_cap)]
        block = f"#### Lezione {prefix} — {title}\n{snippet}"
        lessons_blocks.append(block)
        remaining -= len(block)

    lessons_text = "\n\n".join(lessons_blocks) if lessons_blocks else "(Nessuna lezione già generata finora: proponi convenzioni tipografiche coerenti con il corso.)"
    existing_block = (
        f"\n### NOTAZIONE ATTUALE (da consolidare/ripulire senza perdere i simboli validi)\n{existing_notation.strip()[:12000]}\n"
        if (existing_notation or "").strip()
        else ""
    )
    extra_block = f"\n### ISTRUZIONI SPECIFICHE DELLO STUDENTE\n{user_instructions.strip()}\n" if (user_instructions or "").strip() else ""
    desc_text = course_description.strip() or "(Nessuna descrizione)"

    return f"""Sei un docente universitario rigoroso. Devi creare o consolidare la **Nota di Notazione Ufficiale** del corso "{course_name}" in italiano.
Descrizione corso: {desc_text}

### OBIETTIVO E FORMATO OBBLIGATORIO
Restituisci **SOLO** il corpo Markdown della nota (SENZA frontmatter YAML `---` e SENZA commenti fuori dalla nota), usando ESATTAMENTE questa struttura a due sezioni:

# Notazione — {course_name}

## Convenzioni tipografiche
- Elenco sintetico e chiaro di regole tipografiche LaTeX valide per tutto il corso (vettori, tensori, matrici, versori, derivate temporali/spaziali, trasposto, prodotti scalari/vettoriali/diadici, unità di misura).

## Registro simboli

| Simbolo | Significato | Note / Convenzione | Lezione |
| :--- | :--- | :--- | :--- |
| `$...$` | ... | ... | `001` |

### REGOLE RIGOROSE
1. Mantieni la nota **compatta e schematica** (solo regole pratiche e tabella dei simboli essenziali, niente discorsi lunghi).
2. Nella colonna `Lezione`, indica il prefisso a 3 cifre della prima lezione in cui il simbolo compare (es. `001`, `002`) oppure `globale` solo per notazioni generali usate fin dall'inizio.
3. NON inventare né anticipare simboli appartenenti a lezioni future non presenti negli estratti qui sotto.
4. Elimina eventuali duplicati o ambiguità presenti nella bozza attuale.
{existing_block}{extra_block}
### LEZIONI GIÀ GENERATE FINORA
{lessons_text}"""


PATCH_JSON_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "target_heading": {"type": "string"},
        "insert_mode": {
            "type": "string",
            "enum": ["end_of_section", "after_anchor", "end_of_note"],
        },
        "anchor_text": {"type": "string"},
        "patch_md": {"type": "string"},
        "summary": {"type": "string"},
    },
    "required": ["target_heading", "insert_mode", "anchor_text", "patch_md", "summary"],
}


def format_conversation_for_patch(
    messages: list[dict[str, Any]],
    *,
    max_chars: int = 16000,
) -> str:
    """Format a full multi-turn doubt conversation cleanly for patch synthesis.

    Preserves all student turns verbatim and keeps full detail on the most recent
    exchanges while compacting very long earlier tutor turns only if needed to fit
    within `max_chars`.
    """
    clean_msgs = [
        m for m in (messages or []) if (m.get("content") or "").strip()
    ]
    if not clean_msgs:
        return ""

    def _render_entries(older_assistant_cap: int | None) -> str:
        lines: list[str] = []
        n = len(clean_msgs)
        recent_start = max(0, n - 4)
        turn = 0
        for idx, m in enumerate(clean_msgs):
            role = (m.get("role") or "").strip().lower()
            content = (m.get("content") or "").strip()
            if role == "user":
                turn += 1
                label = f"[Turno {turn} · Studente]"
            else:
                label = f"[Turno {max(turn, 1)} · Tutor]"
                if (
                    older_assistant_cap is not None
                    and idx < recent_start
                    and len(content) > older_assistant_cap
                ):
                    head = content[: older_assistant_cap // 2].rstrip()
                    tail = content[-(older_assistant_cap // 2) :].lstrip()
                    content = f"{head}\n[... parte centrale omessa per brevità ...]\n{tail}"
            lines.append(f"{label}\n{content}")
        return "\n\n---\n\n".join(lines)

    full_text = _render_entries(None)
    if len(full_text) <= max_chars:
        return full_text

    for cap in (2200, 1400, 900, 500):
        compact = _render_entries(cap)
        if len(compact) <= max_chars:
            return compact
    return _render_entries(400)[-max_chars:]


def build_propose_patch_prompt(
    course_name: str,
    lesson_title: str,
    lesson_md: str,
    *,
    focus_text: str = "",
    doubts: list[dict[str, Any]] | None = None,
    chat_excerpt: str = "",
    prior_lessons: list[dict[str, Any]] | None = None,
    course_notation: str = "",
    is_full_conversation: bool = False,
    previous_patch_md: str = "",
) -> str:
    """Build prompt to generate a clear, breathable surgical Markdown/LaTeX patch for an Obsidian note."""
    prior_list = prior_lessons or []
    prior_lines = []
    for p in prior_list[-12:]:
        pref = (p.get("number_prefix") or "").strip()
        title = (p.get("title") or "").strip()
        stem = (p.get("obsidian_stem") or "").strip()
        label = f"{pref} {title}".strip()
        if stem:
            prior_lines.append(f"- [[{stem}]] ({label})")
        else:
            prior_lines.append(f"- {label}")
    prior_block = (
        "\n".join(prior_lines)
        if prior_lines
        else "(Nessuna lezione precedente — prima lezione del corso.)"
    )

    doubts_block = ""
    if doubts:
        lines = [
            f"- **{d.get('topic') or 'Punto critico'}**: {d.get('detail') or ''}".strip()
            for d in doubts
        ]
        doubts_block = "\n### PUNTI CRITICI DA CHIARIRE\n" + "\n".join(lines) + "\n"

    focus_block = (
        f"\n### CONTENUTO / ISTRUZIONE DA INTEGRARE\n{focus_text.strip()[:7000]}\n"
        if (focus_text or "").strip()
        else ""
    )
    if (chat_excerpt or "").strip():
        chat_title = (
            "INTERA CONVERSAZIONE SUL DUBBIO (analizza tutto il percorso fino al chiarimento finale)"
            if is_full_conversation
            else "ESTRATTO CHAT RECENTE"
        )
        chat_block = f"\n### {chat_title}\n{chat_excerpt.strip()[:16500]}\n"
    else:
        chat_block = ""

    prev_patch_block = (
        f"\n### BOZZA PATCH PRECEDENTE DA AFFINARE\n{previous_patch_md.strip()[:8000]}\n"
        if (previous_patch_md or "").strip()
        else ""
    )

    selected_notation = select_notation_for_capture(
        course_notation,
        max_chars=9000,
        focus_text=f"{lesson_title}\n{focus_text}\n{chat_excerpt[:3000]}\n{(lesson_md or '')[:2000]}",
    )
    notation_block = (
        f"\n### NOTAZIONE DEL CORSO (rispetta questi simboli)\n{selected_notation.strip()}\n"
        if selected_notation.strip()
        else ""
    )

    headings = [
        m.group(0).strip()
        for m in re.finditer(r"^#{1,4}\s+.+$", lesson_md or "", flags=re.MULTILINE)
    ]
    headings_block = (
        "\n".join(headings[:40]) if headings else "(Nessun heading presente nella nota.)"
    )

    note_excerpt = _strip_frontmatter_and_deltas(lesson_md)[:14000]

    conversation_synthesis_rule = (
        "\n- **Sintesi dell'intera conversazione**: lo studente ha chiarito il dubbio attraverso più domande e risposte. "
        "Parti dal **punto d'arrivo finale** raggiunto negli ultimi turni (includendo l'intuizione chiave o l'analogia "
        "che ha sbloccato il dubbio) invece di riassumere solo la prima risposta o ripetere gli equivoci intermedi.\n"
        if is_full_conversation
        else ""
    )
    refine_rule = (
        "\n- **Affinamento mirato**: rielabora la *bozza patch precedente* applicando fedelmente la richiesta di "
        "affinamento dello studente (es. più breve, più visiva, aggiunta di tabella/analogia, meno conti).\n"
        if (previous_patch_md or "").strip()
        else ""
    )

    return f"""Sei un tutor universitario rigoroso. Lo studente studia e modifica questa nota direttamente su Obsidian e vuole **inserire una patch chirurgica** (NON riscrivere la nota).

Corso: **{course_name}**
Lezione: **{lesson_title}**

### ISOLAMENTO CRONOLOGICO (OBBLIGATORIO)
Puoi citare tramite `[[wikilink]]` **solo** le seguenti lezioni precedenti (MAI lezioni future):
{prior_block}
{notation_block}{doubts_block}{focus_block}{chat_block}{prev_patch_block}
### HEADING ESISTENTI NELLA NOTA
{headings_block}

### ESTRATTO NOTA ATTUALE (da Obsidian)
{note_excerpt or "(Nota ancora vuota.)"}

### REGOLE DI STILE E CHIAREZZA PER `patch_md` (FONDAMENTALI)
Lo studente legge la nota su Obsidian durante il ripasso: la patch deve essere **ariosa, leggibile a colpo d'occhio e facile da digerire** (mai un muro di testo denso).{conversation_synthesis_rule}{refine_rule}
- **Contenitore**: usa un callout Obsidian **aperto** (`> [!tip] <Titolo sintetico>` oppure `> [!info] <Titolo sintetico>`). NON usare callout richiudibili (`+`/`-`), NON includere frontmatter YAML e NON riscrivere paragrafi già presenti nella nota.
- **Intuizione subito in apertura**: inizia con 1–2 frasi chiarissime che rispondono direttamente al dubbio prima di qualsiasi dettaglio.
- **Respiro visivo**: separa SEMPRE introduzione, elenchi, tabelle, formule display e conclusione con una riga vuota prefissata da `>` (es. una riga con solo `>`).
- **Punti brevi, niente muri di testo**: ogni punto elenco o paragrafo deve essere breve e scansionabile (**massimo 1–2 righe** per punto). Evita parentesi annidate e frasi sovraccariche.
- **Formule ben separate**: qualsiasi formula non banale (rapporti, espressioni di confronto, definizioni importanti) va su riga dedicata in blocco display (`> $$...$$`), MAI incastrata in mezzo a una frase lunga.
- **Niente conti intermedi pesanti**: evita derivazioni o integrali lunghi se non sono strettamente il cuore del dubbio; privilegia significato fisico, analogia intuitiva (se emersa in chat) e risultato finale leggibile.
- **Mini-tabelle per i confronti**: quando il chiarimento confronta due casi o grandezze (es. caso A vs caso B, $\\alpha_3'$ fissato vs $M_t$ fissato), usa una mini-tabella Markdown pulita (2–3 colonne, celle brevi) dentro il callout (`> | ... | ... |`).
- **Sicurezza tabelle Markdown/Obsidian**: dentro le celle di una tabella NON usare MAI `|` o `\\|` nudi dentro `$...$`; usa sempre `\\lvert ... \\rvert`, `\\lVert ... \\rVert`, `\\vert` o `\\Vert` (e `[[nome\\|alias]]` per i wikilink con alias).

### REGOLE DI OUTPUT (SOLO JSON conforme allo schema)
1. `patch_md`: il blocco callout Markdown/LaTeX completo e ben spaziato da aggiungere alla nota.
2. `target_heading`: copia **esattamente** uno degli heading elencati sopra in cui inserire la patch (senza `#` iniziali). Se la nota è vuota o va in fondo, lascia stringa vuota `""`.
3. `insert_mode`:
   - `"end_of_section"` (preferito): inserisce in fondo alla sezione `target_heading`.
   - `"after_anchor"`: solo se fornisci in `anchor_text` una singola riga/frase **esatta e univoca** presa dalla nota sopra.
   - `"end_of_note"`: in fondo alla nota.
4. `summary`: una singola frase breve in italiano che spiega cosa aggiunge la patch."""
