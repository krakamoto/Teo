#!/usr/bin/env bash
# build-dist.sh — Crea i tar.gz di distribuzione per CachyOS
# Genera:
#   dist/teo-server-VERSIONE.tar.gz   → fisso  (Teo + sync server)
#   dist/teo-client-VERSIONE.tar.gz   → portatile (Teo in modalità client)
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
VERSION="${1:-$(date +%Y%m%d)}"
DIST_DIR="$SCRIPT_DIR/dist"

mkdir -p "$DIST_DIR"

# File e cartelle da includere in ENTRAMBI i pacchetti
COMMON_FILES=(
    app/
    static/
    requirements.txt
    run.sh
    teo-launch.sh
    install-cachyos.sh
    README.md
    sync.env.example
)

# File aggiuntivi solo per il SERVER (fisso)
SERVER_EXTRA=(
    sync_server/
    teo-sync@.service
    setup-sync-server.sh
    git-push.sh
)

# File aggiuntivi solo per il CLIENT (portatile)
CLIENT_EXTRA=(
    setup-sync-client.sh
)

echo "=== Build Teo v${VERSION} per CachyOS ==="

# ---------------------------------------------------------------------------
# Pacchetto SERVER (fisso)
# ---------------------------------------------------------------------------
echo ""
echo "→ Creo pacchetto SERVER (fisso)..."
SERVER_DIR="$(mktemp -d)/teo-server-${VERSION}"
mkdir -p "$SERVER_DIR"

for item in "${COMMON_FILES[@]}"; do
    src="$SCRIPT_DIR/$item"
    if [[ -e "$src" ]]; then
        cp -r "$src" "$SERVER_DIR/"
    else
        echo "  WARN: $item non trovato, skip"
    fi
done

for item in "${SERVER_EXTRA[@]}"; do
    src="$SCRIPT_DIR/$item"
    if [[ -e "$src" ]]; then
        cp -r "$src" "$SERVER_DIR/"
    else
        echo "  WARN: $item non trovato, skip"
    fi
done

# Scrivi un README speciale per il server
cat > "$SERVER_DIR/README-INSTALLAZIONE.txt" <<'EOF'
=== TEO — PACCHETTO SERVER (PC FISSO) ===

Questo pacchetto contiene Teo + il server di sincronizzazione.
Installazione su CachyOS:

1. Estrai questo archivio nella tua home:
      tar -xzf teo-server-*.tar.gz -C ~/UniAi/

2. Installa le dipendenze e il menu Start:
      cd ~/UniAi/teo-server-*/
      chmod +x install-cachyos.sh setup-sync-server.sh git-push.sh
      ./install-cachyos.sh

3. Configura il server di sync (esegui UNA VOLTA):
      ./setup-sync-server.sh
      ← Segna l'IP e il token che ti mostra, servono sul portatile.

4. Avvia Teo normalmente dal menu Start o con:
      ./teo-launch.sh

NOTA: il server di sync si avvia automaticamente al boot
come servizio systemd (teo-sync.service).
EOF

# Crea tar
SERVER_TAR="$DIST_DIR/teo-server-${VERSION}.tar.gz"
tar -czf "$SERVER_TAR" -C "$(dirname "$SERVER_DIR")" "$(basename "$SERVER_DIR")"
echo "✓ $SERVER_TAR"
echo "  Dimensione: $(du -sh "$SERVER_TAR" | cut -f1)"

# ---------------------------------------------------------------------------
# Pacchetto CLIENT (portatile)
# ---------------------------------------------------------------------------
echo ""
echo "→ Creo pacchetto CLIENT (portatile)..."
CLIENT_DIR="$(mktemp -d)/teo-client-${VERSION}"
mkdir -p "$CLIENT_DIR"

for item in "${COMMON_FILES[@]}"; do
    src="$SCRIPT_DIR/$item"
    if [[ -e "$src" ]]; then
        cp -r "$src" "$CLIENT_DIR/"
    else
        echo "  WARN: $item non trovato, skip"
    fi
done

for item in "${CLIENT_EXTRA[@]}"; do
    src="$SCRIPT_DIR/$item"
    if [[ -e "$src" ]]; then
        cp -r "$src" "$CLIENT_DIR/"
    fi
done

# Scrivi un README speciale per il client
cat > "$CLIENT_DIR/README-INSTALLAZIONE.txt" <<'EOF'
=== TEO — PACCHETTO CLIENT (PORTATILE) ===

Questo pacchetto contiene Teo in modalità client.
I progressi vengono sincronizzati con il PC fisso.

Installazione su CachyOS:

1. Estrai questo archivio nella tua home:
      tar -xzf teo-client-*.tar.gz -C ~/UniAi/

2. Installa le dipendenze e il menu Start:
      cd ~/UniAi/teo-client-*/
      chmod +x install-cachyos.sh setup-sync-client.sh
      ./install-cachyos.sh

3. Configura la connessione al fisso (esegui UNA VOLTA):
      ./setup-sync-client.sh
      ← Inserisci l'IP del fisso e il token generato dal server.

4. Avvia Teo normalmente dal menu Start o con:
      ./teo-launch.sh

NOTE:
- Teo funziona anche offline (DB locale), la sync avviene
  automaticamente quando il fisso è raggiungibile.
- Puoi cambiare URL/token in Teo → Impostazioni → Sync.
EOF

# Crea tar
CLIENT_TAR="$DIST_DIR/teo-client-${VERSION}.tar.gz"
tar -czf "$CLIENT_TAR" -C "$(dirname "$CLIENT_DIR")" "$(basename "$CLIENT_DIR")"
echo "✓ $CLIENT_TAR"
echo "  Dimensione: $(du -sh "$CLIENT_TAR" | cut -f1)"

# ---------------------------------------------------------------------------
# Riepilogo
# ---------------------------------------------------------------------------
echo ""
echo "=== Pacchetti creati in $DIST_DIR ==="
ls -lh "$DIST_DIR"/teo-*.tar.gz
echo ""
echo "Prossimi passi:"
echo "  • Copia teo-server-${VERSION}.tar.gz sul fisso e seguì README-INSTALLAZIONE.txt"
echo "  • Copia teo-client-${VERSION}.tar.gz sul portatile e seguì README-INSTALLAZIONE.txt"
echo "  • Oppure esegui ./git-push.sh per pubblicare su GitHub e clonare direttamente."
