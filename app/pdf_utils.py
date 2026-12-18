from __future__ import annotations

import math
import re
import subprocess
from pathlib import Path
from typing import Any

from . import config, image_optimizer

_FIGURE_REF_RE = re.compile(
    r"\b(?:fig(?:ura|\.)?|grafico|schema|diagramma|tabella|immagine|plot|chart|figure)\b",
    re.IGNORECASE,
)


def get_pdf_page_count(path: str | Path) -> int | None:
    """Return total page count of a PDF using pdfinfo, or None if unavailable."""
    pdf_path = Path(path).expanduser()
    if not pdf_path.is_file():
        return None
    try:
        res = subprocess.run(
            ["pdfinfo", str(pdf_path)],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        if res.returncode != 0:
            return None
        match = re.search(r"^Pages:\s+(\d+)", res.stdout, re.MULTILINE)
        return int(match.group(1)) if match else None
    except Exception:
        return None


def extract_pdf_text(
    path: str | Path,
    page_start: int | None = None,
    page_end: int | None = None,
    max_chars: int = 55000,
) -> str:
    """Extract text from a PDF file (optionally bounded by page range) via pdftotext."""
    pdf_path = Path(path).expanduser()
    if not pdf_path.is_file():
        raise FileNotFoundError(f"PDF non trovato: {pdf_path}")

    cmd = ["pdftotext"]
    if page_start is not None and page_start >= 1:
        cmd.extend(["-f", str(page_start)])
    if page_end is not None and page_end >= 1:
        cmd.extend(["-l", str(page_end)])
    cmd.extend([str(pdf_path), "-"])

    res = subprocess.run(
        cmd,
        capture_output=True,
        timeout=45,
        check=False,
    )
    if res.returncode != 0:
        err = res.stderr.decode("utf-8", errors="replace").strip()
        raise RuntimeError(f"Errore pdftotext su {pdf_path.name}: {err or res.returncode}")

    text = res.stdout.decode("utf-8", errors="replace")
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    if len(text) > max_chars:
        text = (
            text[:max_chars]
            + "\n\n[... testo troncato per limite di contesto; restringi l'intervallo di pagine per una lettura integrale ...]"
        )
    return text


def is_scanned_or_low_text(
    text: str,
    page_count: int = 1,
    min_chars_per_page: int | None = None,
) -> bool:
    """Return True if extracted PDF text is empty or below the per-page character threshold."""
    threshold = min_chars_per_page if min_chars_per_page is not None else config.PDF_TEXT_PAGE_MIN_CHARS
    compact_len = len(re.sub(r"\s+", "", text or ""))
    return compact_len < (max(1, page_count) * max(1, threshold))


def _extract_pages_text_batch(
    pdf_path: Path,
    p_start: int,
    p_end: int,
    max_chars_per_page: int = 24000,
) -> dict[int, str]:
    """Extract text for pages p_start..p_end in one pdftotext call split on form-feed."""
    expected = p_end - p_start + 1
    cmd = ["pdftotext", "-f", str(p_start), "-l", str(p_end), str(pdf_path), "-"]
    try:
        res = subprocess.run(cmd, capture_output=True, timeout=60, check=False)
        if res.returncode == 0:
            raw = res.stdout.decode("utf-8", errors="replace")
            parts = raw.split("\x0c")
            if parts and parts[-1] == "":
                parts = parts[:-1]
            if len(parts) == expected:
                out: dict[int, str] = {}
                for offset, part in enumerate(parts):
                    cleaned = re.sub(r"\n{3,}", "\n\n", part).strip()
                    if len(cleaned) > max_chars_per_page:
                        cleaned = cleaned[:max_chars_per_page]
                    out[p_start + offset] = cleaned
                return out
    except Exception:
        pass

    # Fallback per-pagina se il separatore form-feed non corrisponde
    out = {}
    for p in range(p_start, p_end + 1):
        try:
            out[p] = extract_pdf_text(pdf_path, page_start=p, page_end=p, max_chars=max_chars_per_page)
        except Exception:
            out[p] = ""
    return out


def _pages_with_embedded_images(pdf_path: Path, p_start: int, p_end: int) -> set[int]:
    """Return page numbers in [p_start, p_end] that contain embedded raster images via a single pdfimages call."""
    pages: set[int] = set()
    try:
        res = subprocess.run(
            ["pdfimages", "-list", "-f", str(p_start), "-l", str(p_end), str(pdf_path)],
            capture_output=True,
            text=True,
            timeout=25,
            check=False,
        )
        if res.returncode != 0:
            return pages
        lines = [ln.strip() for ln in res.stdout.splitlines() if ln.strip()]
        for ln in lines[2:]:
            toks = ln.split()
            if toks and toks[0].isdigit():
                pages.add(int(toks[0]))
    except Exception:
        pass
    return pages


def _render_pdf_page_png(pdf_path: Path, page_num: int, out_prefix: Path, max_side: int) -> Path:
    """Rasterize a single PDF page to PNG using pdftoppm -scale-to."""
    out_prefix.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        "pdftoppm",
        "-png",
        "-singlefile",
        "-scale-to",
        str(max_side),
        "-f",
        str(page_num),
        "-l",
        str(page_num),
        str(pdf_path),
        str(out_prefix),
    ]
    res = subprocess.run(cmd, capture_output=True, timeout=60, check=False)
    if res.returncode != 0:
        err = res.stderr.decode("utf-8", errors="replace").strip()
        raise RuntimeError(f"Errore pdftoppm su {pdf_path.name} pag. {page_num}: {err or res.returncode}")
    png_path = Path(f"{out_prefix}.png")
    if not png_path.is_file():
        raise RuntimeError(f"File rasterizzato non trovato per {pdf_path.name} pag. {page_num}")
    return png_path


