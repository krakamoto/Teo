import base64
import os
import re
import shutil
import tempfile
import unicodedata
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
