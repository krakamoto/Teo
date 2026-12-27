from __future__ import annotations

import os
import re
import tempfile
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from . import obsidian

INDEX_FILENAME = "_Indice.md"

_WIKILINK_FULL_RE = re.compile(r"(!?)\[\[([^\]|#]+)(#[^\]|]+)?(\|[^\]]+)?\]\]")
_WIKILINK_PROTECTED_RE = re.compile(
    r"(```[\s\S]*?```|~~~[\s\S]*?~~~|`[^`\n]+`)|(!?)\[\[([^\]|#]+)(#[^\]|]+)?(\|[^\]]+)?\]\]"
)
_HEADING_RE = re.compile(r"^#{1,6}\s+", re.MULTILINE)


def _atomic_write(dest: Path, content: str) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".teo_vm_", suffix=".md", dir=str(dest.parent))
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


def _iter_vault_md_files(root: Path, folder: str = "") -> list[Path]:
    target = obsidian.safe_vault_path(root, folder) if folder else root
    if not target.is_dir():
        return []
    files: list[Path] = []
    for cur, _, filenames in obsidian.root_walk(target):
        for fname in filenames:
            if not fname.endswith(".md"):
                continue
            if fname.lower() in obsidian.IGNORED_NOTE_NAMES or ".bak" in fname.lower():
                continue
            files.append(cur / fname)
    files.sort(key=lambda p: str(p.relative_to(root)).lower())
    return files


def _extract_summary(meta: dict[str, Any], body: str) -> str:
    if isinstance(meta.get("summary"), str) and meta["summary"].strip():
        return meta["summary"].strip()
    for line in (body or "").splitlines():
        s = line.strip()
        if not s or s.startswith("#") or s.startswith(">") or s.startswith("![") or s.startswith("---"):
            continue
        return s[:180] + ("..." if len(s) > 180 else "")
    return ""


def _canonical_subject_notes(subject_dir: Path) -> list[dict[str, Any]]:
    """Collect canonical notes in subject_dir, preferring numbered notes over unnumbered duplicates."""
    raw_entries: list[dict[str, Any]] = []
    for cur, _, filenames in obsidian.root_walk(subject_dir):
        for fname in filenames:
            if not fname.endswith(".md"):
                continue
            if fname.lower() in obsidian.IGNORED_NOTE_NAMES or ".bak" in fname.lower():
                continue
            fpath = cur / fname
            raw = fpath.read_text(encoding="utf-8", errors="replace")
            meta, body = obsidian.parse_frontmatter(raw)
            prefix, stem_title = obsidian.split_prefix_and_title(fpath.stem)
            title = str(meta.get("title") or stem_title).strip()
            norm_key = obsidian.normalize_title(stem_title or title)
            tags = meta.get("tags") if isinstance(meta.get("tags"), list) else []
            links = [m.group(2).strip() for m in _WIKILINK_FULL_RE.finditer(body) if not m.group(1)]
            headings = len(_HEADING_RE.findall(body))
            rel_sub = str(fpath.relative_to(subject_dir))
            raw_entries.append(
                {
                    "path": fpath,
                    "rel_sub": rel_sub,
                    "stem": fpath.stem,
                    "prefix": prefix,
                    "is_numbered": prefix.isdigit(),
                    "title": title,
                    "norm_key": norm_key,
                    "summary": _extract_summary(meta, body),
                    "tags": [str(t).strip() for t in tags if str(t).strip()],
                    "links": links,
                    "headings": headings,
                }
            )

    by_norm: dict[str, list[dict[str, Any]]] = {}
    for item in raw_entries:
        key = item["norm_key"] or item["stem"].lower()
        by_norm.setdefault(key, []).append(item)

    canonical: list[dict[str, Any]] = []
    for group in by_norm.values():
        numbered = [g for g in group if g["is_numbered"]]
        if numbered:
            numbered.sort(key=lambda g: (int(g["prefix"]), g["stem"].lower()))
            canonical.extend(numbered)
        else:
            canonical.extend(group)

    canonical.sort(
        key=lambda g: (
            0 if g["is_numbered"] else 1,
            int(g["prefix"]) if g["is_numbered"] else 0,
            g["stem"].lower(),
        )
    )
    return canonical


def rebuild_subject_index(
    vault_root: Path,
    folder_rel: str,
    subject_name: str = "",
) -> dict[str, Any]:
    """Generate or update `<folder_rel>/_Indice.md` with canonical notes, stats, and tags."""
    root = vault_root.expanduser().resolve()
    if not root.is_dir():
        raise FileNotFoundError(f"Vault Obsidian non trovato: {root}")
    target_dir = obsidian.safe_vault_path(root, folder_rel)
    if not target_dir.is_dir():
        raise FileNotFoundError(f"Cartella materia non trovata: {folder_rel}")

    notes = _canonical_subject_notes(target_dir)
    subj_title = subject_name.strip() or target_dir.name
    now_str = datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")

    total_links = sum(len(n["links"]) for n in notes)
    total_headings = sum(n["headings"] for n in notes)
    tag_counts = Counter(t for n in notes for t in n["tags"] if t.lower() not in {"lezione", "appunti", "teo"})

    lines: list[str] = [
        f"# Indice — {subj_title}",
        "",
        f"- **Note canoniche**: {len(notes)}",
        f"- **Wikilink totali**: {total_links}",
        f"- **Sezioni (heading)**: {total_headings}",
    ]
    if tag_counts:
        top_tags = ", ".join(f"`#{t}` ({c})" for t, c in tag_counts.most_common(12))
        lines.append(f"- **Tag ricorrenti**: {top_tags}")

    lines.extend(["", "## Elenco delle note", ""])
    if not notes:
        lines.append("_Nessuna nota presente in questa cartella._")
    else:
        for n in notes:
            line = f"- [[{n['stem']}]]"
            if n["summary"]:
                line += f" — {n['summary']}"
            lines.append(line)

    meta = {
        "title": f"Indice — {subj_title}",
        "subject": subj_title,
        "generated_by": "Teo",
        "updated": now_str,
        "note_count": len(notes),
    }
    index_path = target_dir / INDEX_FILENAME
    _atomic_write(index_path, obsidian.serialize_frontmatter(meta, "\n".join(lines)))

    return {
        "folder": folder_rel,
        "index_rel_path": str(index_path.relative_to(root)),
        "note_count": len(notes),
        "total_links": total_links,
        "total_headings": total_headings,
    }


