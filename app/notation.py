import re
from typing import Any

NOTATION_FILENAME = "_notazione.md"

_DELTA_RE = re.compile(
    r"<teo-notation-delta>\s*(.*?)\s*</teo-notation-delta>",
    re.IGNORECASE | re.DOTALL,
)
_STREAMING_DELTA_TAIL_RE = re.compile(
    r"\n*<teo-notation-delta>[\s\S]*$",
    re.IGNORECASE,
)
_TABLE_SEP_RE = re.compile(r"^[\s|:-]+$")


def default_notation_template(course_name: str = "") -> str:
    """Return the canonical Markdown template for a course notation note."""
    title = f"# Notazione — {course_name.strip()}" if course_name.strip() else "# Notazione del corso"
    return (
        f"{title}\n\n"
        "## Convenzioni tipografiche\n\n"
        "## Registro simboli\n\n"
        "| Simbolo | Significato | Note / Convenzione | Lezione |\n"
        "| :--- | :--- | :--- | :--- |\n"
    )


def _normalize_symbol_key(sym: str) -> str:
    """Normalize a LaTeX/Markdown symbol for deduplication."""
    s = (sym or "").strip()
    if len(s) >= 2 and s.startswith("`") and s.endswith("`"):
        s = s[1:-1].strip()
    while len(s) >= 2 and s.startswith("$$") and s.endswith("$$"):
        s = s[2:-2].strip()
    while len(s) >= 2 and s.startswith("$") and s.endswith("$"):
        s = s[1:-1].strip()
    return re.sub(r"\s+", " ", s).strip()


def _normalize_lesson_tag(tag: str) -> str:
    """Normalize the Lezione column value ('globale' or lesson prefix)."""
    raw = (tag or "").strip().strip("`'\" ")
    raw = re.sub(r"^(?:lez(?:ione)?\.?\s*)", "", raw, flags=re.IGNORECASE).strip()
    if raw.lower() in ("", "-", "—", "globale", "global", "all", "tutte"):
        return "globale"
    return raw


def _count_unescaped_math_delimiters(text: str) -> int:
    """Count unescaped `$` / `$$` math delimiters in a table line."""
    count = 0
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch == "\\":
            i += 2
            continue
        if ch == "$":
            count += 1
            if i + 1 < n and text[i + 1] == "$":
                i += 2
            else:
                i += 1
            continue
        i += 1
    return count


def _split_table_row(line: str) -> list[str]:
    """Split a Markdown table row into cells, preserving escaped pipes and math-enclosed pipes."""
    s = line.strip()
    if s.startswith("|"):
        s = s[1:]
    if s.endswith("|") and not s.endswith(r"\|"):
        s = s[:-1]
    delim_count = _count_unescaped_math_delimiters(s)
    track_math = delim_count >= 2 and delim_count % 2 == 0
    cells: list[str] = []
    buf: list[str] = []
    in_math = False
    i = 0
    n = len(s)
    while i < n:
        ch = s[i]
        if ch == "\\":
            buf.append(ch)
            if i + 1 < n:
                buf.append(s[i + 1])
            i += 2
            continue
        if track_math and ch == "$":
            in_math = not in_math
            buf.append(ch)
            if i + 1 < n and s[i + 1] == "$":
                buf.append("$")
                i += 2
            else:
                i += 1
            continue
        if ch == "|" and not in_math:
            cells.append("".join(buf).strip())
            buf = []
            i += 1
            continue
        buf.append(ch)
        i += 1
    cells.append("".join(buf).strip())
    return cells


def _escape_cell(text: str) -> str:
    """Escape raw newlines and unescaped pipes inside a Markdown table cell."""
    cleaned = re.sub(r"\s+", " ", (text or "").strip())
    return re.sub(r"(?<!\\)\|", r"\\|", cleaned)


