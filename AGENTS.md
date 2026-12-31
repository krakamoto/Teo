# AGENTS.md — Contesto per AI su **Teo**

Questo file fornisce a qualsiasi assistente AI il contesto architetturale, funzionale e operativo per lavorare rapidamente e in sicurezza su **Teo**.

---

## 1. Cos'è Teo e principi chiave
**Teo** è una web app locale per lo studio universitario progressivo integrata bidirezionalmente con un vault **Obsidian** e alimentata dalla CLI **Antigravity (`agy`)**.

Principi architetturali fondamentali:
1. **Isolamento cronologico rigoroso**: ogni lezione `N` riceve nei prompt AI **solo** le proprie fonti collegate e l'elenco/titoli delle lezioni precedenti `1…N-1`, mai le lezioni successive (`> N`).
2. **Teoria estesa senza riassunti**: generazione streaming in Markdown + LaTeX (KaTeX), callout Obsidian (`[!info]`, `[!tip]`, `[!question]`, `[!warning]`), wikilink e supporto alla creazione automatica di allegati/SVG nel vault tramite `extract_and_save_vault_attachments`.
3. **Aggiornamento in-place su Obsidian**: prima di sovrascrivere una nota esistente nel vault, `app/obsidian.py` esegue un backup in `data/backups/` e preserva il frontmatter YAML originale (`parse_frontmatter` / `serialize_frontmatter`).
4. **UI e testi interamente in italiano**: tutta l'interfaccia, i messaggi di errore/toast e i prompt AI sono in italiano.

---

## 2. Stack tecnico
- **Backend**: Python 3.10+, FastAPI, Uvicorn (`127.0.0.1:8765`), Pydantic, PyYAML.
- **Database**: SQLite locale in `data/study.db` con `PRAGMA journal_mode = WAL`, `PRAGMA foreign_keys = ON` e chiavi primarie **UUIDv7** (`new_id()` in `app/db.py`).
- **Frontend**: Vanilla HTML/CSS/JS in `static/` (nessun bundler/build step), `marked` + `katex` via CDN, streaming **SSE** (`streamSSE` in `static/app.js`). Cache-busting automatico dei file statici tramite `_compute_code_version()` in `app/main.py` e header `Cache-Control: no-store`.
- **AI & PDF**:
  - `agy` CLI (`app/agy_client.py`) per elenco modelli (`agy models`), streaming prompt (`stream_prompt`) e output JSON strutturato (`run_prompt_json`), rispettando `MAX_ARG_STRLEN` tramite `truncate_prompt_bytes()`.
  - `poppler` (`pdfinfo`, `pdftotext` in `app/pdf_utils.py`) per conteggio pagine ed estrazione testo da intervalli di pagine PDF.

---

## 3. Mappa dei file principali

### Backend (`app/`)
- `app/config.py`: percorsi (`BASE_DIR`, `DATA_DIR`, `DB_PATH`, `BACKUPS_DIR`, `UPLOADS_DIR`, `STATIC_DIR`) e costanti di default (`DEFAULT_VAULT_PATH`, `DEFAULT_THEORY_MODEL`, `DEFAULT_FAST_MODEL`).
- `app/db.py`: schema SQLite (`SCHEMA_SQL`), connessione `get_db()`, UUIDv7 `new_id()`, migrazione automatica da ID interi a UUID, gestione tombstones (`sync_deletions`, `record_deletion`, `apply_deletions`), helper `settings` (`get_all_settings`, `get_setting`, `set_setting`) e seeding dei default (inclusi i modelli per singolo compito).
- `app/main.py`: applicazione FastAPI (`lifespan` avvia `init_db`, `_init_sync_settings`, `quota.background_loop`, `_startup_sync`, `sync_client.background_sync_loop`) e tutti gli endpoint REST/SSE.
- `app/prompts.py`: builder dei prompt e JSON schema (`QUIZ_JSON_SCHEMA`, `SYLLABUS_JSON_SCHEMA`) per teoria, chat tutor, integrazione dubbi, quiz, Q&A post-quiz e proposta scaletta.
- `app/agy_client.py`: wrapper asincrono su `agy` CLI (`list_models` con cache 10 min e `FALLBACK_MODELS`, `stream_prompt`, `run_prompt_json`).
- `app/obsidian.py`: lettura/scrittura sicura nel vault (`safe_vault_path` anti path-traversal), discovery cartelle/note, matching in-place delle note (`find_existing_lesson_note`), backup, salvataggio note e allegati/SVG (`extract_and_save_vault_attachments`, `resolve_attachment`).
- `app/pdf_utils.py`: `get_pdf_page_count` e `extract_pdf_text` con `page_start`/`page_end`.
- `app/quota.py`: lettura quota reale del piano Google AI via TUI efimera `agy --settings` (pseudo-terminale, nessun consumo token), snapshot su `quota_snapshots` e previsioni esaurimento per finestre `5h` e `weekly`.
- `app/usage.py`: registrazione consumo token (`token_usage`) per attività/modello e statistiche/budget giornalieri e settimanali.
- `app/sync_client.py`: client di sincronizzazione bidirezionale (pull/push ogni 5 min + avvio + manuale) verso il server remoto.

