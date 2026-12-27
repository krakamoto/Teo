import base64
import os
import re
import shutil
import tempfile
import unicodedata
import urllib.parse
import uuid
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import yaml

from . import config
from .notation import NOTATION_FILENAME

BACKUPS_DIR = config.BACKUPS_DIR
_ORIG_BACKUPS_DIR = BACKUPS_DIR

SKIP_DIRS = {
    ".obsidian",
    ".trash",
    ".cestino_allegati_orfani",
    "Allegati",
    ".git",
    "gemini-scribe",
}
IGNORED_NOTE_NAMES = {"_indice.md", NOTATION_FILENAME}


def safe_vault_path(vault_root: Path, rel_path: str) -> Path:
    """Resolve a relative path inside the vault and block any path traversal."""
    root = vault_root.expanduser().resolve()
    clean_rel = (rel_path or "").strip().lstrip("/")
    target = (root / clean_rel).resolve() if clean_rel else root
    if target != root and not target.is_relative_to(root):
        raise ValueError(f"Percorso fuori dal vault non consentito: {rel_path}")
    return target


def split_prefix_and_title(stem: str) -> tuple[str, str]:
    """Extract leading numeric prefix (e.g. '001', '01') and clean title from a note stem."""
    m = re.match(r"^(\d{1,4})[\s._-]+(.+)$", stem.strip())
    if m:
        return m.group(1), m.group(2).strip()
    return "", stem.strip()


def normalize_title(text: str) -> str:
    """Normalize a title for fuzzy/exact comparison across filenames and YAML titles."""
    nfkd = unicodedata.normalize("NFKD", text or "")
    ascii_str = "".join(c for c in nfkd if not unicodedata.combining(c))
    cleaned = re.sub(r"[^a-zA-Z0-9\s]", " ", ascii_str).lower()
    return re.sub(r"\s+", " ", cleaned).strip()


_OBSIDIAN_UNSAFE_CHARS_RE = re.compile(r'[\\/:*?"<>|#^\[\]\x00-\x1f]+')


def sanitize_obsidian_title(title: str, *, fallback: str = "Lezione") -> str:
    """Sanitize a note title so it is valid for Obsidian filenames and wikilinks."""
    text = str(title or "").strip()
    if not text:
        return fallback
    text = re.sub(r"\s*[–—-]\s*:+\s*|\s*:+\s*[–—-]\s*", " - ", text)
    text = re.sub(r"\s*:+\s*", " - ", text)
    text = _OBSIDIAN_UNSAFE_CHARS_RE.sub(" ", text)
    text = re.sub(r"\s+", " ", text)
    text = re.sub(r"\s+-(?:\s+-)+\s+", " - ", text)
    text = text.strip(" .-–—")
    return text or fallback


def sanitize_filename(name: str, *, fallback: str = "Lezione") -> str:
    """Remove Obsidian- and filesystem-unsafe characters from a note title or filename."""
    return sanitize_obsidian_title(name, fallback=fallback)


def parse_frontmatter(text: str) -> tuple[dict[str, Any], str]:
    """Split optional YAML frontmatter from Markdown body."""
    clean_text = (text or "").lstrip("\ufeff")
    if not clean_text.startswith("---"):
        return {}, clean_text
    lines = clean_text.splitlines(keepends=True)
    if not lines or lines[0].strip() != "---":
        return {}, clean_text
    end_idx = None
    for idx in range(1, len(lines)):
        if lines[idx].strip() == "---":
            end_idx = idx
            break
    if end_idx is None:
        return {}, clean_text
    yaml_raw = "".join(lines[1:end_idx])
    body = "".join(lines[end_idx + 1 :]).lstrip("\r\n")
    try:
        parsed = yaml.safe_load(yaml_raw)
        if isinstance(parsed, dict):
            return parsed, body
    except Exception:
        pass
    return {}, clean_text


def serialize_frontmatter(meta: dict[str, Any], body: str) -> str:
    """Serialize YAML frontmatter and Markdown body cleanly."""
    clean_body = body.lstrip("\r\n")
    yaml_str = yaml.safe_dump(
        meta,
        allow_unicode=True,
        sort_keys=False,
        default_flow_style=False,
    ).strip()
    return f"---\n{yaml_str}\n---\n\n{clean_body.rstrip()}\n"


def list_vault_folders(vault_root: Path) -> list[dict[str, Any]]:
    """List folders in the Obsidian vault with markdown note counts."""
    root = vault_root.expanduser().resolve()
    if not root.is_dir():
        raise FileNotFoundError(f"Vault Obsidian non trovato: {root}")

    folders: list[dict[str, Any]] = []
    for current, dirnames, filenames in root_walk(root):
        rel = "." if current == root else str(current.relative_to(root))
        md_count = sum(
            1
            for f in filenames
            if f.endswith(".md") and f.lower() not in IGNORED_NOTE_NAMES and ".bak" not in f.lower()
        )
        if md_count > 0 or rel != ".":
            folders.append(
                {
                    "rel_path": "" if rel == "." else rel,
                    "label": "Radice vault" if rel == "." else rel,
                    "note_count": md_count,
                }
            )
    folders.sort(key=lambda item: (item["rel_path"] == "", item["rel_path"].lower()))
    return folders


def root_walk(root: Path):
    """Walk vault directories while skipping Obsidian metadata/trash/attachment dirs."""
    import os

    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS and not d.startswith("."))
        yield Path(dirpath), dirnames, filenames


def _sort_key_note(item: dict[str, Any]) -> tuple[int, int, str]:
    prefix = item.get("number_prefix") or ""
    if prefix.isdigit():
        return (0, int(prefix), item["name"].lower())
    return (1, 0, item["name"].lower())


