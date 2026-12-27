from __future__ import annotations

import asyncio
import json
import logging
import math
import os
import re
import shutil
import tempfile
from pathlib import Path
from typing import Any

from PIL import Image

from . import agy_client, config, figures, image_optimizer, notation, obsidian, pdf_utils, sync_client, vault_maintenance
from .db import get_db, get_setting, new_id, now_iso

logger = logging.getLogger("teo.vision")

_BASE_IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp"}
_HEIF_EXTS = {ext for ext in (".heic", ".heif") if ext in Image.registered_extensions()}
IMAGE_EXTENSIONS = _BASE_IMAGE_EXTENSIONS | _HEIF_EXTS

CAPTURE_VISION_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "title": {"type": "string"},
        "summary": {"type": "string"},
        "subject": {"type": "string"},
        "confidence": {"type": "number"},
        "warnings": {"type": "array", "items": {"type": "string"}},
        "analyzedImageIndexes": {"type": "array", "items": {"type": "integer"}},
        "notes": {
            "type": "array",
            "minItems": 1,
            "maxItems": 6,
            "items": {
                "type": "object",
                "properties": {
                    "title": {"type": "string"},
                    "summary": {"type": "string"},
                    "markdown": {"type": "string"},
                    "tags": {"type": "array", "items": {"type": "string"}},
                    "aliases": {"type": "array", "items": {"type": "string"}},
                    "keyConcepts": {"type": "array", "items": {"type": "string"}},
                    "wikilinks": {"type": "array", "items": {"type": "string"}},
                    "figures": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "imageIndex": {"type": "integer"},
                                "caption": {"type": "string"},
                                "type": {"type": "string"},
                                "bbox": {
                                    "type": "object",
                                    "properties": {
                                        "x": {"type": "number"},
                                        "y": {"type": "number"},
                                        "width": {"type": "number"},
                                        "height": {"type": "number"},
                                    },
                                    "required": ["x", "y", "width", "height"],
                                },
                            },
                            "required": ["imageIndex", "caption", "bbox"],
                        },
                    },
                },
                "required": ["title", "markdown"],
            },
        },
        "notationDelta": {"type": "string"},
    },
    "required": ["title", "notes", "analyzedImageIndexes"],
}

_WIKILINK_RE = re.compile(r"(?<!!)\[\[([^\]|#]+)(?:#[^\]|]+)?(?:\|[^\]]+)?\]\]")


def _vault_note_index(vault_root: Path) -> set[str]:
    """Collect normalized note stems and filenames present in the vault."""
    names: set[str] = set()
    if not vault_root.is_dir():
        return names
    for cur, _, files in obsidian.root_walk(vault_root):
        for f in files:
            if not f.endswith(".md") or f.lower() in obsidian.IGNORED_NOTE_NAMES:
                continue
            stem = Path(f).stem
            names.add(stem.lower())
            names.add(obsidian.normalize_title(stem))
            _, clean_title = obsidian.split_prefix_and_title(stem)
            if clean_title:
                names.add(clean_title.lower())
                names.add(obsidian.normalize_title(clean_title))
    return names


def verify_wikilinks(markdown: str, vault_root: Path) -> tuple[str, list[dict[str, Any]]]:
    """Extract [[wikilinks]] from Markdown and check whether each target exists in the vault."""
    text = markdown or ""
    existing = _vault_note_index(vault_root)
    seen: set[str] = set()
    links: list[dict[str, Any]] = []
    for m in _WIKILINK_RE.finditer(text):
        target = m.group(1).strip()
        if not target or target in seen:
            continue
        seen.add(target)
        norm = obsidian.normalize_title(target)
        exists = target.lower() in existing or (bool(norm) and norm in existing)
        links.append({"target": target, "exists": exists})
    return text, links


