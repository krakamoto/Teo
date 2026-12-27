from __future__ import annotations

import os
from pathlib import Path

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from . import config, sync_client, vault_maintenance
from .db import get_db, get_setting

router = APIRouter()


class RebuildIndexesRequest(BaseModel):
    folder: str = ""


class LinkMaintenanceRequest(BaseModel):
    folder: str = ""
    dry_run: bool = True
    rebuild_indexes: bool = True


class RenumberRequest(BaseModel):
    folder: str
    dry_run: bool = True


class RenameSymbolRequest(BaseModel):
    folder: str
    old_symbol: str
    new_symbol: str
    status_filter: str = "all"
    include_notation: bool = True
    dry_run: bool = True


def _get_vault_root(conn) -> Path:
    raw = get_setting(conn, "vault_path", config.DEFAULT_VAULT_PATH)
    root = Path(raw).expanduser().resolve()
    if not root.is_dir():
        raise HTTPException(status_code=404, detail=f"Vault Obsidian non trovato: {root}")
    return root


@router.post("/api/vault/rebuild-artifacts")
def api_vault_rebuild_artifacts(payload: RebuildIndexesRequest | None = None):
    body = payload or RebuildIndexesRequest()
    with get_db() as conn:
        root = _get_vault_root(conn)
    try:
        return vault_maintenance.rebuild_all_indexes(root, folder=body.folder)
    except (FileNotFoundError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/api/vault/clean-links")
def api_vault_clean_links(payload: LinkMaintenanceRequest | None = None):
    body = payload or LinkMaintenanceRequest()
    with get_db() as conn:
        root = _get_vault_root(conn)
    try:
        return vault_maintenance.clean_broken_wikilinks(
            root,
            folder=body.folder,
            dry_run=body.dry_run,
            rebuild_indexes=body.rebuild_indexes,
        )
    except (FileNotFoundError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/api/vault/normalize-links")
def api_vault_normalize_links(payload: LinkMaintenanceRequest | None = None):
    body = payload or LinkMaintenanceRequest()
    with get_db() as conn:
        root = _get_vault_root(conn)
    try:
        return vault_maintenance.normalize_wikilinks(
            root,
            folder=body.folder,
            dry_run=body.dry_run,
            rebuild_indexes=body.rebuild_indexes,
        )
    except (FileNotFoundError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/api/vault/renumber")
def api_vault_renumber(payload: RenumberRequest):
    if not payload.folder.strip():
        raise HTTPException(status_code=400, detail="Specifica la cartella del corso da rinumerare.")
    with get_db() as conn:
        root = _get_vault_root(conn)
        try:
            res = vault_maintenance.renumber_notes(
                root,
                folder=payload.folder.strip(),
                dry_run=payload.dry_run,
                conn=conn if not payload.dry_run else None,
            )
        except (FileNotFoundError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not payload.dry_run and res.get("updated_db_lessons", 0) > 0:
        sync_client.schedule_push()
    return res


@router.post("/api/vault/rename-symbol")
def api_vault_rename_symbol(payload: RenameSymbolRequest):
    if not payload.folder.strip():
        raise HTTPException(status_code=400, detail="Specifica la cartella del corso su cui rinominare il simbolo.")
    with get_db() as conn:
        root = _get_vault_root(conn)
        try:
            res = vault_maintenance.rename_symbol_in_course(
                root,
                folder=payload.folder.strip(),
                old_symbol=payload.old_symbol,
                new_symbol=payload.new_symbol,
                status_filter=payload.status_filter,
                include_notation=payload.include_notation,
                dry_run=payload.dry_run,
                conn=conn,
            )
        except (FileNotFoundError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not payload.dry_run and (res.get("updated_db_lessons", 0) > 0 or res.get("updated_db_notation")):
        sync_client.schedule_push()
    return res


@router.get("/api/vault/webdav-status")
def api_vault_webdav_status():
    pw = os.environ.get("WEBDAV_PASSWORD", config.WEBDAV_PASSWORD)
    user = os.environ.get("WEBDAV_USERNAME", config.WEBDAV_USERNAME) or "teo"
    return {
        "enabled": config.is_webdav_enabled(),
        "path": config.get_webdav_path(),
        "username": user,
        "password_configured": bool(pw),
        "auto_clean_links": config.WEBDAV_AUTO_CLEAN_LINKS,
        "max_upload_mb": config.WEBDAV_MAX_UPLOAD_MB,
    }