def list_vault_notes(vault_root: Path, folder: str = "", recursive: bool = False) -> list[dict[str, Any]]:
    """List markdown notes inside a vault folder (or entire vault)."""
    root = vault_root.expanduser().resolve()
    if not root.is_dir():
        raise FileNotFoundError(f"Vault Obsidian non trovato: {root}")

    target_dir = safe_vault_path(root, folder)
    if not target_dir.is_dir():
        return []

    notes: list[dict[str, Any]] = []
    if recursive:
        walker = root_walk(target_dir)
    else:
        entries = sorted(target_dir.iterdir(), key=lambda p: p.name.lower())
        walker = [(target_dir, [], [p.name for p in entries if p.is_file()])]

    for current, _, filenames in walker:
        for fname in filenames:
            if not fname.endswith(".md"):
                continue
            if fname.lower() in IGNORED_NOTE_NAMES or ".bak" in fname.lower():
                continue
            fpath = current / fname
            rel_path = str(fpath.relative_to(root))
            prefix, title_from_name = split_prefix_and_title(fpath.stem)
            title = title_from_name
            status = ""
            try:
                with fpath.open("r", encoding="utf-8", errors="replace") as fh:
                    head_text = fh.read(4096)
                meta, _ = parse_frontmatter(head_text)
                if isinstance(meta.get("title"), str) and meta["title"].strip():
                    title = meta["title"].strip()
                if isinstance(meta.get("status"), str):
                    status = meta["status"].strip()
            except Exception:
                pass
            stat = fpath.stat()
            notes.append(
                {
                    "rel_path": rel_path,
                    "name": fname,
                    "number_prefix": prefix,
                    "title": title,
                    "status": status,
                    "size": stat.st_size,
                    "modified": datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc).isoformat(),
                }
            )

    notes.sort(key=_sort_key_note)
    return notes


def read_vault_note(vault_root: Path, rel_path: str) -> dict[str, Any]:
    """Read a vault markdown file and return parsed metadata, body, and raw text."""
    fpath = safe_vault_path(vault_root, rel_path)
    if not fpath.is_file():
        raise FileNotFoundError(f"Nota non trovata nel vault: {rel_path}")
    raw = fpath.read_text(encoding="utf-8", errors="replace")
    meta, body = parse_frontmatter(raw)
    prefix, stem_title = split_prefix_and_title(fpath.stem)
    title = str(meta.get("title") or stem_title).strip()
    return {
        "rel_path": rel_path,
        "title": title,
        "number_prefix": prefix,
        "meta": meta,
        "body": body,
        "raw": raw,
    }


def find_existing_lesson_note(
    vault_root: Path,
    course_folder: str,
    obsidian_rel_path: str,
    number_prefix: str,
    title: str,
) -> Path | None:
    """Locate an existing Obsidian note for a lesson so updates edit in-place instead of duplicating."""
    root = vault_root.expanduser().resolve()
    if obsidian_rel_path:
        try:
            linked = safe_vault_path(root, obsidian_rel_path)
            if linked.is_file():
                return linked
        except ValueError:
            pass

    if not course_folder:
        return None
    try:
        target_dir = safe_vault_path(root, course_folder)
    except ValueError:
        return None
    if not target_dir.is_dir():
        return None

    norm_target_title = normalize_title(title)
    target_num = int(number_prefix) if number_prefix and number_prefix.isdigit() else None

    candidates: list[tuple[int, Path]] = []
    for fpath in sorted(target_dir.iterdir()):
        if not fpath.is_file() or not fpath.name.endswith(".md"):
            continue
        if fpath.name.lower() in IGNORED_NOTE_NAMES or ".bak" in fpath.name.lower():
            continue

        file_prefix, stem_title = split_prefix_and_title(fpath.stem)
        norm_stem = normalize_title(stem_title)
        norm_yaml = ""
        try:
            with fpath.open("r", encoding="utf-8", errors="replace") as fh:
                head_text = fh.read(3000)
            meta, _ = parse_frontmatter(head_text)
            if isinstance(meta.get("title"), str):
                norm_yaml = normalize_title(meta["title"])
        except Exception:
            pass

        if norm_target_title and (norm_target_title == norm_stem or norm_target_title == norm_yaml):
            return fpath

        if target_num is not None and file_prefix.isdigit() and int(file_prefix) == target_num:
            target_words = set(norm_target_title.split())
            file_words = set((norm_yaml or norm_stem).split())
            overlap = len(target_words & file_words)
            candidates.append((overlap, fpath))

    if candidates:
        candidates.sort(key=lambda item: item[0], reverse=True)
        return candidates[0][1]
    return None


def _atomic_write_bytes(dest: Path, data: bytes) -> None:
    """Write bytes atomically via a temporary file in the same directory and os.replace."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".teo_tmp_", suffix=dest.suffix or ".tmp", dir=str(dest.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_path, dest)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise


def _atomic_write_text(dest: Path, content: str) -> None:
    """Write UTF-8 text atomically via temporary file and os.replace."""
    _atomic_write_bytes(dest, content.encode("utf-8"))


def backup_vault_file(vault_root: Path, file_path: Path, max_backups: int = 100) -> Path:
    """Save a collision-safe timestamped backup copy outside the vault and prune old backups."""
    backups_dir = BACKUPS_DIR if BACKUPS_DIR != _ORIG_BACKUPS_DIR else config.BACKUPS_DIR
    backups_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    uniq = uuid.uuid4().hex[:6]
    rel = str(file_path.resolve().relative_to(vault_root.expanduser().resolve()))
    safe_name = rel.replace("/", "__")
    backup_path = backups_dir / f"{ts}_{uniq}__{safe_name}"
    shutil.copy2(file_path, backup_path)
    try:
        entries = sorted(
            (p for p in backups_dir.iterdir() if p.is_file() and not p.name.endswith(".db")),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
        for old in entries[max_backups:]:
            old.unlink(missing_ok=True)
    except Exception:
        pass
    return backup_path


def trash_vault_file(vault_root: Path, rel_path: str) -> dict[str, Any]:
    """Back up a vault file and move it safely into the vault's .trash folder."""
    root = vault_root.expanduser().resolve()
    target = safe_vault_path(root, rel_path)
    if not target.is_file():
        return {"trashed": False, "reason": "not_found", "rel_path": rel_path}

    backup_vault_file(root, target)
    trash_dir = root / ".trash"
    trash_dir.mkdir(parents=True, exist_ok=True)
    dest = trash_dir / target.name
    if dest.exists():
        ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        dest = trash_dir / f"{target.stem}_{ts}{target.suffix}"
        if dest.exists():
            dest = trash_dir / f"{target.stem}_{ts}_{uuid.uuid4().hex[:6]}{target.suffix}"

    shutil.move(str(target), str(dest))
    return {
        "trashed": True,
        "rel_path": rel_path,
        "trash_rel_path": str(dest.relative_to(root)),
    }


