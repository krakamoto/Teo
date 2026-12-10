#!/usr/bin/env bash
set -euo pipefail

# ---------------------------------------------------------------------------
# Teo — Setup automatico Tailscale, MagicDNS, Sync e Google Drive (rclone)
# Supporta sia il ruolo Client (portatile / fisso) che Server (teo-srv).
# ---------------------------------------------------------------------------

REPO_DIR="$(cd "$(dirname "$(readlink -f "$0")")" && pwd)"
DEFAULT_PORT="8765"
DEFAULT_RCLONE_REMOTE="gdrive:TeoSync"

ROLE=""
SERVER_URL_ARG=""
TOKEN_ARG=""
DEVICE_ID_ARG=""
MATERIALS_PATH_ARG=""
RCLONE_REMOTE_ARG=""
PORT="${DEFAULT_PORT}"
SERVE_MODE="auto" # auto | yes | no
SKIP_RCLONE="false"
SKIP_BACKUP_TIMER="false"
CHECK_ONLY="false"
NON_INTERACTIVE="false"

info()  { printf "\033[1;34m[Teo]\033[0m %s\n" "$*"; }
ok()    { printf "\033[1;32m[OK]\033[0m  %s\n" "$*"; }
warn()  { printf "\033[1;33m[ATTENZIONE]\033[0m %s\n" "$*"; }
err()   { printf "\033[1;31m[ERRORE]\033[0m %s\n" "$*" >&2; }

