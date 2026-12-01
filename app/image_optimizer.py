from __future__ import annotations

from pathlib import Path
from typing import Any

from PIL import Image, ImageOps

from . import config


def _estimate_background_color(img: Image.Image) -> tuple[int, int, int]:
    """Estimate background RGB color from image border pixels using median per channel."""
    w, h = img.size
    pixels = img.load()
    rs: list[int] = []
    gs: list[int] = []
    bs: list[int] = []

    step_x = max(1, w // 64)
    step_y = max(1, h // 64)

    for x in range(0, w, step_x):
        for y in (0, h - 1):
            r, g, b = pixels[x, y]
            rs.append(r)
            gs.append(g)
            bs.append(b)
    for y in range(0, h, step_y):
        for x in (0, w - 1):
            r, g, b = pixels[x, y]
            rs.append(r)
            gs.append(g)
            bs.append(b)

    if not rs:
        return (255, 255, 255)
    rs.sort()
    gs.sort()
    bs.sort()
    mid = len(rs) // 2
    return (rs[mid], gs[mid], bs[mid])


def _detect_safe_crop_box(
    img: Image.Image,
    *,
    analysis_side: int,
    threshold: int,
    padding_ratio: float,
    max_ink_loss_ratio: float,
    min_content_ratio: float,
) -> tuple[tuple[int, int, int, int] | None, bool]:
    """Compute a safe outer-margin crop box on a downscaled copy, returning (box, crop_applied)."""
    orig_w, orig_h = img.size
    if orig_w < 32 or orig_h < 32:
        return None, False

    scale = min(1.0, float(analysis_side) / float(max(orig_w, orig_h)))
    small_w = max(1, int(round(orig_w * scale)))
    small_h = max(1, int(round(orig_h * scale)))
    small = img.resize((small_w, small_h), Image.Resampling.BILINEAR)

    bg_r, bg_g, bg_b = _estimate_background_color(small)
    pixels = small.load()

    min_x = small_w
    min_y = small_h
    max_x = -1
    max_y = -1
    total_ink = 0
    fg_mask = [[False] * small_w for _ in range(small_h)]

    thresh_sum = threshold * 3
    for y in range(small_h):
        row_mask = fg_mask[y]
        for x in range(small_w):
            r, g, b = pixels[x, y]
            diff = abs(r - bg_r) + abs(g - bg_g) + abs(b - bg_b)
            if diff > thresh_sum:
                row_mask[x] = True
                total_ink += 1
                if x < min_x:
                    min_x = x
                if x > max_x:
                    max_x = x
                if y < min_y:
                    min_y = y
                if y > max_y:
                    max_y = y

    total_pixels = small_w * small_h
    if total_ink == 0 or max_x < min_x or max_y < min_y:
        return None, False

    content_ratio = float(total_ink) / float(total_pixels)
    if content_ratio < min_content_ratio and (max_x - min_x + 1) * (max_y - min_y + 1) < total_pixels * min_content_ratio:
        return None, False

    pad_x = max(2, int(round(small_w * padding_ratio)))
    pad_y = max(2, int(round(small_h * padding_ratio)))

    cx0 = max(0, min_x - pad_x)
    cy0 = max(0, min_y - pad_y)
    cx1 = min(small_w, max_x + 1 + pad_x)
    cy1 = min(small_h, max_y + 1 + pad_y)

    # Skip crop if it barely trims anything (< 3% per axis)
    if (cx1 - cx0) >= small_w * 0.97 and (cy1 - cy0) >= small_h * 0.97:
        return None, False

    kept_ink = 0
    for y in range(cy0, cy1):
        row_mask = fg_mask[y]
        for x in range(cx0, cx1):
            if row_mask[x]:
                kept_ink += 1

    ink_loss = float(total_ink - kept_ink) / float(total_ink)
    if ink_loss > max_ink_loss_ratio:
        return None, False

    inv_scale_x = float(orig_w) / float(small_w)
    inv_scale_y = float(orig_h) / float(small_h)
    box = (
        max(0, int(cx0 * inv_scale_x)),
        max(0, int(cy0 * inv_scale_y)),
        min(orig_w, int(round(cx1 * inv_scale_x))),
        min(orig_h, int(round(cy1 * inv_scale_y))),
    )
    if box[2] - box[0] < 16 or box[3] - box[1] < 16:
        return None, False
    return box, True


def prepare_image_for_vision(
    src_path: Path | str,
    out_path: Path | str,
    *,
    max_side: int | None = None,
    jpeg_quality: int | None = None,
    crop_enabled: bool | None = None,
    analysis_side: int | None = None,
    threshold: int | None = None,
    padding_ratio: float | None = None,
    max_ink_loss_ratio: float | None = None,
    min_content_ratio: float | None = None,
) -> dict[str, Any]:
    """Normalize EXIF orientation, safely trim outer margins, resize, and save JPEG for Vision AI."""
    src = Path(src_path)
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)

    eff_max_side = max_side if max_side is not None else config.IMAGE_MAX_SIDE
    eff_quality = jpeg_quality if jpeg_quality is not None else config.IMAGE_JPEG_QUALITY
    eff_crop = crop_enabled if crop_enabled is not None else config.IMAGE_CROP_ENABLED
    eff_analysis_side = analysis_side if analysis_side is not None else config.IMAGE_CROP_ANALYSIS_SIDE
    eff_threshold = threshold if threshold is not None else config.IMAGE_CROP_THRESHOLD
    eff_padding = padding_ratio if padding_ratio is not None else config.IMAGE_CROP_PADDING_RATIO
    eff_ink_loss = max_ink_loss_ratio if max_ink_loss_ratio is not None else config.IMAGE_CROP_MAX_INK_LOSS_RATIO
    eff_min_content = min_content_ratio if min_content_ratio is not None else config.IMAGE_CROP_MIN_CONTENT_RATIO

    with Image.open(src) as raw_img:
        transposed = ImageOps.exif_transpose(raw_img)
        if transposed.mode in ("RGBA", "LA", "P"):
            rgba = transposed.convert("RGBA")
            bg = Image.new("RGB", rgba.size, (255, 255, 255))
            bg.paste(rgba, mask=rgba.split()[3])
            img = bg
        else:
            img = transposed.convert("RGB")

        orig_w, orig_h = img.size
        crop_applied = False
        if eff_crop:
            box, crop_applied = _detect_safe_crop_box(
                img,
                analysis_side=eff_analysis_side,
                threshold=eff_threshold,
                padding_ratio=eff_padding,
                max_ink_loss_ratio=eff_ink_loss,
                min_content_ratio=eff_min_content,
            )
            if crop_applied and box is not None:
                img = img.crop(box)

        cur_w, cur_h = img.size
        longest = max(cur_w, cur_h)
        if longest > eff_max_side and eff_max_side > 0:
            ratio = float(eff_max_side) / float(longest)
            new_w = max(1, int(round(cur_w * ratio)))
            new_h = max(1, int(round(cur_h * ratio)))
            img = img.resize((new_w, new_h), Image.Resampling.LANCZOS)

        final_w, final_h = img.size
        img.save(out, format="JPEG", quality=eff_quality, optimize=True)

    return {
        "sourcePath": str(src),
        "outputPath": str(out),
        "originalWidth": orig_w,
        "originalHeight": orig_h,
        "finalWidth": final_w,
        "finalHeight": final_h,
        "cropApplied": crop_applied,
    }