_TABLE_SEP_LINE_RE = re.compile(r"^[\s|:-]+$")
_BLOCKQUOTE_PREFIX_RE = re.compile(r"^(\s*(?:>\s*)+)(.*)$")
_FENCE_OPEN_RE = re.compile(r"^\s*(?:>\s*)*(`{3,}|~{3,})")


def _count_unescaped_math_delims_outside_code(line: str) -> int:
    """Count unescaped `$` / `$$` math delimiters outside inline backtick code spans."""
    count = 0
    in_code = False
    i = 0
    n = len(line)
    while i < n:
        ch = line[i]
        if ch == "`":
            in_code = not in_code
            i += 1
            continue
        if in_code:
            i += 1
            continue
        if ch == "\\":
            i += 2
            continue
        if ch == "$":
            count += 1
            if i + 1 < n and line[i + 1] == "$":
                i += 2
            else:
                i += 1
            continue
        i += 1
    return count


def _sanitize_math_pipes_in_table_line(line: str) -> str:
    """Replace bare `|` (and LaTeX `\\|`) inside `$...$` math spans on a table row with `\\vert` / `\\Vert`."""
    if "|" not in line or "$" not in line:
        return line
    delim_count = _count_unescaped_math_delims_outside_code(line)
    if delim_count < 2 or delim_count % 2 != 0:
        return line

    out: list[str] = []
    in_math = False
    in_code = False
    i = 0
    n = len(line)
    while i < n:
        ch = line[i]
        if not in_math and ch == "`":
            in_code = not in_code
            out.append(ch)
            i += 1
            continue
        if in_code:
            out.append(ch)
            i += 1
            continue
        if ch == "\\":
            if in_math and i + 1 < n and line[i + 1] == "|":
                nxt = line[i + 2] if i + 2 < n else ""
                out.append(r"\Vert " if nxt.isascii() and nxt.isalpha() else r"\Vert")
                i += 2
                continue
            out.append(ch)
            if i + 1 < n:
                out.append(line[i + 1])
            i += 2
            continue
        if ch == "$":
            in_math = not in_math
            out.append(ch)
            if i + 1 < n and line[i + 1] == "$":
                out.append("$")
                i += 2
            else:
                i += 1
            continue
        if ch == "|" and in_math:
            nxt = line[i + 1] if i + 1 < n else ""
            out.append(r"\vert " if nxt.isascii() and nxt.isalpha() else r"\vert")
            i += 1
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def sanitize_markdown_table_pipes(markdown_text: str) -> str:
    """Protect Markdown/Obsidian table rows by converting bare math pipes (`|`, `\\|`) to `\\vert` / `\\Vert`."""
    if not markdown_text or "|" not in markdown_text or "$" not in markdown_text:
        return markdown_text

    lines = markdown_text.splitlines(keepends=True)
    result: list[str] = []
    fence_char = ""
    fence_len = 0

    for raw_line in lines:
        line_ending = ""
        if raw_line.endswith("\r\n"):
            core, line_ending = raw_line[:-2], "\r\n"
        elif raw_line.endswith("\n"):
            core, line_ending = raw_line[:-1], "\n"
        else:
            core = raw_line

        fence_m = _FENCE_OPEN_RE.match(core)
        if fence_m:
            marker = fence_m.group(1)
            if not fence_char:
                fence_char, fence_len = marker[0], len(marker)
            elif marker[0] == fence_char and len(marker) >= fence_len:
                fence_char, fence_len = "", 0
            result.append(raw_line)
            continue

        if fence_char:
            result.append(raw_line)
            continue

        prefix = ""
        body = core
        bq_m = _BLOCKQUOTE_PREFIX_RE.match(core)
        if bq_m:
            prefix, body = bq_m.group(1), bq_m.group(2)

        stripped = body.strip()
        if stripped.startswith("|") and stripped.count("|") >= 2 and not _TABLE_SEP_LINE_RE.match(stripped):
            sanitized = _sanitize_math_pipes_in_table_line(body)
            result.append(f"{prefix}{sanitized}{line_ending}")
        else:
            result.append(raw_line)

    return "".join(result)


