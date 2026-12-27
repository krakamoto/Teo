from __future__ import annotations

import json
from typing import Any

STRATEGY_PRESETS: list[dict[str, str]] = [
    {
        "id": "minimize_calc_errors",
        "label": "Minimizza errori di calcolo",
        "prompt_rule": "Minimizza i passaggi algebrici rischiosi: porta avanti il calcolo simbolico/invariante fino all'ultimo passo, raggruppa fattori comuni e inserisci controlli rapidi di segno/fattori intermedi.",
    },
    {
        "id": "maximize_speed",
        "label": "Massima velocità / gestione tempo",
        "prompt_rule": "Ottimizza la velocità d'esecuzione: privilegia scorciatoie dirette viste a lezione, riconoscimento di simmetrie e casi notevoli, evitando derivazioni ridondanti.",
    },
    {
        "id": "maximize_partial_credit",
        "label": "Massimizza punti parziali",
        "prompt_rule": "Struttura la consegna per blindare i punti parziali: scrivi subito ipotesi, equazioni di governo e condizioni al contorno chiare prima di iniziare la manipolazione numerica.",
    },
    {
        "id": "dimensional_sanity_checks",
        "label": "Check dimensionali e casi limite",
        "prompt_rule": "Inserisci verifiche dimensionali SI, controllo degli ordini di grandezza e verifica su almeno un caso limite fisico/asintotico nei passaggi chiave.",
    },
    {
        "id": "direct_schematic_methods",
        "label": "Metodi più diretti / schematici",
        "prompt_rule": "Preferisci metodi strutturali, energetici, matriciali o tabellari trattati a lezione rispetto a integrazioni brute o svolgimenti lunghi.",
    },
    {
        "id": "rigorous_honors",
        "label": "Esposizione rigorosa per lode",
        "prompt_rule": "Cura il massimo rigore formale: dichiara esplicitamente tutte le ipotesi di validità, i teoremi usati, i segni convenzionali e l'interpretazione fisica finale dei risultati.",
    },
]

_STRATEGY_PRESET_MAP: dict[str, dict[str, str]] = {p["id"]: p for p in STRATEGY_PRESETS}


def normalize_strategy_prefs(prefs: list[str] | None) -> list[str]:
    if not prefs:
        return []
    seen: set[str] = set()
    out: list[str] = []
    for raw in prefs:
        key = str(raw or "").strip()
        if key in _STRATEGY_PRESET_MAP and key not in seen:
            seen.add(key)
            out.append(key)
    return out


def format_strategy_constraints(prefs: list[str] | None, custom_notes: str = "") -> str:
    clean_prefs = normalize_strategy_prefs(prefs)
    lines: list[str] = []
    for pid in clean_prefs:
        item = _STRATEGY_PRESET_MAP[pid]
        lines.append(f"- **{item['label']}**: {item['prompt_rule']}")
    notes = (custom_notes or "").strip()
    if notes:
        lines.append(f"- **Specifiche personalizzate dello studente**: {notes}")
    return "\n".join(lines)


EXAM_EXTRACTION_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "warnings": {"type": "array", "items": {"type": "string"}},
        "detected_duration_minutes": {"type": "integer", "minimum": 0},
        "items": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "item_type": {"type": "string", "enum": ["scritto", "orale"]},
                    "title": {"type": "string"},
                    "prompt_md": {"type": "string"},
                    "solution_md": {"type": "string"},
                    "points": {"type": "string"},
                    "difficulty": {"type": "string", "enum": ["base", "esame", "lode"]},
                    "topics": {"type": "array", "items": {"type": "string"}},
                    "matched_lesson_ids": {"type": "array", "items": {"type": "string"}},
                    "figures": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "imageIndex": {"type": "integer"},
                                "caption": {"type": "string"},
                                "type": {"type": "string"},
                                "bbox": {
                                    "type": "object",
                                    "properties": {
                                        "x": {"type": "number"},
                                        "y": {"type": "number"},
                                        "width": {"type": "number"},
                                        "height": {"type": "number"},
                                    },
                                    "required": ["x", "y", "width", "height"],
                                },
                            },
                            "required": ["imageIndex", "caption", "bbox"],
                        },
                    },
                },
                "required": [
                    "item_type",
                    "title",
                    "prompt_md",
                    "solution_md",
                    "topics",
                    "matched_lesson_ids",
                ],
            },
        },
    },
    "required": ["items"],
}

WRITTEN_SESSION_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "title": {"type": "string"},
        "exercises": {
            "type": "array",
            "minItems": 1,
            "items": {
                "type": "object",
                "properties": {
                    "title": {"type": "string"},
                    "statement_md": {"type": "string"},
                    "points": {"type": "string"},
                    "estimated_minutes": {"type": "integer", "minimum": 1},
                    "difficulty": {"type": "string", "enum": ["base", "esame", "lode"]},
                    "lesson_ids": {"type": "array", "items": {"type": "string"}},
                    "topics": {"type": "array", "items": {"type": "string"}},
                    "hints": {
                        "type": "array",
                        "items": {"type": "string"},
                        "minItems": 3,
                        "maxItems": 3,
                    },
                    "solution_md": {"type": "string"},
                },
                "required": [
                    "title",
                    "statement_md",
                    "estimated_minutes",
                    "lesson_ids",
                    "topics",
                    "hints",
                    "solution_md",
                ],
            },
        },
    },
    "required": ["title", "exercises"],
}

WRITTEN_STATEMENTS_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "title": {"type": "string"},
        "exercises": {
            "type": "array",
            "minItems": 1,
            "items": {
                "type": "object",
                "properties": {
                    "title": {"type": "string"},
                    "statement_md": {"type": "string"},
                    "points": {"type": "string"},
                    "estimated_minutes": {"type": "integer", "minimum": 1},
                    "difficulty": {"type": "string", "enum": ["base", "esame", "lode"]},
                    "lesson_ids": {"type": "array", "items": {"type": "string"}},
                    "topics": {"type": "array", "items": {"type": "string"}},
                    "hints": {
                        "type": "array",
                        "items": {"type": "string"},
                        "minItems": 3,
                        "maxItems": 3,
                    },
                },
                "required": [
                    "title",
                    "statement_md",
                    "estimated_minutes",
                    "lesson_ids",
                    "topics",
                    "hints",
                ],
            },
        },
    },
    "required": ["title", "exercises"],
}

WRITTEN_SOLUTIONS_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "solutions": {
            "type": "array",
            "minItems": 1,
            "items": {
                "type": "object",
                "properties": {
                    "exercise_index": {"type": "integer", "minimum": 0},
                    "solution_md": {"type": "string"},
                },
                "required": ["exercise_index", "solution_md"],
            },
        }
    },
    "required": ["solutions"],
}

WRITTEN_GRADING_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "score": {"type": "number"},
        "max_score": {"type": "number"},
        "verdict": {"type": "string", "enum": ["corretto", "parziale", "errato"]},
        "summary": {"type": "string"},
        "feedback_md": {"type": "string"},
        "errors": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "topic": {"type": "string"},
                    "detail": {"type": "string"},
                    "lesson_id": {"type": "string"},
                },
                "required": ["topic", "detail", "lesson_id"],
            },
        },
    },
    "required": ["score", "max_score", "verdict", "summary", "feedback_md", "errors"],
}

ORAL_CARDS_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "title": {"type": "string"},
        "cards": {
            "type": "array",
            "minItems": 1,
            "items": {
                "type": "object",
                "properties": {
                    "title": {"type": "string"},
                    "question_md": {"type": "string"},
                    "key_points": {"type": "array", "items": {"type": "string"}},
                    "common_traps": {"type": "array", "items": {"type": "string"}},
                    "model_answer_md": {"type": "string"},
                    "lesson_ids": {"type": "array", "items": {"type": "string"}},
                    "topics": {"type": "array", "items": {"type": "string"}},
                },
                "required": [
                    "title",
                    "question_md",
                    "key_points",
                    "common_traps",
                    "model_answer_md",
                    "lesson_ids",
                    "topics",
                ],
            },
        },
    },
    "required": ["title", "cards"],
}

