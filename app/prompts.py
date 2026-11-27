from typing import Any


QUIZ_JSON_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "title": {"type": "string"},
        "questions": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "question": {"type": "string"},
                    "options": {
                        "type": "array",
                        "items": {"type": "string"},
                        "minItems": 4,
                        "maxItems": 4,
                    },
                    "correct_index": {"type": "integer", "minimum": 0, "maximum": 3},
                    "explanation": {"type": "string"},
                    "topic": {"type": "string"},
                },
                "required": ["question", "options", "correct_index", "explanation", "topic"],
            },
        },
    },
    "required": ["title", "questions"],
}

SYLLABUS_JSON_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "lessons": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "number_prefix": {"type": "string"},
                    "title": {"type": "string"},
                    "summary": {"type": "string"},
                },
                "required": ["number_prefix", "title", "summary"],
            },
        }
    },
    "required": ["lessons"],
}


def _format_prior_lessons(prior_lessons: list[dict[str, Any]]) -> str:
    if not prior_lessons:
        return "Nessuna lezione precedente: questa è la prima lezione del corso, parti dai fondamentali."
    lines = []
    for item in prior_lessons:
        prefix = f"{item['number_prefix']} " if item.get("number_prefix") else ""
        lines.append(f"- {prefix}{item['title']} (stato: {item.get('status', 'da_fare')})")
    return "\n".join(lines)


def build_theory_prompt(
    course_name: str,
    lesson_title: str,
    lesson_number: str,
    prior_lessons: list[dict[str, Any]],
    sources_text: str,
    existing_md: str,
    user_instructions: str,
    mode: str = "generate",
) -> str:
    prior_block = _format_prior_lessons(prior_lessons)
    prefix_label = f"{lesson_number} " if lesson_number else ""

    existing_block = ""
    if existing_md.strip():
        existing_block = (
            "\n### CONTENUTO ATTUALE DELLA NOTA (da aggiornare/migliorare, NON duplicare file)\n"
            f"```markdown\n{existing_md[:24000]}\n```\n"
        )

    extra_block = f"\n### ISTRUZIONI SPECIFICHE DELLO STUDENTE\n{user_instructions.strip()}\n" if user_instructions.strip() else ""

    mode_desc = (
        "Migliora, espandi e chiarisci la nota esistente mantenendo i contenuti validi e la sezione "
        "`## Chiarimenti e punti critici` se già presente."
        if mode == "improve" and existing_md.strip()
        else "Scrivi o rigenera la nota completa di teoria per questa lezione."
    )

    return f"""Sei un docente universitario di Ingegneria Spaziale paziente, rigoroso e didattico.
Corso: {course_name}
Lezione corrente: {prefix_label}{lesson_title}
Compito: {mode_desc}

### REGOLE PEDAGOGICHE INDEROGABILI
1. **NIENTE RIASSUNTI STRIMINZITI**: Sviluppa la teoria in modo ESTESO, completo e autosufficiente. Non limitarti a elenchi puntati telegrafici: spiega il significato fisico/geometrico, tutte le ipotesi, i passaggi algebrici/matematici intermedi e le conseguenze.
2. **ORDINE CRONOLOGICO E PREREQUISITI STRETTI**:
   Le UNICI lezioni già affrontate dallo studente finora sono queste:
{prior_block}

   NON dare MAI per scontati concetti, definizioni, teoremi o oggetti matematici/fisici appartenenti a lezioni future che non compaiono nell'elenco sopra o nelle fonti di questa lezione.
3. **ANTICIPAZIONI ESPLICITE**: Se ha senso collegare l'argomento corrente a un'applicazione futura per motivare lo studio (es. citare il tensore degli sforzi mentre si spiegano le basi di algebra lineare), NON usarlo nei passaggi formali e inseriscilo solo come breve callout Obsidian:
   > [!info] Anticipazione: <nome concetto>
   > <spiegazione intuitiva di 1-2 righe su cos'è e perché servirà più avanti>
4. **FORMATTAZIONE OBSIDIAN**:
   - Restituisci SOLO il corpo Markdown della nota (SENZA frontmatter YAML `---`, perché lo gestisce l'app).
   - Inizia con `# {lesson_title}` e organizza in sezioni chiare (`## ...`).
   - Usa LaTeX standard (`$...$` inline e `$$...$$` in blocco su riga separata).
   - Se nella nota esistente è presente la sezione `## Chiarimenti e punti critici` (o link `![[...]]` ad immagini/allegati), PRESERVALI fedelmente.
   - **GRAFICI, FIGURE E ALLEGATI NEL VAULT**:
     - NON usare MAI blocchi ```` ```tikz ```` o `\begin{{tikzpicture}}` (non vengono compilati in Obsidian/Teo).
     - Quando un concetto geometrico, vettoriale, fisico, strutturale o un grafico beneficia di una figura chiara (es. vettori, proiezioni, sistemi di riferimento, corpi deformati, diagrammi), crea un file `.svg` nella cartella `Allegati/` del corso emettendo un blocco nel formato esatto:
       `<teo-file name="fig-nome-descrittivo.svg">`
       `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 460 280" width="460" height="280">...</svg>`
       `</teo-file>`
     - Per gli SVG usa uno sfondo bianco arrotondato (`<rect x="2" y="2" width="..." height="..." rx="10" fill="#ffffff" stroke="#e2e8f0" stroke-width="1.5"/>`), frecce definite con `<marker>`, colori ad alto contrasto (`#2563eb`, `#dc2626`, `#0d9488`, `#ea580c`, `#0f172a`) e testo ben spaziato senza sovrapposizioni.
     - Puoi anche creare altri allegati utili (`.csv`, `.txt`, `.json`, `.html`) con `<teo-file name="nome.ext">...</teo-file>`. Teo salverà automaticamente il file in `Allegati/` e sostituirà il blocco con `![[nome.svg]]` (o `[[nome.ext]]`).
   - Se sono presenti fonti qui sotto, attieniti fedelmente al loro contenuto e al loro ordine.

### FONTI AUTORIZZATE PER QUESTA LEZIONE
{sources_text if sources_text.strip() else "(Nessuna fonte esterna allegata: sviluppa rigorosamente l'argomento indicato nel titolo rispettando i prerequisiti sopra.)"}
{existing_block}{extra_block}"""