def prepare_pdf_hybrid(
    pdf_path: str | Path,
    work_dir: str | Path,
    *,
    page_start: int | None = None,
    page_end: int | None = None,
    start_image_index: int = 0,
    max_pages: int | None = None,
    force_render: bool = False,
) -> dict[str, Any]:
    """Process a PDF page-by-page: extract digital text and rasterize scanned, figure, or forced pages."""
    src = Path(pdf_path).expanduser().resolve()
    if not src.is_file():
        raise FileNotFoundError(f"PDF non trovato: {src}")

    out_dir = Path(work_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    total_doc_pages = get_pdf_page_count(src) or 1
    eff_max_pages = max_pages if max_pages is not None else config.PDF_MAX_PAGES_PER_FILE

    p_start = max(1, page_start) if page_start else 1
    if page_start and page_start > total_doc_pages:
        raise ValueError(
            f"La pagina iniziale richiesta ({page_start}) supera il totale del PDF ({total_doc_pages} pagine)."
        )
    p_end = min(total_doc_pages, page_end) if page_end else total_doc_pages
    if p_end < p_start:
        p_end = p_start
    if (p_end - p_start + 1) > eff_max_pages:
        raise ValueError(
            f"Il PDF '{src.name}' supera il limite di {eff_max_pages} pagine per file "
            f"(richieste {p_end - p_start + 1}). Specifica un intervallo di pagine."
        )

    pages_info: list[dict[str, Any]] = []
    images_info: list[dict[str, Any]] = []
    next_img_idx = start_image_index

    text_pages = 0
    rendered_pages = 0
    figure_pages = 0

    texts_by_page = (
        _extract_pages_text_batch(src, p_start, p_end, max_chars_per_page=24000)
        if config.PDF_TEXT_EXTRACTION_ENABLED
        else {}
    )
    embedded_image_pages = (
        _pages_with_embedded_images(src, p_start, p_end)
        if (not force_render and config.PDF_RENDER_FIGURE_PAGES)
        else set()
    )

    for p in range(p_start, p_end + 1):
        page_text = texts_by_page.get(p, "")
        low_text = (not config.PDF_TEXT_EXTRACTION_ENABLED) or is_scanned_or_low_text(page_text, page_count=1)
        has_fig_ref = bool(_FIGURE_REF_RE.search(page_text)) or (p in embedded_image_pages)

        if force_render or low_text:
            raw_png = _render_pdf_page_png(
                src,
                p,
                out_dir / f"raw_p{p:04d}",
                max_side=config.PDF_RENDER_MAX_SIDE,
            )
            opt_jpg = out_dir / f"img_{next_img_idx:04d}_p{p:04d}.jpg"
            try:
                opt_meta = image_optimizer.prepare_image_for_vision(
                    raw_png,
                    opt_jpg,
                    max_side=config.PDF_RENDER_MAX_SIDE,
                    crop_enabled=False,
                )
            finally:
                raw_png.unlink(missing_ok=True)
            rendered_pages += 1
            img_mode = "forced_image" if (force_render and not low_text) else "scanned"
            img_entry = {
                "imageIndex": next_img_idx,
                "pageNumber": p,
                "sourceName": src.name,
                "path": str(opt_jpg),
                "mode": img_mode,
                "optMeta": opt_meta,
            }
            images_info.append(img_entry)
            pages_info.append(
                {
                    "pageNumber": p,
                    "mode": "image",
                    "text": page_text,
                    "imageIndex": next_img_idx,
                    "imagePath": str(opt_jpg),
                }
            )
            next_img_idx += 1
        elif config.PDF_RENDER_FIGURE_PAGES and has_fig_ref:
            raw_png = _render_pdf_page_png(
                src,
                p,
                out_dir / f"raw_fig_p{p:04d}",
                max_side=config.PDF_FIGURE_RENDER_MAX_SIDE,
            )
            opt_jpg = out_dir / f"img_{next_img_idx:04d}_fig_p{p:04d}.jpg"
            try:
                opt_meta = image_optimizer.prepare_image_for_vision(
                    raw_png,
                    opt_jpg,
                    max_side=config.PDF_FIGURE_RENDER_MAX_SIDE,
                    crop_enabled=False,
                )
            finally:
                raw_png.unlink(missing_ok=True)
            text_pages += 1
            figure_pages += 1
            img_entry = {
                "imageIndex": next_img_idx,
                "pageNumber": p,
                "sourceName": src.name,
                "path": str(opt_jpg),
                "mode": "figure_page",
                "optMeta": opt_meta,
            }
            images_info.append(img_entry)
            pages_info.append(
                {
                    "pageNumber": p,
                    "mode": "text_and_figure",
                    "text": page_text,
                    "imageIndex": next_img_idx,
                    "imagePath": str(opt_jpg),
                }
            )
            next_img_idx += 1
        else:
            text_pages += 1
            pages_info.append(
                {
                    "pageNumber": p,
                    "mode": "text",
                    "text": page_text,
                    "imageIndex": None,
                    "imagePath": None,
                }
            )

    num_selected = p_end - p_start + 1
    parts = max(1, math.ceil(float(num_selected) / float(max(1, config.PDF_PAGES_PER_ANALYSIS))))
    return {
        "pages": pages_info,
        "images": images_info,
        "stats": {
            "pdfCount": 1,
            "totalPages": num_selected,
            "textPages": text_pages,
            "renderedPages": rendered_pages,
            "figurePages": figure_pages,
            "analysisParts": parts,
        },
    }
