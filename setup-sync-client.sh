#!/usr/bin/env bash
# setup-sync-client.sh — Configura il portatile come client di sync per Teo
# Eseguire sul portatile dopo aver eseguito setup-sync-server.sh sul fisso.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

echo "=== Teo Sync — Setup Client (portatile) ==="

# 1. Installa dipendenze
if [[ ! -d "$SCRIPT_DIR/.venv" ]]; then
    echo "→ Creo virtual environment..."
    python3 -m venv "$SCRIPT_DIR/.venv"
fi
"$SCRIPT_DIR/.venv/bin/pip" install -q --upgrade pip
"$SCRIPT_DIR/.venv/bin/pip" install -q -r "$SCRIPT_DIR/requirements.txt"

# 2. Chiedi URL e token
read -rp "Inserisci l'URL del server (es. http://192.168.1.100:8765): " SERVER_URL
read -rp "Inserisci il token segreto: " SYNC_TOKEN
echo ""

# 3. Scrivi la config nel DB locale tramite Python
"$SCRIPT_DIR/.venv/bin/python3" - <<PYEOF
import sys
sys.path.insert(0, '$SCRIPT_DIR')
from app.config import ensure_dirs
from app.db import init_db, get_db, set_setting
ensure_dirs()
init_db()
with get_db() as conn:
    set_setting(conn, 'sync_server_url', '${SERVER_URL}'.rstrip('/'))
    set_setting(conn, 'sync_token', '${SYNC_TOKEN}')
    set_setting(conn, 'sync_enabled', 'true')
print("✓ Configurazione sync salvata nel DB locale")
PYEOF

echo ""
echo "=== Setup completato ==="
echo "Avvia Teo normalmente con ./teo-launch.sh"
echo "La sync avverrà automaticamente all'avvio e ogni 5 minuti."
echo "Puoi anche usare il pulsante Sync nella UI di Teo."
