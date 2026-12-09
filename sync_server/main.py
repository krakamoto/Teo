"""
Teo Sync Server — micro-servizio REST standalone che espone il database SQLite di Teo
ai client remoti (portatile, altri PC sulla LAN).

Autenticazione: header  X-Teo-Token: <token>
Il token viene letto dalla variabile d'ambiente TEO_SYNC_TOKEN.

Avvio rapido:
    TEO_SYNC_TOKEN=segreto uvicorn sync_server.main:app --host 0.0.0.0 --port 8765
"""

import sys
from contextlib import asynccontextmanager
from pathlib import Path

# Aggiungiamo la root del progetto al path in modo da poter importare app.*
ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app import webdav
from app.config import ensure_dirs, is_webdav_enabled
from app.db import init_db
from app.sync_routes import (
    SYNC_VERSION,
    create_sync_router,
    get_sync_token,
    require_token,
)

SYNC_TOKEN = get_sync_token()

if not SYNC_TOKEN:
    print(
        "[teo-sync] WARNING: TEO_SYNC_TOKEN non impostato! "
        "Il server accetterà qualsiasi connessione — imposta la variabile prima di esporre sulla rete.",
        file=sys.stderr,
    )


@asynccontextmanager
async def lifespan(_: FastAPI):
    ensure_dirs()
    init_db()
    yield


app = FastAPI(title="Teo Sync Server", version=SYNC_VERSION, lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(create_sync_router(role="sync-server"))
if is_webdav_enabled():
    app.include_router(webdav.router)

__all__ = ["app", "SYNC_VERSION", "SYNC_TOKEN", "require_token"]