def parse_notation(notation_md: str) -> dict[str, Any]:
    """Parse course notation Markdown into header, conventions, symbol rows, and extra sections."""
    lines = (notation_md or "").splitlines()
    header = ""
    conventions: list[str] = []
    symbols: list[dict[str, str]] = []
    extra_sections: list[tuple[str, list[str]]] = []

    current_section: str | None = None
    extra_idx: int | None = None

    for raw_line in lines:
        stripped = raw_line.strip()
        if stripped.startswith("# ") and current_section is None and not header:
            header = stripped
            continue

        if stripped.startswith("## "):
            sec_title = stripped[3:].strip()
            low = sec_title.lower()
            if "convenzion" in low:
                current_section = "conventions"
            elif "simbol" in low or "registro" in low:
                current_section = "symbols"
            else:
                current_section = "extra"
                extra_sections.append((sec_title, []))
                extra_idx = len(extra_sections) - 1
            continue

        if current_section == "conventions":
            if stripped:
                conventions.append(stripped)
        elif current_section == "symbols":
            if not stripped.startswith("|") or _TABLE_SEP_RE.match(stripped):
                continue
            cells = _split_table_row(stripped)
            if not cells:
                continue
            first_low = cells[0].lower().strip("`* ")
            if first_low in ("simbolo", "symbol") and len(cells) >= 2 and "significato" in cells[1].lower():
                continue
            symbol = cells[0] if len(cells) > 0 else ""
            meaning = cells[1] if len(cells) > 1 else ""
            note = cells[2] if len(cells) > 2 else ""
            lesson = _normalize_lesson_tag(cells[3] if len(cells) > 3 else "globale")
            if symbol or meaning:
                symbols.append(
                    {
                        "symbol": symbol,
                        "meaning": meaning,
                        "note": note,
                        "lesson": lesson,
                    }
                )
        elif current_section == "extra" and extra_idx is not None:
            extra_sections[extra_idx][1].append(raw_line)

    return {
        "header": header,
        "conventions": conventions,
        "symbols": symbols,
        "extra_sections": extra_sections,
    }


def render_notation(parsed: dict[str, Any], course_name: str = "") -> str:
    """Serialize parsed notation sections into canonical Markdown."""
    header = parsed.get("header") or (
        f"# Notazione — {course_name.strip()}" if course_name.strip() else "# Notazione del corso"
    )
    parts: list[str] = [header, "", "## Convenzioni tipografiche"]
    conventions: list[str] = parsed.get("conventions") or []
    if conventions:
        parts.append("")
        parts.extend(conventions)

    parts.extend(["", "## Registro simboli", ""])
    parts.append("| Simbolo | Significato | Note / Convenzione | Lezione |")
    parts.append("| :--- | :--- | :--- | :--- |")
    for row in parsed.get("symbols") or []:
        parts.append(
            f"| {_escape_cell(row.get('symbol', ''))} "
            f"| {_escape_cell(row.get('meaning', ''))} "
            f"| {_escape_cell(row.get('note', ''))} "
            f"| {_escape_cell(_normalize_lesson_tag(row.get('lesson', 'globale')))} |"
        )

    for sec_title, sec_lines in parsed.get("extra_sections") or []:
        body = "\n".join(sec_lines).strip()
        if body:
            parts.extend(["", f"## {sec_title}", "", body])

    return "\n".join(parts).rstrip() + "\n"


_LATEX_TOKEN_RE = re.compile(r"\\(?:mathbf|boldsymbol|mathbb|mathcal|mathrm|widetilde|tilde|hat|bar)\{[^}]+\}|\\[A-Za-z]+")


def _symbol_matches_focus(symbol: str, focus_text: str) -> bool:
    """Return True if a symbol (or one of its specific LaTeX tokens) appears in focus_text."""
    if not focus_text:
        return False
    norm = _normalize_symbol_key(symbol)
    if len(norm) >= 2 and norm in focus_text:
        return True
    for tok in _LATEX_TOKEN_RE.findall(norm):
        if len(tok) >= 3 and tok in focus_text:
            return True
    return False


