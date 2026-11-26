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
