#!/usr/bin/env bash
# setup-unified-server.sh — Installa e attiva il servizio systemd unificato Teo
# Sostituisce eventuali servizi legacy uniai.service e teo-sync.service.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$(readlink -f "$0")")" && pwd)"
CONFIG_DIR="${HOME}/.config/teo"
ENV_FILE="${CONFIG_DIR}/server.env"
LEGACY_SYNC_ENV="${CONFIG_DIR}/sync.env"
SERVICE_DIR="${HOME}/.config/systemd/user"
SERVICE_FILE="${SERVICE_DIR}/teo.service"
TEMPLATE_FILE="${SCRIPT_DIR}/teo.service"

echo "=== Teo Unified Server — Setup systemd ==="

if [[ ! -f "${TEMPLATE_FILE}" ]]; then
    echo "Errore: unit template non trovata in ${TEMPLATE_FILE}" >&2
    exit 1
fi

# 1. Virtual environment e dipendenze Python
if [[ ! -d "${SCRIPT_DIR}/.venv" ]]; then
    echo "→ Creo virtual environment..."
    python3 -m venv "${SCRIPT_DIR}/.venv"
fi

if ! "${SCRIPT_DIR}/.venv/bin/python" -c "import fastapi, uvicorn, yaml, PIL, multipart" >/dev/null 2>&1; then
    echo "→ Installo/aggiorno dipendenze Python..."
    "${SCRIPT_DIR}/.venv/bin/pip" install -q --upgrade pip
    "${SCRIPT_DIR}/.venv/bin/pip" install -q -r "${SCRIPT_DIR}/requirements.txt"
else
    echo "→ Dipendenze Python già presenti nel virtual environment."
fi

# 2. Configurazione server.env
mkdir -p "${CONFIG_DIR}"
if [[ ! -f "${ENV_FILE}" ]]; then
    TOKEN=""
    if [[ -f "${LEGACY_SYNC_ENV}" ]]; then
        TOKEN="$(grep -E '^TEO_SYNC_TOKEN=' "${LEGACY_SYNC_ENV}" | head -n 1 | cut -d= -f2- | tr -d '[:space:]' || true)"
    fi
    if [[ -z "${TOKEN}" ]]; then
        TOKEN="$("${SCRIPT_DIR}/.venv/bin/python" -c "import secrets; print(secrets.token_urlsafe(32))")"
    fi
    cat > "${ENV_FILE}" <<EOF
# Configurazione Teo Unified Server
TEO_HOST=0.0.0.0
TEO_PORT=8765
TEO_SYNC_TOKEN=${TOKEN}

# Autenticazione remota opzionale (localhost resta sempre esente salvo TRUST_PROXY=true)
APP_PASSWORD=
COOKIE_SECURE=false
TRUST_PROXY=false

# WebDAV per Obsidian Mobile (Remotely Save)
WEBDAV_ENABLED=false
WEBDAV_PATH=/webdav
WEBDAV_USERNAME=teo
WEBDAV_PASSWORD=
WEBDAV_AUTO_CLEAN_LINKS=true

# Percorso vault Obsidian (opzionale, sovrascrive il default se impostato)
# TEO_VAULT_PATH=${HOME}/Documents
EOF
    chmod 600 "${ENV_FILE}"
    echo "→ Creato file di configurazione: ${ENV_FILE}"
else
    echo "→ File di configurazione già esistente: ${ENV_FILE}"
    TOKEN="$(grep -E '^TEO_SYNC_TOKEN=' "${ENV_FILE}" | head -n 1 | cut -d= -f2- | tr -d '[:space:]' || true)"
fi

# 3. Arresta e disabilita servizi legacy (uniai.service, teo-sync.service)
_stop_disable_unit() {
    local unit="$1"
    if systemctl --user show-environment >/dev/null 2>&1; then
        systemctl --user stop "${unit}" >/dev/null 2>&1 || true
        systemctl --user disable "${unit}" >/dev/null 2>&1 || true
    elif command -v busctl >/dev/null 2>&1; then
        busctl --user call org.freedesktop.systemd1 /org/freedesktop/systemd1 \
            org.freedesktop.systemd1.Manager StopUnit ss "${unit}" replace >/dev/null 2>&1 || true
        busctl --user call org.freedesktop.systemd1 /org/freedesktop/systemd1 \
            org.freedesktop.systemd1.Manager DisableUnitFiles asb 1 "${unit}" false >/dev/null 2>&1 || true
    fi
}