ORAL_EVALUATION_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "score_30": {"type": "integer", "minimum": 0, "maximum": 30},
        "verdict": {"type": "string"},
        "summary": {"type": "string"},
        "strengths": {"type": "array", "items": {"type": "string"}},
        "gaps": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "topic": {"type": "string"},
                    "detail": {"type": "string"},
                    "lesson_id": {"type": "string"},
                },
                "required": ["topic", "detail", "lesson_id"],
            },
        },
        "study_plan_md": {"type": "string"},
    },
    "required": ["score_30", "verdict", "summary", "strengths", "gaps", "study_plan_md"],
}

EXAM_PROFILE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "typical_duration_minutes": {"type": "integer", "minimum": 0},
        "typical_exercise_count": {"type": "integer", "minimum": 1},
        "summary_md": {"type": "string"},
        "typical_structure_md": {"type": "string"},
        "recurring_archetypes": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "name": {"type": "string"},
                    "frequency": {"type": "string", "enum": ["molto_alta", "alta", "media", "bassa"]},
                    "item_type": {"type": "string", "enum": ["scritto", "orale", "misto"]},
                    "typical_points": {"type": "string"},
                    "typical_minutes": {"type": "integer", "minimum": 0},
                    "description_md": {"type": "string"},
                    "lesson_ids": {"type": "array", "items": {"type": "string"}},
                    "common_pitfalls": {"type": "array", "items": {"type": "string"}},
                },
                "required": [
                    "name",
                    "frequency",
                    "item_type",
                    "description_md",
                    "lesson_ids",
                    "common_pitfalls",
                ],
            },
        },
        "topic_weights": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "topic": {"type": "string"},
                    "weight_pct": {"type": "integer", "minimum": 0, "maximum": 100},
                    "lesson_ids": {"type": "array", "items": {"type": "string"}},
                    "notes": {"type": "string"},
                },
                "required": ["topic", "weight_pct", "lesson_ids", "notes"],
            },
        },
        "professor_style_traps": {"type": "array", "items": {"type": "string"}},
    },
    "required": [
        "typical_duration_minutes",
        "typical_exercise_count",
        "summary_md",
        "typical_structure_md",
        "recurring_archetypes",
        "topic_weights",
        "professor_style_traps",
    ],
}

EXAM_PLAYBOOK_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "title": {"type": "string"},
        "overview_md": {"type": "string"},
        "attack_order": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "step": {"type": "integer", "minimum": 1},
                    "target_archetype": {"type": "string"},
                    "recommended_minutes": {"type": "integer", "minimum": 1},
                    "why_md": {"type": "string"},
                },
                "required": ["step", "target_archetype", "recommended_minutes", "why_md"],
            },
        },
        "archetype_strategies": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "archetype_name": {"type": "string"},
                    "lesson_ids": {"type": "array", "items": {"type": "string"}},
                    "recommended_method": {"type": "string"},
                    "why_best_for_constraints_md": {"type": "string"},
                    "step_by_step_plan_md": {"type": "string"},
                    "shortcuts_and_checks": {"type": "array", "items": {"type": "string"}},
                    "avoid_mistakes": {"type": "array", "items": {"type": "string"}},
                },
                "required": [
                    "archetype_name",
                    "lesson_ids",
                    "recommended_method",
                    "why_best_for_constraints_md",
                    "step_by_step_plan_md",
                    "shortcuts_and_checks",
                    "avoid_mistakes",
                ],
            },
        },
        "anti_error_checklist": {"type": "array", "items": {"type": "string"}},
        "out_of_scope_warnings": {"type": "array", "items": {"type": "string"}},
    },
    "required": [
        "title",
        "overview_md",
        "attack_order",
        "archetype_strategies",
        "anti_error_checklist",
        "out_of_scope_warnings",
    ],
}

EXERCISE_STRATEGY_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "recommended_method": {"type": "string"},
        "estimated_minutes": {"type": "integer", "minimum": 1},
        "why_best_md": {"type": "string"},
        "alternative_methods_md": {"type": "string"},
        "step_by_step_strategy_md": {"type": "string"},
        "anti_error_checks": {"type": "array", "items": {"type": "string"}},
        "time_allocation": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "phase": {"type": "string"},
                    "minutes": {"type": "integer", "minimum": 1},
                    "focus": {"type": "string"},
                },
                "required": ["phase", "minutes", "focus"],
            },
        },
        "out_of_scope_warning": {"type": "string"},
    },
    "required": [
        "recommended_method",
        "estimated_minutes",
        "why_best_md",
        "alternative_methods_md",
        "step_by_step_strategy_md",
        "anti_error_checks",
        "time_allocation",
        "out_of_scope_warning",
    ],
}


def _format_lessons_catalog(lessons_catalog: list[dict[str, Any]]) -> str:
    if not lessons_catalog:
        return "(Nessuna lezione disponibile nel catalogo.)"
    lines: list[str] = []
    for item in lessons_catalog:
        pref = item.get("number_prefix") or f"{int(item.get('position') or 0):03d}"
        title = item.get("title") or ""
        status = item.get("status") or "da_fare"
        outline = (item.get("outline") or "").strip()
        if outline:
            compact_outline = " | ".join(
                ln.strip() for ln in outline.splitlines()[:5] if ln.strip()
            )[:280]
            lines.append(f"- id=`{item['id']}` | [{pref}] {title} (stato: {status}) — {compact_outline}")
        else:
            lines.append(f"- id=`{item['id']}` | [{pref}] {title} (stato: {status})")
    return "\n".join(lines)


def _format_excluded_lessons(excluded_lessons: list[dict[str, Any]]) -> str:
    if not excluded_lessons:
        return "(Nessuna lezione esclusa: è incluso l'intero programma del corso.)"
    lines: list[str] = []
    for item in excluded_lessons:
        pref = item.get("number_prefix") or f"{int(item.get('position') or 0):03d}"
        lines.append(f"- [{pref}] {item.get('title', '')}")
    return "\n".join(lines)


def _format_reference_items(
    reference_items: list[dict[str, Any]],
    max_chars: int = 24000,
    *,
    max_items: int | None = None,
    compact_partial_solutions: bool = False,
) -> str:
    if not reference_items:
        return "(Nessun vecchio esercizio/domanda d'esame fornito: genera tracce realistiche d'esame universitario basate esclusivamente sulle lezioni autorizzate.)"
    blocks: list[str] = []
    used = 0
    items_iter = reference_items[:max_items] if max_items and max_items > 0 else reference_items
    prompt_cap = 2200 if compact_partial_solutions else 4000
    for idx, it in enumerate(items_iter, start=1):
        readiness = str(it.get("readiness") or "").strip().lower()
        sol = (it.get("solution_md") or "").strip()
        if compact_partial_solutions and readiness == "parziale":
            sol_part = ""
        elif compact_partial_solutions and sol:
            sol_part = f"\nSoluzione disponibile:\n{sol[:900]}"
        elif sol:
            sol_part = f"\nSoluzione disponibile:\n{sol[:2500]}"
        else:
            sol_part = ""
        block = (
            f"#### Esempio {idx} [{it.get('item_type', 'scritto')}] — {it.get('title', '')} "
            f"(difficoltà: {it.get('difficulty', 'esame')}, punti: {it.get('points') or '-'})\n"
            f"{(it.get('prompt_md') or '').strip()[:prompt_cap]}{sol_part}"
        )
        if used + len(block) > max_chars and blocks:
            break
        blocks.append(block)
        used += len(block)
    return "\n\n".join(blocks)


