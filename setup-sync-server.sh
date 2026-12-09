#!/usr/bin/env bash
# setup-sync-server.sh — Configura il fisso come server di sync per Teo
# Eseguire UNA SOLA VOLTA sul PC fisso.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
USER_NAME="$(whoami)"
CONFIG_DIR="$HOME/.config/teo"
ENV_FILE="$CONFIG_DIR/sync.env"
SERVICE_NAME="teo-sync@${USER_NAME}.service"

echo "=== Teo Sync — Setup Server (fisso) ==="

# 1. Installa dipendenze Python se mancanti
if [[ ! -d "$SCRIPT_DIR/.venv" ]]; then
    echo "→ Creo virtual environment..."
    python3 -m venv "$SCRIPT_DIR/.venv"
fi

echo "→ Installo dipendenze Python..."
"$SCRIPT_DIR/.venv/bin/pip" install -q --upgrade pip
"$SCRIPT_DIR/.venv/bin/pip" install -q -r "$SCRIPT_DIR/requirements.txt"

# 2. Genera token segreto se non esiste
mkdir -p "$CONFIG_DIR"
if [[ ! -f "$ENV_FILE" ]]; then
    TOKEN=$(python3 -c "import secrets; print(secrets.token_urlsafe(32))")
    echo "TEO_SYNC_TOKEN=${TOKEN}" > "$ENV_FILE"
    chmod 600 "$ENV_FILE"
    echo "→ Token generato e salvato in $ENV_FILE"
    echo "   TOKEN: ${TOKEN}"
    echo "   ⚠  Copia questo token sul portatile!"
else
    echo "→ File env già esistente: $ENV_FILE"
    TOKEN=$(grep TEO_SYNC_TOKEN "$ENV_FILE" | cut -d= -f2)
    echo "   TOKEN attuale: ${TOKEN}"
fi

# 3. Installa e abilita il servizio systemd (--user)
if [[ -f "$SCRIPT_DIR/teo-sync@.service" ]]; then
    mkdir -p "$HOME/.config/systemd/user"
    systemctl --user disable teo-sync.service >/dev/null 2>&1 || true
    sed -e "/^User=/d" \
        -e "s|/home/%i/UniAi/Teo|$SCRIPT_DIR|g" \
        -e "s|/home/%i|$HOME|g" \
        -e "s|%i|$USER_NAME|g" \
        -e "s|WantedBy=multi-user.target|WantedBy=default.target|g" \
        "$SCRIPT_DIR/teo-sync@.service" \
        > "$HOME/.config/systemd/user/teo-sync.service"
    
    systemctl --user daemon-reload
    systemctl --user enable --now teo-sync.service
    sleep 2
    echo "→ Servizio teo-sync.service abilitato e avviato"
    systemctl --user status teo-sync.service --no-pager || true
else
    echo "→ File .service non trovato, avvio manuale:"
    echo "   TEO_SYNC_TOKEN=${TOKEN} .venv/bin/uvicorn sync_server.main:app --host 0.0.0.0 --port 8765"
fi

# 4. Mostra IP locale
LOCAL_IP=$(ip route get 1 2>/dev/null | awk '{for(i=1;i<=NF;i++) if($i=="src") print $(i+1)}' | head -1 || hostname -I | awk '{print $1}')
echo ""
echo "=== Configurazione completata ==="
echo "   Server URL per il portatile: http://${LOCAL_IP}:8765"
echo "   Token: ${TOKEN}"
echo ""
echo "Sul portatile, apri Teo → Impostazioni → Sync e inserisci:"
echo "   URL server: http://${LOCAL_IP}:8765  (oppure https://<nome-tailscale>.ts.net)"
echo "   Token: ${TOKEN}"
echo ""
echo "Opzionale (Server Debian con Tailscale + Google Drive):"
echo "   tailscale serve --bg 8765"
echo "   cp \"$SCRIPT_DIR/teo-backup.service\" \"$SCRIPT_DIR/teo-backup.timer\" ~/.config/systemd/user/"
echo "   systemctl --user daemon-reload && systemctl --user enable --now teo-backup.timer"