def save_lesson_to_vault(
    vault_root: Path,
    course_name: str,
    course_folder: str,
    obsidian_rel_path: str,
    number_prefix: str,
    title: str,
    status: str,
    content_md: str,
) -> dict[str, Any]:
    """Update an existing Obsidian note in-place, or create a new one only if none matches."""
    root = vault_root.expanduser().resolve()
    if not root.is_dir():
        raise FileNotFoundError(f"Vault Obsidian non trovato: {root}")

    _, body_clean = parse_frontmatter(content_md or "")
    body_clean = sanitize_markdown_table_pipes(body_clean)
    clean_title = sanitize_obsidian_title(title)
    now_str = datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")

    existing_path = find_existing_lesson_note(
        vault_root=root,
        course_folder=course_folder,
        obsidian_rel_path=obsidian_rel_path,
        number_prefix=number_prefix,
        title=clean_title,
    )

    backup_path_str: str | None = None
    if existing_path is not None:
        backup_path = backup_vault_file(root, existing_path)
        backup_path_str = str(backup_path)
        if _OBSIDIAN_UNSAFE_CHARS_RE.search(existing_path.stem):
            old_prefix, old_stem_title = split_prefix_and_title(existing_path.stem)
            safe_stem_prefix = sanitize_filename(old_prefix, fallback="") if old_prefix else ""
            safe_stem_title = sanitize_filename(old_stem_title or clean_title)
            new_name = f"{safe_stem_prefix} {safe_stem_title}.md" if safe_stem_prefix else f"{safe_stem_title}.md"
            sanitized_path = existing_path.parent / new_name
            if sanitized_path != existing_path and not sanitized_path.exists():
                os.replace(existing_path, sanitized_path)
                existing_path = sanitized_path
        old_raw = existing_path.read_text(encoding="utf-8", errors="replace")
        old_meta, _ = parse_frontmatter(old_raw)

        meta: dict[str, Any] = dict(old_meta)
        meta["title"] = clean_title
        if "course" not in meta or not meta["course"]:
            meta["course"] = course_name
        if "subject" not in meta or not meta["subject"]:
            meta["subject"] = course_name
        meta["status"] = status or meta.get("status") or "in_corso"
        meta["updated"] = now_str
        if "created" not in meta:
            meta["created"] = now_str

        final_text = serialize_frontmatter(meta, body_clean)
        _atomic_write_text(existing_path, final_text)
        rel_out = str(existing_path.relative_to(root))
        try:
            from . import vault_maintenance

            eff_folder = course_folder.strip() or (
                str(existing_path.parent.relative_to(root)) if existing_path.parent != root else ""
            )
            if eff_folder:
                vault_maintenance.rebuild_subject_index(root, eff_folder, course_name)
        except Exception:
            pass
        return {
            "rel_path": rel_out,
            "abs_path": str(existing_path),
            "updated_existing": True,
            "backup_path": backup_path_str,
        }

    # No matching note found: create one in the course folder
    folder_rel = course_folder.strip() or f"Uni/{sanitize_filename(course_name)}"
    target_dir = safe_vault_path(root, folder_rel)
    target_dir.mkdir(parents=True, exist_ok=True)

    safe_prefix = sanitize_filename(number_prefix, fallback="") if (number_prefix or "").strip() else ""
    filename = f"{safe_prefix} {clean_title}.md" if safe_prefix else f"{clean_title}.md"
    new_path = safe_vault_path(root, f"{folder_rel}/{filename}")

    slug_course = re.sub(r"[^a-z0-9]+", "-", course_name.lower()).strip("-") or "corso"
    meta = {
        "title": clean_title,
        "course": course_name,
        "subject": course_name,
        "tags": ["lezione", "appunti", slug_course, "teo"],
        "aliases": [clean_title],
        "source": "Teo",
        "created": now_str,
        "updated": now_str,
        "status": status or "in_corso",
    }
    final_text = serialize_frontmatter(meta, body_clean)
    _atomic_write_text(new_path, final_text)
    rel_out = str(new_path.relative_to(root))
    try:
        from . import vault_maintenance

        vault_maintenance.rebuild_subject_index(root, folder_rel, course_name)
    except Exception:
        pass
    return {
        "rel_path": rel_out,
        "abs_path": str(new_path),
        "updated_existing": False,
        "backup_path": None,
    }


def read_course_notation(vault_root: Path, course_folder: str) -> dict[str, Any] | None:
    """Read `<course_folder>/_notazione.md` safely if it exists in the vault."""
    folder_rel = (course_folder or "").strip().strip("/")
    if not folder_rel:
        return None
    root = vault_root.expanduser().resolve()
    if not root.is_dir():
        return None
    rel_path = f"{folder_rel}/{NOTATION_FILENAME}"
    target_path = safe_vault_path(root, rel_path)
    if not target_path.is_file():
        return None
    raw = target_path.read_text(encoding="utf-8", errors="replace")
    meta, body = parse_frontmatter(raw)
    mtime_iso = (
        datetime.fromtimestamp(target_path.stat().st_mtime, tz=timezone.utc)
        .replace(microsecond=0)
        .isoformat()
        .replace("+00:00", "Z")
    )
    return {
        "rel_path": rel_path,
        "abs_path": str(target_path),
        "meta": meta,
        "body": body,
        "mtime_iso": mtime_iso,
    }


def save_course_notation(
    vault_root: Path,
    course_name: str,
    course_folder: str,
    content_md: str,
) -> dict[str, Any]:
    """Save `<course_folder>/_notazione.md` safely, backing up and preserving YAML frontmatter."""
    root = vault_root.expanduser().resolve()
    if not root.is_dir():
        raise FileNotFoundError(f"Vault Obsidian non trovato: {root}")

    _, body_clean = parse_frontmatter(content_md or "")
    now_str = datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    folder_rel = (course_folder or "").strip().strip("/") or f"Uni/{sanitize_filename(course_name)}"
    target_dir = safe_vault_path(root, folder_rel)
    target_dir.mkdir(parents=True, exist_ok=True)
    rel_path = f"{folder_rel}/{NOTATION_FILENAME}"
    target_path = safe_vault_path(root, rel_path)

    if target_path.is_file():
        backup_path = backup_vault_file(root, target_path)
        old_raw = target_path.read_text(encoding="utf-8", errors="replace")
        old_meta, _ = parse_frontmatter(old_raw)
        meta: dict[str, Any] = dict(old_meta)
        if not meta.get("title"):
            meta["title"] = f"Notazione — {course_name}"
        if not meta.get("course"):
            meta["course"] = course_name
        if not meta.get("subject"):
            meta["subject"] = course_name
        meta["updated"] = now_str
        if "created" not in meta:
            meta["created"] = now_str
        _atomic_write_text(target_path, serialize_frontmatter(meta, body_clean))
        return {
            "rel_path": rel_path,
            "abs_path": str(target_path),
            "updated_existing": True,
            "backup_path": str(backup_path),
            "updated_at": now_str,
        }

    slug_course = re.sub(r"[^a-z0-9]+", "-", course_name.lower()).strip("-") or "corso"
    meta = {
        "title": f"Notazione — {course_name}",
        "course": course_name,
        "subject": course_name,
        "tags": ["notazione", slug_course, "teo"],
        "source": "Teo",
        "created": now_str,
        "updated": now_str,
    }
    _atomic_write_text(target_path, serialize_frontmatter(meta, body_clean))
    return {
        "rel_path": rel_path,
        "abs_path": str(target_path),
        "updated_existing": False,
        "backup_path": None,
        "updated_at": now_str,
    }