def filter_notation_for_lesson(
    notation_md: str,
    lesson_prefix: str = "",
    prior_prefixes: set[str] | None = None,
    lesson_position: int | None = None,
    max_chars: int = 9000,
    focus_text: str = "",
) -> str:
    """Filter notation for lesson N, excluding any symbols introduced in future lessons."""
    if not (notation_md or "").strip():
        return ""

    parsed = parse_notation(notation_md)
    conventions = parsed["conventions"]
    symbols = parsed["symbols"]
    extra_sections = parsed["extra_sections"]

    if not conventions and not symbols and not extra_sections:
        return ""

    allowed_strs: set[str] = {"globale"}
    allowed_ints: set[int] = set()

    def _add_tag(val: str | None) -> None:
        t = (val or "").strip()
        if not t:
            return
        allowed_strs.add(t.lower())
        if t.isdigit():
            allowed_ints.add(int(t))

    _add_tag(lesson_prefix)
    if not (lesson_prefix or "").strip() and lesson_position is not None:
        _add_tag(f"{lesson_position:03d}")
        _add_tag(str(lesson_position))
    for p in prior_prefixes or set():
        _add_tag(p)

    filtered_symbols: list[dict[str, str]] = []
    for row in symbols:
        tag = _normalize_lesson_tag(row.get("lesson", "globale"))
        if tag == "globale" or tag.lower() in allowed_strs or (tag.isdigit() and int(tag) in allowed_ints):
            filtered_symbols.append(row)

    if not conventions and not filtered_symbols and not extra_sections:
        return ""

    filtered_parsed = {
        "header": parsed["header"],
        "conventions": conventions,
        "symbols": filtered_symbols,
        "extra_sections": extra_sections,
    }
    rendered = render_notation(filtered_parsed)
    if len(rendered) <= max_chars:
        return rendered

    # Prioritize keeping global symbols, focus-referenced symbols, and most recent lessons
    focus = focus_text or ""
    ranked_indices = sorted(
        range(len(filtered_symbols)),
        key=lambda i: (
            1
            if (
                _normalize_lesson_tag(filtered_symbols[i].get("lesson", "globale")) == "globale"
                or _symbol_matches_focus(filtered_symbols[i].get("symbol", ""), focus)
            )
            else 0,
            int(t) if (t := _normalize_lesson_tag(filtered_symbols[i].get("lesson", "globale"))).isdigit() else -1,
            i,
        ),
    )

    lo, hi = 1, len(filtered_symbols)
    best_rendered = ""
    while lo <= hi:
        mid = (lo + hi) // 2
        drop_set = set(ranked_indices[:mid])
        candidate_symbols = [row for idx, row in enumerate(filtered_symbols) if idx not in drop_set]
        filtered_parsed["symbols"] = candidate_symbols
        cand = render_notation(filtered_parsed)
        if len(cand) <= max_chars:
            best_rendered = cand
            hi = mid - 1
        else:
            lo = mid + 1

    if best_rendered:
        return best_rendered
    return rendered[:max_chars].rstrip() + "\n"


def select_notation_for_capture(
    notation_md: str,
    max_chars: int = 9000,
    focus_text: str = "",
) -> str:
    """Select course notation for Vision OCR / Patch prompts without blind head-truncation.

    Preserves global conventions, extra sections, global symbols, focus-matched symbols,
    and symbols from the most recent lessons instead of slicing from the start of the file.
    """
    if not (notation_md or "").strip():
        return ""

    parsed = parse_notation(notation_md)
    conventions = parsed["conventions"]
    symbols = parsed["symbols"]
    extra_sections = parsed["extra_sections"]

    if not conventions and not symbols and not extra_sections:
        raw = notation_md.strip()
        if len(raw) <= max_chars:
            return raw + "\n"
        return raw[-max_chars:].lstrip() + "\n"

    rendered = render_notation(parsed)
    if len(rendered) <= max_chars:
        return rendered

    focus = focus_text or ""
    ranked_indices = sorted(
        range(len(symbols)),
        key=lambda i: (
            1
            if (
                _normalize_lesson_tag(symbols[i].get("lesson", "globale")) == "globale"
                or _symbol_matches_focus(symbols[i].get("symbol", ""), focus)
            )
            else 0,
            int(t) if (t := _normalize_lesson_tag(symbols[i].get("lesson", "globale"))).isdigit() else -1,
            i,
        ),
    )

    lo, hi = 1, len(symbols)
    best_rendered = ""
    while lo <= hi:
        mid = (lo + hi) // 2
        drop_set = set(ranked_indices[:mid])
        candidate_symbols = [row for idx, row in enumerate(symbols) if idx not in drop_set]
        cand_parsed = {
            "header": parsed["header"],
            "conventions": conventions,
            "symbols": candidate_symbols,
            "extra_sections": extra_sections,
        }
        cand = render_notation(cand_parsed)
        if len(cand) <= max_chars:
            best_rendered = cand
            hi = mid - 1
        else:
            lo = mid + 1

    if best_rendered:
        return best_rendered
    return rendered[:max_chars].rstrip() + "\n"