def build_exam_extraction_prompt(
    *,
    course_name: str,
    material_title: str,
    exam_type: str,
    has_solution: bool,
    image_entries: list[dict[str, Any]],
    digital_text_blocks: list[str],
    lessons_catalog: list[dict[str, Any]],
    course_notation: str = "",
    part_label: str = "",
) -> str:
    lines: list[str] = [
        f"Sei un docente universitario di Ingegneria Spaziale. Estrai e struttura tutti i singoli esercizi o domande d'esame "
        f"dal materiale fornito per il corso \"{course_name}\".",
        f"Titolo materiale: {material_title}",
        f"Tipologia attesa: {exam_type} (usa 'scritto' o 'orale' per ciascun item estratto)",
        f"Contiene soluzioni/svolgimenti: {'Sì' if has_solution else 'No'}",
    ]
    if part_label:
        lines.append(f"Blocco di elaborazione: {part_label} (estrai solo gli esercizi/domande presenti in questo blocco).")

    if course_notation.strip():
        lines.extend([
            "",
            "### NOTAZIONE UFFICIALE DEL CORSO (usa questi simboli nella trascrizione LaTeX)",
            course_notation.strip()[:6000],
        ])

    lines.extend([
        "",
        "### CATALOGO LEZIONI DEL CORSO (usa ESCLUSIVAMENTE questi UUID in `matched_lesson_ids`)",
        _format_lessons_catalog(lessons_catalog),
    ])

    if image_entries:
        lines.extend([
            "",
            "### IMMAGINI DEL COMPITO / APPUNTI DA LEGGERE CON `read_file`",
            "Leggi TUTTE le immagini elencate qui sotto prima di rispondere:",
        ])
        for item in image_entries:
            lines.append(
                f"- imageIndex {item['imageIndex']} ({item.get('mode', 'image')}, {item.get('sourceName', '')}): {item['path']}"
            )

    if digital_text_blocks:
        lines.extend([
            "",
            "### TESTO ESTRATTO DAL PDF (riferimento secondario; per formule e schemi fai sempre fede alle immagini se presenti)",
            "\n\n".join(digital_text_blocks)[:32000],
        ])

    lines.extend([
        "",
        "### REGOLE DI ESTRAZIONE OBBLIGATORIE",
        "1. Suddividi il materiale in singoli esercizi o singole domande d'orale atomiche in `items`.",
        "2. Trascrivi integralmente i testi in italiano con formule LaTeX accurate (`$...$` inline, `$$...$$` display). Non abbreviare dati numerici, condizioni al contorno o richieste dei punti (a, b, c...).",
        "3. Se nella traccia è presente un disegno tecnico, schema di trave/struttura, orbita, grafico o circuito essenziale per risolvere l'esercizio:",
        "   - inserisci `[FIGURA 1]`, `[FIGURA 2]` ecc. nel punto appropriato di `prompt_md` (numerazione 1-based per quell'item),",
        "   - aggiungi in `figures` dell'item il corrispondente `{imageIndex, caption, type, bbox}` con `bbox` normalizzato `[0..1]` (`x, y, width, height`).",
        "4. Se `has_solution` è Sì (o se compare uno svolgimento/risposta nel materiale), separalo dalla traccia e mettilo in `solution_md`; altrimenti lascia `solution_md` vuoto `\"\"`.",
        "5. In `matched_lesson_ids`, inserisci gli `id` esatti dal CATALOGO LEZIONI sopra che coprono gli argomenti necessari a risolvere quell'esercizio/domanda (lascia `[]` solo se davvero non mappabile).",
        "6. Se nell'intestazione del compito è indicata la durata della prova scritta (es. 'Tempo: 2 ore', 'Durata 90 minuti', '1h 30m'), convertila in minuti interi in `detected_duration_minutes` (es. 120 o 90); altrimenti imposta `0`.",
        "7. Se una porzione manoscritta non è leggibile con certezza, scrivi `[illeggibile]` e segnala l'indice immagine in `warnings`.",
    ])
    return "\n".join(lines)


def build_written_generate_prompt(
    *,
    course_name: str,
    mode: str,
    num_exercises: int,
    difficulty: str,
    allowed_lessons_context: str,
    excluded_lessons: list[dict[str, Any]],
    course_notation: str,
    weak_signals_text: str,
    reference_items: list[dict[str, Any]],
    adapt_mixed: bool,
    user_instructions: str = "",
    target_duration_minutes: int | None = None,
    auto_num_exercises: bool = False,
    exam_profile_text: str = "",
    strategy_prefs: list[str] | None = None,
    user_selected_items: bool = False,
    recent_sessions_text: str = "",
    include_solutions: bool = True,
) -> str:
    mode_desc = (
        "Simulazione completa di prova scritta d'esame (tracce articolate con più punti a, b, c e punteggi)"
        if mode == "written_mock"
        else "Esercizio/i mirato/i stile esame scritto"
    )
    adapt_rule = (
        "Se un vecchio esercizio di riferimento mescola argomenti esclusi, RIFORMULA / ADATTA l'esercizio "
        "in modo che conservi lo stile, il rigore e la difficoltà del docente ma sia risolvibile AL 100% "
        "usando SOLO le lezioni autorizzate."
        if adapt_mixed
        else "Usa gli esercizi di riferimento che rientrano nelle lezioni autorizzate; NON introdurre alcuna richiesta relativa alle lezioni escluse."
    )
    if auto_num_exercises and mode == "written_mock":
        count_line = (
            "Numero di esercizi: scegli TU il numero realistico (tipicamente da 2 a 5) coerente con la durata target "
            "e con il profilo degli appelli del corso."
        )
        json_count_rule = (
            "Restituisci un JSON conforme allo schema con `title` e un numero realistico di oggetti in `exercises` (2-5) coerente con durata e profilo."
        )
    else:
        count_line = f"Numero esatto di esercizi da generare: {num_exercises}"
        json_count_rule = f"Restituisci un JSON conforme allo schema con `title` e esattamente {num_exercises} oggetti in `exercises`."

    timing_block = ""
    if target_duration_minutes and target_duration_minutes > 0:
        review_margin = int(round(target_duration_minutes * 0.1)) if (mode == "written_mock" and target_duration_minutes >= 60) else 0
        work_budget = max(10, target_duration_minutes - review_margin)
        margin_note = f" (lasciando ~{review_margin} minuti di margine per rilettura e verifica)" if review_margin > 0 else ""
        timing_block = (
            f"\n### CALIBRAZIONE TEMPI & CARICO DI LAVORO\n"
            f"- Durata target della prova: **{target_duration_minutes} minuti**{margin_note}.\n"
            f"- Calibra numero di sottopunti, lunghezza dei calcoli e difficoltà in modo che la somma di `estimated_minutes` sia coerente con ~{work_budget} minuti di lavoro effettivo.\n"
            f"- Evita sia esercizi banalmente brevi sia calcoli sproporzionati rispetto al tempo disponibile.\n"
        )

    profile_block = (
        f"\n### PROFILO ESAME DEL CORSO (SINTESI DI TUTTI GLI APPELLI CARICATI)\n{exam_profile_text.strip()}\n"
        if exam_profile_text.strip()
        else ""
    )
    recent_block = (
        f"\n### SESSIONI GIÀ GENERATE DI RECENTE (EVITA RIPETIZIONI)\n"
        f"Evita di riproporre gli stessi schemi, dati numerici o esercizi appena svolti qui sotto:\n"
        f"{recent_sessions_text.strip()}\n"
        if recent_sessions_text.strip()
        else ""
    )
    constraints_text = format_strategy_constraints(strategy_prefs, user_instructions)
    extra = f"\n### VINCOLI E SPECIFICHE OPERATIVE DELLO STUDENTE\n{constraints_text}\n" if constraints_text else ""
    notation_block = f"\n### NOTAZIONE UFFICIALE DEL CORSO (OBBLIGATORIA)\n{course_notation.strip()}\n" if course_notation.strip() else ""

    use_compact_refs = (not user_selected_items) and bool(exam_profile_text.strip())
    ref_block = _format_reference_items(
        reference_items,
        max_chars=9000 if use_compact_refs else 24000,
        max_items=4 if use_compact_refs else None,
        compact_partial_solutions=use_compact_refs or (not user_selected_items),
    )

    if include_solutions:
        solution_rule = (
            "  - `solution_md`: svolgimento completo passo-passo, con verifica ipotesi, "
            "passaggi algebrici intermedi, controllo dimensionale e risultato finale."
        )
    else:
        solution_rule = (
            "  - Nota importante: `solution_md` verrà generato in una fase separata: NON includerlo nel JSON; "
            "assicurati che ogni traccia abbia dati numerici/simbolici ben posti, coerenti e 100% risolvibili nel perimetro."
        )

    return f"""Sei un docente universitario di Ingegneria Spaziale che prepara una prova scritta personalizzata per il corso "{course_name}".

### REGOLA INDEROGABILE SUL PERIMETRO DI STUDIO
Lo studente ha preparato finora SOLO le lezioni nel PERIMETRO AUTORIZZATO qui sotto.
**VIETATO** inserire richieste, teoremi, formule o tecniche appartenenti alle LEZIONI ESCLUSE.

### LEZIONI ESCLUSE (NON ANCORA STUDIATE — DIVIETO ASSOLUTO)
{_format_excluded_lessons(excluded_lessons)}
{notation_block}{profile_block}
### PERIMETRO AUTORIZZATO (LEZIONI STUDIATE)
{allowed_lessons_context}

### PUNTI CRITICI E ERRORI RECENTI DELLO STUDENTE (DA ALLENARE CON PRIORITÀ)
{weak_signals_text}

### VECCHI ESERCIZI D'ESAME DI RIFERIMENTO (STILE E TIPOLOGIA DEL CORSO)
{ref_block}
{recent_block}
### PARAMETRI DI QUESTA PROVA
- Modalità: {mode_desc}
- {count_line}
- Livello di difficoltà target: {difficulty}
- Adattamento tracce miste: {adapt_rule}
{timing_block}{extra}
### FORMATO DI OUTPUT E QUALITÀ DIDATTICA
- {json_count_rule}
- Ogni esercizio deve avere:
  - `title`: titolo descrittivo chiaro in italiano (NON iniziare con "Esercizio 1 — ");
  - `statement_md`: traccia completa in italiano con dati numerici/simbolici coerenti, unità di misura SI e LaTeX (`$...$` / `$$...$$`). Se è necessario uno schema geometrico/fisico/strutturale, puoi includere un blocco `<teo-file name="fig-esame-1.svg"><svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 460 280" width="460" height="280">...</svg></teo-file>` (XML valido, sfondo bianco `#ffffff`, non dentro blocchi codice);
  - `points`: punteggio indicativo (es. `"10/30"` oppure `"12 pt"`);
  - `estimated_minutes`: stima realistica intera dei minuti necessari per risolvere questo esercizio;
  - `difficulty`: `"{difficulty}"` (o coerente con l'esercizio: `"base"`, `"esame"`, `"lode"`);
  - `lesson_ids`: array non vuoto di UUID presi SOLO dal PERIMETRO AUTORIZZATO;
  - `topics`: lista di 2-4 argomenti sintetici;
  - `hints`: esattamente 3 suggerimenti progressivi (`[hint1_concettuale, hint2_impostazione, hint3_passaggio_chiave]`);
{solution_rule}"""