def rebuild_all_indexes(
    vault_root: Path,
    folder: str = "",
) -> dict[str, Any]:
    """Rebuild `_Indice.md` for a specific folder or every folder containing notes in the vault."""
    root = vault_root.expanduser().resolve()
    if not root.is_dir():
        raise FileNotFoundError(f"Vault Obsidian non trovato: {root}")

    if folder.strip():
        res = rebuild_subject_index(root, folder.strip())
        return {"ok": True, "subjects": 1, "details": [res]}

    details: list[dict[str, Any]] = []
    for cur, _, filenames in obsidian.root_walk(root):
        if cur == root:
            continue
        has_md = any(
            f.endswith(".md") and f.lower() not in obsidian.IGNORED_NOTE_NAMES and ".bak" not in f.lower()
            for f in filenames
        )
        if has_md:
            rel = str(cur.relative_to(root))
            details.append(rebuild_subject_index(root, rel))

    return {"ok": True, "subjects": len(details), "details": details}


def _build_vault_target_index(root: Path) -> tuple[set[str], dict[str, str]]:
    """Return (existing_targets_lower, canonical_stem_by_alias) across the entire vault."""
    existing: set[str] = set()
    numbered_by_norm: dict[str, tuple[int, str]] = {}
    unnumbered_by_norm: dict[str, str] = {}

    for cur, _, filenames in obsidian.root_walk(root):
        for fname in filenames:
            if ".bak" in fname.lower():
                continue
            fpath = cur / fname
            rel_str = str(fpath.relative_to(root))
            existing.add(fname.lower())
            existing.add(rel_str.lower())
            if not fname.endswith(".md"):
                continue
            if fname.lower() in obsidian.IGNORED_NOTE_NAMES:
                continue

            stem = fpath.stem
            existing.add(stem.lower())
            prefix, clean_title = obsidian.split_prefix_and_title(stem)
            norm = obsidian.normalize_title(clean_title or stem)
            if prefix.isdigit():
                num_val = int(prefix)
                prev = numbered_by_norm.get(norm)
                if prev is None or num_val < prev[0]:
                    numbered_by_norm[norm] = (num_val, stem)
            else:
                unnumbered_by_norm.setdefault(norm, stem)

            try:
                head = fpath.read_text(encoding="utf-8", errors="replace")[:3000]
                meta, _ = obsidian.parse_frontmatter(head)
                yaml_title = meta.get("title")
                if isinstance(yaml_title, str) and yaml_title.strip():
                    ynorm = obsidian.normalize_title(yaml_title)
                    if prefix.isdigit():
                        numbered_by_norm.setdefault(ynorm, (int(prefix), stem))
                    else:
                        unnumbered_by_norm.setdefault(ynorm, stem)
                aliases = meta.get("aliases")
                if isinstance(aliases, list):
                    for a in aliases:
                        if isinstance(a, str) and a.strip():
                            anorm = obsidian.normalize_title(a)
                            if prefix.isdigit():
                                numbered_by_norm.setdefault(anorm, (int(prefix), stem))
                            else:
                                unnumbered_by_norm.setdefault(anorm, stem)
            except Exception:
                pass

    canonical_map: dict[str, str] = {}
    for norm, (_, stem) in numbered_by_norm.items():
        canonical_map[norm] = stem
        existing.add(norm)
    for norm, stem in unnumbered_by_norm.items():
        if norm not in canonical_map:
            canonical_map[norm] = stem
        existing.add(norm)

    return existing, canonical_map