usage() {
  cat <<EOF
Uso: $(basename "$0") [OPZIONI]

Configura automaticamente Tailscale, MagicDNS, tailscale serve, impostazioni
di sincronizzazione Teo e fallback Google Drive (rclone).

Opzioni:
  --role <client|server>     Ruolo della macchina (client o server)
  --server-url <URL>         URL del server Teo (es. https://teo-srv.tailXXXX.ts.net)
  --token <TOKEN>            Token segreto X-Teo-Token (evita il prompt)
  --device-id <ID>           Identificativo dispositivo per fallback rclone
  --materials-path <PATH>    Cartella locale PDF per percorsi portabili
  --rclone-remote <REMOTE>   Remote rclone per fallback Drive (default: ${DEFAULT_RCLONE_REMOTE})
  --port <PORT>              Porta locale di Teo (default: ${DEFAULT_PORT})
  --serve                    Attiva tailscale serve --bg <PORT> senza chiedere
  --no-serve                 Salta la configurazione di tailscale serve
  --skip-rclone              Salta installazione/configurazione rclone
  --skip-backup-timer        (Solo server) Salta setup teo-backup.timer
  --check                    Modalità diagnostica in sola lettura (non modifica nulla)
  --non-interactive          Usa i default rilevati senza prompt interattivi
  -h, --help                 Mostra questo aiuto
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --role)
      [[ $# -ge 2 ]] || { err "Manca il valore per --role"; exit 2; }
      ROLE="$2"
      shift 2
      ;;
    --server-url)
      [[ $# -ge 2 ]] || { err "Manca il valore per --server-url"; exit 2; }
      SERVER_URL_ARG="$2"
      shift 2
      ;;
    --token)
      [[ $# -ge 2 ]] || { err "Manca il valore per --token"; exit 2; }
      TOKEN_ARG="$2"
      shift 2
      ;;
    --device-id)
      [[ $# -ge 2 ]] || { err "Manca il valore per --device-id"; exit 2; }
      DEVICE_ID_ARG="$2"
      shift 2
      ;;
    --materials-path)
      [[ $# -ge 2 ]] || { err "Manca il valore per --materials-path"; exit 2; }
      MATERIALS_PATH_ARG="$2"
      shift 2
      ;;
    --rclone-remote)
      [[ $# -ge 2 ]] || { err "Manca il valore per --rclone-remote"; exit 2; }
      RCLONE_REMOTE_ARG="$2"
      shift 2
      ;;
    --port)
      [[ $# -ge 2 ]] || { err "Manca il valore per --port"; exit 2; }
      PORT="$2"
      shift 2
      ;;
    --serve)
      SERVE_MODE="yes"
      shift
      ;;
    --no-serve)
      SERVE_MODE="no"
      shift
      ;;
    --skip-rclone)
      SKIP_RCLONE="true"
      shift
      ;;
    --skip-backup-timer)
      SKIP_BACKUP_TIMER="true"
      shift
      ;;
    --check)
      CHECK_ONLY="true"
      shift
      ;;
    --non-interactive)
      NON_INTERACTIVE="true"
      shift
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      err "Opzione non riconosciuta: $1"
      usage >&2
      exit 2
      ;;
  esac
done

if [[ -n "${ROLE}" && "${ROLE}" != "client" && "${ROLE}" != "server" ]]; then
  err "Ruolo non valido '${ROLE}'. Usa 'client' oppure 'server'."
  exit 2
fi

if ! [[ "${PORT}" =~ ^[0-9]+$ ]] || (( PORT < 1 || PORT > 65535 )); then
  err "Porta non valida: ${PORT}"
  exit 2
fi

# Guardia anti-root (saltata solo in modalità diagnostica --check)
if [[ "${CHECK_ONLY}" != "true" && "${EUID}" -eq 0 ]]; then
  err "Non eseguire questo script con sudo o come root."
  echo "    Eseguilo come utente normale: ./$(basename "$0")"
  echo "    Lo script userà 'sudo' solo per i singoli comandi di sistema e salverà"
  echo "    le configurazioni utente (~/.config/rclone, ~/.config/teo, data/study.db) nel tuo account."
  exit 1
fi

get_py_bin() {
  if [[ -x "${REPO_DIR}/.venv/bin/python" ]]; then
    echo "${REPO_DIR}/.venv/bin/python"
  elif command -v python3 >/dev/null 2>&1; then
    command -v python3
  elif command -v python >/dev/null 2>&1; then
    command -v python
  else
    return 1
  fi
}

resolve_db_path() {
  if [[ -n "${TEO_DB_PATH:-}" ]]; then
    local py
    if py="$(get_py_bin 2>/dev/null)"; then
      "${py}" -c "import os; from pathlib import Path; print(Path(os.environ['TEO_DB_PATH']).expanduser())"
    else
      echo "${TEO_DB_PATH}"
    fi
  else
    echo "${REPO_DIR}/data/study.db"
  fi
}

ensure_venv() {
  if [[ ! -d "${REPO_DIR}/.venv" ]]; then
    info "Creazione ambiente virtuale Python (.venv)..."
    local sys_py=""
    if command -v python3 >/dev/null 2>&1; then
      sys_py="python3"
    elif command -v python >/dev/null 2>&1; then
      sys_py="python"
    else
      err "Python 3 non trovato nel sistema."
      exit 1
    fi
    "${sys_py}" -m venv "${REPO_DIR}/.venv"
  fi
  if ! "${REPO_DIR}/.venv/bin/python" -c "import fastapi, uvicorn, yaml" >/dev/null 2>&1; then
    info "Installazione dipendenze Python da requirements.txt..."
    "${REPO_DIR}/.venv/bin/pip" install -q --upgrade pip
    "${REPO_DIR}/.venv/bin/pip" install -q -r "${REPO_DIR}/requirements.txt"
    ok "Dipendenze Python installate."
  fi
}

install_missing_packages() {
  local need_tailscale="false"
  local need_rclone="false"

  if ! command -v tailscale >/dev/null 2>&1; then
    need_tailscale="true"
  fi
  if [[ "${SKIP_RCLONE}" != "true" ]] && ! command -v rclone >/dev/null 2>&1; then
    need_rclone="true"
  fi

  if [[ "${need_tailscale}" == "false" && "${need_rclone}" == "false" ]]; then
    ok "Pacchetti di rete necessari già installati (tailscale$([[ "${SKIP_RCLONE}" != "true" ]] && echo ", rclone"))."
    return 0
  fi

  if command -v pacman >/dev/null 2>&1; then
    local pkgs=()
    [[ "${need_tailscale}" == "true" ]] && pkgs+=("tailscale")
    [[ "${need_rclone}" == "true" ]] && pkgs+=("rclone")
    info "Installazione pacchetti via pacman: ${pkgs[*]}"
    sudo pacman -S --needed --noconfirm "${pkgs[@]}"
    ok "Pacchetti installati: ${pkgs[*]}"
  elif command -v apt-get >/dev/null 2>&1; then
    if [[ "${need_tailscale}" == "true" ]]; then
      if apt-cache show tailscale >/dev/null 2>&1; then
        info "Installazione tailscale via apt-get..."
        sudo apt-get update -qq
        sudo apt-get install -y tailscale
      elif command -v curl >/dev/null 2>&1; then
        info "Installazione tailscale tramite script ufficiale Tailscale..."
        curl -fsSL https://tailscale.com/install.sh | sh
      else
        err "Né pacchetto apt tailscale né curl disponibili per installare Tailscale."
        exit 1
      fi
    fi
    if [[ "${need_rclone}" == "true" ]]; then
      info "Installazione rclone via apt-get..."
      sudo apt-get update -qq
      sudo apt-get install -y rclone
    fi
    ok "Dipendenze di sistema installate."
  else
    warn "Package manager pacman/apt-get non rilevato: verifica manualmente tailscale e rclone."
  fi
}

ensure_tailscaled() {
  if command -v systemctl >/dev/null 2>&1; then
    if ! systemctl is-active --quiet tailscaled; then
      info "Avvio e abilitazione del servizio tailscaled..."
      sudo systemctl enable --now tailscaled
    fi
    ok "Servizio tailscaled attivo."
  else
    warn "systemctl non disponibile: assicurati che tailscaled sia avviato."
  fi
}

fix_magicdns() {
  if ! command -v systemctl >/dev/null 2>&1; then
    return 0
  fi
  if systemctl is-active --quiet systemd-resolved && systemctl is-active --quiet NetworkManager; then
    local stub="/run/systemd/resolve/stub-resolv.conf"
    if [[ -f "${stub}" ]]; then
      local current_target=""
      current_target="$(readlink -f /etc/resolv.conf 2>/dev/null || true)"
      if [[ "${current_target}" != "${stub}" ]]; then
        info "Correggo /etc/resolv.conf per abilitare MagicDNS (stub systemd-resolved)..."
        sudo ln -sf "${stub}" /etc/resolv.conf
        sudo systemctl restart NetworkManager tailscaled
        sleep 2
      fi
      if command -v resolvectl >/dev/null 2>&1 && resolvectl status 2>/dev/null | grep -qE 'resolv\.conf mode:\s*stub'; then
        ok "MagicDNS configurato correttamente (resolv.conf mode: stub)."
      else
        warn "Symlink /etc/resolv.conf aggiornato, ma 'resolvectl status' non conferma ancora mode: stub."
      fi
    fi
  fi
}

# Esporta le variabili TS_BACKEND_STATE, TS_SELF_DNS, TS_SELF_SHORT, TS_MAGIC_SUFFIX,
# TS_SUGGESTED_URL, TS_HEALTH_JSON tramite tailscale status --json.
read_tailscale_info() {
  TS_BACKEND_STATE=""
  TS_SELF_DNS=""
  TS_SELF_SHORT=""
  TS_MAGIC_SUFFIX=""
  TS_SUGGESTED_URL=""
  TS_HEALTH_COUNT="0"

  if ! command -v tailscale >/dev/null 2>&1; then
    return 1
  fi
  local raw_json=""
  if ! raw_json="$(tailscale status --json 2>/dev/null)"; then
    return 1
  fi

  local py=""
  if ! py="$(get_py_bin 2>/dev/null)"; then
    return 1
  fi
  local parsed=""
  parsed="$(printf "%s" "${raw_json}" | "${py}" -c '
import json, shlex, sys
try:
    data = json.load(sys.stdin)
except Exception:
    sys.exit(1)
state = str(data.get("BackendState") or "")
self_info = data.get("Self") or {}
self_dns = str(self_info.get("DNSName") or "").rstrip(".")
self_short = self_dns.split(".")[0] if self_dns else str(self_info.get("HostName") or "")
suffix = str(data.get("MagicDNSSuffix") or "").strip(".")
health = data.get("Health") or []
suggested = ""
for peer in (data.get("Peer") or {}).values():
    pdns = str(peer.get("DNSName") or "").rstrip(".")
    phost = str(peer.get("HostName") or "")
    if pdns.startswith("teo-srv.") or phost == "teo-srv":
        suggested = f"https://{pdns}" if pdns else (f"https://teo-srv.{suffix}" if suffix else "")
        break
print(f"TS_BACKEND_STATE={shlex.quote(state)}")
print(f"TS_SELF_DNS={shlex.quote(self_dns)}")
print(f"TS_SELF_SHORT={shlex.quote(self_short)}")
print(f"TS_MAGIC_SUFFIX={shlex.quote(suffix)}")
print(f"TS_SUGGESTED_URL={shlex.quote(suggested)}")
print(f"TS_HEALTH_COUNT={len(health)}")
')" || return 1

  eval "${parsed}"
  return 0
}

ensure_tailscale_connected() {
  if ! read_tailscale_info || [[ "${TS_BACKEND_STATE}" != "Running" ]]; then
    info "Connessione a Tailscale (potrebbe aprirsi il link di login nel browser)..."
    if ! tailscale up >/dev/null 2>&1; then
      sudo tailscale up --operator="${USER}"
    fi
    sleep 1
    if ! read_tailscale_info || [[ "${TS_BACKEND_STATE}" != "Running" ]]; then
      err "Tailscale non risulta connesso (BackendState=${TS_BACKEND_STATE:-sconosciuto})."
      exit 1
    fi
  fi
  ok "Tailscale connesso: ${TS_SELF_DNS:-${TS_SELF_SHORT:-nodo attivo}}"
}

enable_tailscale_serve() {
  local target_port="${1:-${PORT}}"
  info "Configurazione tailscale serve sulla porta ${target_port}..."
  if ! tailscale serve --bg "${target_port}" >/dev/null 2>&1; then
    info "Imposto ${USER} come operatore Tailscale per usare tailscale serve senza root..."
    sudo tailscale set --operator="${USER}"
    tailscale serve --bg "${target_port}"
  fi
  local status_out=""
  status_out="$(tailscale serve status 2>/dev/null || true)"
  if printf "%s" "${status_out}" | grep -q "127.0.0.1:${target_port}"; then
    ok "tailscale serve attivo: https://${TS_SELF_DNS:-<nodo>.ts.net} -> http://127.0.0.1:${target_port}"
  else
    warn "tailscale serve eseguito, verifica l'output di 'tailscale serve status':"
    printf "%s\n" "${status_out}"
  fi
}

validate_rclone_remote() {
  local raw_remote="$1"
  local py=""
  if ! py="$(get_py_bin 2>/dev/null)"; then
    return 1
  fi
  PYTHONPATH="${REPO_DIR}" "${py}" -c '
import sys
from app.sync_fallback import validate_remote
print(validate_remote(sys.argv[1]))
' "${raw_remote}"
}

setup_rclone_remote() {
  local raw_remote="$1"
  local clean_remote=""
  if ! clean_remote="$(validate_rclone_remote "${raw_remote}")"; then
    err "Remote rclone non valido: ${raw_remote}"
    return 1
  fi

  local remote_name="${clean_remote%%:*}"
  local remote_sub="${clean_remote#*:}"
  local is_local="false"
  if [[ -n "${DISPLAY:-}" || -n "${WAYLAND_DISPLAY:-}" ]]; then
    is_local="true"
  fi

  if rclone listremotes 2>/dev/null | grep -Fxq "${remote_name}:"; then
    local probe_out=""
    if probe_out="$(rclone lsd "${remote_name}:" --max-depth 1 --contimeout 8s --timeout 15s --retries 1 --low-level-retries 1 2>&1)"; then
      ok "Remote rclone '${remote_name}:' già configurato e autenticato."
    else
      warn "Remote '${remote_name}:' presente ma token OAuth mancante/scaduto: avvio riautenticazione Google Drive..."
      if [[ "${is_local}" == "true" ]]; then
        info "Si aprirà il browser per completare il login OAuth su Google Drive."
      else
        info "Sessione headless rilevata: segui le istruzioni a schermo di rclone per autorizzare Drive."
      fi
      if ! rclone config update "${remote_name}" scope=drive config_is_local="${is_local}" config_refresh_token=true; then
        rclone config reconnect "${remote_name}:"
      fi
    fi
  else
    info "Creazione remote Google Drive '${remote_name}:' (config_is_local=${is_local})..."
    if [[ "${is_local}" == "true" ]]; then
      info "Si aprirà il browser per completare il login OAuth su Google Drive."
    else
      info "Sessione headless rilevata: segui le istruzioni a schermo di rclone per autorizzare Drive."
    fi
    rclone config create "${remote_name}" drive scope=drive config_is_local="${is_local}"
  fi

  if [[ -n "${remote_sub}" ]]; then
    info "Creazione/verifica cartella remota ${clean_remote}/devices ..."
    rclone mkdir "${clean_remote}/devices"
  fi
  if rclone lsd "${clean_remote}" >/dev/null 2>&1; then
    ok "Fallback Google Drive verificato (${clean_remote})."
  else
    warn "Remote '${remote_name}:' configurato, ma la verifica di '${clean_remote}' non è riuscita."
  fi
}

run_check_mode() {
  local db_path
  db_path="$(resolve_db_path)"
  local py=""
  py="$(get_py_bin 2>/dev/null || true)"
  local errors=0

  echo "=== Teo Tailscale & Sync — Diagnostica (sola lettura) ==="
  echo "Repository: ${REPO_DIR}"
  echo "Database:   ${db_path}"
  echo ""

  # 1. Tailscale & MagicDNS
  if command -v tailscale >/dev/null 2>&1; then
    ok "Binario tailscale presente: $(command -v tailscale)"
  else
    err "tailscale non installato."
    errors=$((errors + 1))
  fi

  if command -v systemctl >/dev/null 2>&1; then
    if systemctl is-active --quiet tailscaled 2>/dev/null; then
      ok "Servizio tailscaled attivo."
    else
      err "Servizio tailscaled non attivo."
      errors=$((errors + 1))
    fi

    if systemctl is-active --quiet systemd-resolved 2>/dev/null && systemctl is-active --quiet NetworkManager 2>/dev/null; then
      local stub="/run/systemd/resolve/stub-resolv.conf"
      local cur_resolv=""
      cur_resolv="$(readlink -f /etc/resolv.conf 2>/dev/null || true)"
      if [[ "${cur_resolv}" == "${stub}" ]]; then
        ok "/etc/resolv.conf punta correttamente a ${stub}."
      else
        err "/etc/resolv.conf (${cur_resolv:-assente}) non punta a ${stub} (MagicDNS compromesso)."
        errors=$((errors + 1))
      fi
      if command -v resolvectl >/dev/null 2>&1 && resolvectl status 2>/dev/null | grep -qE 'resolv\.conf mode:\s*stub'; then
        ok "systemd-resolved attivo in modalità stub."
      else
        warn "resolvectl status non riporta mode: stub."
      fi
    fi
  fi

  if read_tailscale_info; then
    if [[ "${TS_BACKEND_STATE}" == "Running" ]]; then
      ok "Tailscale connesso: ${TS_SELF_DNS:-${TS_SELF_SHORT}} (tailnet ${TS_MAGIC_SUFFIX:-sconosciuta})."
    else
      err "Tailscale non in stato Running (stato: ${TS_BACKEND_STATE:-sconosciuto})."
      errors=$((errors + 1))
    fi
    if (( TS_HEALTH_COUNT > 0 )); then
      warn "tailscale status riporta ${TS_HEALTH_COUNT} avviso/i di health check."
    else
      ok "Nessun warning di health check in tailscale status."
    fi
    if [[ -n "${TS_SUGGESTED_URL}" ]]; then
      if getent hosts teo-srv >/dev/null 2>&1; then
        ok "Risoluzione MagicDNS breve 'teo-srv' OK."
      else
        err "Impossibile risolvere il nome MagicDNS breve 'teo-srv'."
        errors=$((errors + 1))
      fi
    fi
  else
    err "Impossibile leggere 'tailscale status --json' (demone non raggiungibile o non avviato)."
    errors=$((errors + 1))
  fi

  # 2. tailscale serve
  if command -v tailscale >/dev/null 2>&1; then
    local serve_out=""
    if serve_out="$(tailscale serve status 2>/dev/null)"; then
      if printf "%s" "${serve_out}" | grep -qE "proxy http://127\.0\.0\.1:${PORT}"; then
        ok "tailscale serve attivo sulla porta ${PORT}."
      elif printf "%s" "${serve_out}" | grep -qi "No serve config"; then
        if [[ "${ROLE}" == "server" || "${SERVE_MODE}" == "yes" ]]; then
          err "tailscale serve non configurato sulla porta ${PORT}."
          errors=$((errors + 1))
        else
          warn "tailscale serve non configurato (opzionale sui client on-demand)."
        fi
      else
        warn "tailscale serve attivo con configurazione diversa da porta ${PORT}."
      fi
    else
      err "Impossibile leggere 'tailscale serve status'."
      errors=$((errors + 1))
    fi
  fi

  # 3. Database Teo (sola lettura) & /sync/health
  local db_rclone=""
  if [[ -n "${py}" && -f "${db_path}" ]]; then
    local db_report=""
    if db_report="$("${py}" - "${db_path}" <<'PYEOF'
import json, sqlite3, sys, urllib.error, urllib.request
from pathlib import Path

db_path = Path(sys.argv[1])
conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
conn.row_factory = sqlite3.Row
try:
    rows = {r["key"]: r["value"] for r in conn.execute("SELECT key, value FROM settings")}
finally:
    conn.close()

sync_enabled = rows.get("sync_enabled", "false")
sync_url = rows.get("sync_server_url", "").rstrip("/")
sync_token = rows.get("sync_token", "")
sync_device_id = rows.get("sync_device_id", "")
sync_fallback = rows.get("sync_fallback_rclone", "")
materials_path = rows.get("materials_path", "")
vault_path = rows.get("vault_path", "")

token_mask = f"<impostato ({len(sync_token)} char)>" if sync_token else "<mancante>"
health_ok = None
health_msg = ""
if sync_enabled.lower() == "true" and sync_url:
    try:
        req = urllib.request.Request(f"{sync_url}/sync/health", headers={"X-Teo-Token": sync_token})
        with urllib.request.urlopen(req, timeout=5.0) as resp:
            payload = json.loads(resp.read())
        health_ok = resp.status == 200 and payload.get("status") == "ok"
        health_msg = f"HTTP {resp.status} ({payload.get('role', 'ok')})"
    except urllib.error.HTTPError as exc:
        health_ok = False
        health_msg = f"HTTP {exc.code}"
    except Exception as exc:
        health_ok = False
        health_msg = str(exc)

print(json.dumps({
    "sync_enabled": sync_enabled,
    "sync_server_url": sync_url,
    "token_mask": token_mask,
    "has_token": bool(sync_token),
    "sync_device_id": sync_device_id,
    "sync_fallback_rclone": sync_fallback,
    "materials_path": materials_path,
    "vault_path": vault_path,
    "health_ok": health_ok,
    "health_msg": health_msg,
}))
PYEOF
    )"; then
      local cfg_parsed=""
      cfg_parsed="$(printf "%s" "${db_report}" | "${py}" -c '
import json, shlex, sys
d = json.load(sys.stdin)
for k, v in d.items():
    val = "" if v is None else str(v)
    print(f"DB_{k.upper()}={shlex.quote(val)}")
')"
      eval "${cfg_parsed}"
      db_rclone="${DB_SYNC_FALLBACK_RCLONE}"
      info "Impostazioni DB:"
      echo "    sync_enabled         = ${DB_SYNC_ENABLED}"
      echo "    sync_server_url      = ${DB_SYNC_SERVER_URL:-<vuoto>}"
      echo "    sync_token           = ${DB_TOKEN_MASK}"
      echo "    sync_device_id       = ${DB_SYNC_DEVICE_ID:-<vuoto>}"
      echo "    sync_fallback_rclone = ${DB_SYNC_FALLBACK_RCLONE:-<vuoto>}"
      echo "    materials_path       = ${DB_MATERIALS_PATH:-<vuoto>}"
      echo "    vault_path           = ${DB_VAULT_PATH:-<vuoto>}"

      if [[ "${DB_HEALTH_OK}" == "True" ]]; then
        ok "Endpoint sync raggiungibile: ${DB_SYNC_SERVER_URL}/sync/health (${DB_HEALTH_MSG})."
      elif [[ "${DB_HEALTH_OK}" == "False" ]]; then
        err "Endpoint sync non raggiungibile o errore auth: ${DB_HEALTH_MSG}"
        errors=$((errors + 1))
      else
        warn "Sync server URL non testato (sync_enabled=${DB_SYNC_ENABLED}, url=${DB_SYNC_SERVER_URL:-vuoto})."
      fi
    else
      err "Errore lettura database ${db_path}."
      errors=$((errors + 1))
    fi
  elif [[ ! -f "${db_path}" ]]; then
    warn "Database non ancora creato in ${db_path}."
  else
    warn "Interprete Python non trovato per leggere ${db_path}."
  fi

  # 4. rclone
  if [[ "${SKIP_RCLONE}" != "true" ]]; then
    local target_remote="${RCLONE_REMOTE_ARG:-${db_rclone:-${DEFAULT_RCLONE_REMOTE}}}"
    if command -v rclone >/dev/null 2>&1; then
      ok "Binario rclone presente: $(command -v rclone)"
      local rname="${target_remote%%:*}"
      if rclone listremotes 2>/dev/null | grep -Fxq "${rname}:"; then
        ok "Remote rclone '${rname}:' configurato."
        local lsd_out=""
        if lsd_out="$(rclone lsd "${target_remote}" --contimeout 8s --timeout 15s --retries 1 --low-level-retries 1 2>&1)"; then
          ok "Cartella remota '${target_remote}' accessibile."
        elif printf "%s" "${lsd_out}" | grep -qiE "empty token|oauth|invalid_grant|token"; then
          err "Remote '${rname}:' presente ma token OAuth mancante o scaduto (esegui: rclone config reconnect ${rname}: oppure ./setup-tailscale.sh --role client)."
          errors=$((errors + 1))
        else
          warn "Remote '${rname}:' presente, ma '${target_remote}' non è accessibile o non esiste ancora."
        fi
      else
        err "Remote rclone '${rname}:' non configurato in ~/.config/rclone/rclone.conf."
        errors=$((errors + 1))
      fi
    else
      err "rclone non installato."
      errors=$((errors + 1))
    fi
  fi

  echo ""
  if (( errors == 0 )); then
    ok "Diagnostica completata: nessun problema rilevato."
    return 0
  else
    err "Diagnostica completata con ${errors} problema/i da risolvere."
    return 1
  fi
}

run_server_setup() {
  info "Avvio setup ruolo SERVER (Teo Unified Server + Tailscale)..."
  bash "${REPO_DIR}/setup-unified-server.sh"

  if [[ "${SERVE_MODE}" != "no" ]]; then
    enable_tailscale_serve "${PORT}"
  fi

  local target_remote="${RCLONE_REMOTE_ARG:-${DEFAULT_RCLONE_REMOTE}}"
  if [[ "${SKIP_RCLONE}" != "true" && -n "${target_remote}" ]]; then
    setup_rclone_remote "${target_remote}"
  fi

  if [[ "${SKIP_BACKUP_TIMER}" != "true" && -f "${REPO_DIR}/teo-backup.service" && -f "${REPO_DIR}/teo-backup.timer" ]]; then
    local unit_dir="${HOME}/.config/systemd/user"
    mkdir -p "${unit_dir}"
    if [[ "${REPO_DIR}" == "${HOME}/UniAi/Teo" ]]; then
      cp "${REPO_DIR}/teo-backup.service" "${unit_dir}/teo-backup.service"
    else
      sed "s|%h/UniAi/Teo|${REPO_DIR}|g" "${REPO_DIR}/teo-backup.service" > "${unit_dir}/teo-backup.service"
    fi
    cp "${REPO_DIR}/teo-backup.timer" "${unit_dir}/teo-backup.timer"
    if command -v systemctl >/dev/null 2>&1; then
      systemctl --user daemon-reload
      systemctl --user enable --now teo-backup.timer
      ok "Timer backup automatico abilitato (teo-backup.timer)."
    fi
  fi

  echo ""
  ok "Setup SERVER completato!"
  echo "  • URL Tailscale HTTPS: https://${TS_SELF_DNS:-<nome-tailscale>.ts.net}"
  echo "  • Configurazione env:  ${HOME}/.config/teo/server.env"
  echo "  • Per leggere il token sync da copiare sui client:"
  echo "      grep '^TEO_SYNC_TOKEN=' ~/.config/teo/server.env"
}

run_client_setup() {
  local db_path
  db_path="$(resolve_db_path)"
  local py="${REPO_DIR}/.venv/bin/python"

  info "Avvio setup ruolo CLIENT..."

  # 1. Backup a caldo del DB locale se esiste
  if [[ -f "${db_path}" ]]; then
    local ts_utc
    ts_utc="$(date -u +%Y%m%d-%H%M%SZ)"
    local backup_path="${REPO_DIR}/data/backups/study.db.pre-tailscale-setup-${ts_utc}.bak"
    mkdir -p "$(dirname "${backup_path}")"
    "${py}" - "${db_path}" "${backup_path}" <<'PYEOF'
import os, sqlite3, sys
src_path, dst_path = sys.argv[1], sys.argv[2]
src = sqlite3.connect(src_path, timeout=30.0)
dst = sqlite3.connect(dst_path)
try:
    src.backup(dst)
finally:
    dst.close()
    src.close()
assert os.path.getsize(dst_path) > 0, "Backup vuoto"
PYEOF
    ok "Backup a caldo DB creato: ${backup_path}"
  fi

  # 2. Lettura impostazioni attuali dal DB
  local cur_json=""
  cur_json="$(PYTHONPATH="${REPO_DIR}" "${py}" - <<'PYEOF'
import json
from app.db import get_db, get_setting, init_db
init_db()
with get_db() as conn:
    print(json.dumps({
        "sync_server_url": get_setting(conn, "sync_server_url", ""),
        "has_token": bool(get_setting(conn, "sync_token", "")),
        "token_len": len(get_setting(conn, "sync_token", "")),
        "sync_device_id": get_setting(conn, "sync_device_id", ""),
        "sync_fallback_rclone": get_setting(conn, "sync_fallback_rclone", ""),
        "materials_path": get_setting(conn, "materials_path", ""),
        "vault_path": get_setting(conn, "vault_path", ""),
    }))
PYEOF
  )"
  local cur_parsed=""
  cur_parsed="$(printf "%s" "${cur_json}" | "${py}" -c '
import json, shlex, sys
d = json.load(sys.stdin)
for k, v in d.items():
    print(f"CUR_{k.upper()}={shlex.quote(str(v))}")
')"
  eval "${cur_parsed}"

  # 3. Calcolo default intelligenti
  local def_url="${CUR_SYNC_SERVER_URL}"
  if [[ -n "${SERVER_URL_ARG}" ]]; then
    def_url="${SERVER_URL_ARG}"
  elif [[ -n "${TS_SUGGESTED_URL}" ]]; then
    if [[ -z "${def_url}" ]] || [[ "${def_url}" =~ ^https?://(192\.168\.|10\.|172\.(1[6-9]|2[0-9]|3[01])\.) ]]; then
      def_url="${TS_SUGGESTED_URL}"
    fi
  fi

  local def_dev="${CUR_SYNC_DEVICE_ID}"
  if [[ -n "${DEVICE_ID_ARG}" ]]; then
    def_dev="${DEVICE_ID_ARG}"
  elif [[ -z "${def_dev}" ]] || [[ "${def_dev}" =~ ^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}- ]]; then
    def_dev="${TS_SELF_SHORT:-$(hostname -s)}"
  fi

  local def_mat="${CUR_MATERIALS_PATH}"
  if [[ -n "${MATERIALS_PATH_ARG}" ]]; then
    def_mat="${MATERIALS_PATH_ARG}"
  elif [[ -z "${def_mat}" && -d "${HOME}/Documents/unip" ]]; then
    def_mat="${HOME}/Documents/unip"
  fi

  local def_rclone=""
  if [[ "${SKIP_RCLONE}" != "true" ]]; then
    if [[ -n "${RCLONE_REMOTE_ARG}" ]]; then
      def_rclone="${RCLONE_REMOTE_ARG}"
    elif [[ -n "${CUR_SYNC_FALLBACK_RCLONE}" ]]; then
      def_rclone="${CUR_SYNC_FALLBACK_RCLONE}"
    else
      def_rclone="${DEFAULT_RCLONE_REMOTE}"
    fi
  fi

  local final_url="${def_url}"
  local final_token="${TOKEN_ARG}"
  local final_dev="${def_dev}"
  local final_mat="${def_mat}"
  local final_rclone="${def_rclone}"
  local do_serve="false"
  if [[ "${SERVE_MODE}" == "yes" ]]; then
    do_serve="true"
  elif [[ "${SERVE_MODE}" == "auto" ]]; then
    do_serve="true"
  fi

  # 4. Prompt interattivi se non --non-interactive
  if [[ "${NON_INTERACTIVE}" != "true" ]]; then
    local ans=""
    read -rp "URL server sync [${def_url}]: " ans
    final_url="${ans:-${def_url}}"

    if [[ -z "${final_token}" ]]; then
      if [[ "${CUR_HAS_TOKEN}" == "True" ]]; then
        read -rsp "Token sync (Invio per mantenere quello salvato da ${CUR_TOKEN_LEN} caratteri): " ans
        echo ""
        final_token="${ans}"
      else
        read -rsp "Token sync (X-Teo-Token dal server): " ans
        echo ""
        final_token="${ans}"
      fi
    fi

    read -rp "Device ID [${def_dev}]: " ans
    final_dev="${ans:-${def_dev}}"

    read -rp "Cartella materiali PDF (materials_path) [${def_mat}]: " ans
    final_mat="${ans:-${def_mat}}"

    if [[ "${SKIP_RCLONE}" != "true" ]]; then
      read -rp "Fallback Google Drive rclone (vuoto per disabilitare) [${def_rclone}]: " ans
      if [[ -n "${ans}" ]]; then
        final_rclone="${ans}"
      else
        final_rclone="${def_rclone}"
      fi
    fi

    if [[ "${SERVE_MODE}" == "auto" ]]; then
      read -rp "Esporre anche questo client nella tailnet con 'tailscale serve --bg ${PORT}'? [S/n]: " ans
      case "${ans}" in
        n|N|no|NO) do_serve="false" ;;
        *) do_serve="true" ;;
      esac
    fi
  fi

  final_url="${final_url%/}"
  final_rclone="${final_rclone%/}"

  # 5. Scrittura impostazioni nel DB
  PYTHONPATH="${REPO_DIR}" TEO_SETUP_URL="${final_url}" TEO_SETUP_TOKEN="${final_token}" \
    TEO_SETUP_DEV="${final_dev}" TEO_SETUP_MAT="${final_mat}" TEO_SETUP_RCLONE="${final_rclone}" \
    "${py}" - <<'PYEOF'
import os
from app.db import get_db, init_db, set_setting

init_db()
with get_db() as conn:
    set_setting(conn, "sync_enabled", "true")
    set_setting(conn, "sync_server_url", os.environ["TEO_SETUP_URL"].strip().rstrip("/"))
    tok = os.environ["TEO_SETUP_TOKEN"].strip()
    if tok:
        set_setting(conn, "sync_token", tok)
    dev = os.environ["TEO_SETUP_DEV"].strip()
    if dev:
        set_setting(conn, "sync_device_id", dev, updated_at="")
    set_setting(conn, "materials_path", os.environ["TEO_SETUP_MAT"].strip())
    set_setting(conn, "sync_fallback_rclone", os.environ["TEO_SETUP_RCLONE"].strip().rstrip("/"))
PYEOF
  ok "Impostazioni salvate nel database Teo (${db_path})."

  # 6. tailscale serve opzionale
  if [[ "${do_serve}" == "true" ]]; then
    enable_tailscale_serve "${PORT}"
  fi

  # 7. Setup rclone se configurato
  if [[ "${SKIP_RCLONE}" != "true" && -n "${final_rclone}" ]]; then
    setup_rclone_remote "${final_rclone}"
  fi

  # 8. Test sync reale
  if [[ -n "${final_url}" || -n "${final_rclone}" ]]; then
    info "Eseguo test di sincronizzazione bidirezionale..."
    local sync_res=""
    if sync_res="$(PYTHONPATH="${REPO_DIR}" "${py}" -c '
import asyncio, json
from app import sync_client
res = asyncio.run(sync_client.sync_now("both"))
print(json.dumps(res))
' 2>&1)"; then
      local sync_ok=""
      sync_ok="$(printf "%s" "${sync_res}" | "${py}" -c 'import json,sys; d=json.load(sys.stdin); print("1" if d.get("ok") else "0")' 2>/dev/null || echo "0")"
      if [[ "${sync_ok}" == "1" ]]; then
        ok "Sync verificata con successo: ${sync_res}"
      else
        warn "La sync ha restituito un errore: ${sync_res}"
      fi
    else
      warn "Test sync non riuscito: ${sync_res}"
    fi
  fi

  echo ""
  ok "Setup CLIENT completato!"
  echo "  • Avvia Teo dal menu Start o con: ${REPO_DIR}/teo-launch.sh"
  echo "  • Per verificare tutto in sola lettura: ${REPO_DIR}/setup-tailscale.sh --check"
}

main() {
  if [[ "${CHECK_ONLY}" == "true" ]]; then
    run_check_mode
    exit $?
  fi

  info "Configurazione automatica Teo + Tailscale (${REPO_DIR})"

  ensure_venv
  install_missing_packages
  ensure_tailscaled
  fix_magicdns
  ensure_tailscale_connected

  local chosen_role="${ROLE}"
  if [[ -z "${chosen_role}" ]]; then
    if [[ "${NON_INTERACTIVE}" == "true" ]]; then
      chosen_role="client"
    else
      echo ""
      echo "Seleziona il ruolo di questa macchina:"
      echo "  [1] Client (portatile / PC fisso sincronizzato con teo-srv)"
      echo "  [2] Server (teo-srv con Teo Unified Server e backup timer)"
      read -rp "Scelta [1]: " role_choice
      case "${role_choice}" in
        2|server|SERVER) chosen_role="server" ;;
        *) chosen_role="client" ;;
      esac
    fi
  fi

  if [[ "${chosen_role}" == "server" ]]; then
    run_server_setup
  else
    run_client_setup
  fi
}

main "$@"
