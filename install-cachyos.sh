#!/usr/bin/env bash
set -euo pipefail

# ---------------------------------------------------------------------------
# Teo — Script di installazione automatica per CachyOS / Arch Linux
# ---------------------------------------------------------------------------

REPO_DIR="$(cd "$(dirname "$(readlink -f "$0")")" && pwd)"
APP_NAME="Teo"
DESKTOP_DIR="${HOME}/.local/share/applications"
ICON_DIR="${HOME}/.local/share/icons/hicolor/scalable/apps"
DESKTOP_FILE="${DESKTOP_DIR}/teo.desktop"
ICON_FILE="${ICON_DIR}/teo.svg"

info()  { printf "\033[1;34m[Teo]\033[0m %s\n" "$*"; }
ok()    { printf "\033[1;32m[OK]\033[0m  %s\n" "$*"; }
warn()  { printf "\033[1;33m[ATTENZIONE]\033[0m %s\n" "$*"; }
err()   { printf "\033[1;31m[ERRORE]\033[0m %s\n" "$*" >&2; }

info "Installazione di ${APP_NAME} da: ${REPO_DIR}"

# 1. Dipendenze di sistema via pacman (CachyOS / Arch)
if command -v pacman >/dev/null 2>&1; then
  MISSING_PKGS=()
  for pkg in python poppler xdg-utils curl git; do
    if ! pacman -Qi "${pkg}" >/dev/null 2>&1; then
      MISSING_PKGS+=("${pkg}")
    fi
  done
  if (( ${#MISSING_PKGS[@]} > 0 )); then
    info "Installazione pacchetti di sistema mancanti: ${MISSING_PKGS[*]}"
    sudo pacman -S --needed --noconfirm "${MISSING_PKGS[@]}"
  else
    ok "Tutte le dipendenze di sistema (python, poppler, xdg-utils, curl, git) sono già installate."
  fi
else
  warn "pacman non trovato: assicurati di avere installati python3, pdftotext/pdfinfo (poppler) e xdg-open."
fi

# 2. Virtualenv Python e dipendenze
cd "${REPO_DIR}"
if [[ ! -d ".venv" ]]; then
  info "Creazione ambiente virtuale Python (.venv)..."
  python -m venv .venv
fi

info "Installazione/aggiornamento dipendenze Python da requirements.txt..."
"${REPO_DIR}/.venv/bin/pip" install --upgrade pip >/dev/null
"${REPO_DIR}/.venv/bin/pip" install -r "${REPO_DIR}/requirements.txt"
ok "Dipendenze Python installate."

# 3. Permessi sugli script di avvio
chmod +x "${REPO_DIR}/run.sh" "${REPO_DIR}/teo-launch.sh" "${REPO_DIR}/install-cachyos.sh" "${REPO_DIR}/setup-tailscale.sh"

# 4. Icona e voce nel menu Start di CachyOS
info "Installazione icona e voce nel menu applicazioni..."
mkdir -p "${DESKTOP_DIR}" "${ICON_DIR}"
cp "${REPO_DIR}/static/teo-icon.svg" "${ICON_FILE}"

cat > "${DESKTOP_FILE}" <<EOF
[Desktop Entry]
Type=Application
Version=1.0
Name=Teo
GenericName=Studio Universitario AI
Comment=App di studio universitario progressivo integrata con Obsidian e Antigravity
Exec=${REPO_DIR}/teo-launch.sh
Path=${REPO_DIR}
Icon=teo
Terminal=false
Categories=Education;Science;Office;
Keywords=studio;universita;obsidian;quiz;teo;ai;
StartupNotify=true
EOF

if command -v desktop-file-validate >/dev/null 2>&1; then
  desktop-file-validate "${DESKTOP_FILE}" && ok "File .desktop validato."
fi
if command -v update-desktop-database >/dev/null 2>&1; then
  update-desktop-database "${DESKTOP_DIR}" >/dev/null 2>&1 || true
fi
if command -v gtk-update-icon-cache >/dev/null 2>&1; then
  gtk-update-icon-cache -f -t "${HOME}/.local/share/icons/hicolor" >/dev/null 2>&1 || true
fi
ok "Teo aggiunto al menu applicazioni (${DESKTOP_FILE})."

# 5. Arresta eventuale istanza precedente così al prossimo avvio carica subito la nuova versione
if pkill -f "uvicorn app.main:app.*--port 8765" 2>/dev/null; then
  ok "Istanza precedente di Teo arrestata: al prossimo avvio verrà caricata la nuova versione."
fi

# 6. Verifica Antigravity CLI (agy)
if command -v agy >/dev/null 2>&1 || [[ -x "${HOME}/.gemini/bin/agy" ]] || [[ -x "${HOME}/.local/bin/agy" ]]; then
  ok "Antigravity CLI (agy) trovata."
else
  warn "La CLI 'agy' (Antigravity) non risulta nel PATH."
  echo "    Installa Antigravity CLI e accedi al tuo account Google eseguendo 'agy' da terminale"
  echo "    prima di generare lezioni o quiz con Teo."
fi

# 7. Configurazione opzionale Tailscale, sync remota e fallback Google Drive
TAILSCALE_CONFIGURED="false"
if [[ -t 0 && -x "${REPO_DIR}/setup-tailscale.sh" ]]; then
  echo
  read -rp "Vuoi configurare ora Tailscale, sync remota e fallback Google Drive? [s/N] " ts_choice
  case "${ts_choice}" in
    s|S|y|Y|si|SI|sì|SÌ)
      "${REPO_DIR}/setup-tailscale.sh" --role client
      TAILSCALE_CONFIGURED="true"
      ;;
  esac
fi

echo
ok "Installazione completata!"
echo "  • Avvia Teo dal menu Start di CachyOS cercando \"Teo\""
echo "  • Oppure da terminale: ${REPO_DIR}/teo-launch.sh"
echo "  • Al primo avvio apri 'Impostazioni & Modelli' per impostare il percorso del tuo vault Obsidian."
if [[ "${TAILSCALE_CONFIGURED}" != "true" ]]; then
  echo "  • Per configurare Tailscale, sync e fallback Drive in seguito: ${REPO_DIR}/setup-tailscale.sh"
fi