def clean_broken_wikilinks(
    vault_root: Path,
    *,
    folder: str = "",
    dry_run: bool = True,
    rebuild_indexes: bool = False,
) -> dict[str, Any]:
    """Convert orphan [[wikilinks]] (non-embed) to plain text, leaving existing notes & attachments intact."""
    root = vault_root.expanduser().resolve()
    if not root.is_dir():
        raise FileNotFoundError(f"Vault Obsidian non trovato: {root}")

    existing_targets, _ = _build_vault_target_index(root)
    md_files = _iter_vault_md_files(root, folder)

    changes: list[dict[str, Any]] = []
    removed_total = 0

    for fpath in md_files:
        raw = fpath.read_text(encoding="utf-8", errors="replace")
        removed_in_file: list[str] = []

        def _replace(match: re.Match[str]) -> str:
            if match.group(1) is not None:
                return match.group(0)
            bang, target, _heading, alias = match.group(2), match.group(3), match.group(4), match.group(5)
            if bang == "!":
                return match.group(0)
            clean_t = target.strip()
            norm_t = obsidian.normalize_title(clean_t)
            t_stem = Path(clean_t).stem.lower()
            if (
                clean_t.lower() in existing_targets
                or t_stem in existing_targets
                or (norm_t and norm_t in existing_targets)
            ):
                return match.group(0)
            removed_in_file.append(clean_t)
            if alias and alias.startswith("|"):
                return alias[1:].strip() or clean_t
            return clean_t

        new_raw = _WIKILINK_PROTECTED_RE.sub(_replace, raw)
        if removed_in_file and new_raw != raw:
            rel = str(fpath.relative_to(root))
            changes.append({"rel_path": rel, "removed": removed_in_file})
            removed_total += len(removed_in_file)
            if not dry_run:
                obsidian.backup_vault_file(root, fpath)
                _atomic_write(fpath, new_raw)

    if not dry_run and rebuild_indexes:
        rebuild_all_indexes(root, folder=folder)

    return {
        "ok": True,
        "dry_run": dry_run,
        "changed_files": len(changes),
        "removed_links": removed_total,
        "changes": changes,
    }


def _build_canonical_lookup(search_root: Path) -> tuple[set[str], dict[str, str]]:
    """Return (exact_numbered_stems_lower, canonical_stem_by_norm) for markdown notes under search_root."""
    exact_numbered: set[str] = set()
    numbered_by_norm: dict[str, tuple[int, str]] = {}
    unnumbered_by_norm: dict[str, str] = {}

    if not search_root.is_dir():
        return exact_numbered, {}

    def _register(norm_key: str, prefix: str, stem: str) -> None:
        if not norm_key:
            return
        if prefix.isdigit():
            num_val = int(prefix)
            prev = numbered_by_norm.get(norm_key)
            if prev is None or num_val < prev[0]:
                numbered_by_norm[norm_key] = (num_val, stem)
        else:
            unnumbered_by_norm.setdefault(norm_key, stem)

    for cur, _, filenames in obsidian.root_walk(search_root):
        for fname in filenames:
            if ".bak" in fname.lower() or not fname.endswith(".md"):
                continue
            if fname.lower() in obsidian.IGNORED_NOTE_NAMES:
                continue
            fpath = cur / fname
            stem = fpath.stem
            prefix, clean_title = obsidian.split_prefix_and_title(stem)
            if prefix.isdigit():
                exact_numbered.add(stem.lower())
            _register(obsidian.normalize_title(clean_title or stem), prefix, stem)
            _register(obsidian.normalize_title(stem), prefix, stem)
            try:
                head = fpath.read_text(encoding="utf-8", errors="replace")[:3000]
                meta, _ = obsidian.parse_frontmatter(head)
                yaml_title = meta.get("title")
                if isinstance(yaml_title, str) and yaml_title.strip():
                    _register(obsidian.normalize_title(yaml_title), prefix, stem)
                aliases = meta.get("aliases")
                if isinstance(aliases, list):
                    for a in aliases:
                        if isinstance(a, str) and a.strip():
                            _register(obsidian.normalize_title(a), prefix, stem)
            except Exception:
                pass

    canonical_map: dict[str, str] = {}
    for norm, (_, stem) in numbered_by_norm.items():
        canonical_map[norm] = stem
    for norm, stem in unnumbered_by_norm.items():
        if norm not in canonical_map:
            canonical_map[norm] = stem
    return exact_numbered, canonical_map


def _rewrite_canonical_wikilinks(
    raw: str,
    *,
    primary_exact: set[str],
    primary_map: dict[str, str],
    fallback_exact: set[str],
    fallback_map: dict[str, str],
) -> tuple[str, list[dict[str, str]]]:
    """Rewrite [[wikilinks]] outside code blocks/inline code to canonical vault stems."""
    if not raw or "[[" not in raw:
        return raw, []

    updates: list[dict[str, str]] = []

    def _replace(match: re.Match[str]) -> str:
        if match.group(1) is not None:
            return match.group(0)
        bang, target, heading, alias = match.group(2), match.group(3), match.group(4), match.group(5)
        if bang == "!":
            return match.group(0)
        clean_t = target.strip()
        if not clean_t:
            return match.group(0)
        low_t = clean_t.lower()
        if low_t in primary_exact or low_t in fallback_exact:
            return match.group(0)

        _, clean_title = obsidian.split_prefix_and_title(clean_t)
        norm_clean = obsidian.normalize_title(clean_title or clean_t)
        norm_full = obsidian.normalize_title(clean_t)

        canonical_stem = (
            primary_map.get(norm_clean)
            or primary_map.get(norm_full)
            or fallback_map.get(norm_clean)
            or fallback_map.get(norm_full)
        )
        if not canonical_stem or canonical_stem == clean_t:
            return match.group(0)
        updates.append({"from": clean_t, "to": canonical_stem})
        return f"[[{canonical_stem}{heading or ''}{alias or ''}]]"

    new_raw = _WIKILINK_PROTECTED_RE.sub(_replace, raw)
    return new_raw, updates