def extract_notation_delta(markdown_text: str) -> tuple[str, str]:
    """Extract and strip all <teo-notation-delta>...</teo-notation-delta> blocks from lesson Markdown."""
    if not markdown_text or "<teo-notation-delta" not in markdown_text.lower():
        return markdown_text, ""

    deltas: list[str] = []

    def _collect(match: re.Match[str]) -> str:
        inner = (match.group(1) or "").strip()
        if inner:
            deltas.append(inner)
        return ""

    cleaned = _DELTA_RE.sub(_collect, markdown_text)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned).strip()
    return cleaned, "\n".join(deltas).strip()


def merge_notation_delta(
    existing_md: str,
    delta_text: str,
    lesson_tag: str,
    course_name: str = "",
) -> tuple[str, int, int]:
    """Deterministically merge delta conventions and symbols into the course notation Markdown."""
    if not (delta_text or "").strip():
        return existing_md, 0, 0

    base_md = existing_md if (existing_md or "").strip() else default_notation_template(course_name)
    parsed = parse_notation(base_md)

    tag = _normalize_lesson_tag(lesson_tag) if (lesson_tag or "").strip() else "globale"
    existing_keys = {
        _normalize_symbol_key(r.get("symbol", ""))
        for r in parsed["symbols"]
        if _normalize_symbol_key(r.get("symbol", ""))
    }
    existing_convs = {
        re.sub(r"^[-*]\s*", "", c).strip().lower()
        for c in parsed["conventions"]
        if c.strip()
    }

    added_symbols = 0
    added_conventions = 0

    for raw_line in delta_text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if line.startswith("#"):
            continue
        if line.startswith("|"):
            if _TABLE_SEP_RE.match(line):
                continue
            cells = _split_table_row(line)
            if len(cells) < 2:
                continue
            first_low = cells[0].lower().strip("`* ")
            if first_low in ("simbolo", "symbol") and "significato" in cells[1].lower():
                continue
            symbol = cells[0].strip()
            meaning = cells[1].strip()
            note = cells[2].strip() if len(cells) > 2 else ""
            raw_lesson = _normalize_lesson_tag(cells[3]) if len(cells) > 3 else ""
            row_lesson = "globale" if raw_lesson.lower() == "globale" else tag
            key = _normalize_symbol_key(symbol)
            if not key or not meaning or key in existing_keys:
                continue
            existing_keys.add(key)
            parsed["symbols"].append(
                {
                    "symbol": symbol,
                    "meaning": meaning,
                    "note": note,
                    "lesson": row_lesson,
                }
            )
            added_symbols += 1
        elif line.startswith("- ") or line.startswith("* "):
            conv_body = line[2:].strip()
            if not conv_body:
                continue
            conv_key = conv_body.lower()
            if conv_key in existing_convs:
                continue
            existing_convs.add(conv_key)
            parsed["conventions"].append(f"- {conv_body}")
            added_conventions += 1

    if added_symbols == 0 and added_conventions == 0:
        return existing_md, 0, 0

    merged_md = render_notation(parsed, course_name=course_name)
    return merged_md, added_symbols, added_conventions
