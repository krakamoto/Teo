from __future__ import annotations

import base64
import email.utils
import hmac
import logging
import mimetypes
import os
import shutil
import tempfile
from pathlib import Path
from urllib.parse import quote, unquote, urlparse
from xml.sax.saxutils import escape as xml_escape

from fastapi import APIRouter, Request, Response
from fastapi.responses import FileResponse, PlainTextResponse

from . import config, obsidian, vault_maintenance
from .db import get_db, get_setting

logger = logging.getLogger("teo.webdav")

DAV_METHODS = ["OPTIONS", "GET", "HEAD", "PUT", "DELETE", "PROPFIND", "PROPPATCH", "MKCOL", "COPY", "MOVE"]
DAV_METHODS_HEADER = ", ".join(DAV_METHODS)

router = APIRouter()

_MIME_OVERRIDES = {
    ".md": "text/markdown; charset=utf-8",
    ".markdown": "text/markdown; charset=utf-8",
    ".canvas": "application/json; charset=utf-8",
}


def _webdav_credentials() -> tuple[str, str]:
    user = os.environ.get("WEBDAV_USERNAME", config.WEBDAV_USERNAME) or "teo"
    pw = os.environ.get("WEBDAV_PASSWORD", config.WEBDAV_PASSWORD) or ""
    return user, pw


def _require_basic_auth(request: Request) -> Response | None:
    expected_user, expected_pw = _webdav_credentials()
    if not expected_pw:
        return PlainTextResponse(
            "WEBDAV_PASSWORD non configurata sul server.",
            status_code=401,
            headers={"WWW-Authenticate": 'Basic realm="Teo Obsidian Vault", charset="UTF-8"'},
        )
    auth_header = request.headers.get("authorization", "")
    if auth_header.startswith("Basic "):
        try:
            decoded = base64.b64decode(auth_header[6:].strip()).decode("utf-8")
            if ":" in decoded:
                u, p = decoded.split(":", 1)
                if (
                    hmac.compare_digest(u.encode("utf-8"), expected_user.encode("utf-8"))
                    and hmac.compare_digest(p.encode("utf-8"), expected_pw.encode("utf-8"))
                ):
                    return None
        except Exception:
            pass
    return PlainTextResponse(
        "Autenticazione WebDAV richiesta.",
        status_code=401,
        headers={"WWW-Authenticate": 'Basic realm="Teo Obsidian Vault", charset="UTF-8"'},
    )


def _get_vault_root() -> Path:
    override = os.environ.get("WEBDAV_ROOT", config.WEBDAV_ROOT).strip()
    if override:
        raw = override
    else:
        with get_db() as conn:
            raw = get_setting(conn, "vault_path", config.DEFAULT_VAULT_PATH)
    root = Path(raw).expanduser().resolve()
    if not root.is_dir():
        raise FileNotFoundError(f"Vault Obsidian non trovato: {root}")
    return root


def _clean_rel_path(raw_subpath: str) -> str:
    decoded = unquote(raw_subpath or "")
    segments = [seg for seg in decoded.split("/") if seg]
    for seg in segments:
        if seg in (".", "..") or "\\" in seg or "\x00" in seg:
            raise ValueError("Percorso WebDAV non consentito.")
    return "/".join(segments)


def _resolve_destination(request: Request, vault_root: Path, base_prefix: str) -> Path:
    dest_hdr = request.headers.get("destination", "").strip()
    if not dest_hdr:
        raise ValueError("Header Destination mancante.")
    parsed = urlparse(dest_hdr)
    raw_path = unquote(parsed.path or dest_hdr)
    prefix = base_prefix.rstrip("/")
    if prefix and raw_path.startswith(prefix):
        raw_path = raw_path[len(prefix) :]
    rel = _clean_rel_path(raw_path.lstrip("/"))
    return obsidian.safe_vault_path(vault_root, rel)


def _format_href(base_prefix: str, rel_path: str, is_dir: bool) -> str:
    prefix = base_prefix.rstrip("/")
    encoded = "/".join(quote(seg) for seg in rel_path.split("/") if seg)
    href = f"{prefix}/{encoded}" if encoded else f"{prefix}/"
    if is_dir and not href.endswith("/"):
        href += "/"
    return href