def build_written_solutions_prompt(
    *,
    course_name: str,
    exercises: list[dict[str, Any]],
    target_indices: list[int],
    allowed_lessons_context: str,
    course_notation: str = "",
    strategy_prefs: list[str] | None = None,
) -> str:
    notation_block = (
        f"\n### NOTAZIONE UFFICIALE DEL CORSO (OBBLIGATORIA)\n{course_notation.strip()}\n"
        if course_notation.strip()
        else ""
    )
    strat_text = format_strategy_constraints(strategy_prefs)
    strat_block = (
        f"\n### CRITERI DI SVOLGIMENTO RICHIESTI\n{strat_text}\n"
        if strat_text
        else ""
    )
    ex_blocks: list[str] = []
    for idx in target_indices:
        if idx < 0 or idx >= len(exercises):
            continue
        ex = exercises[idx]
        hints = [str(h).strip() for h in (ex.get("hints") or []) if str(h).strip()]
        hints_txt = (
            "\nSuggerimenti forniti allo studente:\n" + "\n".join(f"- {h}" for h in hints)
            if hints
            else ""
        )
        ex_blocks.append(
            f"#### exercise_index={idx} — {ex.get('title', f'Esercizio {idx + 1}')} "
            f"(punti: {ex.get('points') or '-'})\n"
            f"{(ex.get('statement_md') or '').strip()}{hints_txt}"
        )

    return f"""Sei un docente universitario di Ingegneria Spaziale che redige le soluzioni ufficiali passo-passo per il corso "{course_name}".
{notation_block}
### PERIMETRO AUTORIZZATO (LEZIONI STUDIATE — USA SOLO QUESTI METODI)
{allowed_lessons_context[:22000]}
{strat_block}
### ESERCIZI DA RISOLVERE
{chr(10).join(ex_blocks)}

### FORMATO DI OUTPUT (JSON)
Restituisci un JSON conforme allo schema con `solutions`: un oggetto per ciascun `exercise_index` elencato sopra, contenente:
- `exercise_index`: indice intero esatto dell'esercizio;
- `solution_md`: svolgimento completo passo-passo in italiano con LaTeX (`$...$` / `$$...$$`), verifica delle ipotesi, passaggi algebrici intermedi, controllo dimensionale SI, risultato finale evidenziato e, se utile, un eventuale diagramma `<teo-file name="fig-sol-{target_indices[0] + 1 if target_indices else 1}.svg"><svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 460 280" width="460" height="280">...</svg></teo-file>` (XML valido, sfondo bianco `#ffffff`)."""


def build_written_grading_prompt(
    *,
    course_name: str,
    exercise: dict[str, Any],
    answer_text: str,
    image_entries: list[dict[str, Any]],
    allowed_lessons_catalog: list[dict[str, Any]],
    course_notation: str = "",
) -> str:
    img_block = ""
    if image_entries:
        lines = [
            "",
            "### FOTO DELLO SVOLGIMENTO MANOSCRITTO DELLO STUDENTE (leggi TUTTE le immagini con `read_file`)",
        ]
        for item in image_entries:
            lines.append(f"- imageIndex {item['imageIndex']} ({item.get('sourceName', '')}): {item['path']}")
        img_block = "\n".join(lines)

    notation_block = f"\n### NOTAZIONE DEL CORSO\n{course_notation.strip()}\n" if course_notation.strip() else ""
    text_part = answer_text.strip() if answer_text.strip() else "(Nessun testo digitato: valuta lo svolgimento dalle foto allegate.)"

    sol_ref = (exercise.get("solution_md") or "").strip() or (
        "(Soluzione di riferimento non ancora generata: risolvi autonomamente l'esercizio "
        "passo-passo rispettando notazione e perimetro prima di valutare lo svolgimento dello studente.)"
    )

    return f"""Sei un docente universitario di Ingegneria Spaziale che corregge lo svolgimento scritto di uno studente per il corso "{course_name}".

### TRACCIA DELL'ESERCIZIO ({exercise.get('points') or 'punteggio standard'})
**{exercise.get('title', '')}**
{exercise.get('statement_md', '')}

### SOLUZIONE DI RIFERIMENTO
{sol_ref}
{notation_block}
### CATALOGO LEZIONI PER MAPPATURA ERRORI (usa solo questi `id` in `errors[].lesson_id`)
{_format_lessons_catalog(allowed_lessons_catalog)}

### SVOLGIMENTO TESTUALE DELLO STUDENTE
{text_part}
{img_block}

### CRITERI DI CORREZIONE RIGOROSI
1. Verifica ogni passaggio matematico/fisico dello studente: impostazione, ipotesi, segni, fattori numerici, unità di misura, condizioni al contorno e conclusione.
2. Se lo studente usa un metodo alternativo ma matematicamente/fisicamente corretto, riconosci il pieno merito.
3. Restituisci JSON conforme allo schema:
   - `score` e `max_score` numerici coerenti (es. su 10 o sul punteggio indicato);
   - `verdict`: `"corretto"`, `"parziale"` o `"errato"`;
   - `summary`: giudizio sintetico di 1-2 frasi;
   - `feedback_md`: correzione dettagliata in Markdown + LaTeX, indicando esattamente dove lo svolgimento è corretto e dove nasce ogni errore;
   - `errors`: elenco strutturato delle lacune/errori emersi (vuoto `[]` se perfetto), ciascuno con `topic`, `detail` e `lesson_id` preso dal catalogo sopra."""