def resolve_attachment(vault_root: Path, course_folder: str, filename: str) -> Path | None:
    """Resolve an Obsidian wikilink attachment like 'Pasted image ...png' safely."""
    root = vault_root.expanduser().resolve()
    clean_name = Path(filename).name
    if not clean_name:
        return None

    search_dirs: list[Path] = []
    if course_folder:
        try:
            cdir = safe_vault_path(root, course_folder)
            search_dirs.extend([cdir / "Allegati", cdir])
        except ValueError:
            pass
    search_dirs.extend([root / "Allegati", root])

    for d in search_dirs:
        candidate = (d / clean_name).resolve()
        if candidate.is_relative_to(root) and candidate.is_file():
            return candidate
    return None


_IMAGE_EXTS = {".svg", ".png", ".jpg", ".jpeg", ".webp", ".gif"}
_ALLOWED_ATTACHMENT_EXTS = _IMAGE_EXTS | {".csv", ".txt", ".md", ".json"}
_ATTACHMENT_CHECK_EXTS = _IMAGE_EXTS | {".csv", ".txt", ".json"}
_TEO_FILE_RE = re.compile(
    r"(?:```[a-zA-Z0-9_-]*[ \t]*\r?\n)?[ \t]*<teo-file\s+([^>]*?)>(.*?)</teo-file>[ \t]*(?:\r?\n```)?",
    re.IGNORECASE | re.DOTALL,
)
_ATTR_RE = re.compile(r"""([a-zA-Z_][a-zA-Z0-9_-]*)\s*=\s*(?:"([^"]*)"|'([^']*)')""")
_INNER_FENCE_RE = re.compile(
    r"^\s*```[a-zA-Z0-9_-]*[ \t]*\r?\n([\s\S]*?)\r?\n```\s*$"
)
_SVG_EXTRACT_RE = re.compile(r"<svg\b[^>]*>[\s\S]*?</svg>", re.IGNORECASE)
_SVG_OPEN_TAG_RE = re.compile(r"<svg\b([^>]*)>", re.IGNORECASE)
_UNESCAPED_AMP_RE = re.compile(
    r"&(?!amp;|lt;|gt;|quot;|apos;|#\d+;|#x[0-9a-fA-F]+;)"
)
_FENCED_CODE_RE = re.compile(r"(```[\s\S]*?```|~~~[\s\S]*?~~~)")
_INLINE_CODE_RE = re.compile(r"`[^`\n]+`")
_EMBED_WIKILINK_RE = re.compile(r"!\[\[([^\]|]+?)(?:\|[^\]]*)?\]\]")


def _strip_inner_code_fence(body: str) -> str:
    """Remove an optional Markdown fenced code block wrapping `<teo-file>` content."""
    stripped = (body or "").strip()
    m = _INNER_FENCE_RE.match(stripped)
    return m.group(1).strip() if m else stripped


_DANGEROUS_SVG_TAGS = frozenset({"script", "foreignobject", "iframe", "object", "embed"})


def _is_unsafe_svg_href(val: str) -> bool:
    low = re.sub(r"[\x00-\x20]+", "", val or "").lower()
    if not low or low.startswith("#"):
        return False
    if low.startswith("data:image/"):
        return False
    return low.startswith(("javascript:", "vbscript:", "data:", "http:", "https:", "//"))


def normalize_and_validate_svg(raw_svg: str) -> str | None:
    """Normalize an SVG payload (xmlns, bare `&`, code fences), reject active scripts/handlers, and validate XML."""
    cleaned = _strip_inner_code_fence(raw_svg)
    m = _SVG_EXTRACT_RE.search(cleaned)
    if not m:
        return None
    svg = m.group(0).strip()

    open_m = _SVG_OPEN_TAG_RE.search(svg)
    if not open_m:
        return None
    if "xmlns=" not in open_m.group(1).lower():
        svg = _SVG_OPEN_TAG_RE.sub(
            lambda om: f'<svg xmlns="http://www.w3.org/2000/svg"{om.group(1)}>',
            svg,
            count=1,
        )

    svg = _UNESCAPED_AMP_RE.sub("&amp;", svg)
    try:
        el = ET.fromstring(svg)
    except ET.ParseError:
        return None

    tag = el.tag.lower()
    if not (tag == "svg" or tag.endswith("}svg")):
        return None

    for node in el.iter():
        local_tag = node.tag.split("}")[-1].lower() if isinstance(node.tag, str) else ""
        if local_tag in _DANGEROUS_SVG_TAGS:
            return None
        for attr_name, attr_val in node.attrib.items():
            local_attr = attr_name.split("}")[-1].lower()
            if local_attr.startswith("on"):
                return None
            if local_attr in ("href", "src", "action", "formaction") and _is_unsafe_svg_href(str(attr_val)):
                return None

    return svg


def _sanitize_attachment_filename(raw_name: str, content: str) -> str:
    base = Path(raw_name or "allegato").name
    stem = sanitize_filename(Path(base).stem)
    ext = Path(base).suffix.lower()
    if not ext and content.lstrip().lower().startswith("<svg"):
        ext = ".svg"
    if ext not in _ALLOWED_ATTACHMENT_EXTS:
        ext = ".txt"
    return f"{stem}{ext}"


