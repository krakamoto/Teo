#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$(readlink -f "$0")")" && pwd)"
cd "${SCRIPT_DIR}"
HOST="${TEO_HOST:-127.0.0.1}"
PORT="${TEO_PORT:-8765}"
exec "${SCRIPT_DIR}/.venv/bin/python" -m uvicorn app.main:app --host "${HOST}" --port "${PORT}"
