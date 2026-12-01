"""Deterministic image, PDF, and Obsidian vault fixture generators for Teo E2E tests.

Works cleanly BOTH when `Pillow` (`PIL`) is installed and when it is NOT
installed (pure-Python PNG/PDF 1.4 + Poppler/Ghostscript compatibility).
All generators write strictly to caller-provided `dest` paths (in `/tmp`).
"""

from __future__ import annotations

import shutil
import struct
import subprocess
import tempfile
import zlib
from pathlib import Path
from typing import Any, Sequence

try:
    from PIL import Image, ImageDraw  # type: ignore

    HAS_PIL = True
except ImportError:
    Image = None  # type: ignore
    ImageDraw = None  # type: ignore
    HAS_PIL = False


# ---------------------------------------------------------------------------
# Pure-Python PNG & RGB canvas helpers
# ---------------------------------------------------------------------------


def _png_chunk(chunk_type: bytes, data: bytes) -> bytes:
    crc = zlib.crc32(chunk_type + data) & 0xFFFFFFFF
    return struct.pack(">I", len(data)) + chunk_type + data + struct.pack(">I", crc)


def _write_png_rgb(dest: Path, width: int, height: int, rgb_bytes: bytes | bytearray) -> Path:
    expected = width * height * 3
    if len(rgb_bytes) != expected:
        raise ValueError(f"Expected {expected} RGB bytes for {width}x{height}, got {len(rgb_bytes)}")
    dest.parent.mkdir(parents=True, exist_ok=True)

    stride = width * 3
    raw_rows = bytearray()
    mv = memoryview(rgb_bytes)
    for y in range(height):
        raw_rows.append(0)  # filter type 0 (None)
        raw_rows.extend(mv[y * stride : (y + 1) * stride])

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    idat = zlib.compress(bytes(raw_rows), level=6)
    png_bytes = (
        b"\x89PNG\r\n\x1a\n"
        + _png_chunk(b"IHDR", ihdr)
        + _png_chunk(b"IDAT", idat)
        + _png_chunk(b"IEND", b"")
    )
    dest.write_bytes(png_bytes)
    return dest


def _make_rgb_canvas(width: int, height: int, bg: tuple[int, int, int] = (255, 255, 255)) -> bytearray:
    row = bytes(bg) * width
    return bytearray(row * height)


def _fill_rect_rgb(
    canvas: bytearray,
    width: int,
    height: int,
    x0: int,
    y0: int,
    x1: int,
    y1: int,
    color: tuple[int, int, int],
) -> None:
    x0 = max(0, min(width, x0))
    x1 = max(0, min(width, x1))
    y0 = max(0, min(height, y0))
    y1 = max(0, min(height, y1))
    if x1 <= x0 or y1 <= y0:
        return
    fill_row = bytes(color) * (x1 - x0)
    stride = width * 3
    for y in range(y0, y1):
        start = y * stride + x0 * 3
        canvas[start : start + len(fill_row)] = fill_row


# ---------------------------------------------------------------------------
# Image fixture generators
# ---------------------------------------------------------------------------