def normalize_wikilinks_text(
    markdown: str,
    vault_root: Path,
    *,
    course_folder: str = "",
) -> tuple[str, list[dict[str, str]]]:
    """Normalize [[wikilinks]] in a Markdown string against real Obsidian files on disk."""
    if not markdown or "[[" not in markdown:
        return markdown, []
    root = vault_root.expanduser().resolve()
    if not root.is_dir():
        return markdown, []

    vault_exact, vault_map = _build_canonical_lookup(root)
    course_exact: set[str] = set()
    course_map: dict[str, str] = {}
    if course_folder and course_folder.strip():
        try:
            cdir = obsidian.safe_vault_path(root, course_folder)
            if cdir.is_dir():
                course_exact, course_map = _build_canonical_lookup(cdir)
        except ValueError:
            pass

    return _rewrite_canonical_wikilinks(
        markdown,
        primary_exact=course_exact,
        primary_map=course_map,
        fallback_exact=vault_exact,
        fallback_map=vault_map,
    )


def normalize_wikilinks(
    vault_root: Path,
    *,
    folder: str = "",
    dry_run: bool = True,
    rebuild_indexes: bool = False,
) -> dict[str, Any]:
    """Normalize [[wikilinks]] to canonical numbered filenames (e.g. [[Limiti]] -> [[001 Limiti]])."""
    root = vault_root.expanduser().resolve()
    if not root.is_dir():
        raise FileNotFoundError(f"Vault Obsidian non trovato: {root}")

    vault_exact, vault_map = _build_canonical_lookup(root)
    dir_lookup_cache: dict[Path, tuple[set[str], dict[str, str]]] = {}

    def _get_dir_lookup(dir_path: Path) -> tuple[set[str], dict[str, str]]:
        if dir_path == root:
            return vault_exact, vault_map
        if dir_path not in dir_lookup_cache:
            dir_lookup_cache[dir_path] = _build_canonical_lookup(dir_path)
        return dir_lookup_cache[dir_path]

    md_files = _iter_vault_md_files(root, folder)

    changes: list[dict[str, Any]] = []
    updated_links = 0

    for fpath in md_files:
        raw = fpath.read_text(encoding="utf-8", errors="replace")
        primary_exact, primary_map = _get_dir_lookup(fpath.parent)
        new_raw, file_updates = _rewrite_canonical_wikilinks(
            raw,
            primary_exact=primary_exact,
            primary_map=primary_map,
            fallback_exact=vault_exact,
            fallback_map=vault_map,
        )
        if file_updates and new_raw != raw:
            rel = str(fpath.relative_to(root))
            changes.append({"rel_path": rel, "updates": file_updates})
            updated_links += len(file_updates)
            if not dry_run:
                obsidian.backup_vault_file(root, fpath)
                _atomic_write(fpath, new_raw)

    if not dry_run and rebuild_indexes:
        rebuild_all_indexes(root, folder=folder)

    return {
        "ok": True,
        "dry_run": dry_run,
        "changed_files": len(changes),
        "updated_links": updated_links,
        "changes": changes,
    }


def _rewrite_wikilinks_text(raw: str, stem_map: dict[str, str]) -> tuple[str, int]:
    """Rewrite non-embed [[wikilinks]] matching keys in stem_map and return (new_text, hits)."""
    if not raw or not stem_map:
        return raw, 0
    hits = 0

    def _replace(match: re.Match[str]) -> str:
        nonlocal hits
        if match.group(1) is not None:
            return match.group(0)
        bang, target, heading, alias = match.group(2), match.group(3), match.group(4), match.group(5)
        if bang == "!":
            return match.group(0)
        clean_t = target.strip()
        if clean_t in stem_map:
            hits += 1
            return f"[[{stem_map[clean_t]}{heading or ''}{alias or ''}]]"
        return match.group(0)

    new_raw = _WIKILINK_PROTECTED_RE.sub(_replace, raw)
    return new_raw, hits


