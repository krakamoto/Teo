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
            bang, target, _heading, alias = match.group(1), match.group(2), match.group(3), match.group(4)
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

        new_raw = _WIKILINK_FULL_RE.sub(_replace, raw)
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

    _, canonical_map = _build_vault_target_index(root)
    md_files = _iter_vault_md_files(root, folder)

    changes: list[dict[str, Any]] = []
    updated_links = 0

    for fpath in md_files:
        raw = fpath.read_text(encoding="utf-8", errors="replace")
        file_updates: list[dict[str, str]] = []

        def _replace(match: re.Match[str]) -> str:
            bang, target, heading, alias = match.group(1), match.group(2), match.group(3), match.group(4)
            if bang == "!":
                return match.group(0)
            clean_t = target.strip()
            _, clean_title = obsidian.split_prefix_and_title(clean_t)
            norm = obsidian.normalize_title(clean_title or clean_t)
            canonical_stem = canonical_map.get(norm)
            if not canonical_stem or canonical_stem == clean_t:
                return match.group(0)
            # Only rewrite if canonical_stem actually has a numeric prefix or resolves an alias
            file_updates.append({"from": clean_t, "to": canonical_stem})
            return f"[[{canonical_stem}{heading or ''}{alias or ''}]]"

        new_raw = _WIKILINK_FULL_RE.sub(_replace, raw)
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
        new_name = f"{new_prefix} {clean_title}.md"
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
        hits = 0

        def _replace(match: re.Match[str]) -> str:
            nonlocal hits
            bang, target, heading, alias = match.group(1), match.group(2), match.group(3), match.group(4)
            if bang == "!":
                return match.group(0)
            clean_t = target.strip()
            if clean_t in stem_map:
                hits += 1
                return f"[[{stem_map[clean_t]}{heading or ''}{alias or ''}]]"
            return match.group(0)

        new_raw = _WIKILINK_FULL_RE.sub(_replace, raw)
        if hits > 0 and new_raw != raw:
            rel_str = str(fpath.relative_to(root))
            link_updates.append({"rel_path": rel_str, "count": hits, "_new_raw": new_raw})

    if not dry_run and renames:
        # Two-phase rename to avoid collisions when e.g. 002 -> 001 while 001 -> 003
        temp_moves: list[tuple[Path, Path]] = []
        for item in renames:
            src = root / item["old_rel_path"]
            tmp = src.with_name(f".teo_renum_{os.getpid()}_{src.name}")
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
            for old_rel, new_rel in rel_map.items():
                new_pref = prefix_by_new_rel[new_rel]
                conn.execute(
                    "UPDATE lessons SET obsidian_rel_path = ?, number_prefix = ? WHERE obsidian_rel_path = ?",
                    (new_rel, new_pref, old_rel),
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
