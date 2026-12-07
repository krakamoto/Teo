from __future__ import annotations

import re
import unicodedata
from pathlib import Path
from typing import Any

from PIL import Image


def _slugify_type(value: str) -> str:
    nfkd = unicodedata.normalize("NFKD", value or "")
    ascii_str = "".join(c for c in nfkd if not unicodedata.combining(c))
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_str.lower()).strip("-")
    return slug[:24] or "figura"


def _parse_bbox(raw_bbox: Any, img_w: int, img_h: int) -> tuple[int, int, int, int] | None:
    """Convert normalized [0..1] or pixel bbox into clamped (x0, y0, x1, y1) pixel coordinates."""
    if isinstance(raw_bbox, dict):
        if all(k in raw_bbox for k in ("x", "y", "width", "height")):
            x = float(raw_bbox["x"])
            y = float(raw_bbox["y"])
            w = float(raw_bbox["width"])
            h = float(raw_bbox["height"])
        elif all(k in raw_bbox for k in ("x1", "y1", "x2", "y2")):
            x = float(raw_bbox["x1"])
            y = float(raw_bbox["y1"])
            w = float(raw_bbox["x2"]) - x
            h = float(raw_bbox["y2"]) - y
        else:
            return None
    elif isinstance(raw_bbox, (list, tuple)) and len(raw_bbox) >= 4:
        x, y, w, h = float(raw_bbox[0]), float(raw_bbox[1]), float(raw_bbox[2]), float(raw_bbox[3])
    else:
        return None

    if w <= 0 or h <= 0:
        return None

    # Normalized [0..1] coordinates if all values are <= 1.05
    if x <= 1.05 and y <= 1.05 and w <= 1.05 and h <= 1.05 and (x + w) <= 1.1:
        x0 = int(round(x * img_w))
        y0 = int(round(y * img_h))
        x1 = int(round((x + w) * img_w))
        y1 = int(round((y + h) * img_h))
    else:
        x0 = int(round(x))
        y0 = int(round(y))
        x1 = int(round(x + w))
        y1 = int(round(y + h))

    x0 = max(0, min(img_w - 1, x0))
    y0 = max(0, min(img_h - 1, y0))
    x1 = max(0, min(img_w, x1))
    y1 = max(0, min(img_h, y1))

    if (x1 - x0) < 8 or (y1 - y0) < 8:
        return None
    return (x0, y0, x1, y1)


def extract_and_save_figures(
    figures: list[dict[str, Any]],
    source_images: list[Path | str],
    subject_dir: Path,
    job_id: str,
    note_index: int = 1,
    *,
    attachments_subdir: str = "Allegati",
) -> list[dict[str, Any]]:
    """Crop detected figures from prepared source images and save them as PNGs in Allegati/."""
    if not figures or not source_images:
        return []

    att_dir = subject_dir / attachments_subdir
    saved: list[dict[str, Any]] = []
    safe_job = re.sub(r"[^a-zA-Z0-9_-]", "", job_id or "job")[:8] or "job"

    for idx, fig in enumerate(figures, start=1):
        if not isinstance(fig, dict):
            continue
        raw_idx = fig.get("imageIndex", fig.get("image_index", 0))
        try:
            img_idx = int(raw_idx)
        except (TypeError, ValueError):
            continue
        if img_idx < 0 or img_idx >= len(source_images):
            continue

        img_path = Path(source_images[img_idx])
        if not img_path.is_file():
            continue

        bbox_raw = fig.get("bbox") or fig
        caption = str(fig.get("caption") or fig.get("didascalia") or f"Figura {idx}").strip()
        fig_type = str(fig.get("type") or fig.get("kind") or "figura").strip()
        slug = _slugify_type(fig_type)

        try:
            with Image.open(img_path) as im:
                rgb = im.convert("RGB")
                w, h = rgb.size
                box = _parse_bbox(bbox_raw, w, h)
                if box is None:
                    continue
                cropped = rgb.crop(box)
                att_dir.mkdir(parents=True, exist_ok=True)
                filename = f"fig-{safe_job}-n{note_index}-f{idx}-{slug}.png"
                out_path = att_dir / filename
                counter = 2
                while out_path.exists():
                    filename = f"fig-{safe_job}-n{note_index}-f{idx}-{slug}-{counter}.png"
                    out_path = att_dir / filename
                    counter += 1
                cropped.save(out_path, format="PNG", optimize=True)
        except Exception:
            continue

        saved.append(
            {
                "filename": filename,
                "relPath": f"{attachments_subdir}/{filename}",
                "absPath": str(out_path),
                "caption": caption,
                "type": fig_type,
                "imageIndex": img_idx,
            }
        )
    return saved


def inject_figures_into_markdown(markdown: str, saved_figures: list[dict[str, Any]]) -> str:
    """Replace [FIGURA ...] placeholders or append saved figure embeds to Markdown."""
    text = (markdown or "").rstrip()
    if not saved_figures:
        return text

    remaining: list[dict[str, Any]] = []
    for idx, fig in enumerate(saved_figures, start=1):
        rel = fig["relPath"]
        caption = (fig.get("caption") or f"Figura {idx}").replace("]", ")").replace("[", "(")
        embed = f"![{caption}]({rel})\n*{caption}*"

        # Avoid duplicate embed if already present
        if rel in text:
            continue

        # Try replacing placeholder like [FIGURA 1] or [FIGURA: ...]
        pattern = re.compile(rf"\[FIGURA\s*{idx}(?:\s*:[^\]]*)?\]", re.IGNORECASE)
        if pattern.search(text):
            text = pattern.sub(lambda _m: embed, text, count=1)
        else:
            remaining.append({"embed": embed})

    if remaining:
        blocks = "\n\n".join(item["embed"] for item in remaining)
        if text:
            text = f"{text}\n\n{blocks}"
        else:
            text = blocks
    return text