def build_chat_prompt(
    course_name: str,
    lesson_title: str,
    prior_lessons: list[dict[str, Any]],
    lesson_md: str,
    sources_text: str,
    chat_history: list[dict[str, Any]],
    user_message: str,
) -> str:
    prior_block = _format_prior_lessons(prior_lessons)
    history_lines = []
    for msg in chat_history[-12:]:
        role_lbl = "Studente" if msg["role"] == "user" else "Docente"
        history_lines.append(f"{role_lbl}: {msg['content']}")
    history_block = "\n\n".join(history_lines) if history_lines else "(inizio conversazione)"

    return f"""Sei il tutor personale dello studente di Ingegneria Spaziale per la lezione corrente.
Corso: {course_name}
Lezione corrente: {lesson_title}

### VINCOLI DIDATTICI
- Rispondi in italiano in modo chiaro, esteso e mai sbrigativo, usando LaTeX (`$...$` e `$$...$$`) per le formule.
- Rispetta rigorosamente l'ordine cronologico del corso. Lezioni già fatte finora:
{prior_block}
- Non dare per scontato alcun concetto di lezioni future non ancora spiegate. Se fai un cenno al futuro, segnalalo esplicitamente come **Anticipazione** e definiscilo in 1-2 righe.
- Quando lo studente mostra di non aver capito un passaggio, individua la radice del dubbio e spiegala con un esempio concreto o un'analogia geometrica/fisica.

### NOTA DELLA LEZIONE CORRENTE
{lesson_md[:24000] if lesson_md.strip() else "(Nota ancora vuota)"}

### ESTRATTI DALLE FONTI DI QUESTA LEZIONE
{sources_text[:28000] if sources_text.strip() else "(Nessuna fonte allegata)"}

### CRONOLOGIA CHAT RECENTE
{history_block}

### DOMANDA DELLO STUDENTE
{user_message}"""