def _prop_response_xml(href: str, target: Path) -> str:
    st = target.stat()
    is_dir = target.is_dir()
    mtime_http = email.utils.formatdate(st.st_mtime, usegmt=True)
    etag = f'"{int(st.st_mtime_ns)}-{st.st_size}"'
    name = xml_escape(target.name or "/")

    if is_dir:
        res_type = "<D:resourcetype><D:collection/></D:resourcetype>"
        size_xml = ""
        ctype_xml = ""
    else:
        res_type = "<D:resourcetype/>"
        size_xml = f"<D:getcontentlength>{st.st_size}</D:getcontentlength>"
        ctype = _MIME_OVERRIDES.get(target.suffix.lower()) or mimetypes.guess_type(target.name)[0] or "application/octet-stream"
        ctype_xml = f"<D:getcontenttype>{xml_escape(ctype)}</D:getcontenttype>"

    return (
        "<D:response>"
        f"<D:href>{xml_escape(href)}</D:href>"
        "<D:propstat>"
        "<D:prop>"
        f"<D:displayname>{name}</D:displayname>"
        f"{res_type}"
        f"<D:getlastmodified>{xml_escape(mtime_http)}</D:getlastmodified>"
        f"<D:getetag>{xml_escape(etag)}</D:getetag>"
        f"{size_xml}"
        f"{ctype_xml}"
        "</D:prop>"
        "<D:status>HTTP/1.1 200 OK</D:status>"
        "</D:propstat>"
        "</D:response>"
    )


def _auto_clean_links_if_enabled(vault_root: Path) -> None:
    if not config.WEBDAV_AUTO_CLEAN_LINKS:
        return
    try:
        clean_root = vault_root
        try:
            with get_db() as conn:
                raw_vp = get_setting(conn, "vault_path", config.DEFAULT_VAULT_PATH)
            vp = Path(raw_vp).expanduser().resolve()
            if vp.is_dir():
                clean_root = vp
        except Exception:
            pass
        res = vault_maintenance.clean_broken_wikilinks(clean_root, dry_run=False)
        if res["removed_links"] > 0:
            logger.info("[webdav] rimossi %d wikilink orfani in %d note.", res["removed_links"], res["changed_files"])
    except Exception as exc:
        logger.warning("[webdav] pulizia wikilink non riuscita: %s", exc)