def _atomic_write_text(dest: Path, content: str) -> None:
    """Write text atomically via a temporary file in the same directory and os.replace."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".teo_tmp_", suffix=".md", dir=str(dest.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(content)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_path, dest)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise


def _next_number_prefix(folder: Path) -> int:
    """Return next 1-based numeric prefix based on existing numbered notes in folder."""
    max_num = 0
    if folder.is_dir():
        for entry in folder.iterdir():
            if not entry.is_file() or not entry.name.endswith(".md"):
                continue
            low = entry.name.lower()
            if low in obsidian.IGNORED_NOTE_NAMES or ".bak" in low:
                continue
            prefix, _ = obsidian.split_prefix_and_title(entry.stem)
            if prefix.isdigit():
                max_num = max(max_num, int(prefix))
    return max_num + 1


_PART_TITLE_PATTERNS = (
    re.compile(r"\s*\((?:[^()]*?[-–—:,]\s*)?(?:parte|part|blocco)\s+\d+(?:\s*/\s*\d+)?\)\s*$", re.IGNORECASE),
    re.compile(r"\s*[-–—:,]\s*(?:parte|part|blocco)\s+\d+(?:\s*/\s*\d+)?\s*$", re.IGNORECASE),
    re.compile(r"\s+(?:parte|part|blocco)\s+\d+\s*/\s*\d+\s*$", re.IGNORECASE),
    re.compile(r"^(?:parte|part|blocco)\s+\d+(?:\s*/\s*\d+)?\s*[-–—:]\s*", re.IGNORECASE),
)


def _clean_note_title(title: str) -> str:
    """Strip internal chunk/part labels and Obsidian-unsafe characters from generated note titles."""
    cleaned = str(title or "").strip()
    if not cleaned:
        return ""
    prev = None
    while prev != cleaned:
        prev = cleaned
        for pat in _PART_TITLE_PATTERNS:
            cleaned = pat.sub("", cleaned).strip()
    if not cleaned:
        cleaned = str(title or "").strip()
    return obsidian.sanitize_obsidian_title(cleaned, fallback="")


def _resolve_unique_note_path(folder: Path, prefix: str, title: str) -> Path:
    """Resolve a non-colliding .md path inside folder without overwriting existing files."""
    safe_title = obsidian.sanitize_filename(title)
    base_name = f"{prefix} {safe_title}" if prefix else safe_title
    candidate = folder / f"{base_name}.md"
    if not candidate.exists():
        return candidate
    suffix = 2
    while True:
        alt = folder / f"{base_name} ({suffix}).md"
        if not alt.exists():
            return alt
        suffix += 1


def _load_course_context(conn, course_id: str | None, course_name: str, vault_root: Path) -> dict[str, Any]:
    """Load course record, notation Markdown, and existing note titles for prompt grounding."""
    course_row = None
    if course_id:
        row = conn.execute("SELECT * FROM courses WHERE id = ?", (course_id,)).fetchone()
        if row:
            course_row = dict(row)
    if course_row is None and course_name.strip():
        row = conn.execute(
            "SELECT * FROM courses WHERE lower(name) = lower(?)",
            (course_name.strip(),),
        ).fetchone()
        if row:
            course_row = dict(row)

    eff_name = (course_row["name"] if course_row else course_name.strip()) or "Appunti"
    folder_rel = (course_row["obsidian_folder"] if course_row else "") or f"Uni/{obsidian.sanitize_filename(eff_name)}"

    notation_md = ""
    if course_row:
        notation_md = course_row.get("notation_md") or ""
    if not notation_md and vault_root.is_dir():
        try:
            course_dir = obsidian.safe_vault_path(vault_root, folder_rel)
            not_file = course_dir / notation.NOTATION_FILENAME
            if not_file.is_file():
                notation_md = not_file.read_text(encoding="utf-8", errors="replace")
        except Exception:
            pass

    existing_titles: list[str] = []
    if vault_root.is_dir():
        try:
            notes = obsidian.list_vault_notes(vault_root, folder=folder_rel, recursive=False)
            existing_titles = [n["name"][:-3] if n["name"].endswith(".md") else n["name"] for n in notes[:200]]
        except Exception:
            pass

    return {
        "course_row": course_row,
        "course_name": eff_name,
        "folder_rel": folder_rel,
        "notation_md": notation_md,
        "existing_titles": existing_titles,
    }


def build_capture_vision_prompt(
    *,
    course_name: str,
    image_entries: list[dict[str, Any]],
    digital_text_blocks: list[str],
    existing_titles: list[str],
    notation_md: str = "",
    requested_title: str = "",
    lesson_date: str = "",
    user_tags: list[str] | None = None,
    user_notes: str = "",
    part_label: str = "",
) -> str:
    """Build Italian Vision prompt instructing agy to inspect prepared images via read_file."""
    lines: list[str] = [
        "Sei un assistente universitario esperto. Analizza gli appunti forniti (immagini e/o testo estratto da PDF) "
        "e trasformali in note Markdown didattiche, complete e rigorose per Obsidian, interamente in italiano.",
        "",
        f"CORSO / MATERIA: {course_name}",
    ]
    if requested_title:
        lines.append(f"TITOLO RICHIESTO DALL'UTENTE: {requested_title}")
    if lesson_date:
        lines.append(f"DATA LEZIONE: {lesson_date}")
    if user_tags:
        lines.append(f"TAG RICHIESTI: {', '.join(user_tags)}")
    if user_notes:
        lines.append(f"NOTE / ISTRUZIONI DELL'UTENTE: {user_notes}")
    if part_label:
        lines.append(
            f"CONTESTO INTERNO ELABORAZIONE (NON inserire nel titolo delle note): blocco {part_label} dello stesso caricamento."
        )

    if existing_titles:
        lines.append("")
        lines.append("NOTE ESISTENTI NEL CORSO (usale per [[wikilink]] coerenti):")
        for t in existing_titles:
            lines.append(f"- {t}")

    if notation_md.strip():
        focus_hint = "\n".join(
            part
            for part in (
                requested_title,
                user_notes,
                *(digital_text_blocks[:2]),
            )
            if part
        )
        selected_notation = notation.select_notation_for_capture(
            notation_md,
            max_chars=9000,
            focus_text=focus_hint,
        )
        if selected_notation.strip():
            lines.append("")
            lines.append("NOTAZIONE DEL CORSO (_notazione.md) — RISPETTA RIGOROSAMENTE QUESTI SIMBOLI E CONVENZIONI:")
            lines.append(selected_notation.strip())

    if image_entries:
        lines.append("")
        lines.append(
            "IMMAGINI PREPARATE DA LEGGERE CON IL TOOL `read_file` "
            "(leggi TUTTE le immagini elencate qui sotto prima di rispondere):"
        )
        for item in image_entries:
            idx = item["imageIndex"]
            p = item["path"]
            src_name = item.get("sourceName", "")
            mode = item.get("mode", "photo")
            lines.append(f"- imageIndex {idx} ({mode}, {src_name}): {p}")

    if digital_text_blocks:
        lines.append("")
        lines.append("TESTO ESTRATTO DALLE PAGINE DIGITALI DEL PDF:")
        lines.append("\n\n".join(digital_text_blocks)[:48000])

    lines.extend(
        [
            "",
            "REGOLE OBBLIGATORIE:",
            "1. Scrivi tutto in italiano con formule matematiche in LaTeX ($...$ e $$...$$) e callout Obsidian ([!info], [!tip], [!warning], [!example]).",
            "2. Divisione automatica in note: genera 1 sola nota se le fonti trattano lo stesso argomento; "
            "dividi in più note atomiche (massimo 6) SOLO se ci sono argomenti chiaramente distinti.",
            "3. Parti illeggibili: se una parola o formula manoscritta non è leggibile con certezza, scrivi `[illeggibile]` "
            "nel punto esatto, aggiungi un callout `> [!warning] Parte illeggibile` e segnala l'indice immagine in `warnings`.",
            "4. Figure originali: NON inventare mai URL o immagini esterne e NON ridisegnare grafici/schemi complessi in ASCII. "
            "Per ogni schema, grafico, tabella o disegno presente nelle immagini, restituisci una voce in `figures` con "
            "`imageIndex` (indice intero dell'immagine sopra), `caption`, `type` (schema/grafico/tabella/diagramma) e "
            "`bbox` normalizzato `[0..1]` (`x`, `y`, `width`, `height`). Puoi inserire il segnaposto `[FIGURA N]` nel Markdown.",
            "5. Inserisci in `analyzedImageIndexes` tutti gli `imageIndex` delle immagini effettivamente lette.",
            "6. Rispondi SOLO con JSON valido conforme allo schema richiesto.",
            "7. Titoli puliti: assegna a ogni nota un titolo descrittivo dell'argomento trattato, SENZA prefissi numerici (es. '001'), SENZA diciture o suffissi di suddivisione del caricamento come 'Parte 1', 'Parte 1/2', '(Parte 1)', '(Lezione N - Parte 1)', 'Part 1/2' o 'Blocco 1/2', e SENZA caratteri non ammessi da Obsidian nei nomi file (\\ / : * ? \" < > | # ^ [ ]); usa ' - ' oppure una virgola al posto di ':'.",
            "8. Disambiguazione calligrafica senza sovra-correzione: SOLO quando un simbolo manoscritto è graficamente ambiguo tra lettere simili (es. greche vs latine come η/r, ν/v, ω/w, ρ/p, ϑ/θ, ξ/ζ), risolvi l'ambiguità confrontando `_notazione.md`, le dimensioni fisiche e la coerenza delle equazioni; se il tratto è chiaro e il contesto conferma l'altro simbolo (es. raggio r vs campo vettoriale), NON forzare sostituzioni. Se l'incertezza permane, segnala il simbolo in `warnings`.",
            "9. Coerenza simboli intra-batch e aggiornamento notazione: se la stessa grandezza fisica compare su più pagine o in più note dello stesso caricamento, usa un solo simbolo LaTeX coerente (privilegiando quello già definito in `_notazione.md`); se due pagine sembrano usare grafie simili per lo stesso simbolo, unifica sulla forma coerente col corso e segnalalo in `warnings`. Se compaiono simboli nuovi non presenti in `_notazione.md`, puoi elencarli nel campo opzionale `notationDelta` come righe Markdown `| `$simbolo$` | significato | note |` (senza ripetere simboli esistenti).",
        ]
    )
    return "\n".join(lines)


def _merge_chunk_results(results: list[dict[str, Any]], default_subject: str) -> dict[str, Any]:
    """Merge multi-part Vision JSON outputs into a single coherent job result (max 6 notes)."""
    if not results:
        raise ValueError("Nessun risultato restituito dal modello Vision.")
    if len(results) == 1:
        res = dict(results[0])
        notes = []
        for n in (res.get("notes") or [])[:6]:
            nd = dict(n)
            if nd.get("title"):
                nd["title"] = _clean_note_title(nd["title"])
            notes.append(nd)
        res["notes"] = notes
        if res.get("title"):
            res["title"] = _clean_note_title(res["title"])
        return res

    all_notes: list[dict[str, Any]] = []
    all_warnings: list[str] = []
    all_notation_deltas: list[str] = []
    analyzed_indexes: set[int] = set()
    confidences: list[float] = []

    for part in results:
        for n in part.get("notes") or []:
            nd = dict(n)
            if nd.get("title"):
                nd["title"] = _clean_note_title(nd["title"])
            all_notes.append(nd)
        for w in part.get("warnings") or []:
            if w and w not in all_warnings:
                all_warnings.append(str(w))
        part_delta = str(part.get("notationDelta") or "").strip()
        if part_delta:
            all_notation_deltas.append(part_delta)
        for idx in part.get("analyzedImageIndexes") or []:
            try:
                analyzed_indexes.add(int(idx))
            except (TypeError, ValueError):
                pass
        if isinstance(part.get("confidence"), (int, float)):
            confidences.append(float(part["confidence"]))

    # Cap at 6 notes by merging overflow into the last note
    if len(all_notes) > 6:
        head = all_notes[:5]
        tail_md = "\n\n---\n\n".join(
            f"## {n.get('title', 'Sezione')}\n\n{n.get('markdown', '')}" for n in all_notes[5:]
        )
        merged_last = dict(all_notes[5])
        merged_last["markdown"] = tail_md
        merged_last["figures"] = [f for n in all_notes[5:] for f in (n.get("figures") or [])]
        all_notes = head + [merged_last]

    avg_conf = sum(confidences) / len(confidences) if confidences else 0.85
    raw_title = results[0].get("title") or (all_notes[0].get("title") if all_notes else default_subject)
    title = _clean_note_title(raw_title) or default_subject
    return {
        "title": title,
        "summary": results[0].get("summary", ""),
        "subject": results[0].get("subject") or default_subject,
        "confidence": round(avg_conf, 3),
        "warnings": all_warnings,
        "notationDelta": "\n".join(all_notation_deltas).strip(),
        "analyzedImageIndexes": sorted(analyzed_indexes),
        "notes": all_notes,
    }


def _prepare_job_inputs(
    source_files: list[dict[str, Any]],
    work_dir: Path,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, Any]]:
    """Optimize uploaded images and run hybrid PDF processing into work_dir."""
    prep_dir = work_dir / "prepared"
    prep_dir.mkdir(parents=True, exist_ok=True)

    image_entries: list[dict[str, Any]] = []
    image_processing_stats: list[dict[str, Any]] = []
    digital_chunks: list[dict[str, Any]] = []
    pdf_stats = {
        "pdfCount": 0,
        "totalPages": 0,
        "textPages": 0,
        "renderedPages": 0,
        "figurePages": 0,
        "analysisParts": 0,
    }
    next_idx = 0

    for item in source_files:
        fpath = Path(item["path"])
        if not fpath.is_file():
            continue
        ext = fpath.suffix.lower()
        orig_name = item.get("originalName") or fpath.name

        if ext == ".pdf":
            pdf_res = pdf_utils.prepare_pdf_hybrid(
                fpath,
                prep_dir / f"pdf_{pdf_stats['pdfCount']}",
                start_image_index=next_idx,
            )
            st = pdf_res["stats"]
            pdf_stats["pdfCount"] += 1
            pdf_stats["totalPages"] += st["totalPages"]
            pdf_stats["textPages"] += st["textPages"]
            pdf_stats["renderedPages"] += st["renderedPages"]
            pdf_stats["figurePages"] += st["figurePages"]
            pdf_stats["analysisParts"] += st["analysisParts"]

            for img in pdf_res["images"]:
                if len(image_entries) >= config.AI_MAX_IMAGES_PER_JOB:
                    break
                image_entries.append(img)
                image_processing_stats.append(img["optMeta"])
                next_idx = max(next_idx, img["imageIndex"] + 1)

            for pg in pdf_res["pages"]:
                if pg.get("text"):
                    digital_chunks.append(
                        {
                            "sourceName": orig_name,
                            "pageNumber": pg["pageNumber"],
                            "text": pg["text"],
                            "imageIndex": pg.get("imageIndex"),
                        }
                    )
        else:
            if len(image_entries) >= config.AI_MAX_IMAGES_PER_JOB:
                continue
            opt_path = prep_dir / f"photo_{next_idx:04d}.jpg"
            opt_meta = image_optimizer.prepare_image_for_vision(fpath, opt_path)
            image_entries.append(
                {
                    "imageIndex": next_idx,
                    "pageNumber": None,
                    "sourceName": orig_name,
                    "path": str(opt_path),
                    "mode": "photo",
                    "optMeta": opt_meta,
                }
            )
            image_processing_stats.append(opt_meta)
            next_idx += 1

    return (
        image_entries,
        digital_chunks,
        {"imageProcessing": image_processing_stats, "pdf": pdf_stats},
    )


async def extract_source_vision_markdown(
    source_path: Path,
    source_type: str,
    *,
    model: str,
    page_start: int | None = None,
    page_end: int | None = None,
    course_name: str = "",
    notation_md: str = "",
    attachments_dir: Path | None = None,
    source_id: str = "src",
) -> tuple[str, list[dict[str, Any]]]:
    """Run Vision extraction via agy on a single lesson source (image or PDF)."""
    with tempfile.TemporaryDirectory(prefix="teo_src_extract_") as tmp:
        work_dir = Path(tmp)
        prep_dir = work_dir / "prepared"
        prep_dir.mkdir(parents=True, exist_ok=True)

        image_entries: list[dict[str, Any]] = []
        digital_blocks: list[str] = []

        if source_type in ("pdf_upload", "pdf_local"):
            pdf_res = await asyncio.to_thread(
                pdf_utils.prepare_pdf_hybrid,
                source_path,
                prep_dir,
                page_start=page_start,
                page_end=page_end,
                start_image_index=0,
            )
            image_entries = pdf_res["images"][: config.AI_MAX_IMAGES_PER_JOB]
            for pg in pdf_res["pages"]:
                if pg.get("text"):
                    digital_blocks.append(f"[Pag. {pg['pageNumber']}]\n{pg['text']}")
        else:
            opt_path = prep_dir / "source_0000.jpg"
            opt_meta = await asyncio.to_thread(
                image_optimizer.prepare_image_for_vision, source_path, opt_path
            )
            image_entries.append(
                {
                    "imageIndex": 0,
                    "sourceName": source_path.name,
                    "path": str(opt_path),
                    "mode": "photo",
                    "optMeta": opt_meta,
                }
            )

        if not image_entries and digital_blocks:
            return "\n\n".join(digital_blocks), []

        prompt = build_capture_vision_prompt(
            course_name=course_name or "Corso universitario",
            image_entries=image_entries,
            digital_text_blocks=digital_blocks,
            existing_titles=[],
            notation_md=notation_md,
        )
        add_dirs = [prep_dir]
        payload, _ = await agy_client.run_prompt_json(
            prompt=prompt,
            schema=CAPTURE_VISION_SCHEMA,
            model=model,
            cwd=str(prep_dir),
            purpose="source_vision_extract",
            add_dirs=add_dirs,
        )
        notes = payload.get("notes") or []
        parts_md: list[str] = []
        saved_figs: list[dict[str, Any]] = []
        src_imgs = [Path(e["path"]) for e in image_entries]

        for idx, n in enumerate(notes, start=1):
            md = str(n.get("markdown") or "").strip()
            if attachments_dir is not None and n.get("figures"):
                cropped = await asyncio.to_thread(
                    figures.extract_and_save_figures,
                    n.get("figures") or [],
                    src_imgs,
                    attachments_dir.parent,
                    source_id,
                    note_index=idx,
                    attachments_subdir=attachments_dir.name,
                )
                saved_figs.extend(cropped)
                md = figures.inject_figures_into_markdown(md, cropped)
            title = _clean_note_title(str(n.get("title") or ""))
            if title and len(notes) > 1:
                parts_md.append(f"## {title}\n\n{md}")
            elif md:
                parts_md.append(md)

        return "\n\n".join(parts_md).strip(), saved_figs


def save_capture_job_to_vault(
    job_id: str,
    *,
    course_id: str | None = None,
    target_lesson_id: str | None = None,
) -> dict[str, Any]:
    """Save a processed capture job into the Obsidian vault and Teo database."""
    with get_db() as conn:
        row = conn.execute("SELECT * FROM capture_jobs WHERE id = ?", (job_id,)).fetchone()
        if not row:
            raise LookupError(f"Job non trovato: {job_id}")
        job = dict(row)

        if job["status"] == "saved":
            saved_ids = json.loads(job.get("saved_lesson_ids_json") or "[]")
            saved_paths = json.loads(job.get("vault_paths_json") or "[]")
            return {
                "ok": True,
                "already_saved": True,
                "job_id": job_id,
                "course_id": course_id or job.get("course_id") or "",
                "saved_lesson_ids": saved_ids,
                "vault_paths": saved_paths,
                "vaultPaths": saved_paths,
                "message": "Job già salvato nel vault Obsidian.",
            }
        if job["status"] != "completed":
            raise ValueError(f"Il job non è pronto per il salvataggio (stato: {job['status']})")

        vault_raw = get_setting(conn, "vault_path", config.DEFAULT_VAULT_PATH)
        vault_root = Path(vault_raw).expanduser().resolve()
        if not vault_root.is_dir():
            raise FileNotFoundError(f"Vault Obsidian non trovato: {vault_root}")

        eff_course_id = course_id or job.get("course_id") or None
        ctx = _load_course_context(conn, eff_course_id, job.get("course_name") or "", vault_root)

        course_row = ctx["course_row"]
        course_name = ctx["course_name"]
        folder_rel = ctx["folder_rel"]

        if course_row is None:
            eff_course_id = new_id()
            ts_now = now_iso()
            conn.execute(
                "INSERT INTO courses (id, name, obsidian_folder, description, created_at) VALUES (?, ?, ?, ?, ?)",
                (eff_course_id, course_name, folder_rel, "", ts_now),
            )
        else:
            eff_course_id = course_row["id"]

        subject_dir = obsidian.safe_vault_path(vault_root, folder_rel)
        subject_dir.mkdir(parents=True, exist_ok=True)

        result_obj = json.loads(job["result_json"]) if job.get("result_json") else {}
        notes = result_obj.get("notes") or []
        if not notes:
            fallback_title = _clean_note_title(job.get("requested_title") or course_name or "Appunti") or "Appunti"
            notes = [
                {
                    "title": fallback_title,
                    "summary": "",
                    "markdown": job.get("markdown") or "",
                    "tags": json.loads(job.get("user_tags_json") or "[]"),
                    "aliases": [],
                    "figures": [],
                }
            ]

        prep_dir = config.CAPTURE_DIR / job_id / "prepared"
        source_images: list[Path] = []
        if prep_dir.is_dir():
            # Keep image index ordering consistent with img_XXXX / photo_XXXX naming
            for p in sorted(prep_dir.rglob("*.jpg")):
                source_images.append(p)
            # Re-index by explicit index encoded in filename if present
            indexed: dict[int, Path] = {}
            for p in source_images:
                m = re.search(r"(?:photo|img)_(\d+)", p.name)
                if m:
                    indexed[int(m.group(1))] = p
            if indexed:
                max_i = max(indexed.keys())
                source_images = [indexed.get(i, Path("")) for i in range(max_i + 1)]

        eff_target_lesson = target_lesson_id or job.get("target_lesson_id") or None
        saved_lesson_ids: list[str] = []
        vault_paths: list[str] = []
        now_str = now_iso()

        if eff_target_lesson:
            lrow = conn.execute("SELECT * FROM lessons WHERE id = ?", (eff_target_lesson,)).fetchone()
            if not lrow:
                raise LookupError(f"Lezione di destinazione non trovata: {eff_target_lesson}")
            lesson_dict = dict(lrow)

            combined_parts: list[str] = []
            for idx, n in enumerate(notes, start=1):
                md = str(n.get("markdown") or "").strip()
                saved_figs = figures.extract_and_save_figures(
                    n.get("figures") or [],
                    source_images,
                    subject_dir,
                    job_id,
                    note_index=idx,
                )
                md = figures.inject_figures_into_markdown(md, saved_figs)
                md, _ = vault_maintenance.normalize_wikilinks_text(md, vault_root, course_folder=folder_rel)
                t = str(n.get("title") or "").strip()
                combined_parts.append(f"## {t}\n\n{md}" if (t and len(notes) > 1) else md)

            combined_md = "\n\n".join(p for p in combined_parts if p).strip()
            src_id = new_id()
            src_label = job.get("requested_title") or (notes[0].get("title") if notes else "Appunti acquisiti")
            conn.execute(
                "INSERT INTO lesson_sources (id, lesson_id, source_type, label, path, extracted_md, created_at) "
                "VALUES (?, ?, 'capture_note', ?, ?, ?, ?)",
                (src_id, eff_target_lesson, src_label, f"capture://{job_id}", combined_md, now_str),
            )

            if not (lesson_dict.get("content_md") or "").strip() and combined_md:
                target_status = lesson_dict.get("status") or "da_fare"
                save_res = obsidian.save_lesson_to_vault(
                    vault_root=vault_root,
                    course_name=course_name,
                    course_folder=folder_rel,
                    obsidian_rel_path=lesson_dict.get("obsidian_rel_path") or "",
                    number_prefix=lesson_dict.get("number_prefix") or "",
                    title=lesson_dict["title"],
                    status=target_status,
                    content_md=combined_md,
                )
                conn.execute(
                    "UPDATE lessons SET content_md = ?, obsidian_rel_path = ?, status = ?, updated_at = ? WHERE id = ?",
                    (combined_md, save_res["rel_path"], target_status, now_str, eff_target_lesson),
                )
                vault_paths.append(save_res["rel_path"])

            saved_lesson_ids.append(eff_target_lesson)
        else:
            pos_row = conn.execute(
                "SELECT COALESCE(MAX(position), 0) AS m FROM lessons WHERE course_id = ?",
                (eff_course_id,),
            ).fetchone()
            next_pos = int(pos_row["m"]) + 1
            next_num = _next_number_prefix(subject_dir)
            slug_course = re.sub(r"[^a-z0-9]+", "-", course_name.lower()).strip("-") or "corso"
            user_tags = json.loads(job.get("user_tags_json") or "[]")

            for idx, n in enumerate(notes, start=1):
                raw_note_title = str(n.get("title") or job.get("requested_title") or "").strip()
                note_title = _clean_note_title(raw_note_title) or f"Lezione {next_num}"
                prefix_str = f"{next_num:03d}"
                next_num += 1

                md = str(n.get("markdown") or "").strip()
                saved_figs = figures.extract_and_save_figures(
                    n.get("figures") or [],
                    source_images,
                    subject_dir,
                    job_id,
                    note_index=idx,
                )
                md = figures.inject_figures_into_markdown(md, saved_figs)
                md, _ = vault_maintenance.normalize_wikilinks_text(md, vault_root, course_folder=folder_rel)

                raw_aliases = n.get("aliases") if isinstance(n.get("aliases"), list) else []
                clean_aliases = list(
                    dict.fromkeys(
                        ca
                        for a in raw_aliases
                        if (ca := obsidian.sanitize_obsidian_title(str(a or ""), fallback=""))
                    )
                )
                if not clean_aliases:
                    clean_aliases = [note_title]
                note_tags = list(dict.fromkeys(["lezione", "appunti", slug_course, "teo", *user_tags, *(n.get("tags") or [])]))
                meta: dict[str, Any] = {
                    "title": note_title,
                    "course": course_name,
                    "subject": course_name,
                    "tags": note_tags,
                    "aliases": clean_aliases,
                    "source": "Teo",
                    "created": now_str,
                    "updated": now_str,
                    "status": "da_fare",
                }
                if job.get("lesson_date"):
                    meta["date"] = job["lesson_date"]
                if n.get("summary"):
                    meta["summary"] = n["summary"]

                dest_path = _resolve_unique_note_path(subject_dir, prefix_str, note_title)
                final_text = obsidian.serialize_frontmatter(meta, md)
                _atomic_write_text(dest_path, final_text)
                rel_out = str(dest_path.relative_to(vault_root))
                vault_paths.append(rel_out)

                lid = new_id()
                conn.execute(
                    "INSERT INTO lessons (id, course_id, position, number_prefix, title, status, obsidian_rel_path, content_md, created_at, updated_at) "
                    "VALUES (?, ?, ?, ?, ?, 'da_fare', ?, ?, ?, ?)",
                    (lid, eff_course_id, next_pos, prefix_str, note_title, rel_out, md, now_str, now_str),
                )
                next_pos += 1
                saved_lesson_ids.append(lid)

        notation_delta = str(result_obj.get("notationDelta") or "").strip()
        if notation_delta and saved_lesson_ids:
            try:
                first_row = conn.execute(
                    "SELECT number_prefix FROM lessons WHERE id = ?",
                    (saved_lesson_ids[0],),
                ).fetchone()
                lesson_tag = (first_row["number_prefix"] if first_row else "") or "globale"
                merged_not, added_sym, added_conv = notation.merge_notation_delta(
                    ctx["notation_md"],
                    notation_delta,
                    lesson_tag=lesson_tag,
                    course_name=course_name,
                )
                if added_sym > 0 or added_conv > 0:
                    obsidian.save_course_notation(
                        vault_root=vault_root,
                        course_name=course_name,
                        course_folder=folder_rel,
                        content_md=merged_not,
                    )
                    conn.execute(
                        "UPDATE courses SET notation_md = ?, notation_updated_at = ? WHERE id = ?",
                        (merged_not.strip(), now_str, eff_course_id),
                    )
            except Exception as exc:
                logger.warning("Aggiornamento notazione da OCR saltato per job %s: %s", job_id, exc)

        conn.execute(
            "UPDATE capture_jobs SET status = 'saved', course_id = ?, course_name = ?, "
            "saved_lesson_ids_json = ?, vault_paths_json = ?, updated_at = ? WHERE id = ?",
            (
                eff_course_id,
                course_name,
                json.dumps(saved_lesson_ids, ensure_ascii=False),
                json.dumps(vault_paths, ensure_ascii=False),
                now_str,
                job_id,
            ),
        )

    try:
        if vault_paths:
            vault_maintenance.rebuild_subject_index(vault_root, folder_rel, course_name)
    except Exception:
        pass

    # Clean up temporary capture files once safely written to vault + DB
    job_dir = config.CAPTURE_DIR / job_id
    if job_dir.is_dir():
        shutil.rmtree(job_dir, ignore_errors=True)

    try:
        sync_client.schedule_push()
    except Exception:
        pass

    return {
        "ok": True,
        "job_id": job_id,
        "course_id": eff_course_id,
        "saved_lesson_ids": saved_lesson_ids,
        "vault_paths": vault_paths,
        "vaultPaths": vault_paths,
        "message": f"Salvate {len(vault_paths)} note nel vault Obsidian.",
    }


class CaptureWorker:
    """Background worker processing uploaded capture_jobs via agy Vision."""

    def __init__(self, poll_interval: float = 1.5) -> None:
        self.poll_interval = poll_interval
        self._wake_event = asyncio.Event()
        self._stop_event = asyncio.Event()
        self._task: asyncio.Task | None = None

    def start(self) -> None:
        if self._task is None or self._task.done():
            self._recover_stale_processing_jobs()
            self._stop_event.clear()
            self._task = asyncio.create_task(self._run_loop())

    def _recover_stale_processing_jobs(self) -> None:
        try:
            with get_db() as conn:
                conn.execute(
                    "UPDATE capture_jobs SET status = 'uploaded', updated_at = ? WHERE status = 'processing'",
                    (now_iso(),),
                )
        except Exception as exc:
            logger.warning("Impossibile recuperare job in processing: %s", exc)

    async def stop(self) -> None:
        self._stop_event.set()
        self._wake_event.set()
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None

    def wake(self) -> None:
        self._wake_event.set()

    async def _run_loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                job_id = await asyncio.to_thread(self._claim_next_job)
                if job_id:
                    await self.process_job(job_id)
                    continue
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.exception("Errore nel loop CaptureWorker: %s", exc)

            self._wake_event.clear()
            try:
                await asyncio.wait_for(self._wake_event.wait(), timeout=self.poll_interval)
            except asyncio.TimeoutError:
                pass

    def _claim_next_job(self) -> str | None:
        with get_db() as conn:
            row = conn.execute(
                "SELECT id FROM capture_jobs WHERE status = 'uploaded' ORDER BY created_at ASC LIMIT 1"
            ).fetchone()
            if not row:
                return None
            jid = row["id"]
            conn.execute(
                "UPDATE capture_jobs SET status = 'processing', error = NULL, updated_at = ? WHERE id = ?",
                (now_iso(), jid),
            )
            return jid

    async def process_job(self, job_id: str) -> None:
        with get_db() as conn:
            row = conn.execute("SELECT * FROM capture_jobs WHERE id = ?", (job_id,)).fetchone()
            if not row:
                return
            job = dict(row)
            if job["status"] == "cancelled":
                return
            conn.execute(
                "UPDATE capture_jobs SET status = 'processing', error = NULL, updated_at = ? WHERE id = ?",
                (now_iso(), job_id),
            )
            vault_raw = get_setting(conn, "vault_path", config.DEFAULT_VAULT_PATH)
            vault_root = Path(vault_raw).expanduser().resolve()
            vision_model = (
                (job.get("model") or "").strip()
                or get_setting(conn, "vision_model", config.DEFAULT_VISION_MODEL)
                or config.DEFAULT_VISION_MODEL
            )
            auto_save = get_setting(conn, "auto_save_capture", "false").lower() == "true"
            ctx = _load_course_context(conn, job.get("course_id"), job.get("course_name") or "", vault_root)

        work_dir = config.CAPTURE_DIR / job_id
        source_files = json.loads(job.get("source_files_json") or "[]")
        user_tags = json.loads(job.get("user_tags_json") or "[]")

        try:
            image_entries, digital_chunks, prep_stats = await asyncio.to_thread(
                _prepare_job_inputs, source_files, work_dir
            )
            if not image_entries and not digital_chunks:
                raise ValueError("Nessuna immagine o pagina PDF valida da analizzare.")

            # Group into analysis parts if PDF has many pages or many images
            max_imgs_per_call = max(6, config.PDF_PAGES_PER_ANALYSIS)
            parts_results: list[dict[str, Any]] = []
            total_usage = {"inputTokens": 0, "outputTokens": 0, "cachedInputTokens": 0}

            if len(image_entries) <= max_imgs_per_call and len(digital_chunks) <= config.PDF_PAGES_PER_ANALYSIS:
                chunks = [(image_entries, digital_chunks)]
            else:
                num_parts = min(
                    config.PDF_MAX_ANALYSIS_PARTS,
                    max(
                        1,
                        math.ceil(max(len(image_entries), 1) / float(max_imgs_per_call)),
                        math.ceil(max(len(digital_chunks), 1) / float(max(1, config.PDF_PAGES_PER_ANALYSIS))),
                    ),
                )
                img_step = max(1, math.ceil(len(image_entries) / float(num_parts))) if image_entries else 0
                txt_step = max(1, math.ceil(len(digital_chunks) / float(num_parts))) if digital_chunks else 0
                chunks = []
                for i in range(num_parts):
                    sub_imgs = image_entries[i * img_step : (i + 1) * img_step] if img_step else []
                    sub_txt = digital_chunks[i * txt_step : (i + 1) * txt_step] if txt_step else []
                    if sub_imgs or sub_txt:
                        chunks.append((sub_imgs, sub_txt))

            prep_dir = work_dir / "prepared"
            running_notation_md = ctx["notation_md"]
            for idx, (sub_imgs, sub_txt) in enumerate(chunks, start=1):
                part_lbl = f"{idx}/{len(chunks)}" if len(chunks) > 1 else ""
                txt_blocks = [
                    f"[{c['sourceName']} pag. {c['pageNumber']}]\n{c['text']}" for c in sub_txt
                ]
                prompt = build_capture_vision_prompt(
                    course_name=ctx["course_name"],
                    image_entries=sub_imgs,
                    digital_text_blocks=txt_blocks,
                    existing_titles=ctx["existing_titles"],
                    notation_md=running_notation_md,
                    requested_title=job.get("requested_title") or "",
                    lesson_date=job.get("lesson_date") or "",
                    user_tags=user_tags,
                    user_notes=job.get("user_notes") or "",
                    part_label=part_lbl,
                )
                payload, usage = await agy_client.run_prompt_json(
                    prompt=prompt,
                    schema=CAPTURE_VISION_SCHEMA,
                    model=vision_model,
                    cwd=str(prep_dir if prep_dir.is_dir() else work_dir),
                    purpose="capture_vision",
                    add_dirs=[prep_dir] if prep_dir.is_dir() else None,
                )
                parts_results.append(payload)
                part_delta = str((payload or {}).get("notationDelta") or "").strip()
                if part_delta:
                    try:
                        running_notation_md, _, _ = notation.merge_notation_delta(
                            running_notation_md,
                            part_delta,
                            lesson_tag="ocr",
                            course_name=ctx["course_name"],
                        )
                    except Exception:
                        pass
                total_usage["inputTokens"] += int(usage.get("input_tokens") or usage.get("inputTokens") or 0)
                total_usage["outputTokens"] += int(usage.get("output_tokens") or usage.get("outputTokens") or 0)
                total_usage["cachedInputTokens"] += int(
                    usage.get("cache_read_tokens") or usage.get("cachedInputTokens") or 0
                )

            merged = _merge_chunk_results(parts_results, ctx["course_name"])
            notes = merged.get("notes") or []

            all_links: list[dict[str, Any]] = []
            seen_link_targets: set[str] = set()
            for n in notes:
                norm_md, _ = vault_maintenance.normalize_wikilinks_text(
                    n.get("markdown") or "",
                    vault_root,
                    course_folder=ctx["folder_rel"],
                )
                n["markdown"] = norm_md
                _, n_links = verify_wikilinks(norm_md, vault_root)
                for lk in n_links:
                    if lk["target"] not in seen_link_targets:
                        seen_link_targets.add(lk["target"])
                        all_links.append(lk)

            combined_md = "\n\n---\n\n".join(
                f"# {n.get('title', 'Nota')}\n\n{n.get('markdown', '')}" if len(notes) > 1 else str(n.get("markdown") or "")
                for n in notes
            ).strip()

            merged["links"] = all_links
            merged["ai"] = {
                "modelUsed": vision_model,
                "usage": total_usage,
                "imageProcessing": prep_stats["imageProcessing"],
                "pdf": prep_stats["pdf"],
            }

            extracted_text = "\n\n".join(c["text"] for c in digital_chunks)[:50000]
            warnings = merged.get("warnings") or []
            confidence = merged.get("confidence")
            now_str = now_iso()

            with get_db() as conn:
                cur_row = conn.execute("SELECT status FROM capture_jobs WHERE id = ?", (job_id,)).fetchone()
                if cur_row and cur_row["status"] == "cancelled":
                    return
                conn.execute(
                    "UPDATE capture_jobs SET status = 'completed', extracted_text = ?, markdown = ?, "
                    "result_json = ?, warnings_json = ?, confidence = ?, error = NULL, "
                    "processed_at = ?, updated_at = ? WHERE id = ?",
                    (
                        extracted_text,
                        combined_md,
                        json.dumps(merged, ensure_ascii=False),
                        json.dumps(warnings, ensure_ascii=False),
                        confidence,
                        now_str,
                        now_str,
                        job_id,
                    ),
                )

            if auto_save:
                await asyncio.to_thread(save_capture_job_to_vault, job_id)

        except Exception as exc:
            logger.exception("Errore elaborazione job %s: %s", job_id, exc)
            with get_db() as conn:
                conn.execute(
                    "UPDATE capture_jobs SET status = 'failed', error = ?, updated_at = ? WHERE id = ?",
                    (str(exc), now_iso(), job_id),
                )


capture_worker = CaptureWorker()