def build_integrate_doubts_prompt(
    course_name: str,
    lesson_title: str,
    lesson_md: str,
    doubts: list[dict[str, Any]],
    chat_history: list[dict[str, Any]],
) -> str:
    doubt_lines = []
    for d in doubts:
        doubt_lines.append(f"- [{d.get('source', 'chat')}] **{d['topic']}**: {d['detail']}")
    doubts_block = "\n".join(doubt_lines) if doubt_lines else "(Nessun dubbio esplicito in elenco; analizza la chat qui sotto.)"

    chat_lines = []
    for msg in chat_history[-20:]:
        role_lbl = "Studente" if msg["role"] == "user" else "Docente"
        mark = " [SEGNATO COME DIFFICOLTÀ]" if msg.get("is_doubt") else ""
        chat_lines.append(f"{role_lbl}{mark}: {msg['content']}")
    chat_block = "\n\n".join(chat_lines) if chat_lines else "(Nessun messaggio chat)"

    return f"""Devi aggiornare la nota Obsidian della lezione integrando i chiarimenti sui punti in cui lo studente ha avuto difficoltà, in modo che rileggendo la nota questi concetti risultino cristallini.

Corso: {course_name}
Lezione: {lesson_title}

### REGOLE DI AGGIORNAMENTO IN-PLACE
1. Mantieni INTATTA tutta la teoria, le formule e eventuali immagini `![[...]]` già presenti nella nota attuale (non cancellare né accorciare spiegazioni esistenti).
2. Aggiungi o aggiorna alla fine della nota (prima di eventuali appendici) una sezione intitolata esattamente:
   `## Chiarimenti e punti critici`
3. Dentro `## Chiarimenti e punti critici`, per ogni difficoltà emersa dalla chat o dai quiz, crea un blocco strutturato e ben spiegato usando i callout Obsidian:
   > [!question] Dubbio: <titolo chiaro del punto critico>
   > <spiegazione breve di dove nasce la confusione o l'errore comune>

   > [!tip] Chiarimento passo-passo
   > <spiegazione estesa, intuitiva e rigorosa con formule LaTeX che risolve definitivamente il dubbio>
4. Se esisteva già una sezione `## Chiarimenti e punti critici`, UNISCI i nuovi chiarimenti a quelli già presenti senza perderli ed evitando duplicati.
5. Se un chiarimento beneficia di un diagramma o grafico esplicativo, NON usare ```` ```tikz ````: genera un file SVG tramite `<teo-file name="fig-chiarimento-breve.svg"><svg xmlns="http://www.w3.org/2000/svg" viewBox="...">...</svg></teo-file>` (sfondo bianco `#ffffff`, frecce e label ad alto contrasto); Teo lo salverà automaticamente in `Allegati/` collegandolo con `![[...]]`.
6. Restituisci SOLO il corpo Markdown completo e aggiornato della nota (SENZA frontmatter YAML `---`).

### NOTA ATTUALE
```markdown
{lesson_md[:32000] if lesson_md.strip() else f"# {lesson_title}"}
```

### DIFFICOLTÀ E ERRORI REGISTRATI
{doubts_block}

### ESTRATTO CHAT DELLA LEZIONE
{chat_block[:24000]}"""


def build_quiz_prompt(
    course_name: str,
    lesson_title: str,
    prior_lessons: list[dict[str, Any]],
    lesson_md: str,
    sources_text: str,
    num_questions: int = 5,
    include_prior: bool = False,
) -> str:
    prior_block = _format_prior_lessons(prior_lessons)
    scope_rule = (
        "Puoi includere anche richiami alle lezioni precedenti elencate sopra, oltre alla lezione corrente."
        if include_prior
        else "Concentrati ESCLUSIVAMENTE sugli argomenti della lezione corrente (usando le lezioni precedenti solo come linguaggio di base)."
    )

    return f"""Genera un quiz universitario a risposta multipla in italiano per verificare la comprensione profonda (non solo mnemonica) della lezione.
Corso: {course_name}
Lezione corrente: {lesson_title}
Numero esatto di domande: {num_questions}

### REGOLE RIGOROSE
1. {scope_rule}
2. Lezioni precedenti già svolte:
{prior_block}
   VIETATO inserire domande o opzioni che richiedano concetti di lezioni future non ancora spiegate.
3. Ogni domanda deve avere esattamente 4 opzioni plausibili (`options`), un `correct_index` (0..3), un campo `topic` sintetico (2-5 parole) e una `explanation` didattica dettagliata che spieghi perché la risposta corretta è giusta e perché le altre sono sbagliate.
4. Usa LaTeX (`$...$`) dentro testi e spiegazioni quando ci sono formule o simboli matematici.

### CONTENUTO DELLA LEZIONE CORRENTE
{lesson_md[:26000] if lesson_md.strip() else "(Nota lezione non ancora scritta: usa le fonti qui sotto)"}

### FONTI DELLA LEZIONE CORRENTE
{sources_text[:26000] if sources_text.strip() else "(Nessuna fonte aggiuntiva)"}"""


