# Teo — Studio Universitario Progressivo

Web app locale per lo studio universitario costruita con FastAPI, SQLite e Antigravity CLI (`agy`), integrata bidirezionalmente con il tuo vault **Obsidian**.

## Funzionalità principali
- **Isolamento cronologico rigoroso**: ogni lezione legge solo le proprie fonti (PDF con intervallo pagine o note Obsidian) e i titoli delle lezioni precedenti `1…N-1`, senza anticipare concetti futuri.
- **Teoria estesa in LaTeX**: spiegazioni complete senza riassunti, renderizzate con KaTeX, callout Obsidian (`[!info]`, `[!question]`, `[!tip]`) e immagini del vault.
- **Aggiornamento in-place su Obsidian**: modifica le note esistenti preservando il frontmatter YAML e salvando un backup locale prima di ogni scrittura.
- **Chat tutor & punti critici**: registra i dubbi emersi durante lo studio e li integra direttamente nella nota.
- **Quiz interattivi + Q&A post-quiz**: genera quiz strutturati, salva i tentativi e permette di chiedere spiegazioni passo-passo sulle risposte sbagliate.
- **Proposta scaletta**: deriva automaticamente l'elenco cronologico delle lezioni dal **registro lezioni** (testo incollato o file `.txt`/`.md`) o da un PDF.
- **Tracker quota Google AI**: monitora le finestre reali (5 ore e settimanale) del piano Google con previsioni di esaurimento.

## Prerequisiti
- **CachyOS / Arch Linux** (o qualsiasi Linux con Python 3.10+ e `poppler`)
- **Antigravity CLI (`agy`)** installata e autenticata con il tuo account Google

## Installazione automatica su CachyOS
```bash
git clone https://github.com/krakamoto/Teo.git teo
cd teo
./install-cachyos.sh
```

Lo script:
1. Installa eventuali dipendenze di sistema mancanti via `pacman` (`python`, `poppler`, `xdg-utils`, `curl`, `git`).
2. Crea `.venv` e installa i pacchetti Python da `requirements.txt`.
3. Installa l'icona e la voce **Teo** nel menu Start di CachyOS (`~/.local/share/applications/teo.desktop`).

## Avvio
- Dal **menu Start** di CachyOS cercando **Teo**, oppure:
```bash
./teo-launch.sh
```
Al primo avvio su un nuovo PC apri **Impostazioni & Modelli** per configurare il percorso del tuo vault Obsidian.

## Configurazione automatica Tailscale, Sync e Google Drive
Lo script `setup-tailscale.sh` automatizza l'installazione e la configurazione di Tailscale, il fix MagicDNS (`systemd-resolved` + NetworkManager), `tailscale serve`, le impostazioni di sync nel database locale e il fallback Google Drive via `rclone`:

```bash
# Setup guidato (chiede ruolo client/server e parametri)
./setup-tailscale.sh

# Configurazione diretta di un PC client (portatile / fisso)
./setup-tailscale.sh --role client

# Configurazione diretta del server centrale (teo-srv + unified server + backup timer)
./setup-tailscale.sh --role server

# Diagnostica in sola lettura (non modifica nulla)
./setup-tailscale.sh --check
```