### Frontend (`static/`)
- `static/index.html`: layout con icon rail (`Oggi`, `Corsi`, `Calendario & Piano Studio`, `Acquisisci & Coda`, `Strumenti Vault`), cassetto corsi richiudibile, viste (`view-today`, `view-welcome`, `view-course`, `view-lesson`, `view-capture`, `view-vault-tools`, `view-planner`), tab del corso (`lessons`, `exam`) e della lezione (`theory`, `sources`, `chat`, `quiz`, `links`, `patch`), widget quota/sync e container modali/toast.
- `static/app.js`: stato globale `state`, renderer Markdown+KaTeX+Callout+Wikilink (`renderMarkdownWithMath`), gestione job concorrenti in background (`activeJobs` con `AbortController`), memoria di navigazione per tab/corso (`TeoTabMemory` persistita in `sessionStorage` sotto `teo_tab_memory_v1`, così si azzera alla chiusura dell'app) + ripristino scroll per vista/tab (`state.viewScrollTop`), persistenza automatica per-compito dei selettori modello, flussi SSE e modali.
- `static/today.js`: dashboard cockpit **Oggi** (`window.TeoToday`).
- `static/planner.js`: modulo **Calendario, Obiettivi & Chat Strategica** (`window.TeoPlanner`), integrato con `TeoTabMemory` per ricordare sub-tab (`calendar`/`goals`/`chat`), thread attivo e vista calendario (`month`/`week`).
- `static/exam.js`: modulo **Preparazione Esame** (`window.TeoExam`), integrato con `TeoTabMemory` per ricordare per singolo corso l'ultimo sub-tab (`generator`/`profile`/`archive`/`sessions`).
- `static/companion.js`: modalità layout lezione (`companion`, `reader`, `sidekick`), pannello wikilink/backlink e patch chirurgiche in-place su Obsidian (`window.TeoCompanion`).
- `static/styles.css`, `static/theme-carta.css` & `static/teo-icon.svg`: stile tema scuro/Carta Accademica e icona app.

### Sync Server & Script di lancio
- `sync_server/main.py`: server FastAPI autonomo autenticato con header `X-Teo-Token` (`/sync/health`, `/sync/dump`, `/sync/push`, `/sync/courses`).
- `run.sh` / `teo-launch.sh`: avviano `.venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 8765`.
- `install-cachyos.sh`, `setup-sync-client.sh`, `setup-sync-server.sh`, `teo-sync@.service`: installazione su CachyOS/Arch e setup servizio systemd sync.

---

## 4. Schema SQLite e Settings

### Tabelle principali (`app/db.py`)
- `settings (key PK, value, updated_at)`: configurazione persistente chiave-valore con timestamp UTC `updated_at` per la risoluzione dei conflitti LWW (`''` per i default iniziali).
- `courses (id, name, obsidian_folder, description, created_at)`
- `lessons (id, course_id, position, number_prefix, title, status, obsidian_rel_path, content_md, created_at, updated_at)`
- `lesson_sources (id, lesson_id, source_type, label, path, page_start, page_end, created_at)` (`pdf_local` | `pdf_upload` | `obsidian_note`)
- `chat_messages (id, lesson_id, role, content, is_doubt, model, tokens, created_at)`
- `lesson_doubts (id, lesson_id, topic, detail, source, integrated, created_at)` (`chat` | `quiz` | `manual`)
- `quizzes (id, lesson_id, title, questions_json, model, created_at)`
- `quiz_attempts (id, quiz_id, lesson_id, score, total, answers_json, created_at)`
- `token_usage (...)`, `quota_snapshots (...)`, `sync_deletions (table_name, record_id, deleted_at)`

### Chiavi `settings` per modelli AI e preferenze
Ogni compito dell'app ha una propria chiave persistita in `settings` e salvata automaticamente via `PUT /api/settings` quando l'utente cambia uno qualsiasi dei selettori inline o salva la modale **Impostazioni & Modelli**:
- `theory_model` — tab **Teoria & Nota** (`#theory-model-select`) e integrazione dubbi.
- `chat_model` — tab **Chat & Dubbi** (`#chat-model-select`).
- `quiz_model` — tab **Quiz Interattivo** (`#quiz-model-select`, sincronizzato anche su `fast_model` per retrocompatibilità).
- `quiz_ask_model` — selettore **Chiedi informazioni sul quiz** post-verifica (`#quiz-ask-model`).
- Altre chiavi: `vault_path`, `auto_save_obsidian`, `token_budget_daily`, `token_budget_weekly`, `token_reset_hour`, `token_week_reset_day`, `sync_enabled`, `sync_server_url`, `sync_token`, `sync_last_at`.
- **Nota sync**: `app/sync_client.py` e `sync_server/main.py` sincronizzano i `settings` in modo bidirezionale con strategia **Last-Write-Wins (LWW)** per singola chiave tramite `updated_at` (`set_setting_lww`), escludendo sempre `vault_path` e tutte le chiavi `sync_*`. I default iniziali in `init_db()` hanno `updated_at = ''` per non sovrascrivere scelte esplicite fatte su altri client; le modifiche via `PUT /api/settings` o `PUT /api/usage/settings` aggiornano `updated_at` solo se il valore cambia e avviano un push asincrono debounced (`sync_client.schedule_push()`).

---

## 5. Flussi operativi principali
- **Teoria & Nota**: `POST /api/lessons/{id}/generate` (SSE) → estrae eventuali allegati/SVG generati → aggiorna `lessons.content_md` → se `auto_save_obsidian` è attivo, salva in-place nel vault Obsidian con backup.
- **Fonti**: `POST /api/lessons/{id}/sources/link` o `/upload`; supporto PDF locali con intervallo pagine e note dal vault.
- **Chat & Dubbi**: `POST /api/lessons/{id}/chat` (SSE); i messaggi possono essere flaggati (`PATCH /api/chat/{id}/flag`) o aggiunti manualmente a `lesson_doubts`, poi fusi nella nota con `POST /api/lessons/{id}/integrate-doubts` (SSE).
- **Quiz & Q&A Post-Quiz**: `POST /api/lessons/{id}/quizzes/generate` (JSON strutturato), salvataggio tentativi `POST /api/quizzes/{id}/attempt`, spiegazioni contestuali `POST /api/quizzes/{id}/ask` (SSE).
- **Proposta scaletta**: `POST /api/courses/{id}/propose-syllabus` da testo incollato, `.txt`/`.md` locale o PDF.

---

## 6. Convenzioni di modifica e verifica
1. **Non sporcare il DB reale**: `data/study.db` contiene i dati dell'utente. Nei test automatizzati reindirizzare `app.config.DB_PATH` / `app.db.DB_PATH` su un file temporaneo in `/tmp`.
2. **Eventi sui selettori UI dinamici**: in `static/app.js`, parti della UI (come `#quiz-ask-model` dentro `renderQuizRunner`) vengono ricostruite via `innerHTML`: assicurarsi sempre di riagganciare i listener dopo il rendering e di non inviare `PUT /api/settings` durante il popolamento iniziale.
3. **Verifiche rapide consigliate dopo le modifiche**:
   ```bash
   .venv/bin/python -m py_compile app/*.py sync_server/*.py
   node --check static/app.js
   ```
   Eseguire inoltre test in Python su DB temporaneo richiamando `app.db.init_db` e gli handler di `app.main` (oppure con `uvicorn` locale; `httpx`/`TestClient` non è incluso in `requirements.txt`).
4. **Avvio locale**: `./run.sh` (o `./teo-launch.sh` per aprire anche il browser su `http://127.0.0.1:8765`).