def extract_and_save_vault_attachments(
    vault_root: Path,
    course_folder: str,
    course_name: str,
    markdown_text: str,
) -> tuple[str, list[str]]:
    """Extract `<teo-file name="...">...</teo-file>` blocks, save them in `<course>/Allegati/`, and replace with Obsidian embeds."""
    if not markdown_text or "<teo-file" not in markdown_text.lower():
        return markdown_text, []

    root = vault_root.expanduser().resolve()
    if not root.is_dir():
        return markdown_text, []

    folder_rel = (course_folder or "").strip().strip("/") or f"Uni/{sanitize_filename(course_name)}"
    allegati_rel = f"{folder_rel}/Allegati"
    allegati_dir = safe_vault_path(root, allegati_rel)
    allegati_dir.mkdir(parents=True, exist_ok=True)

    saved_paths: list[str] = []

    def _replace(match: re.Match[str]) -> str:
        attrs = {
            m.group(1).lower(): (m.group(2) if m.group(2) is not None else m.group(3))
            for m in _ATTR_RE.finditer(match.group(1))
        }
        raw_name = attrs.get("name", "").strip()
        encoding = attrs.get("encoding", "").strip().lower()
        body = match.group(2).strip()
        if encoding != "base64":
            body = _strip_inner_code_fence(body)
        if not raw_name or not body:
            return match.group(0)

        filename = _sanitize_attachment_filename(raw_name, body)
        target_path = safe_vault_path(root, f"{allegati_rel}/{filename}")
        ext = target_path.suffix.lower()

        try:
            if encoding == "base64":
                decoded = base64.b64decode(body, validate=True)
                if len(decoded) > 5 * 1024 * 1024:
                    return match.group(0)
                if ext == ".svg":
                    normalized_svg = normalize_and_validate_svg(decoded.decode("utf-8", errors="replace"))
                    if normalized_svg is None:
                        return match.group(0)
                    _atomic_write_text(target_path, normalized_svg + "\n")
                else:
                    _atomic_write_bytes(target_path, decoded)
            else:
                if ext == ".svg":
                    normalized_svg = normalize_and_validate_svg(body)
                    if normalized_svg is None:
                        return match.group(0)
                    body = normalized_svg
                _atomic_write_text(target_path, body + "\n")
        except Exception:
            return match.group(0)

        saved_paths.append(str(target_path.relative_to(root)))
        return f"![[{filename}]]" if ext in _IMAGE_EXTS else f"[[{filename}]]"

    cleaned_md = _TEO_FILE_RE.sub(_replace, markdown_text)
    return cleaned_md, saved_paths


def find_missing_attachments(
    vault_root: Path,
    course_folder: str,
    markdown_text: str,
    *,
    only_exts: set[str] | None = None,
) -> list[str]:
    """Return deduplicated `![[filename]]` embeds whose attachment file cannot be resolved in the vault."""
    if not markdown_text:
        return []
    root = vault_root.expanduser().resolve()
    if not root.is_dir():
        return []

    allowed_exts = {e.lower() for e in only_exts} if only_exts is not None else _ATTACHMENT_CHECK_EXTS
    stripped = _FENCED_CODE_RE.sub("", markdown_text)
    stripped = _INLINE_CODE_RE.sub("", stripped)

    missing: list[str] = []
    seen: set[str] = set()
    for m in _EMBED_WIKILINK_RE.finditer(stripped):
        clean_name = Path(m.group(1).strip()).name
        if not clean_name:
            continue
        ext = Path(clean_name).suffix.lower()
        if ext not in allowed_exts:
            continue
        if clean_name in seen:
            continue
        seen.add(clean_name)
        if resolve_attachment(root, course_folder, clean_name) is None:
            missing.append(clean_name)
    return missing


# ---------------------------------------------------------------------------
# Obsidian URI, File State, Wikilinks/Backlinks & Surgical Markdown Patching
# ---------------------------------------------------------------------------

_WIKILINK_SCAN_RE = re.compile(
    r"(```[\s\S]*?```|~~~[\s\S]*?~~~|`[^`\n]+`)|(!?)\[\[([^\]|#]+)(#[^\]|]+)?(\|[^\]]+)?\]\]"
)
_MD_HEADING_LINE_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*$")


def build_obsidian_uri(
    vault_root: Path,
    rel_path: str,
    vault_name_override: str = "",
) -> str:
    """Build an `obsidian://open?vault=...&file=...` deep-link for a vault note."""
    raw_rel = (rel_path or "").strip().replace("\\", "/").lstrip("/")
    if not raw_rel:
        return ""
    vault_name = (vault_name_override or "").strip()
    if not vault_name:
        try:
            vault_name = vault_root.expanduser().resolve().name
        except Exception:
            vault_name = vault_root.name
    if not vault_name:
        return ""
    if raw_rel.lower().endswith(".md"):
        file_param = raw_rel[:-3]
    else:
        file_param = raw_rel
    return (
        "obsidian://open?vault="
        + urllib.parse.quote(vault_name, safe="")
        + "&file="
        + urllib.parse.quote(file_param, safe="/")
    )


def get_vault_file_state(vault_root: Path, rel_path: str) -> dict[str, Any]:
    """Return lightweight stat info (`exists`, `mtime_ns`, `mtime_iso`, `size`) for a vault note."""
    clean_rel = (rel_path or "").strip()
    if not clean_rel:
        return {"exists": False, "mtime_ns": None, "mtime_iso": "", "size": 0}
    try:
        target = safe_vault_path(vault_root, clean_rel)
        if not target.is_file():
            return {"exists": False, "mtime_ns": None, "mtime_iso": "", "size": 0}
        st = target.stat()
        return {
            "exists": True,
            "mtime_ns": st.st_mtime_ns,
            "mtime_iso": datetime.fromtimestamp(st.st_mtime, tz=timezone.utc).isoformat(),
            "size": st.st_size,
        }
    except (ValueError, OSError):
        return {"exists": False, "mtime_ns": None, "mtime_iso": "", "size": 0}


def _strip_code_spans_keep_lines(text: str) -> str:
    def _blank(match: re.Match[str]) -> str:
        return "\n" * match.group(0).count("\n")

    return _WIKILINK_SCAN_RE.sub(
        lambda m: _blank(m) if m.group(1) else m.group(0),
        text or "",
    )


