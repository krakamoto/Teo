#!/usr/bin/env bash
# git-push.sh — Legge il token da .github_token e pusha su GitHub
# Uso: ./git-push.sh "messaggio del commit"
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TOKEN_FILE="$SCRIPT_DIR/.github_token"

if [[ ! -f "$TOKEN_FILE" ]]; then
    echo "✗ File $TOKEN_FILE non trovato."
    echo "  Crealo con: cp .github_token.example .github_token  (poi inserisci il token)"
    exit 1
fi

# Leggi variabili
source "$TOKEN_FILE"

if [[ -z "${GITHUB_TOKEN:-}" || "$GITHUB_TOKEN" == "incolla_qui_il_tuo_token" ]]; then
    echo "✗ GITHUB_TOKEN non impostato in $TOKEN_FILE"
    exit 1
fi

COMMIT_MSG="${1:-aggiornamento}"
GITHUB_USER="${GITHUB_USER:-krakamoto}"
GITHUB_REPO="${GITHUB_REPO:-Teo}"

cd "$SCRIPT_DIR"

# Configura remote con token (temporaneo, non salvato in config)
REMOTE_URL="https://${GITHUB_USER}:${GITHUB_TOKEN}@github.com/${GITHUB_USER}/${GITHUB_REPO}.git"

echo "→ Aggiungo tutti i file modificati..."
git add -A

# Se non ci sono modifiche, esci silenziosamente
if git diff --cached --quiet; then
    echo "✓ Nessuna modifica da committare."
    exit 0
fi

git commit -m "$COMMIT_MSG"

echo "→ Push su github.com/${GITHUB_USER}/${GITHUB_REPO}..."
git push "$REMOTE_URL" HEAD:main

echo "✓ Push completato!"