def renumber_notes(
    vault_root: Path,
    *,
    folder: str,
    dry_run: bool = True,
    conn=None,
) -> dict[str, Any]:
    """Renumber numbered notes sequentially (001, 002, ...) without gaps and update wikilinks + DB."""
    root = vault_root.expanduser().resolve()
    if not root.is_dir():
        raise FileNotFoundError(f"Vault Obsidian non trovato: {root}")

    target_dir = obsidian.safe_vault_path(root, folder)
    if not target_dir.is_dir():
        raise FileNotFoundError(f"Cartella materia non trovata: {folder}")

    numbered_files: list[tuple[int, Path, str]] = []
    for entry in sorted(target_dir.iterdir()):
        if not entry.is_file() or not entry.name.endswith(".md"):
            continue
        if entry.name.lower() in obsidian.IGNORED_NOTE_NAMES or ".bak" in entry.name.lower():
            continue
        prefix, clean_title = obsidian.split_prefix_and_title(entry.stem)
        if prefix.isdigit():
            numbered_files.append((int(prefix), entry, clean_title))

    numbered_files.sort(key=lambda item: (item[0], item[1].name.lower()))

    renames: list[dict[str, str]] = []
    stem_map: dict[str, str] = {}
    rel_map: dict[str, str] = {}
    prefix_by_new_rel: dict[str, str] = {}

    for idx, (_, old_path, clean_title) in enumerate(numbered_files, start=1):
        new_prefix = f"{idx:03d}"
        safe_title = obsidian.sanitize_filename(clean_title)
        new_name = f"{new_prefix} {safe_title}.md"
        if old_path.name == new_name:
            continue
        new_path = target_dir / new_name
        old_rel = str(old_path.relative_to(root))
        new_rel = str(new_path.relative_to(root))
        renames.append(
            {
                "old_rel_path": old_rel,
                "new_rel_path": new_rel,
                "old_stem": old_path.stem,
                "new_stem": new_path.stem,
                "new_prefix": new_prefix,
            }
        )
        stem_map[old_path.stem] = new_path.stem
        rel_map[old_rel] = new_rel
        prefix_by_new_rel[new_rel] = new_prefix

    all_md = _iter_vault_md_files(root)
    link_updates: list[dict[str, Any]] = []
    for fpath in all_md:
        raw = fpath.read_text(encoding="utf-8", errors="replace")
        new_raw, hits = _rewrite_wikilinks_text(raw, stem_map)
        if hits > 0 and new_raw != raw:
            rel_str = str(fpath.relative_to(root))
            link_updates.append({"rel_path": rel_str, "count": hits, "_new_raw": new_raw})

    if not dry_run and renames:
        # Two-phase rename to avoid collisions when e.g. 002 -> 001 while 001 -> 003
        temp_moves: list[tuple[Path, Path]] = []
        for idx, item in enumerate(renames):
            src = root / item["old_rel_path"]
            tmp = src.with_name(f".teo_renum_{os.getpid()}_{idx}_{src.name}")
            os.replace(src, tmp)
            temp_moves.append((tmp, root / item["new_rel_path"]))
        for tmp, dst in temp_moves:
            os.replace(tmp, dst)

        for lu in link_updates:
            orig_rel = lu["rel_path"]
            effective_rel = rel_map.get(orig_rel, orig_rel)
            target_f = root / effective_rel
            if target_f.is_file():
                obsidian.backup_vault_file(root, target_f)
                _atomic_write(target_f, lu["_new_raw"])

        if conn is not None:
            ts = datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
            for old_rel, new_rel in rel_map.items():
                new_pref = prefix_by_new_rel[new_rel]
                conn.execute(
                    "UPDATE lessons SET obsidian_rel_path = ?, number_prefix = ?, updated_at = ? WHERE obsidian_rel_path = ?",
                    (new_rel, new_pref, ts, old_rel),
                )

        rebuild_subject_index(root, folder)

    return {
        "ok": True,
        "dry_run": dry_run,
        "folder": folder,
        "renamed_count": len(renames),
        "renames": renames,
        "updated_link_files": [{"rel_path": lu["rel_path"], "count": lu["count"]} for lu in link_updates],
    }