def _index_course_lessons_for_links(course_lessons: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    by_stem: dict[str, dict[str, Any]] = {}
    by_norm: dict[str, dict[str, Any]] = {}
    by_num: dict[int, dict[str, Any]] = {}
    for lesson in course_lessons or []:
        rel = (lesson.get("obsidian_rel_path") or "").strip()
        if rel:
            stem = Path(rel).stem
            by_stem[stem.lower()] = lesson
            by_stem[rel.replace("\\", "/").lstrip("/").lower()] = lesson
            if rel.lower().endswith(".md"):
                by_stem[rel.replace("\\", "/").lstrip("/")[:-3].lower()] = lesson
            p_stem, stem_title = split_prefix_and_title(stem)
            if stem_title:
                by_norm.setdefault(normalize_title(stem_title), lesson)
            if p_stem.isdigit():
                by_num.setdefault(int(p_stem), lesson)
        title = (lesson.get("title") or "").strip()
        if title:
            by_norm.setdefault(normalize_title(title), lesson)
        pref = (lesson.get("number_prefix") or "").strip()
        if pref.isdigit():
            by_num.setdefault(int(pref), lesson)
        if title and pref:
            by_stem.setdefault(f"{pref} {title}".lower(), lesson)
    return {"by_stem": by_stem, "by_norm": by_norm, "by_num": by_num}


def _resolve_wikilink_target(
    target: str,
    indexes: dict[str, dict[str, Any]],
) -> dict[str, Any] | None:
    clean = (target or "").strip().replace("\\", "/")
    if not clean:
        return None
    low = clean.lower()
    if low.endswith(".md"):
        low_no_ext = low[:-3]
    else:
        low_no_ext = low
    by_stem = indexes["by_stem"]
    by_norm = indexes["by_norm"]
    by_num = indexes["by_num"]

    for key in (low, low_no_ext, Path(low_no_ext).name):
        if key in by_stem:
            return by_stem[key]

    base_name = Path(clean).stem
    norm_full = normalize_title(base_name)
    if norm_full and norm_full in by_norm:
        return by_norm[norm_full]

    pref, stem_title = split_prefix_and_title(base_name)
    if stem_title:
        norm_title = normalize_title(stem_title)
        if norm_title and norm_title in by_norm:
            return by_norm[norm_title]
    if pref.isdigit() and int(pref) in by_num:
        cand = by_num[int(pref)]
        if not stem_title:
            return cand
        cand_words = set(normalize_title(cand.get("title") or "").split())
        tgt_words = set(normalize_title(stem_title).split())
        if not cand_words or not tgt_words or len(cand_words & tgt_words) >= 1:
            return cand
    return None


def _build_vault_note_fallback_index(vault_root: Path, course_folder: str) -> dict[str, str]:
    """Quickly map lowercase note stems inside course_folder (if available) to rel_paths."""
    out: dict[str, str] = {}
    if not vault_root.is_dir():
        return out
    try:
        folder_path = safe_vault_path(vault_root, course_folder) if course_folder else vault_root
    except ValueError:
        return out
    if not folder_path.is_dir():
        return out
    root = vault_root.expanduser().resolve()
    try:
        for cur, _, filenames in root_walk(folder_path):
            for fname in filenames:
                if not fname.endswith(".md") or fname.lower() in IGNORED_NOTE_NAMES:
                    continue
                rel = str((cur / fname).relative_to(root))
                out.setdefault(Path(fname).stem.lower(), rel)
    except OSError:
        pass
    return out


def _extract_snippet_for_target(text: str, target_raw: str) -> str:
    for line in (text or "").splitlines():
        if f"[[{target_raw}" in line:
            cleaned = re.sub(r"\[\[([^\]|]+)(?:\|([^\]]+))?\]\]", lambda m: (m.group(2) or m.group(1)).strip(), line)
            cleaned = re.sub(r"^[#>\-*\s]+", "", cleaned).strip()
            if len(cleaned) > 110:
                return cleaned[:107].rstrip() + "…"
            return cleaned
    return ""


def extract_lesson_links(
    content_md: str,
    lesson_id: str,
    course_lessons: list[dict[str, Any]],
    vault_root: Path,
    course_folder: str = "",
    vault_name_override: str = "",
) -> dict[str, Any]:
    """Extract outgoing `[[wikilink]]`s and course-internal backlinks for a lesson."""
    indexes = _index_course_lessons_for_links(course_lessons)
    root = vault_root.expanduser().resolve()
    vault_fallback: dict[str, str] | None = None

    outgoing: list[dict[str, Any]] = []
    seen_out: set[str] = set()
    for m in _WIKILINK_SCAN_RE.finditer(content_md or ""):
        if m.group(1) or m.group(2) == "!":
            continue
        target = (m.group(3) or "").strip()
        if not target:
            continue
        dedup_key = target.lower()
        if dedup_key in seen_out:
            continue
        seen_out.add(dedup_key)
        alias_raw = (m.group(5) or "").lstrip("|").strip()
        label = alias_raw or Path(target).stem
        matched = _resolve_wikilink_target(target, indexes)
        if matched is not None:
            rel = (matched.get("obsidian_rel_path") or "").strip()
            uri = build_obsidian_uri(root, rel, vault_name_override) if rel else ""
            outgoing.append(
                {
                    "target": target,
                    "alias": alias_raw,
                    "label": label,
                    "resolved": True,
                    "lesson_id": matched.get("id") or "",
                    "number_prefix": matched.get("number_prefix") or "",
                    "title": matched.get("title") or label,
                    "obsidian_rel_path": rel,
                    "obsidian_uri": uri,
                }
            )
        else:
            if vault_fallback is None:
                vault_fallback = _build_vault_note_fallback_index(root, course_folder)
            rel = vault_fallback.get(Path(target).stem.lower(), "")
            uri = build_obsidian_uri(root, rel, vault_name_override) if rel else ""
            outgoing.append(
                {
                    "target": target,
                    "alias": alias_raw,
                    "label": label,
                    "resolved": bool(rel),
                    "lesson_id": "",
                    "number_prefix": "",
                    "title": label,
                    "obsidian_rel_path": rel,
                    "obsidian_uri": uri,
                }
            )

    backlinks: list[dict[str, Any]] = []
    seen_back: set[str] = set()
    for other in course_lessons or []:
        oid = other.get("id") or ""
        if not oid or oid == lesson_id or oid in seen_back:
            continue
        other_md = other.get("content_md") or ""
        if "[[" not in other_md:
            continue
        for m in _WIKILINK_SCAN_RE.finditer(other_md):
            if m.group(1) or m.group(2) == "!":
                continue
            target = (m.group(3) or "").strip()
            if not target:
                continue
            matched = _resolve_wikilink_target(target, indexes)
            if matched is not None and matched.get("id") == lesson_id:
                seen_back.add(oid)
                rel = (other.get("obsidian_rel_path") or "").strip()
                backlinks.append(
                    {
                        "lesson_id": oid,
                        "number_prefix": other.get("number_prefix") or "",
                        "title": other.get("title") or "",
                        "obsidian_rel_path": rel,
                        "obsidian_uri": build_obsidian_uri(root, rel, vault_name_override) if rel else "",
                        "snippet": _extract_snippet_for_target(other_md, target),
                    }
                )
                break

    return {"outgoing": outgoing, "backlinks": backlinks}


def apply_markdown_patch(
    raw_text: str,
    *,
    target_heading: str = "",
    insert_mode: str = "end_of_section",
    anchor_text: str = "",
    patch_md: str = "",
) -> dict[str, Any]:
    """Deterministically insert a surgical Markdown block while preserving YAML frontmatter."""
    clean_patch = (patch_md or "").strip("\r\n").rstrip()
    if not clean_patch.strip():
        raise ValueError("Il contenuto della patch non può essere vuoto")

    meta, body = parse_frontmatter(raw_text or "")
    has_frontmatter = bool(meta)
    lines = body.splitlines()
    patch_lines = clean_patch.splitlines()

    insert_idx: int | None = None
    applied_location = "In fondo alla nota"

    norm_mode = (insert_mode or "end_of_section").strip().lower()
    clean_anchor = (anchor_text or "").strip()

    # 1. Exact/whitespace-normalized unique anchor match
    if norm_mode == "after_anchor" and clean_anchor:
        exact_matches = [i for i, ln in enumerate(lines) if clean_anchor in ln]
        if len(exact_matches) == 1:
            insert_idx = exact_matches[0] + 1
            applied_location = "Subito dopo il punto indicato"
        else:
            norm_anchor = re.sub(r"\s+", " ", clean_anchor).lower()
            fuzzy_matches = [
                i for i, ln in enumerate(lines) if norm_anchor in re.sub(r"\s+", " ", ln).lower()
            ]
            if len(fuzzy_matches) == 1:
                insert_idx = fuzzy_matches[0] + 1
                applied_location = "Subito dopo il punto indicato"

    # 2. Target heading section end
    clean_heading = (target_heading or "").strip()
    if insert_idx is None and clean_heading and norm_mode != "end_of_note":
        clean_heading_text = re.sub(r"^#{1,6}\s+", "", clean_heading).strip()
        norm_tgt = normalize_title(clean_heading_text)
        heading_hits: list[tuple[int, int, str]] = []
        for idx, ln in enumerate(lines):
            hm = _MD_HEADING_LINE_RE.match(ln)
            if not hm:
                continue
            lvl = len(hm.group(1))
            htxt = hm.group(2).strip()
            if normalize_title(htxt) == norm_tgt or (
                norm_tgt and (norm_tgt in normalize_title(htxt) or normalize_title(htxt) in norm_tgt)
            ):
                heading_hits.append((idx, lvl, htxt))
        if heading_hits:
            h_idx, h_lvl, matched_title = heading_hits[0]
            end_idx = len(lines)
            for j in range(h_idx + 1, len(lines)):
                hm = _MD_HEADING_LINE_RE.match(lines[j])
                if hm and len(hm.group(1)) <= h_lvl:
                    end_idx = j
                    break
            # Back up over trailing blank lines inside the section
            while end_idx > h_idx + 1 and not lines[end_idx - 1].strip():
                end_idx -= 1
            insert_idx = end_idx
            applied_location = f"In fondo a «{matched_title}»"

    # 3. Fallback: end of note
    if insert_idx is None:
        end_idx = len(lines)
        while end_idx > 0 and not lines[end_idx - 1].strip():
            end_idx -= 1
        insert_idx = end_idx
        applied_location = "In fondo alla nota"

    before = lines[:insert_idx]
    after = lines[insert_idx:]

    block: list[str] = []
    if before and before[-1].strip():
        block.append("")
    block.extend(patch_lines)
    if after and after[0].strip():
        block.append("")

    new_lines = before + block + after
    new_body = "\n".join(new_lines).lstrip("\r\n").rstrip() + "\n"
    patched_raw = serialize_frontmatter(meta, new_body) if has_frontmatter else new_body

    # Build compact diff preview hunks (2 context lines before/after)
    ctx_before = [ln for ln in before[-3:] if ln is not None]
    ctx_after = [ln for ln in after[:3] if ln is not None]
    diff_hunks: list[dict[str, str]] = []
    for ln in ctx_before[-2:]:
        diff_hunks.append({"type": "ctx", "text": ln})
    for ln in patch_lines:
        diff_hunks.append({"type": "add", "text": ln})
    for ln in ctx_after[:2]:
        diff_hunks.append({"type": "ctx", "text": ln})

    return {
        "patched_raw": patched_raw,
        "patched_body": new_body,
        "applied_location": applied_location,
        "added_lines": len(patch_lines),
        "diff_hunks": diff_hunks,
    }
