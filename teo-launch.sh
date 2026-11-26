#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$(readlink -f "$0")")" && pwd)"
URL="http://127.0.0.1:8765"
HEALTH_URL="${URL}/api/health"
LOG_FILE="${SCRIPT_DIR}/data/teo.log"

mkdir -p "${SCRIPT_DIR}/data"

is_running() {
  "${SCRIPT_DIR}/.venv/bin/python" -c "import urllib.request; urllib.request.urlopen('${HEALTH_URL}', timeout=1)" >/dev/null 2>&1
}

needs_restart() {
  "${SCRIPT_DIR}/.venv/bin/python" - <<PYEOF
import json, sys, urllib.request
try:
    with urllib.request.urlopen("${HEALTH_URL}", timeout=1.5) as resp:
        data = json.loads(resp.read())
    # Riavvia se il server segnala codice su disco aggiornato o è una vecchia versione senza campo 'version'
    if data.get("stale") is True or "version" not in data:
        print(data.get("pid", ""))
        sys.exit(0)
    sys.exit(1)
except Exception:
    sys.exit(1)
PYEOF
}

if is_running; then
  if STALE_PID="$(needs_restart)"; then
    if [[ -n "${STALE_PID}" ]]; then
      kill "${STALE_PID}" 2>/dev/null || true
    else
      pkill -f "uvicorn app.main:app.*--port 8765" 2>/dev/null || true
    fi
    for _ in $(seq 1 20); do
      if ! is_running; then
        break
      fi
      sleep 0.2
    done
  fi
fi

if ! is_running; then
  nohup "${SCRIPT_DIR}/run.sh" >>"${LOG_FILE}" 2>&1 </dev/null &
  for _ in $(seq 1 40); do
    if is_running; then
      break
    fi
    sleep 0.25
  done
fi

exec xdg-open "${URL}" >/dev/null 2>&1