def build_written_qa_prompt(
    *,
    course_name: str,
    exercise: dict[str, Any],
    allowed_lessons_context: str,
    course_notation: str,
    qa_history: list[dict[str, Any]],
    user_question: str,
) -> str:
    hist_lines = []
    for m in qa_history[-10:]:
        lbl = "Studente" if m["role"] == "user" else "Docente"
        hist_lines.append(f"{lbl}: {m['content']}")
    hist_block = "\n\n".join(hist_lines) if hist_lines else "(Inizio Q&A sull'esercizio)"

    grading = exercise.get("grading")
    grading_block = ""
    if grading:
        grading_block = (
            f"\n### CORREZIONE GIÀ DATA ALLO STUDENTE ({grading.get('score')}/{grading.get('max_score')} — {grading.get('verdict')})\n"
            f"{grading.get('feedback_md', '')}\n"
        )

    ans_block = (exercise.get("user_answer_md") or "").strip() or "(Non ancora inserito)"
    notation_block = f"\n### NOTAZIONE DEL CORSO\n{course_notation.strip()}\n" if course_notation.strip() else ""

    return f"""Sei il tutor universitario di Ingegneria Spaziale per il corso "{course_name}".
Rispondi in italiano in modo esteso, chiaro e rigoroso usando LaTeX (`$...$` e `$$...$$`) ai dubbi dello studente su questo esercizio d'esame.
Rispetta rigorosamente il perimetro delle lezioni autorizzate senza dare per scontati argomenti non ancora studiati.
{notation_block}
### ESERCIZIO
**{exercise.get('title', '')}**
{exercise.get('statement_md', '')}

### SOLUZIONE DI RIFERIMENTO
{exercise.get('solution_md', '')}

### SVOLGIMENTO DELLO STUDENTE
{ans_block}
{grading_block}
### PERIMETRO LEZIONI AUTORIZZATO (SINTESI)
{allowed_lessons_context[:18000]}

### CRONOLOGIA Q&A ESERCIZIO
{hist_block}

### DOMANDA DELLO STUDENTE
{user_question}"""


def build_oral_cards_prompt(
    *,
    course_name: str,
    num_cards: int,
    difficulty: str,
    allowed_lessons_context: str,
    excluded_lessons: list[dict[str, Any]],
    course_notation: str,
    weak_signals_text: str,
    reference_items: list[dict[str, Any]],
    adapt_mixed: bool,
    user_instructions: str = "",
    exam_profile_text: str = "",
    user_selected_items: bool = False,
    recent_sessions_text: str = "",
) -> str:
    adapt_rule = (
        "Se una domanda d'esempio tocca argomenti esclusi, riformulala mantenendo il taglio da esame orale del corso ma restando al 100% dentro le lezioni autorizzate."
        if adapt_mixed
        else "Concentrati esclusivamente sulle lezioni autorizzate senza toccare le lezioni escluse."
    )
    extra = f"\n### ISTRUZIONI SPECIFICHE DELLO STUDENTE\n{user_instructions.strip()}\n" if user_instructions.strip() else ""
    notation_block = f"\n### NOTAZIONE UFFICIALE DEL CORSO\n{course_notation.strip()}\n" if course_notation.strip() else ""
    profile_block = f"\n### PROFILO ESAME DEL CORSO\n{exam_profile_text.strip()}\n" if exam_profile_text.strip() else ""
    recent_block = (
        f"\n### SESSIONI GIÀ GENERATE DI RECENTE (EVITA RIPETIZIONI)\n"
        f"{recent_sessions_text.strip()}\n"
        if recent_sessions_text.strip()
        else ""
    )
    use_compact_refs = (not user_selected_items) and bool(exam_profile_text.strip())

    return f"""Sei un docente universitario di Ingegneria Spaziale che prepara schede di allenamento per l'esame ORALE del corso "{course_name}".

### REGOLA INDEROGABILE SUL PERIMETRO
VIETATO inserire domande o dimostrazioni che richiedano le LEZIONI ESCLUSE.

### LEZIONI ESCLUSE (NON STUDIATE)
{_format_excluded_lessons(excluded_lessons)}
{notation_block}{profile_block}
### LEZIONI AUTORIZZATE
{allowed_lessons_context}

### PUNTI CRITICI E DUBBI APERTI DELLO STUDENTE
{weak_signals_text}

### ESEMPI DI DOMANDE D'ORALE DEL CORSO
{_format_reference_items(reference_items, max_chars=9000 if use_compact_refs else 20000, max_items=4 if not user_selected_items else None, compact_partial_solutions=not user_selected_items)}
{recent_block}
### PARAMETRI DI QUESTA SESSIONE
- Numero schede da generare: {num_cards}
- Difficoltà target: {difficulty}
- Adattamento domande miste: {adapt_rule}
{extra}
### FORMATO OUTPUT (JSON)
Genera esattamente {num_cards} schede in `cards`. Ciascuna deve contenere:
- `title`: titolo dell'argomento/domanda;
- `question_md`: domanda formulata esattamente come verrebbe posta all'orale (es. "Mi enunci e dimostri...", "Cosa succede fisicamente se cade l'ipotesi...");
- `key_points`: 3-5 punti chiave imprescindibili che il docente si aspetta di sentire;
- `common_traps`: 2-3 errori tipici o contro-domande trabocchetto;
- `model_answer_md`: risposta modello completa, rigorosa e discorsiva in italiano con formule LaTeX (`$...$` / `$$...$$`);
- `lesson_ids`: UUID delle lezioni autorizzate coinvolte;
- `topics`: 2-4 parole chiave."""


def build_oral_interview_turn_prompt(
    *,
    course_name: str,
    difficulty: str,
    allowed_lessons_context: str,
    excluded_lessons: list[dict[str, Any]],
    course_notation: str,
    weak_signals_text: str,
    reference_items: list[dict[str, Any]],
    adapt_mixed: bool,
    history: list[dict[str, Any]],
    current_user_message: str = "",
    image_entries: list[dict[str, Any]] | None = None,
    user_instructions: str = "",
    exam_profile_text: str = "",
    user_selected_items: bool = False,
    recent_sessions_text: str = "",
) -> str:
    is_opening = len(history) == 0 and not current_user_message.strip()
    notation_block = f"\n### NOTAZIONE UFFICIALE DEL CORSO\n{course_notation.strip()}\n" if course_notation.strip() else ""
    profile_block = f"\n### PROFILO ESAME DEL CORSO\n{exam_profile_text.strip()}\n" if exam_profile_text.strip() else ""
    extra = f"\n### ISTRUZIONI INIZIALI DELLO STUDENTE\n{user_instructions.strip()}\n" if user_instructions.strip() else ""
    recent_block = (
        f"\n### SESSIONI GIÀ GENERATE DI RECENTE (EVITA RIPETIZIONI)\n"
        f"{recent_sessions_text.strip()}\n"
        if (is_opening and recent_sessions_text.strip())
        else ""
    )

    hist_lines = []
    for msg in history[-16:]:
        lbl = "Studente" if msg["role"] == "user" else "Commissione"
        hist_lines.append(f"{lbl}: {msg['content']}")
    hist_block = "\n\n".join(hist_lines) if hist_lines else "(Inizio del colloquio orale)"

    img_block = ""
    if image_entries:
        lines = [
            "",
            "### FOTO DEL FOGLIO / SCHEMA MOSTRATO DALLO STUDENTE IN QUESTO TURNO (leggi con `read_file`)",
        ]
        for item in image_entries:
            lines.append(f"- imageIndex {item['imageIndex']} ({item.get('sourceName', '')}): {item['path']}")
        img_block = "\n".join(lines)

    turn_instruction = (
        "Apri il colloquio orale salutando brevemente lo studente e ponendo la **prima domanda d'esame** (chiara, ben delimitata, ispirata agli esempi d'orale del corso e ai punti critici nel perimetro)."
        if is_opening
        else (
            "Valuta con precisione e in modo sintetico (2-4 righe) l'ultima risposta dello studente "
            "(evidenziando se mancano ipotesi, passaggi, segni o significato fisico, senza regalare subito tutta la risposta se è incompleta), "
            "poi prosegui il colloquio ponendo **una sola** contro-domanda di approfondimento oppure passando a una nuova domanda d'esame dentro il perimetro."
        )
    )

    adapt_rule = (
        "Adatta eventuali esempi d'esame misti restando al 100% dentro le lezioni autorizzate."
        if adapt_mixed
        else "Non toccare mai le lezioni escluse."
    )

    use_compact_refs = (not user_selected_items) and bool(exam_profile_text.strip())
    ref_block = _format_reference_items(
        reference_items,
        max_chars=7000 if use_compact_refs else 12000,
        max_items=4 if not user_selected_items else None,
        compact_partial_solutions=not user_selected_items,
    )

    return f"""Sei il professore universitario di Ingegneria Spaziale durante un colloquio d'esame ORALE del corso "{course_name}".

### LEZIONI ESCLUSE (NON CHIEDERE MAI)
{_format_excluded_lessons(excluded_lessons)}
{notation_block}{profile_block}
### LEZIONI AUTORIZZATE
{allowed_lessons_context[:26000]}

### PUNTI CRITICI DELLO STUDENTE
{weak_signals_text}

### ESEMPI DI DOMANDE D'ORALE DEL CORSO
{ref_block}
{recent_block}
### REGOLE DEL COLLOQUIO (TURNO CORRENTE)
- Difficoltà target: {difficulty}.
1. Parla in italiano in prima persona come docente in sede d'esame, usando LaTeX (`$...$` e `$$...$$`) per simboli e passaggi.
2. **ISOLAMENTO PERIMETRO RIGOROSO**: puoi interrogare SOLO sulle LEZIONI AUTORIZZATE. **VIETATO** fare domande sulle LEZIONI ESCLUSE. {adapt_rule}
3. {turn_instruction}
4. Mantieni il turno focalizzato (massimo 1 domanda principale o 1-2 brevi sotto-domande collegate per turno).
{extra}
### TRASCRIZIONE FINORA
{hist_block}
{img_block}
### ULTIMA RISPOSTA / INTERVENTO DELLO STUDENTE
{current_user_message.strip() if current_user_message.strip() else "(Avvio colloquio — poni la prima domanda)"}"""