def realign_course_lessons(
    conn,
    *,
    vault_root: Path,
    course: dict[str, Any],
    dry_run: bool = True,
    remove_missing: bool = True,
    rename_obsidian: bool = True,
) -> dict[str, Any]:
    """Realign course lessons in Teo timeline order (001, 002...), optionally removing orphan notes and renaming Obsidian files + wikilinks."""
    from .db import now_iso, record_deletion_cascade

    root = vault_root.expanduser().resolve()
    vault_available = root.is_dir()

    rows = conn.execute(
        "SELECT * FROM lessons WHERE course_id = ? ORDER BY position ASC, created_at ASC, id ASC",
        (course["id"],),
    ).fetchall()
    lessons = [dict(r) for r in rows]

    missing_lessons: list[dict[str, Any]] = []
    missing_ids: set[str] = set()
    if vault_available:
        for lesson in lessons:
            rel = (lesson.get("obsidian_rel_path") or "").strip()
            if not rel:
                continue
            is_missing = False
            try:
                target = obsidian.safe_vault_path(root, rel)
                is_missing = not target.is_file()
            except ValueError:
                is_missing = True
            if is_missing:
                missing_ids.add(lesson["id"])
                missing_lessons.append(
                    {
                        "id": lesson["id"],
                        "title": lesson["title"],
                        "position": lesson.get("position"),
                        "number_prefix": lesson.get("number_prefix") or "",
                        "obsidian_rel_path": rel,
                    }
                )

    kept_lessons = [
        lesson
        for lesson in lessons
        if not (remove_missing and lesson["id"] in missing_ids)
    ]

    existing_source_paths: dict[str, Path] = {}
    if vault_available and rename_obsidian:
        for lesson in kept_lessons:
            old_rel = (lesson.get("obsidian_rel_path") or "").strip()
            if not old_rel:
                continue
            try:
                candidate = obsidian.safe_vault_path(root, old_rel)
                if candidate.is_file():
                    existing_source_paths[lesson["id"]] = candidate
            except ValueError:
                continue

    all_source_paths = set(existing_source_paths.values())
    reserved_targets: set[Path] = set()

    renumbers: list[dict[str, Any]] = []
    skipped_renames: list[dict[str, Any]] = []
    stem_map: dict[str, str] = {}
    rel_map: dict[str, str] = {}

    for idx, lesson in enumerate(kept_lessons, start=1):
        new_position = idx
        new_prefix = f"{idx:03d}"
        old_position = lesson.get("position")
        old_prefix = (lesson.get("number_prefix") or "").strip()
        old_rel = (lesson.get("obsidian_rel_path") or "").strip()
        new_rel = old_rel
        old_stem = ""
        new_stem = ""
        will_rename_file = False

        old_path = existing_source_paths.get(lesson["id"])
        if old_path is not None:
            old_stem = old_path.stem
            _, raw_clean_title = obsidian.split_prefix_and_title(old_stem)
            clean_title = obsidian.sanitize_filename(raw_clean_title or lesson.get("title") or "Lezione")
            new_name = f"{new_prefix} {clean_title}.md"
            new_path = old_path.parent / new_name
            candidate_rel = str(new_path.relative_to(root))

            if new_path != old_path:
                if (new_path.exists() and new_path not in all_source_paths) or (new_path in reserved_targets):
                    skipped_renames.append(
                        {
                            "id": lesson["id"],
                            "title": lesson["title"],
                            "old_rel_path": old_rel,
                            "target_rel_path": candidate_rel,
                            "reason": "file_collision",
                        }
                    )
                else:
                    reserved_targets.add(new_path)
                    new_rel = candidate_rel
                    new_stem = new_path.stem
                    will_rename_file = True
                    stem_map[old_stem] = new_stem
                    rel_map[old_rel] = new_rel
            else:
                reserved_targets.add(new_path)
                new_stem = old_stem

        if old_position != new_position or old_prefix != new_prefix or old_rel != new_rel:
            renumbers.append(
                {
                    "id": lesson["id"],
                    "title": lesson["title"],
                    "old_position": old_position,
                    "new_position": new_position,
                    "old_prefix": old_prefix,
                    "new_prefix": new_prefix,
                    "old_rel_path": old_rel,
                    "new_rel_path": new_rel,
                    "old_stem": old_stem,
                    "new_stem": new_stem,
                    "will_rename_file": will_rename_file,
                }
            )

    link_updates: list[dict[str, Any]] = []
    if stem_map and vault_available:
        for fpath in _iter_vault_md_files(root):
            raw = fpath.read_text(encoding="utf-8", errors="replace")
            new_raw, hits = _rewrite_wikilinks_text(raw, stem_map)
            if hits > 0 and new_raw != raw:
                rel_str = str(fpath.relative_to(root))
                link_updates.append({"rel_path": rel_str, "count": hits, "_new_raw": new_raw})

    removed_missing_count = 0
    if not dry_run:
        ts = now_iso()

        if remove_missing and missing_lessons:
            for m in missing_lessons:
                record_deletion_cascade(conn, "lessons", m["id"], ts)
                conn.execute("DELETE FROM lessons WHERE id = ?", (m["id"],))
            removed_missing_count = len(missing_lessons)

        file_renames = [r for r in renumbers if r["will_rename_file"]]
        if rename_obsidian and file_renames:
            temp_moves: list[tuple[Path, Path]] = []
            for idx, item in enumerate(file_renames):
                src = root / item["old_rel_path"]
                tmp = src.with_name(f".teo_renum_{os.getpid()}_{idx}_{src.name}")
                os.replace(src, tmp)
                temp_moves.append((tmp, root / item["new_rel_path"]))
            for tmp, dst in temp_moves:
                os.replace(tmp, dst)

        for lu in link_updates:
            orig_rel = lu["rel_path"]
            effective_rel = rel_map.get(orig_rel, orig_rel)
            target_f = root / effective_rel
            if target_f.is_file():
                obsidian.backup_vault_file(root, target_f)
                _atomic_write(target_f, lu["_new_raw"])

        for item in renumbers:
            conn.execute(
                "UPDATE lessons SET position = ?, number_prefix = ?, obsidian_rel_path = ?, updated_at = ? WHERE id = ?",
                (
                    item["new_position"],
                    item["new_prefix"],
                    item["new_rel_path"],
                    ts,
                    item["id"],
                ),
            )

        if stem_map:
            for lesson in kept_lessons:
                raw_md = lesson.get("content_md") or ""
                if not raw_md:
                    continue
                new_md, hits = _rewrite_wikilinks_text(raw_md, stem_map)
                if hits > 0 and new_md != raw_md:
                    conn.execute(
                        "UPDATE lessons SET content_md = ?, updated_at = ? WHERE id = ?",
                        (new_md, ts, lesson["id"]),
                    )

        course_folder = (course.get("obsidian_folder") or "").strip()
        if vault_available and course_folder and (removed_missing_count > 0 or len(file_renames) > 0):
            try:
                if obsidian.safe_vault_path(root, course_folder).is_dir():
                    rebuild_subject_index(root, course_folder, course.get("name") or "")
            except ValueError:
                pass

    return {
        "ok": True,
        "dry_run": dry_run,
        "course_id": course["id"],
        "vault_available": vault_available,
        "missing_lessons": missing_lessons,
        "removed_missing_count": removed_missing_count,
        "renumbers": renumbers,
        "renumbered_count": len(renumbers),
        "renamed_files_count": sum(1 for r in renumbers if r["will_rename_file"]),
        "skipped_renames": skipped_renames,
        "updated_link_files": [{"rel_path": lu["rel_path"], "count": lu["count"]} for lu in link_updates],
        "updated_links_total": sum(lu["count"] for lu in link_updates),
    }


def build_symbol_pattern(symbol: str) -> re.Pattern[str]:
    """Build a LaTeX-aware regex for an exact symbol without touching longer identifiers/commands."""
    tok = (symbol or "").strip()
    if not tok:
        raise ValueError("Specifica il simbolo da cercare.")
    escaped = re.escape(tok)
    prefix = r"(?<![A-Za-z\\])" if tok[0].isascii() and tok[0].isalnum() else ""
    suffix = r"(?![A-Za-z])" if tok[-1].isascii() and tok[-1].isalpha() else ""
    return re.compile(f"{prefix}{escaped}{suffix}")


