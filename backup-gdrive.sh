#!/usr/bin/env bash
# backup-gdrive.sh — Backup a caldo versionato (DB + uploads + Vault) e mirror Vault su Google Drive.
# Pensato per girare sul Server Debian tramite systemd timer (teo-backup.timer).
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$(readlink -f "$0")")" && pwd)"
ENV_FILE="${TEO_BACKUP_ENV:-${HOME}/.config/teo/backup.env}"

if [[ -f "${ENV_FILE}" ]]; then
    # shellcheck disable=SC1090
    source "${ENV_FILE}"
fi

TEO_DIR="${TEO_DIR:-${SCRIPT_DIR}}"
TEO_DB_PATH="${TEO_DB_PATH:-${TEO_DIR}/data/study.db}"
TEO_UPLOADS_DIR="${TEO_UPLOADS_DIR:-${TEO_DIR}/data/uploads}"
TEO_VAULT_PATH="${TEO_VAULT_PATH:-${HOME}/Documents}"
GDRIVE_BACKUP_REMOTE="${GDRIVE_BACKUP_REMOTE:-gdrive:TeoBackup}"
GDRIVE_VAULT_MIRROR_REMOTE="${GDRIVE_VAULT_MIRROR_REMOTE:-gdrive:ObsidianVault}"
ENABLE_VAULT_MIRROR="${ENABLE_VAULT_MIRROR:-true}"

if ! command -v rclone >/dev/null 2>&1; then
    echo "Errore: rclone non installato nel PATH." >&2
    exit 1
fi

TIMESTAMP="$(date -u +%Y%m%d-%H%M%SZ)"
TMP_DIR="$(mktemp -d -t teo-backup-XXXXXX)"
cleanup() {
    rm -rf "${TMP_DIR}"
}
trap cleanup EXIT

echo "[teo-backup] Avvio backup @ ${TIMESTAMP}"

# 1. Snapshot consistente a caldo di SQLite (mai copiare un .db aperto con cp/rclone diretto)
if [[ -f "${TEO_DB_PATH}" ]]; then
    SNAP_DB="${TMP_DIR}/study.db"
    if command -v sqlite3 >/dev/null 2>&1; then
        sqlite3 "${TEO_DB_PATH}" ".backup '${SNAP_DB}'"
    elif [[ -x "${TEO_DIR}/.venv/bin/python" ]]; then
        "${TEO_DIR}/.venv/bin/python" - "${TEO_DB_PATH}" "${SNAP_DB}" <<'PYEOF'
import sqlite3, sys
src_path, dst_path = sys.argv[1], sys.argv[2]
src = sqlite3.connect(src_path, timeout=30.0)
dst = sqlite3.connect(dst_path)
try:
    src.backup(dst)
finally:
    dst.close()
    src.close()
PYEOF
    else
        python3 - "${TEO_DB_PATH}" "${SNAP_DB}" <<'PYEOF'
import sqlite3, sys
src_path, dst_path = sys.argv[1], sys.argv[2]
src = sqlite3.connect(src_path, timeout=30.0)
dst = sqlite3.connect(dst_path)
try:
    src.backup(dst)
finally:
    dst.close()
    src.close()
PYEOF
    fi

    echo "[teo-backup] Carico snapshot DB su ${GDRIVE_BACKUP_REMOTE}/db/ ..."
    rclone copyto "${SNAP_DB}" "${GDRIVE_BACKUP_REMOTE}/db/study.db" \
        --backup-dir "${GDRIVE_BACKUP_REMOTE}/_versions/${TIMESTAMP}/db"
else
    echo "[teo-backup] DB non trovato (${TEO_DB_PATH}), salto snapshot DB."
fi

# 2. Backup versionato uploads
if [[ -d "${TEO_UPLOADS_DIR}" ]]; then
    echo "[teo-backup] Sync uploads su ${GDRIVE_BACKUP_REMOTE}/uploads/ ..."
    rclone sync "${TEO_UPLOADS_DIR}" "${GDRIVE_BACKUP_REMOTE}/uploads" \
        --backup-dir "${GDRIVE_BACKUP_REMOTE}/_versions/${TIMESTAMP}/uploads" \
        --create-empty-src-dirs=false
fi

# 3. Backup versionato Vault Obsidian
if [[ -d "${TEO_VAULT_PATH}" ]]; then
    echo "[teo-backup] Backup Vault su ${GDRIVE_BACKUP_REMOTE}/vault/ ..."
    rclone sync "${TEO_VAULT_PATH}" "${GDRIVE_BACKUP_REMOTE}/vault" \
        --backup-dir "${GDRIVE_BACKUP_REMOTE}/_versions/${TIMESTAMP}/vault" \
        --exclude ".trash/**" \
        --exclude ".git/**" \
        --exclude ".stfolder/**" \
        --exclude ".stversions/**"

    # 4. Mirror pulito per NotebookLM Plus e lettura d'emergenza
    if [[ "${ENABLE_VAULT_MIRROR}" == "true" ]]; then
        echo "[teo-backup] Mirror Vault per NotebookLM su ${GDRIVE_VAULT_MIRROR_REMOTE} ..."
        rclone sync "${TEO_VAULT_PATH}" "${GDRIVE_VAULT_MIRROR_REMOTE}" \
            --exclude ".obsidian/**" \
            --exclude ".trash/**" \
            --exclude ".git/**" \
            --exclude ".stfolder/**" \
            --exclude ".stversions/**"
    fi
else
    echo "[teo-backup] Vault non trovato (${TEO_VAULT_PATH}), salto backup/mirror Vault."
fi

echo "[teo-backup] Completato con successo."