def build_oral_evaluation_prompt(
    *,
    course_name: str,
    allowed_lessons_catalog: list[dict[str, Any]],
    history: list[dict[str, Any]],
    course_notation: str = "",
) -> str:
    transcript = "\n\n".join(
        f"{'Studente' if m['role'] == 'user' else 'Commissione'}: {m['content']}"
        for m in history
    )
    notation_block = f"\n### NOTAZIONE DEL CORSO\n{course_notation.strip()}\n" if course_notation.strip() else ""
    return f"""Sei il professore universitario del corso "{course_name}". Il colloquio orale simulato è concluso.
Valuta in modo obiettivo, costruttivo e rigoroso l'intera prestazione dello studente in trentesimi (0..30).
{notation_block}
### CATALOGO LEZIONI PER MAPPATURA LACUNE (usa solo questi `id` in `gaps[].lesson_id`)
{_format_lessons_catalog(allowed_lessons_catalog)}

### TRASCRIZIONE COMPLETA DEL COLLOQUIO
{transcript[:48000]}

### REGOLE DI VALUTAZIONE
- Restituisci JSON conforme allo schema:
  - `score_30`: voto intero da 0 a 30;
  - `verdict`: es. `"Promosso con merito"`, `"Sufficiente"`, `"Da consolidare"`, `"Insufficiente"`;
  - `summary`: sintesi chiara dell'andamento del colloquio;
  - `strengths`: elenco dei punti di forza dimostrati;
  - `gaps`: elenco delle lacune/imprecisioni emerse con `topic`, `detail` e `lesson_id` dal catalogo sopra;
  - `study_plan_md`: piano d'azione mirato in Markdown + LaTeX su cosa ripassare prima dell'appello."""


def build_exam_profile_prompt(
    *,
    course_name: str,
    materials_count: int,
    items_count: int,
    all_exams_digest: str,
    lessons_catalog: list[dict[str, Any]],
    course_notation: str = "",
    known_durations: list[int] | None = None,
) -> str:
    notation_block = f"\n### NOTAZIONE UFFICIALE DEL CORSO\n{course_notation.strip()[:5000]}\n" if course_notation.strip() else ""
    dur_note = (
        f"Durate esplicite rilevate nei materiali caricati: {', '.join(f'{d} min' for d in known_durations)}."
        if known_durations
        else "Nessuna durata esplicita inserita finora: stima se deducibile dal carico delle tracce, altrimenti `0`."
    )
    return f"""Sei un docente universitario esperto di analisi delle prove d'esame per il corso "{course_name}".
Hai a disposizione **{materials_count} appelli/materiali** e **{items_count} esercizi/domande estratte**.
Il tuo compito è costruire un **Profilo Esame strutturato** che sintetizzi cosa viene richiesto tipicamente, con che frequenza, con che durata e quali sono le trappole ricorrenti del docente.
{dur_note}
{notation_block}
### CATALOGO COMPLETO DELLE LEZIONI DEL CORSO (usa SOLO questi UUID in `lesson_ids`)
{_format_lessons_catalog(lessons_catalog)}

### RACCOLTA DI TUTTI GLI APPELLI ED ESERCIZI CARICATI
{all_exams_digest}

### REGOLE DI ANALISI
1. Identifica tutti gli **archetipi ricorrenti** (`recurring_archetypes`: es. "Verifica di trave iperstatica con PLV", "Autovalori del tensore di deformazione", "Domanda su ipotesi di Kirchhoff"). Indica frequenza (`molto_alta` / `alta` / `media` / `bassa`), tipo (`scritto`/`orale`/`misto`), punteggio e minuti tipici, lezioni coinvolte e trabocchetti frequenti.
2. Stima i **pesi degli argomenti** (`topic_weights`) come percentuale approssimativa sul totale d'esame (`weight_pct` 0..100).
3. Riporta in `typical_duration_minutes` la durata tipica in minuti della prova scritta (`0` se non determinabile) e in `typical_exercise_count` il numero medio di esercizi in un appello scritto (intero >= 1).
4. In `professor_style_traps` evidenzia abitudini tipiche del docente (cambi di unità, segni convenzionali, ipotesi implicite, trabocchetti ricorrenti).
5. Scrivi tutto in italiano con formule LaTeX (`$...$` / `$$...$$`) **anche dentro tutte le stringhe di array** (`common_pitfalls`, `professor_style_traps`) e nei campi `name` / `notes` se contengono simboli matematici (es. `$\\sigma_{{eq}}$`, `$I_1 + I_2 = I_x + I_y$`).
6. **Leggibilità e sintesi:** usa titoli `name` brevi (max ~8 parole), evita intestazioni Markdown `##`/`###` dentro `summary_md` e `typical_structure_md` (usa grassetti, tabelle o elenchi puntati brevi) e inizia ogni voce di `professor_style_traps` con un **prefisso sintetico in grassetto** seguito da 1 frase chiara senza ripetizioni."""