def _dedupe_replaced_notation_rows(
    original_body: str,
    replaced_body: str,
    pairs: list[tuple[str, str, re.Pattern[str], str]],
) -> tuple[str, int]:
    """Drop duplicate symbol table rows in _notazione.md when old->new collides with an existing new row."""
    orig_lines = original_body.splitlines()
    new_lines = replaced_body.splitlines()
    if len(orig_lines) != len(new_lines):
        return replaced_body, 0

    def _norm_first_col(line: str) -> str:
        s = line.strip()
        if not (s.startswith("|") and s.endswith("|")):
            return ""
        cells = [c.strip() for c in s.strip("|").split("|")]
        if len(cells) < 2:
            return ""
        return cells[0].strip("`").strip("$").strip()

    # Symbols that ALREADY existed verbatim as first-column rows before replacement
    preexisting_targets: set[str] = set()
    for line in orig_lines:
        col0 = _norm_first_col(line)
        if col0:
            preexisting_targets.add(col0)

    out_lines: list[str] = []
    dropped = 0
    for o_line, n_line in zip(orig_lines, new_lines):
        if o_line != n_line:
            o_col0 = _norm_first_col(o_line)
            n_col0 = _norm_first_col(n_line)
            if o_col0 and n_col0 and o_col0 != n_col0 and n_col0 in preexisting_targets:
                dropped += 1
                continue
        out_lines.append(n_line)

    if not dropped:
        return replaced_body, 0
    trailing = "\n" if replaced_body.endswith("\n") else ""
    return "\n".join(out_lines) + trailing, dropped


def apply_symbol_fixes_batch(
    vault_root: Path,
    folder: str,
    replacements: list[dict[str, Any]],
    *,
    scope: str = "lesson",
    lesson_rel_path: str = "",
    include_notation: bool = True,
    dry_run: bool = True,
    conn=None,
) -> dict[str, Any]:
    """Preview or apply one or more LaTeX symbol replacements across a lesson, in_corso notes, or course."""
    root = vault_root.expanduser().resolve()
    if not root.is_dir():
        raise FileNotFoundError(f"Vault Obsidian non trovato: {root}")

    folder_rel = (folder or "").strip().strip("/")
    if not folder_rel:
        raise ValueError("Specifica la cartella del corso su cui applicare le correzioni.")

    valid_scopes = {"lesson", "all", "in_corso", "da_fare", "completata"}
    eff_scope = (scope or "lesson").strip().lower()
    if eff_scope not in valid_scopes:
        raise ValueError(f"Ambito non valido: {scope}")

    parsed_pairs: list[tuple[str, str, re.Pattern[str], str]] = []
    seen_old: set[str] = set()
    for item in replacements or []:
        old_tok = str(item.get("old") or item.get("old_symbol") or "").strip()
        new_tok = str(item.get("new") or item.get("new_symbol") or "").strip()
        reason = str(item.get("reason") or "").strip()
        if not old_tok or not new_tok or old_tok == new_tok:
            continue
        if old_tok in seen_old:
            continue
        seen_old.add(old_tok)
        parsed_pairs.append((old_tok, new_tok, build_symbol_pattern(old_tok), reason))

    if not parsed_pairs:
        raise ValueError("Nessuna sostituzione valida specificata.")

    target_dir = obsidian.safe_vault_path(root, folder_rel)
    if not target_dir.is_dir():
        raise FileNotFoundError(f"Cartella corso non trovata nel vault: {folder_rel}")

    ts = datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")

    course_row: dict[str, Any] | None = None
    lessons_by_rel: dict[str, dict[str, Any]] = {}
    if conn is not None:
        crow = conn.execute(
            "SELECT id, name, obsidian_folder, notation_md FROM courses WHERE trim(obsidian_folder, '/') = ?",
            (folder_rel,),
        ).fetchone()
        if crow:
            course_row = dict(crow)
            for lr in conn.execute(
                "SELECT id, number_prefix, title, status, obsidian_rel_path, content_md FROM lessons WHERE course_id = ?",
                (course_row["id"],),
            ).fetchall():
                d = dict(lr)
                rel = (d.get("obsidian_rel_path") or "").strip().strip("/")
                if rel:
                    lessons_by_rel[rel] = d

    norm_lesson_rel = (lesson_rel_path or "").strip().strip("/")
    if eff_scope == "lesson":
        if not norm_lesson_rel:
            raise ValueError("Percorso della lezione corrente non disponibile nel vault Obsidian.")
        single_path = obsidian.safe_vault_path(root, norm_lesson_rel)
        note_files = [single_path] if single_path.is_file() else []
    else:
        note_files = sorted(
            p for p in target_dir.iterdir()
            if p.is_file() and p.suffix == ".md" and p.name.lower() not in obsidian.IGNORED_NOTE_NAMES
        )

    scanned_files = 0
    matched_files: list[dict[str, Any]] = []
    total_replacements = 0
    updated_db_lessons = 0
    notation_replacements = 0
    notation_deduped_rows = 0
    updated_db_notation = False
    pair_totals = [0] * len(parsed_pairs)

    def _apply_pairs(text: str) -> tuple[str, int, list[int]]:
        cur = text
        file_total = 0
        per_pair: list[int] = []
        for _, new_tok, pat, _ in parsed_pairs:
            cur, n = pat.subn(lambda _, repl=new_tok: repl, cur)
            per_pair.append(n)
            file_total += n
        return cur, file_total, per_pair

    def _collect_samples(orig_body: str, limit: int = 5) -> list[dict[str, Any]]:
        samples: list[dict[str, Any]] = []
        for lineno, line in enumerate(orig_body.splitlines(), start=1):
            replaced_line, hits, _ = _apply_pairs(line)
            if hits > 0 and replaced_line != line:
                samples.append(
                    {
                        "line": lineno,
                        "before": line.strip()[:180],
                        "after": replaced_line.strip()[:180],
                    }
                )
                if len(samples) >= limit:
                    break
        return samples

    for fpath in note_files:
        rel = str(fpath.relative_to(root))
        raw = fpath.read_text(encoding="utf-8", errors="replace")
        meta, body = obsidian.parse_frontmatter(raw)
        lesson_rec = lessons_by_rel.get(rel)
        note_status = (
            (lesson_rec.get("status") if lesson_rec else None)
            or str(meta.get("status") or "").strip()
            or "da_fare"
        ).lower()

        if eff_scope not in ("lesson", "all") and note_status != eff_scope:
            continue

        scanned_files += 1
        new_body, count, per_pair = _apply_pairs(body)
        if count <= 0:
            continue

        for i, n in enumerate(per_pair):
            pair_totals[i] += n
        total_replacements += count
        matched_files.append(
            {
                "rel_path": rel,
                "name": fpath.name,
                "status": note_status,
                "is_notation": False,
                "replacements": count,
                "samples": _collect_samples(body),
            }
        )

        if not dry_run:
            obsidian.backup_vault_file(root, fpath)
            updated_meta = dict(meta)
            if updated_meta:
                updated_meta["updated"] = ts
                final_raw = obsidian.serialize_frontmatter(updated_meta, new_body)
            else:
                final_raw = new_body
            _atomic_write(fpath, final_raw)
            if conn is not None and lesson_rec is not None:
                conn.execute(
                    "UPDATE lessons SET content_md = ?, updated_at = ? WHERE id = ?",
                    (new_body.rstrip("\n"), ts, lesson_rec["id"]),
                )
                updated_db_lessons += 1

    if include_notation:
        not_path = target_dir / obsidian.NOTATION_FILENAME
        if not_path.is_file():
            scanned_files += 1
            raw_not = not_path.read_text(encoding="utf-8", errors="replace")
            not_meta, not_body = obsidian.parse_frontmatter(raw_not)
            new_not_body, not_count, not_per_pair = _apply_pairs(not_body)
            if not_count > 0:
                new_not_body, dropped = _dedupe_replaced_notation_rows(not_body, new_not_body, parsed_pairs)
                notation_deduped_rows = dropped
                for i, n in enumerate(not_per_pair):
                    pair_totals[i] += n
                notation_replacements = not_count
                total_replacements += not_count
                rel_not = str(not_path.relative_to(root))
                matched_files.append(
                    {
                        "rel_path": rel_not,
                        "name": not_path.name,
                        "status": "notazione",
                        "is_notation": True,
                        "replacements": not_count,
                        "deduped_rows": dropped,
                        "samples": _collect_samples(not_body),
                    }
                )
                if not dry_run:
                    obsidian.backup_vault_file(root, not_path)
                    updated_meta = dict(not_meta)
                    if updated_meta:
                        updated_meta["updated"] = ts
                        final_not_raw = obsidian.serialize_frontmatter(updated_meta, new_not_body)
                    else:
                        final_not_raw = new_not_body
                    _atomic_write(not_path, final_not_raw)
                    if conn is not None and course_row is not None:
                        conn.execute(
                            "UPDATE courses SET notation_md = ?, notation_updated_at = ? WHERE id = ?",
                            (new_not_body.strip(), ts, course_row["id"]),
                        )
                        updated_db_notation = True

    return {
        "ok": True,
        "dry_run": dry_run,
        "folder": folder_rel,
        "scope": eff_scope,
        "status_filter": eff_scope,
        "include_notation": include_notation,
        "scanned_files": scanned_files,
        "matched_files_count": len(matched_files),
        "total_replacements": total_replacements,
        "notation_replacements": notation_replacements,
        "notation_deduped_rows": notation_deduped_rows,
        "updated_db_lessons": updated_db_lessons,
        "updated_db_notation": updated_db_notation,
        "pair_counts": [
            {
                "old": old_tok,
                "new": new_tok,
                "reason": reason,
                "count": pair_totals[i],
            }
            for i, (old_tok, new_tok, _, reason) in enumerate(parsed_pairs)
        ],
        "files": matched_files,
    }