def make_clean_margin_png(
    dest: str | Path,
    size: tuple[int, int] = (1200, 900),
    margin: int = 250,
    ink_color: tuple[int, int, int] = (15, 15, 15),
) -> Path:
    """Create a PNG with wide white margins and dark ink bars inside the center."""
    p = Path(dest)
    w, h = size
    inner_x0 = min(margin, max(10, w // 4))
    inner_x1 = max(inner_x0 + 40, w - margin)
    inner_y0 = min(margin, max(10, h // 4))
    inner_y1 = max(inner_y0 + 40, h - margin)

    if HAS_PIL:
        p.parent.mkdir(parents=True, exist_ok=True)
        img = Image.new("RGB", (w, h), (255, 255, 255))
        draw = ImageDraw.Draw(img)
        y = inner_y0
        step = 0
        while y + 18 <= inner_y1:
            bar_w = int((inner_x1 - inner_x0) * (0.85 if step % 2 == 0 else 0.65))
            draw.rectangle([inner_x0, y, inner_x0 + bar_w, y + 14], fill=ink_color)
            y += 38
            step += 1
        img.save(p, format="PNG")
        return p

    canvas = _make_rgb_canvas(w, h, (255, 255, 255))
    y = inner_y0
    step = 0
    while y + 18 <= inner_y1:
        bar_w = int((inner_x1 - inner_x0) * (0.85 if step % 2 == 0 else 0.65))
        _fill_rect_rgb(canvas, w, h, inner_x0, y, inner_x0 + bar_w, y + 14, ink_color)
        y += 38
        step += 1
    return _write_png_rgb(p, w, h, canvas)


def make_figure_diagram_png(
    dest: str | Path,
    size: tuple[int, int] = (1000, 800),
    figures: Sequence[dict[str, Any]] | None = None,
) -> tuple[Path, list[dict[str, Any]]]:
    """Create a PNG with distinct colored blocks at known normalized `[x, y, w, h]` bboxes."""
    p = Path(dest)
    w, h = size
    spec_list = list(
        figures
        if figures is not None
        else [
            {"id": "fig1", "bbox": [0.10, 0.25, 0.35, 0.30], "expected_rgb": (220, 40, 40)},
            {"id": "fig2", "bbox": [0.55, 0.25, 0.35, 0.30], "expected_rgb": (30, 90, 220)},
        ]
    )

    if HAS_PIL:
        p.parent.mkdir(parents=True, exist_ok=True)
        img = Image.new("RGB", (w, h), (255, 255, 255))
        draw = ImageDraw.Draw(img)
        draw.rectangle([int(w * 0.08), int(h * 0.05), int(w * 0.92), int(h * 0.10)], fill=(25, 25, 25))
        for fig in spec_list:
            bx, by, bw, bh = fig["bbox"]
            rgb = tuple(fig["expected_rgb"])
            x0, y0 = int(round(bx * w)), int(round(by * h))
            x1, y1 = int(round((bx + bw) * w)), int(round((by + bh) * h))
            draw.rectangle([x0, y0, x1, y1], fill=rgb)
        img.save(p, format="PNG")
        return p, spec_list

    canvas = _make_rgb_canvas(w, h, (255, 255, 255))
    _fill_rect_rgb(canvas, w, h, int(w * 0.08), int(h * 0.05), int(w * 0.92), int(h * 0.10), (25, 25, 25))
    for fig in spec_list:
        bx, by, bw, bh = fig["bbox"]
        rgb = tuple(fig["expected_rgb"])
        x0, y0 = int(round(bx * w)), int(round(by * h))
        x1, y1 = int(round((bx + bw) * w)), int(round((by + bh) * h))
        _fill_rect_rgb(canvas, w, h, x0, y0, x1, y1, rgb)
    _write_png_rgb(p, w, h, canvas)
    return p, spec_list


def make_blank_png(dest: str | Path, size: tuple[int, int] = (800, 600)) -> Path:
    """Create a pure-white PNG image (for low-ink optimizer guard tests)."""
    p = Path(dest)
    w, h = size
    if HAS_PIL:
        p.parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGB", (w, h), (255, 255, 255)).save(p, format="PNG")
        return p
    canvas = _make_rgb_canvas(w, h, (255, 255, 255))
    return _write_png_rgb(p, w, h, canvas)


def _build_exif_app1_segment(orientation: int) -> bytes:
    """Build a minimal valid JPEG APP1 `Exif\\0\\0` segment containing IFD0 Orientation (0x0112)."""
    tiff_header = b"MM\x00\x2a" + struct.pack(">I", 8)
    ifd_count = struct.pack(">H", 1)
    # Tag 0x0112, Type 3 (SHORT), Count 1, Value left-aligned in 4-byte field:
    ifd_entry = struct.pack(">HHI", 0x0112, 3, 1) + struct.pack(">HH", int(orientation), 0)
    next_ifd = struct.pack(">I", 0)
    payload = b"Exif\x00\x00" + tiff_header + ifd_count + ifd_entry + next_ifd
    return b"\xff\xe1" + struct.pack(">H", len(payload) + 2) + payload


def _inject_exif_into_jpeg(jpeg_bytes: bytes, orientation: int) -> bytes:
    if not jpeg_bytes.startswith(b"\xff\xd8"):
        raise ValueError("Invalid JPEG bytes: missing SOI marker")
    app1 = _build_exif_app1_segment(orientation)
    return jpeg_bytes[:2] + app1 + jpeg_bytes[2:]


def make_exif_rotated_jpeg(
    dest: str | Path,
    size: tuple[int, int] = (800, 600),
    orientation: int = 6,
) -> Path:
    """Create a JPEG with EXIF Orientation tag (0x0112) and asymmetric content."""
    p = Path(dest)
    p.parent.mkdir(parents=True, exist_ok=True)
    w, h = size

    if HAS_PIL:
        img = Image.new("RGB", (w, h), (255, 255, 255))
        draw = ImageDraw.Draw(img)
        draw.rectangle([20, 20, min(w - 20, 220), min(h - 20, 140)], fill=(200, 30, 30))
        draw.rectangle([80, int(h * 0.45), w - 80, int(h * 0.52)], fill=(20, 20, 20))
        exif = img.getexif()
        exif[0x0112] = orientation
        img.save(p, format="JPEG", quality=90, exif=exif.tobytes())
        return p

    gs_bin = shutil.which("gs")
    if not gs_bin:
        raise RuntimeError("Neither Pillow nor Ghostscript (`gs`) is available to generate JPEG fixtures")

    with tempfile.TemporaryDirectory(prefix="teo_fix_jpg_") as td:
        ps_path = Path(td) / "page.ps"
        raw_jpg = Path(td) / "raw.jpg"
        ps_code = (
            f"%!PS-Adobe-3.0\n"
            f"<< /PageSize [{w} {h}] >> setpagedevice\n"
            f"1 1 1 setrgbcolor 0 0 {w} {h} rectfill\n"
            f"0.85 0.12 0.12 setrgbcolor 20 {h - 140} 200 120 rectfill\n"
            f"0.1 0.1 0.1 setrgbcolor 80 {int(h * 0.45)} {max(40, w - 160)} 30 rectfill\n"
            f"showpage\n"
        )
        ps_path.write_text(ps_code, encoding="ascii")
        proc = subprocess.run(
            [
                gs_bin,
                "-q",
                "-dNOPAUSE",
                "-dBATCH",
                "-sDEVICE=jpeg",
                "-r72",
                f"-dDEVICEWIDTHPOINTS={w}",
                f"-dDEVICEHEIGHTPOINTS={h}",
                f"-sOutputFile={raw_jpg}",
                str(ps_path),
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode != 0 or not raw_jpg.is_file():
            raise RuntimeError(f"Ghostscript failed generating JPEG: {proc.stderr}")
        p.write_bytes(_inject_exif_into_jpeg(raw_jpg.read_bytes(), orientation))
    return p


def make_corrupt_file(dest: str | Path, empty: bool = False) -> Path:
    """Create a 0-byte or malformed binary file."""
    p = Path(dest)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(b"" if empty else b"NOT_A_VALID_IMAGE_OR_PDF_12345\x00\xff\xfe")
    return p


def make_oversized_file(dest: str | Path, size_mb: int = 22) -> Path:
    """Create an oversized file (> MAX_UPLOAD_MB) using chunked writes."""
    p = Path(dest)
    p.parent.mkdir(parents=True, exist_ok=True)
    total_bytes = int(size_mb) * 1024 * 1024
    chunk = b"\x00" * (1024 * 1024)
    header = b"\x89PNG\r\n\x1a\n"
    with open(p, "wb") as fh:
        fh.write(header)
        remaining = total_bytes - len(header)
        while remaining > 0:
            n = min(len(chunk), remaining)
            fh.write(chunk[:n])
            remaining -= n
    return p


# ---------------------------------------------------------------------------
# Pure-Python PDF 1.4 writer & PDF fixture generators
# ---------------------------------------------------------------------------


def _pdf_escape_text(text: str) -> str:
    # Keep printable ASCII / Latin-1 safe characters for standard Helvetica Type1 font
    safe = text.encode("latin-1", errors="replace").decode("latin-1")
    return safe.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def _write_pdf(dest: Path, pages: Sequence[dict[str, Any]]) -> Path:
    """Write a genuine PDF 1.4 file with exact `xref` offsets, Helvetica text, and FlateDecode RGB images."""
    dest.parent.mkdir(parents=True, exist_ok=True)

    # Object numbers:
    # 1: Catalog
    # 2: Pages
    # 3: Font (/Helvetica)
    # Per page:
    #   page_obj_id
    #   content_obj_id
    #   optional image_obj_id
    objects: dict[int, bytes] = {}
    next_id = 4
    page_ids: list[int] = []

    for page_spec in pages:
        page_id = next_id
        content_id = next_id + 1
        next_id += 2
        page_ids.append(page_id)

        img_spec = page_spec.get("image_rgb")
        img_id: int | None = None
        if img_spec is not None:
            img_id = next_id
            next_id += 1
            iw, ih, irgb = img_spec[0], img_spec[1], img_spec[2]
            box = img_spec[3] if len(img_spec) > 3 else (50, 220, 500, 380)
            z_img = zlib.compress(bytes(irgb), level=6)
            img_header = (
                f"<< /Type /XObject /Subtype /Image /Width {iw} /Height {ih} "
                f"/ColorSpace /DeviceRGB /BitsPerComponent 8 /Filter /FlateDecode "
                f"/Length {len(z_img)} >>\nstream\n"
            ).encode("ascii")
            objects[img_id] = img_header + z_img + b"\nendstream"
        else:
            box = None

        stream_cmds: list[str] = []
        text_lines = page_spec.get("text_lines") or []
        if text_lines:
            stream_cmds.append("BT")
            stream_cmds.append("/F1 12 Tf")
            y = 750
            for line in text_lines:
                stream_cmds.append(f"1 0 0 1 54 {y} Tm ({_pdf_escape_text(line)}) Tj")
                y -= 18
                if y < 50:
                    break
            stream_cmds.append("ET")

        if img_id is not None and box is not None:
            bx, by, bw, bh = box
            stream_cmds.append(f"q {bw} 0 0 {bh} {bx} {by} cm /Im1 Do Q")

        stream_bytes = ("\n".join(stream_cmds) + "\n").encode("latin-1")
        objects[content_id] = (
            f"<< /Length {len(stream_bytes)} >>\nstream\n".encode("ascii")
            + stream_bytes
            + b"\nendstream"
        )

        xobj_part = f" /XObject << /Im1 {img_id} 0 R >>" if img_id is not None else ""
        font_part = " /Font << /F1 3 0 R >>" if text_lines else ""
        page_dict = (
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            f"/Resources <<{font_part}{xobj_part} >> /Contents {content_id} 0 R >>"
        ).encode("ascii")
        objects[page_id] = page_dict

    kids_str = " ".join(f"{pid} 0 R" for pid in page_ids)
    objects[1] = b"<< /Type /Catalog /Pages 2 0 R >>"
    objects[2] = f"<< /Type /Pages /Kids [ {kids_str} ] /Count {len(page_ids)} >>".encode("ascii")
    objects[3] = b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>"

    out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets: dict[int, int] = {}
    max_id = max(objects)
    for obj_id in range(1, max_id + 1):
        offsets[obj_id] = len(out)
        out.extend(f"{obj_id} 0 obj\n".encode("ascii"))
        out.extend(objects[obj_id])
        out.extend(b"\nendobj\n")

    xref_offset = len(out)
    out.extend(f"xref\n0 {max_id + 1}\n".encode("ascii"))
    out.extend(b"0000000000 65535 f \n")
    for obj_id in range(1, max_id + 1):
        out.extend(f"{offsets[obj_id]:010d} 00000 n \n".encode("ascii"))

    out.extend(
        (
            f"trailer\n<< /Size {max_id + 1} /Root 1 0 R >>\n"
            f"startxref\n{xref_offset}\n%%EOF\n"
        ).encode("ascii")
    )
    dest.write_bytes(bytes(out))
    return dest


def _wrap_text(text: str, width: int = 75) -> list[str]:
    lines: list[str] = []
    for raw_para in text.splitlines():
        words = raw_para.split()
        if not words:
            lines.append("")
            continue
        cur = words[0]
        for w in words[1:]:
            if len(cur) + 1 + len(w) <= width:
                cur += " " + w
            else:
                lines.append(cur)
                cur = w
        lines.append(cur)
    return lines


def make_text_pdf(
    dest: str | Path,
    pages_text: Sequence[str] | None = None,
    num_pages: int = 2,
) -> Path:
    """Create a digital multi-page text PDF (>100 chars/page) extractable via `pdftotext`."""
    p = Path(dest)
    if pages_text is None:
        texts = [
            (
                f"Lezione {i + 1}: Dinamica del moto orbitale e leggi di conservazione. "
                f"In questa pagina studiamo il vettore posizione r, il momento angolare specifico h = r x v "
                f"e il teorema dell'energia meccanica totale nel problema dei due corpi."
            )
            for i in range(num_pages)
        ]
    else:
        texts = list(pages_text)

    pages = [{"text_lines": _wrap_text(t)} for t in texts]
    return _write_pdf(p, pages)


def _make_sample_scan_rgb(width: int, height: int, page_idx: int) -> bytes:
    canvas = _make_rgb_canvas(width, height, (255, 255, 255))
    # Draw simulated handwritten dark lines + colored accent block
    for row_idx in range(6):
        y = 80 + row_idx * 70
        _fill_rect_rgb(canvas, width, height, 60, y, width - 80, y + 12, (20, 20, 20))
    accent = (210, 45, 45) if page_idx % 2 == 0 else (35, 95, 210)
    _fill_rect_rgb(canvas, width, height, 80, height // 2, width // 2, height // 2 + 120, accent)
    return bytes(canvas)


def make_scanned_pdf(
    dest: str | Path,
    num_pages: int = 3,
    size: tuple[int, int] = (600, 800),
) -> Path:
    """Create an image-only scanned PDF (zero text operators, genuine `/Subtype /Image` XObjects)."""
    p = Path(dest)
    w, h = size
    pages = []
    for idx in range(num_pages):
        rgb = _make_sample_scan_rgb(w, h, idx)
        pages.append({"image_rgb": (w, h, rgb, (36, 72, 540, 680))})
    return _write_pdf(p, pages)


def make_hybrid_pdf(dest: str | Path) -> Path:
    """Create a 3-page hybrid PDF: text-only page 1, text+figure page 2, scanned image-only page 3."""
    p = Path(dest)
    # Page 1: rich text, no images, no figure keywords
    p1_text = (
        "Capitolo 1: Introduzione analitica al problema dei due corpi. "
        "Consideriamo due masse puntiformi interagenti tramite forza gravitazionale newtoniana. "
        "Riducendo il sistema alle coordinate del centro di massa e alla coordinata relativa, "
        "si ottiene un'equazione differenziale ordinaria del secondo ordine."
    )
    # Page 2: rich text mentioning "vedi Figura 1" + embedded colored diagram XObject
    p2_text = (
        "Capitolo 2: Geometria delle sezioni coniche. Come mostrato nel grafico sottostante "
        "(vedi Figura 1), l'eccentricita e determina il passaggio da orbita ellittica a iperbolica. "
        "Analizziamo il perigeo e l'apogeo in funzione del parametro orbitale semilato retto."
    )
    iw, ih = 400, 300
    diag = _make_rgb_canvas(iw, ih, (255, 255, 255))
    _fill_rect_rgb(diag, iw, ih, 30, 40, 170, 220, (220, 40, 40))
    _fill_rect_rgb(diag, iw, ih, 210, 40, 360, 220, (30, 90, 220))

    # Page 3: scanned image-only page (zero text)
    sw, sh = 500, 700
    scan_rgb = _make_sample_scan_rgb(sw, sh, 2)

    pages = [
        {"text_lines": _wrap_text(p1_text)},
        {"text_lines": _wrap_text(p2_text), "image_rgb": (iw, ih, bytes(diag), (60, 120, 480, 360))},
        {"image_rgb": (sw, sh, scan_rgb, (36, 72, 540, 680))},
    ]
    return _write_pdf(p, pages)


def make_large_pdf(dest: str | Path, num_pages: int = 61) -> Path:
    """Create a large multi-page text PDF (default 61 pages, exceeding the 60-page limit)."""
    return make_text_pdf(dest, num_pages=num_pages)


def make_encrypted_pdf(
    dest: str | Path,
    user_password: str = "secret",
    owner_password: str = "owner",
) -> Path:
    """Create a password-protected PDF using Ghostscript (`gs`)."""
    p = Path(dest)
    p.parent.mkdir(parents=True, exist_ok=True)
    gs_bin = shutil.which("gs")
    if not gs_bin:
        raise RuntimeError("Ghostscript (`gs`) is required to create encrypted PDF fixtures")

    with tempfile.TemporaryDirectory(prefix="teo_fix_enc_") as td:
        plain_pdf = Path(td) / "plain.pdf"
        make_text_pdf(plain_pdf, num_pages=2)
        cmd = [
            gs_bin,
            "-q",
            "-dNOPAUSE",
            "-dBATCH",
            "-sDEVICE=pdfwrite",
            f"-sOwnerPassword={owner_password}",
        ]
        if user_password:
            cmd.append(f"-sUserPassword={user_password}")
        cmd.extend([f"-sOutputFile={p}", str(plain_pdf)])
        proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
        if proc.returncode != 0 or not p.is_file():
            raise RuntimeError(f"Ghostscript failed encrypting PDF: {proc.stderr}")
    return p


# ---------------------------------------------------------------------------
# Obsidian Vault fixture helpers
# ---------------------------------------------------------------------------


def write_notation_file(
    course_dir: str | Path,
    filename: str = "_Notazione.md",
    symbols: Sequence[tuple[str, str, str, str]] | None = None,
) -> Path:
    """Write a canonical `_Notazione.md` / `_notazione.md` file inside `course_dir`."""
    cdir = Path(course_dir)
    cdir.mkdir(parents=True, exist_ok=True)
    rows = list(
        symbols
        if symbols is not None
        else [
            (r"$\underline{r}$", "Vettore posizione orbitale", "Sottolineato per i vettori 3D", "001"),
            (r"$\mu$", "Parametro gravitazionale standard", r"$\mu = G M$", "001"),
            (r"$\mathcal{E}$", "Energia meccanica specifica", "Costante lungo l'orbita", "002"),
            (r"$\mathbf{h}$", "Momento angolare specifico", r"$\mathbf{h} = \underline{r} \times \mathbf{v}$", "002"),
        ]
    )
    table_lines = [
        "| Simbolo | Significato | Note / Convenzione | Lezione |",
        "| --- | --- | --- | --- |",
    ]
    for sym, meaning, note, lesson in rows:
        table_lines.append(f"| {sym} | {meaning} | {note} | {lesson} |")

    content = (
        f"---\n"
        f"title: \"Notazione — {cdir.name}\"\n"
        f"course: \"{cdir.name}\"\n"
        f"source: \"Teo\"\n"
        f"tags:\n  - notazione\n"
        f"---\n\n"
        f"# Notazione — {cdir.name}\n\n"
        f"## Convenzioni tipografiche\n\n"
        f"- I vettori tridimensionali si indicano con sottolineatura `$\\underline{{r}}$`.\n"
        f"- Le grandezze specifiche sono riferite all'unità di massa.\n\n"
        f"## Registro simboli\n\n"
        + "\n".join(table_lines)
        + "\n"
    )
    out = cdir / filename
    out.write_text(content, encoding="utf-8")
    return out


def write_vault_note(
    course_dir: str | Path,
    filename: str,
    title: str,
    content: str,
    source: str = "Teo",
    tags: Sequence[str] | None = None,
    extra_frontmatter: dict[str, Any] | None = None,
) -> Path:
    """Write a markdown note with YAML frontmatter inside `course_dir`."""
    cdir = Path(course_dir)
    cdir.mkdir(parents=True, exist_ok=True)
    tag_list = list(tags or ["appunti"])
    fm_lines = [
        "---",
        f'title: "{title}"',
        f'course: "{cdir.name}"',
        f'subject: "{cdir.name}"',
        f'source: "{source}"',
        "status: \"da_studiare\"",
        "tags:",
    ]
    for t in tag_list:
        fm_lines.append(f"  - {t}")
    if extra_frontmatter:
        for k, v in extra_frontmatter.items():
            if isinstance(v, bool):
                fm_lines.append(f"{k}: {'true' if v else 'false'}")
            elif isinstance(v, (int, float)):
                fm_lines.append(f"{k}: {v}")
            else:
                fm_lines.append(f'{k}: "{v}"')
    fm_lines.append("---")
    full = "\n".join(fm_lines) + "\n\n" + content.lstrip("\n")
    out = cdir / filename
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(full, encoding="utf-8")
    return out


def seed_test_vault(
    vault_dir: str | Path,
    course_folder: str = "Meccanica Orbitale",
    include_notation: bool = True,
    notation_filename: str = "_Notazione.md",
    include_broken_link: bool = True,
    include_uniai_note: bool = True,
) -> dict[str, Any]:
    """Seed a temporary Obsidian vault directory with realistic Italian course notes, figures, notation, and index."""
    vdir = Path(vault_dir)
    cdir = vdir / course_folder
    allegati = cdir / "Allegati"
    cdir.mkdir(parents=True, exist_ok=True)
    allegati.mkdir(parents=True, exist_ok=True)

    fig_path, _ = make_figure_diagram_png(allegati / "fig-orbita.png", size=(600, 400))

    notes: list[Path] = []
    n1 = write_vault_note(
        cdir,
        "001 Introduzione ai due corpi.md",
        title="Introduzione ai due corpi",
        source="Teo",
        content=(
            "# Introduzione ai due corpi\n\n"
            "Equazione fondamentale del moto relativo: $\\ddot{\\underline{r}} = -\\frac{\\mu}{r^3}\\underline{r}$.\n\n"
            "Prosegui con [[002 Leggi di Keplero]].\n"
        ),
    )
    notes.append(n1)

    if include_uniai_note:
        broken_part = "\nRiferimento mancante: [[Nota Inesistente]].\n" if include_broken_link else ""
        n2 = write_vault_note(
            cdir,
            "002 Leggi di Keplero.md",
            title="Leggi di Keplero",
            source="UniAi",
            content=(
                "# Leggi di Keplero\n\n"
                "L'orbita chiusa è un'ellisse con uno dei fuochi nel centro di massa.\n\n"
                "![[fig-orbita.png]]\n"
                f"{broken_part}"
            ),
        )
        notes.append(n2)

    n5 = write_vault_note(
        cdir,
        "005 Gap numerazione.md",
        title="Gap numerazione",
        source="Teo",
        content="# Gap numerazione\n\nNota con numerazione non contigua per test di rinumerazione.\n",
    )
    notes.append(n5)

    notation_path: Path | None = None
    if include_notation:
        notation_path = write_notation_file(cdir, filename=notation_filename)

    index_path = cdir / "_Indice.md"
    index_path.write_text(
        "---\n"
        f'title: "Indice — {cdir.name}"\n'
        'type: "indice-materia"\n'
        'generated_by: "test-seed"\n'
        "---\n\n"
        f"# {cdir.name} — Indice delle note\n\n"
        "- Indice obsoleto di prova.\n",
        encoding="utf-8",
    )

    return {
        "vault_dir": vdir,
        "course_dir": cdir,
        "course_folder": course_folder,
        "allegati_dir": allegati,
        "figure_path": fig_path,
        "notes": notes,
        "notation_path": notation_path,
        "index_path": index_path,
    }