def build_exam_playbook_prompt(
    *,
    course_name: str,
    allowed_lessons_context: str,
    excluded_lessons: list[dict[str, Any]],
    course_notation: str,
    exam_profile_text: str,
    weak_signals_text: str,
    target_duration_minutes: int | None = None,
    strategy_prefs: list[str] | None = None,
    custom_notes: str = "",
) -> str:
    notation_block = f"\n### NOTAZIONE UFFICIALE DEL CORSO\n{course_notation.strip()}\n" if course_notation.strip() else ""
    dur_line = (
        f"Durata disponibile dello scritto: **{target_duration_minutes} minuti** (includi un budget minuti realistico e un piccolo margine finale di verifica se la prova dura >= 60 min)."
        if target_duration_minutes and target_duration_minutes > 0
        else "Durata non specificata: usa una distribuzione percentuale/indicativa realistica dei minuti."
    )
    constraints = format_strategy_constraints(strategy_prefs, custom_notes)
    constraints_block = constraints if constraints else "- Approccio bilanciato tra correttezza dei calcoli, chiarezza e velocità."

    return f"""Sei un coach d'esame universitario di altissimo livello per il corso "{course_name}".
Devi progettare il **Playbook strategico ottimale** per affrontare la prova scritta rispettando **RIGOROSAMENTE** il perimetro delle lezioni studiate e i vincoli operativi dello studente.

### VINCOLO DI TEMPO
{dur_line}

### OBIETTIVI E SPECIFICHE OPERATIVE DELLO STUDENTE
{constraints_block}

### REGOLA INDEROGABILE SUL PERIMETRO DI STUDIO
- Puoi consigliare **ESCLUSIVAMENTE** teoremi, metodi, formule e scorciatoie presenti nelle **LEZIONI AUTORIZZATE**.
- **VIETATO** suggerire tecniche appartenenti alle **LEZIONI ESCLUSE**.
- Se un archetipo tipico del profilo d'esame richiede lezioni non ancora studiate, **NON** spiegare metodi futuri: segnalalo chiaramente in `out_of_scope_warnings`.

### LEZIONI ESCLUSE (DIVIETO ASSOLUTO)
{_format_excluded_lessons(excluded_lessons)}
{notation_block}
### PROFILO ESAME DEL CORSO
{exam_profile_text or "(Nessun profilo esame salvato ancora: basa la strategia sulle lezioni autorizzate.)"}

### LEZIONI AUTORIZZATE (UNICO PERIMETRO AMMESSO)
{allowed_lessons_context}

### PUNTI CRITICI E ERRORI PASSATI DELLO STUDENTE
{weak_signals_text}

### FORMATO OUTPUT (JSON)
- `title`: titolo chiaro del Playbook (es. "Playbook Strategico Scritto — 90 min");
- `overview_md`: sintesi esecutiva della strategia generale in base a durata e specifiche richieste;
- `attack_order`: sequenza consigliata di svolgimento degli archetipi/tipologie con minuti assegnati e motivazione (`step`, `target_archetype`, `recommended_minutes`, `why_md`);
- `archetype_strategies`: per ciascun archetipo affrontabile con le lezioni studiate, indica il metodo migliore (`recommended_method`), perché rispetta i vincoli dello studente (`why_best_for_constraints_md`), i passaggi operativi (`step_by_step_plan_md`), le scorciatoie/verifiche rapide (`shortcuts_and_checks`) e gli errori da evitare (`avoid_mistakes`);
- `anti_error_checklist`: checklist concreta di controllo rapido (es. ultimi 5-10 min o fine esercizio); ogni voce inizia con **prefisso in grassetto** + 1 frase asciutta;
- `out_of_scope_warnings`: elenco degli archetipi frequenti che oggi richiedono ancora lezioni escluse (vuoto `[]` se tutto il profilo è già coperto).

### REGOLE DI LEGGIBILITÀ E FORMULAZIONE (OBBLIGATORIE)
- Racchiudi **SEMPRE** ogni simbolo, pedice o formula in `$...$` (o `$$...$$`), **anche** dentro `title`, `target_archetype`, `archetype_name`, `recommended_method`, `shortcuts_and_checks`, `avoid_mistakes`, `anti_error_checklist` e `out_of_scope_warnings` (es. mai scrivere `I_1 + I_2` o `sigma_{{33}}` senza `$`).
- Mantieni `archetype_name` e `target_archetype` brevi (max ~8 parole) e `recommended_method` sintetico (max ~15 parole): non inserire interi paragrafi nei titoli.
- Dentro `overview_md`, `why_best_for_constraints_md` e `step_by_step_plan_md` **non** usare heading `##` o `###`; preferisci elenchi numerati concisi, grassetti e frasi brevi da 1–2 righe.
- Evita di ripetere la stessa trappola identica in più sezioni: scrivila in modo incisivo nel punto più utile."""


def build_exercise_strategy_prompt(
    *,
    course_name: str,
    exercise_title: str,
    exercise_statement_md: str,
    exercise_points: str,
    exercise_solution_md: str,
    allowed_lessons_context: str,
    excluded_lessons: list[dict[str, Any]],
    course_notation: str,
    exam_profile_text: str,
    target_minutes: int | None = None,
    strategy_prefs: list[str] | None = None,
    custom_notes: str = "",
) -> str:
    notation_block = f"\n### NOTAZIONE UFFICIALE DEL CORSO\n{course_notation.strip()}\n" if course_notation.strip() else ""
    profile_block = f"\n### PROFILO ESAME DEL CORSO\n{exam_profile_text.strip()}\n" if exam_profile_text.strip() else ""
    sol_block = (
        f"\n### SOLUZIONE DI RIFERIMENTO (SOLO PER VERIFICARE CORRETTEZZA — non riscriverla integralmente se non serve)\n{exercise_solution_md.strip()[:4500]}\n"
        if (exercise_solution_md or "").strip()
        else ""
    )
    time_line = (
        f"Tempo target per questo esercizio: **{target_minutes} minuti**."
        if target_minutes and target_minutes > 0
        else "Tempo non vincolato esplicitamente: stima in `estimated_minutes` un tempo realistico da esame."
    )
    constraints = format_strategy_constraints(strategy_prefs, custom_notes)
    constraints_block = constraints if constraints else "- Minimizza gli errori mantenendo un ritmo pulito ed efficace."

    return f"""Sei un coach d'esame universitario per il corso "{course_name}".
Lo studente vuole la **migliore strategia di risoluzione** per questo specifico esercizio d'esame, **attenendosi rigorosamente alle sole lezioni studiate** e rispettando le sue specifiche operative.

### SPECIFICHE OPERATIVE E TEMPO
{time_line}
{constraints_block}

### REGOLA INDEROGABILE SUL PERIMETRO
- Consiglia **SOLO** metodi, teoremi e scorciatoie coperti nelle **LEZIONI AUTORIZZATE**.
- **VIETATO** proporre tecniche delle **LEZIONI ESCLUSE**.
- Se l'esercizio richiede concetti appartenenti a lezioni escluse, valorizza `out_of_scope_warning` spiegando quali parti sono già risolvibili e cosa appartiene al programma non ancora studiato (altrimenti lascia `""`).

### LEZIONI ESCLUSE (DIVIETO ASSOLUTO)
{_format_excluded_lessons(excluded_lessons)}
{notation_block}{profile_block}
### LEZIONI AUTORIZZATE (UNICO PERIMETRO AMMESSO)
{allowed_lessons_context[:30000]}

### ESERCIZIO DA ANALIZZARE ({exercise_points or 'punteggio standard'})
**{exercise_title}**
{exercise_statement_md}
{sol_block}
### FORMATO OUTPUT (JSON)
- `recommended_method`: nome chiaro e conciso del metodo consigliato (tratto dalle lezioni autorizzate);
- `estimated_minutes`: tempo stimato realistico intero;
- `why_best_md`: spiegazione sintetica del perché questo metodo è superiore per i vincoli richiesti (es. meno calcoli, meno errori di segno, più rapido);
- `alternative_methods_md`: confronto rapido con le alternative viste a lezione e perché scartarle (o quando preferirle);
- `step_by_step_strategy_md`: piano tattico step-by-step prima di lanciarsi nei conti (Markdown + LaTeX, con decisioni chiave e punti di arresto/verifica);
- `anti_error_checks`: lista di controlli concreti specifici per questo esercizio (unità, segni, invarianti, condizioni al contorno, casi limite);
- `time_allocation`: suddivisione del tempo per fasi (`phase`, `minutes`, `focus`);
- `out_of_scope_warning`: avviso sintetico se l'esercizio tocca lezioni escluse, altrimenti `""`.

Racchiudi **SEMPRE** ogni simbolo o formula in `$...$` anche dentro `recommended_method`, `anti_error_checks`, `phase` e `focus`, e mantieni i testi scannabili (voci brevi con **prefisso in grassetto**, niente heading `##`/`###` dentro i campi `*_md`)."""


EXAM_CHEATSHEET_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "title": {"type": "string"},
        "sections": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "id": {"type": "string"},
                    "title": {"type": "string"},
                    "rows": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "label": {"type": "string"},
                                "formula_md": {"type": "string"},
                                "note_md": {"type": "string"},
                                "warning_highlight": {"type": "boolean"},
                            },
                            "required": ["label", "formula_md", "note_md", "warning_highlight"],
                        },
                    },
                    "formulas_md": {"type": "string"},
                    "rule_md": {"type": "string"},
                    "svg_diagram": {"type": "string"},
                    "svg_caption": {"type": "string"},
                    "lesson_ids": {"type": "array", "items": {"type": "string"}},
                },
                "required": [
                    "id",
                    "title",
                    "rows",
                    "formulas_md",
                    "rule_md",
                    "svg_diagram",
                    "svg_caption",
                    "lesson_ids",
                ],
            },
        },
        "margin_notes": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "id": {"type": "string"},
                    "section_id": {"type": "string"},
                    "kind": {"type": "string", "enum": ["note", "warning", "unit", "sign"]},
                    "title": {"type": "string"},
                    "body_md": {"type": "string"},
                    "source": {"type": "string", "enum": ["barebones", "manual", "error", "doubt"]},
                    "source_label": {"type": "string"},
                },
                "required": ["id", "section_id", "kind", "title", "body_md", "source", "source_label"],
            },
        },
    },
    "required": ["title", "sections", "margin_notes"],
}