def rename_symbol_in_course(
    vault_root: Path,
    folder: str,
    old_symbol: str,
    new_symbol: str,
    *,
    status_filter: str = "all",
    include_notation: bool = True,
    dry_run: bool = True,
    conn=None,
) -> dict[str, Any]:
    """Safely preview or replace a single LaTeX symbol across notes (and _notazione.md) of a course."""
    valid_statuses = {"all", "in_corso", "da_fare", "completata"}
    eff_status = (status_filter or "all").strip().lower()
    if eff_status not in valid_statuses:
        raise ValueError(f"Filtro stato non valido: {status_filter}")
    old_tok = (old_symbol or "").strip()
    new_tok = (new_symbol or "").strip()
    if not old_tok:
        raise ValueError("Specifica il simbolo errato da cercare.")
    if not new_tok:
        raise ValueError("Specifica il simbolo corretto sostitutivo.")
    if old_tok == new_tok:
        raise ValueError("Il simbolo errato e quello corretto coincidono.")
    res = apply_symbol_fixes_batch(
        vault_root,
        folder,
        [{"old": old_tok, "new": new_tok}],
        scope=eff_status,
        include_notation=include_notation,
        dry_run=dry_run,
        conn=conn,
    )
    res["old_symbol"] = old_tok
    res["new_symbol"] = new_tok
    return res