async def _handle_webdav(request: Request, subpath: str = "") -> Response:
    if not config.is_webdav_enabled():
        return PlainTextResponse("WebDAV non abilitato.", status_code=404)

    auth_err = _require_basic_auth(request)
    if auth_err is not None:
        return auth_err

    method = request.method.upper()
    base_prefix = config.get_webdav_path()

    if method == "OPTIONS":
        return Response(
            status_code=200,
            headers={
                "Allow": DAV_METHODS_HEADER,
                "DAV": "1, 2",
                "MS-Author-Via": "DAV",
            },
        )

    try:
        vault_root = _get_vault_root()
        rel_path = _clean_rel_path(subpath)
        target = obsidian.safe_vault_path(vault_root, rel_path)
    except FileNotFoundError as exc:
        return PlainTextResponse(str(exc), status_code=503)
    except ValueError as exc:
        msg = str(exc)
        code = 403 if "fuori dal vault" in msg.lower() else 400
        return PlainTextResponse(msg, status_code=code)

    if method == "PROPFIND":
        if not target.exists():
            return PlainTextResponse("Non trovato.", status_code=404)
        depth = request.headers.get("depth", "1").strip().lower()
        entries: list[tuple[str, Path]] = [(_format_href(base_prefix, rel_path, target.is_dir()), target)]
        if target.is_dir() and depth != "0":
            for child in sorted(target.iterdir(), key=lambda p: p.name.lower()):
                if child.name.startswith(".") and child.name not in {".obsidian"}:
                    continue
                child_rel = f"{rel_path}/{child.name}" if rel_path else child.name
                entries.append((_format_href(base_prefix, child_rel, child.is_dir()), child))
        xml_body = (
            '<?xml version="1.0" encoding="utf-8"?>'
            '<D:multistatus xmlns:D="DAV:">'
            + "".join(_prop_response_xml(href, p) for href, p in entries)
            + "</D:multistatus>"
        )
        return Response(content=xml_body, status_code=207, media_type="application/xml; charset=utf-8")

    if method == "PROPPATCH":
        if not target.exists():
            return PlainTextResponse("Non trovato.", status_code=404)
        href = _format_href(base_prefix, rel_path, target.is_dir())
        xml_body = (
            '<?xml version="1.0" encoding="utf-8"?>'
            '<D:multistatus xmlns:D="DAV:">'
            f"<D:response><D:href>{xml_escape(href)}</D:href>"
            "<D:propstat><D:prop/><D:status>HTTP/1.1 200 OK</D:status></D:propstat>"
            "</D:response></D:multistatus>"
        )
        return Response(content=xml_body, status_code=207, media_type="application/xml; charset=utf-8")

    if method in ("GET", "HEAD"):
        if not target.exists():
            return PlainTextResponse("Non trovato.", status_code=404)
        if target.is_dir():
            return Response(status_code=200, headers={"Allow": DAV_METHODS_HEADER})
        ctype = _MIME_OVERRIDES.get(target.suffix.lower()) or mimetypes.guess_type(target.name)[0] or "application/octet-stream"
        st = target.stat()
        if method == "HEAD":
            return Response(
                status_code=200,
                headers={"Content-Length": str(st.st_size), "Content-Type": ctype},
            )
        return Response(
            content=target.read_bytes(),
            status_code=200,
            media_type=ctype,
            headers={
                "Content-Length": str(st.st_size),
                "X-Content-Type-Options": "nosniff",
            },
        )

    if method == "MKCOL":
        if target.exists():
            return PlainTextResponse("Esiste già.", status_code=405)
        if not target.parent.is_dir():
            return PlainTextResponse("Cartella padre mancante.", status_code=409)
        target.mkdir(parents=False, exist_ok=True)
        return Response(status_code=201)

    if method == "PUT":
        if target.is_dir():
            return PlainTextResponse("Impossibile sovrascrivere una cartella.", status_code=405)
        body = await request.body()
        max_bytes = config.WEBDAV_MAX_UPLOAD_MB * 1024 * 1024
        if len(body) > max_bytes:
            return PlainTextResponse("File troppo grande per WebDAV.", status_code=413)
        existed = target.exists()
        target.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(prefix=".teo_dav_", dir=str(target.parent))
        tmp_path = Path(tmp_name)
        try:
            with os.fdopen(fd, "wb") as fh:
                fh.write(body)
                fh.flush()
            os.replace(tmp_path, target)
        except Exception:
            tmp_path.unlink(missing_ok=True)
            raise
        return Response(status_code=204 if existed else 201)

    if method == "DELETE":
        if target == vault_root:
            return PlainTextResponse("Impossibile eliminare la radice del vault.", status_code=403)
        if not target.exists():
            return PlainTextResponse("Non trovato.", status_code=404)
        was_dir = target.is_dir()
        was_md = target.suffix.lower() == ".md"
        if was_dir:
            shutil.rmtree(target)
        else:
            target.unlink()
        if was_dir or was_md:
            _auto_clean_links_if_enabled(vault_root)
        return Response(status_code=204)

    if method in ("COPY", "MOVE"):
        if not target.exists():
            return PlainTextResponse("Sorgente non trovata.", status_code=404)
        try:
            dest = _resolve_destination(request, vault_root, base_prefix)
        except ValueError as exc:
            return PlainTextResponse(str(exc), status_code=400)
        if dest == target:
            return PlainTextResponse("Destinazione uguale alla sorgente.", status_code=403)
        overwrite = request.headers.get("overwrite", "T").strip().upper() != "F"
        dest_existed = dest.exists()
        if dest_existed and not overwrite:
            return PlainTextResponse("Destinazione già esistente.", status_code=412)
        dest.parent.mkdir(parents=True, exist_ok=True)

        if method == "COPY":
            if target.is_dir():
                if dest.exists():
                    shutil.rmtree(dest)
                shutil.copytree(target, dest)
            else:
                shutil.copy2(target, dest)
            return Response(status_code=204 if dest_existed else 201)

        # MOVE
        was_dir = target.is_dir()
        was_md = target.suffix.lower() == ".md"
        if dest.exists():
            if dest.is_dir():
                shutil.rmtree(dest)
            else:
                dest.unlink()
        shutil.move(str(target), str(dest))
        if was_dir or was_md:
            _auto_clean_links_if_enabled(vault_root)
        return Response(status_code=204 if dest_existed else 201)

    return PlainTextResponse(f"Metodo non supportato: {method}", status_code=405)


_WEBDAV_PREFIX = config.get_webdav_path()


@router.api_route(_WEBDAV_PREFIX, methods=DAV_METHODS)
async def webdav_root(request: Request):
    return await _handle_webdav(request, "")


@router.api_route(f"{_WEBDAV_PREFIX}/{{subpath:path}}", methods=DAV_METHODS)
async def webdav_subpath(request: Request, subpath: str = ""):
    return await _handle_webdav(request, subpath)