echo "→ Disattivo eventuali servizi legacy (uniai.service, teo-sync.service)..."
_stop_disable_unit "uniai.service"
_stop_disable_unit "teo-sync.service"

# 4. Installa e avvia teo.service (--user)
mkdir -p "${SERVICE_DIR}"
chmod +x "${SCRIPT_DIR}/run.sh"
if [[ "${SCRIPT_DIR}" == "${HOME}/UniAi/Teo" ]]; then
    cp "${TEMPLATE_FILE}" "${SERVICE_FILE}"
else
    sed "s|%h/UniAi/Teo|${SCRIPT_DIR}|g" "${TEMPLATE_FILE}" > "${SERVICE_FILE}"
fi

if systemctl --user show-environment >/dev/null 2>&1; then
    systemctl --user daemon-reload
    systemctl --user enable --now teo.service
    loginctl enable-linger "${USER}" >/dev/null 2>&1 || true
    echo "→ Servizio teo.service abilitato e avviato tramite systemctl --user"
elif command -v busctl >/dev/null 2>&1; then
    busctl --user call org.freedesktop.systemd1 /org/freedesktop/systemd1 \
        org.freedesktop.systemd1.Manager Reload >/dev/null 2>&1 || true
    busctl --user call org.freedesktop.systemd1 /org/freedesktop/systemd1 \
        org.freedesktop.systemd1.Manager EnableUnitFiles asbb 1 "teo.service" false false >/dev/null 2>&1 || true
    busctl --user call org.freedesktop.systemd1 /org/freedesktop/systemd1 \
        org.freedesktop.systemd1.Manager RestartUnit ss "teo.service" replace >/dev/null 2>&1 || true
    loginctl enable-linger "${USER}" >/dev/null 2>&1 || true
    echo "→ Servizio teo.service abilitato e avviato tramite D-Bus (busctl --user)"
else
    echo "Errore: systemd utente non raggiungibile." >&2
    exit 2
fi

# 5. Verifica endpoint di health
PORT_VAL="$(grep -E '^TEO_PORT=' "${ENV_FILE}" | head -n 1 | cut -d= -f2- | tr -d '[:space:]' || true)"
PORT_VAL="${PORT_VAL:-8765}"
BASE_URL="http://127.0.0.1:${PORT_VAL}"

echo "→ Attendo risposta su ${BASE_URL}/api/health ..."
READY=0
for _ in $(seq 1 30); do
    if "${SCRIPT_DIR}/.venv/bin/python" - <<PYEOF >/dev/null 2>&1
import json, urllib.request
with urllib.request.urlopen("${BASE_URL}/api/health", timeout=1.5) as resp:
    data = json.loads(resp.read())
assert data.get("status") == "ok" and data.get("ok") is True
PYEOF
    then
        READY=1
        break
    fi
    sleep 0.5
done

if [[ "${READY}" -ne 1 ]]; then
    echo "Attenzione: /api/health non ha risposto entro il timeout previsto." >&2
    exit 1
fi

"${SCRIPT_DIR}/.venv/bin/python" - <<PYEOF
import json, urllib.request
req = urllib.request.Request("${BASE_URL}/sync/health", headers={"X-Teo-Token": "${TOKEN}"})
with urllib.request.urlopen(req, timeout=3.0) as resp:
    data = json.loads(resp.read())
assert data.get("status") == "ok", f"Unexpected sync health: {data}"
print("→ /api/health e /sync/health verificati con successo:", data)
PYEOF

LOCAL_IP="$(ip route get 1 2>/dev/null | awk '{for(i=1;i<=NF;i++) if($i=="src") print $(i+1)}' | head -1 || hostname -I | awk '{print $1}')"
echo ""
echo "=== Configurazione Teo Unified Server completata ==="
echo "   URL locale:  http://127.0.0.1:${PORT_VAL}"
echo "   URL LAN:     http://${LOCAL_IP:-<IP_FISSO>}:${PORT_VAL}"
echo "   Token Sync:  ${TOKEN}"
echo "   File env:    ${ENV_FILE}"