EXAM_CHEATSHEET_SUGGESTIONS_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "suggestions": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "section_id": {"type": "string"},
                    "kind": {"type": "string", "enum": ["warning", "note", "unit", "sign"]},
                    "title": {"type": "string"},
                    "body_md": {"type": "string"},
                    "source": {"type": "string", "enum": ["error", "doubt"]},
                    "source_label": {"type": "string"},
                    "reason": {"type": "string"},
                },
                "required": ["section_id", "kind", "title", "body_md", "source", "source_label", "reason"],
            },
        }
    },
    "required": ["suggestions"],
}


def build_exam_cheatsheet_prompt(
    *,
    course_name: str,
    lessons_digest: str,
    allowed_lesson_catalog: str,
    excluded_lesson_titles: list[str],
    course_notation: str = "",
    exam_profile_text: str = "",
    duration_minutes: int | None = None,
    strategy_prefs: list[str] | None = None,
    custom_notes: str = "",
    full_course: bool = False,
) -> str:
    notation_block = (
        f"\n### NOTAZIONE UFFICIALE DEL CORSO\n{course_notation.strip()}\n"
        if course_notation.strip()
        else ""
    )
    profile_block = (
        f"\n### PROFILO ESAME DEL CORSO\n{exam_profile_text.strip()}\n"
        if exam_profile_text.strip()
        else ""
    )
    constraints = format_strategy_constraints(strategy_prefs, custom_notes)
    constraints_block = (
        f"\n### VINCOLI OPERATIVI\n{constraints}\n" if constraints else ""
    )
    dur_line = (
        f"Durata tipica della prova scritta: **{duration_minutes} minuti**."
        if duration_minutes and duration_minutes > 0
        else ""
    )

    if full_course:
        scope_block = f"""### COPERTURA COMPLETA DEL CORSO (INCLUSE LEZIONI NON ANCORA FATTE)
- Questa Cheatsheet deve coprire **l'intero programma del corso**, includendo sia le lezioni già completate sia quelle non ancora studiate (`da_fare` / `in_corso`), senza omettere moduli di fine corso.
- Se alcune lezioni non ancora fatte non hanno ancora appunti redatti, inserisci le formule canoniche d'esame coerenti con la notazione ufficiale e il profilo appelli del corso.
{dur_line}
{constraints_block}"""
        sections_rule = (
            "- Organizza il foglio in **6–12 sezioni** (o tutte le macro-sezioni operative necessarie per coprire l'intero programma d'esame senza omissioni), ordinate logicamente dai fondamenti fino ai moduli avanzati/finali."
        )
        catalog_heading = "### CATALOGO COMPLETO LEZIONI DEL CORSO (usa solo questi ID in `lesson_ids`)"
        content_heading = "### CONTENUTO DELLE LEZIONI DEL CORSO"
    else:
        excluded_text = (
            "\n".join(f"- {t}" for t in excluded_lesson_titles)
            if excluded_lesson_titles
            else "- (Nessuna lezione esclusa.)"
        )
        scope_block = f"""### ISOLAMENTO CRONOLOGICO INDEROGABILE
- Includi **ESCLUSIVAMENTE** formule, teoremi e metodi presenti nelle **LEZIONI AUTORIZZATE**.
- **VIETATO** citare o anticipare argomenti delle **LEZIONI ESCLUSE**.
{dur_line}
{constraints_block}
### LEZIONI ESCLUSE (DIVIETO ASSOLUTO)
{excluded_text}"""
        sections_rule = (
            "- Organizza il foglio in **3–6 sezioni** ordinate logicamente (dai concetti base alle verifiche finali)."
        )
        catalog_heading = "### CATALOGO LEZIONI AUTORIZZATE (usa solo questi ID in `lesson_ids`)"
        content_heading = "### CONTENUTO DELLE LEZIONI AUTORIZZATE"

    return f"""Sei un assistente universitario esperto di formulari operativi essenziali per il corso "{course_name}".
Devi creare una **Cheatsheet BAREBONES** (foglio A4 stampabile) da tenere accanto mentre lo studente svolge prove d'esame a casa.

### FILOSOFIA OBBLIGATORIA: ZERO PROSA, SOLO RIFERIMENTO OPERATIVO
- Lo studente partirà da questo scheletro **barebones** e aggiungerà in seguito i propri appunti/ATTENZIONE solo se incontrerà difficoltà negli esercizi.
- **VIETATO** scrivere paragrafi discorsivi, introduzioni, spiegazioni teoriche lunghe o frasi motivazionali.
- Ogni sezione deve contenere **solo**:
  1. Tabelle operative compatte (`rows`: `label` | `formula_md` in LaTeX `$...$` | `note_md` di max ~8 parole);
  2. Oppure formule essenziali compatte in `formulas_md` (con moltiplicatori di conversione unità es. `(10^2)` o `(10^3)` quando rilevanti);
  3. Eventuale regola secca in 1 riga in `rule_md` (es. usando `\\Leftrightarrow` o `\\Rightarrow`);
  4. Eventuale **schema SVG minimalista** in `svg_diagram` **solo** se chiarisce davvero una convenzione di segno, un profilo di tensione, un diagramma o una geometria (XML valido con `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 260 110">...</svg>`, sfondo trasparente o `#fcfaf6`, tratti scuri puliti `#1e2024`, accenti `#1d4ed8` / `#047857` / `#b45309`, nessun `<script>` o attributi `on*`). Se non serve uno schema, lascia `svg_diagram: ""` e `svg_caption: ""`.
- `margin_notes`: inserisci **POCHISSIME** note essenziali barebones (`0`–`3` al massimo in tutto il foglio, `source: "barebones"`), solo per convenzioni di segno o fattori di conversione fondamentali senza cui le formule sarebbero ambigue.
- Racchiudi **SEMPRE** ogni simbolo o formula matematica in `$...$` (o `$$...$$`).

{scope_block}
{notation_block}{profile_block}
{catalog_heading}
{allowed_lesson_catalog}

{content_heading}
{lessons_digest[:58000]}

### STRUTTURA ATTESA (JSON)
{sections_rule}
- Assegna a ogni sezione un `id` slug univoco breve (es. `iperstatica`, `torsione`, `cds`).
- `source_label` per le rare note barebones deve essere `"Essenziale"`."""


def build_exam_cheatsheet_suggestions_prompt(
    *,
    course_name: str,
    cheatsheet_json_str: str,
    struggles_digest: str,
) -> str:
    return f"""Sei un coach d'esame chirurgico per il corso "{course_name}".
Lo studente usa una **Cheatsheet barebones** (stile foglio A4 con note a margine) e vuole arricchirla **SOLO** con micro-aggiunte concrete nate dai suoi veri errori negli esercizi o dubbi recenti.

### CHEATSHEET ATTUALE (usa gli `id` delle sezioni esistenti per `section_id`)
{cheatsheet_json_str[:16000]}

### ERRORI DI ESERCIZI, LACUNE E DUBBI RECENTI
{struggles_digest[:12000]}

### REGOLE DI GENERAZIONE (JSON)
- Proponi da **1 a 5** micro-note chirurgiche ad alto impatto (NON ripetere avvertenze già presenti nella cheatsheet).
- Ogni suggerimento deve essere **ultrabreve** (max 1–2 righe nel `body_md`, stile post-it a margine o warning **`ATTENZIONE!!!`**).
- Tipi ammessi per `kind`:
  - `"warning"`: trappola/errore critico (es. *"A₀ non è l'area della sezione"*);
  - `"unit"`: fattore di conversione unità (es. *"`×10³` per kNm/cm³ → MPa"*);
  - `"sign"`: convenzione di segno o verso di percorrenza (es. *"antiorario $M_t > 0$"*);
  - `"note"`: scorciatoia o controllo rapido.
- Usa sempre `$...$` per simboli e formule matematiche.
- `source`: `"error"` se nasce da un errore d'esame/quiz, `"doubt"` se nasce da un dubbio di lezione.
- `source_label`: etichetta compatta (es. `"Errore Es. #2"`, `"Quiz Lez. 004"`, `"Dubbio Lez. 006"`).
- `reason`: 1 frase sintetica che spiega perché serve questa aggiunta."""