def build_quiz_followup_prompt(
    course_name: str,
    lesson_title: str,
    prior_lessons: list[dict[str, Any]],
    lesson_md: str,
    quiz_title: str,
    questions: list[dict[str, Any]],
    user_answers: list[int],
    user_question: str,
    focus_index: int | None = None,
) -> str:
    prior_block = _format_prior_lessons(prior_lessons)
    quiz_lines: list[str] = []
    for idx, q in enumerate(questions):
        chosen = user_answers[idx] if idx < len(user_answers) else -1
        correct = int(q["correct_index"])
        status_tag = "CORRETTA" if chosen == correct else "SBAGLIATA"
        options = q.get("options") or []
        chosen_txt = options[chosen] if 0 <= chosen < len(options) else "Nessuna"
        correct_txt = options[correct] if 0 <= correct < len(options) else ""
        opts_formatted = "\n".join(f"  {i + 1}) {opt}" for i, opt in enumerate(options))
        quiz_lines.append(
            f"Domanda {idx + 1} [{status_tag}] (Argomento: {q.get('topic', '')}):\n"
            f"{q.get('question', '')}\n"
            f"{opts_formatted}\n"
            f"- Risposta scelta dallo studente: {chosen + 1}) {chosen_txt}\n"
            f"- Risposta corretta: {correct + 1}) {correct_txt}\n"
            f"- Spiegazione sintetica del quiz: {q.get('explanation', '')}"
        )

    focus_note = (
        f"Concentrati in particolare sulla Domanda {focus_index + 1}, spiegando passo-passo la soluzione."
        if focus_index is not None and 0 <= focus_index < len(questions)
        else "Rispondi riferendoti alle domande e alle risposte effettivamente date dallo studente nel quiz qui sotto."
    )

    return f"""Sei il tutor universitario dello studente di Ingegneria Spaziale. Lo studente ha appena completato un quiz e chiede chiarimenti sulle domande e sulle risposte (in particolare quelle sbagliate).
Corso: {course_name}
Lezione corrente: {lesson_title}
Quiz: {quiz_title}

### REGOLE DIDATTICHE
1. {focus_note}
2. Spiega in modo esteso, chiaro e passo-passo: mostra i passaggi matematici/fisici in LaTeX (`$...$` e `$$...$$`), chiarisci **perché la risposta scelta dallo studente è errata** (quale trappola concettuale o errore di segno/ipotesi contiene) e **come si ricava la risposta corretta**.
3. Rispetta rigorosamente l'ordine cronologico del corso. Lezioni già note:
{prior_block}
   Non dare per scontato alcun concetto di lezioni future non ancora spiegate.

### CONTENUTO DELLA LEZIONE DI RIFERIMENTO
{lesson_md[:20000] if lesson_md.strip() else "(Nota della lezione non ancora generata)"}

### RIEPILOGO COMPLETO DEL QUIZ COMPLETATO
{chr(10).join(quiz_lines)}

### RICHIESTA DELLO STUDENTE
{user_question}"""


def build_syllabus_prompt(course_name: str, source_text: str) -> str:
    return f"""Analizza il materiale o il registro lezioni del corso universitario "{course_name}" e proponi una scaletta cronologica ordinata di lezioni, dalla prima all'ultima, evitando salti logici in modo che ogni lezione usi solo concetti già introdotti nelle lezioni precedenti.

Regole:
- Se il testo è un **registro lezioni** (con date, ore o elenco cronologico degli argomenti svolti a lezione), rispetta fedelmente l'ordine cronologico del registro; raggruppa eventualmente più date consecutive solo quando trattano lo stesso identico argomento continuo, oppure mantieni una lezione per ciascuna unità didattica chiara, ignorando note amministrative (es. presentazione esame, ricevimento, assenze).
- Se il testo è un indice di dispensa o programma, organizzalo in lezioni progressive autoconsistenti.

Restituisci un JSON con una lista `lessons`, ciascuna con:
- `number_prefix`: stringa a 3 cifre progressiva ("001", "002", ...)
- `title`: titolo chiaro e conciso della lezione in italiano
- `summary`: breve descrizione di 1-2 righe degli argomenti trattati e dei prerequisiti

### REGISTRO LEZIONI / MATERIALE DEL CORSO
{source_text[:65000]}"""
