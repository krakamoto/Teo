#!/home/giacomo/UniAi/Teo/.venv/bin/python
"""Deterministic `agy` CLI shim for E2E tests.

Emulates real `agy` CLI subcommands (`models`, `--help`, `--settings`), flags
(`--output-format`, `--model`, `--add-dir`, `--json-schema`, `-p`, etc.),
invocation logging (`TEO_FAKE_AGY_LOG`), and scenario/cue-driven JSON and
`stream-json` envelopes matching `Teo/app/agy_client.py`.
"""

from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import os
import re
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".gif"}

BUILTIN_MODELS: list[tuple[str, str]] = [
    ("gemini-4-neon-high", "Gemini 4 Neon (High)"),
    ("gemini-4-neon-xhigh", "Gemini 4 Neon (XHigh)"),
    ("gemini-4-neon-medium", "Gemini 4 Neon (Medium)"),
    ("gemini-4-neon-low", "Gemini 4 Neon (Low)"),
    ("gemini-4-carbon-medium", "Gemini 4 Carbon (Medium)"),
    ("gemini-4-carbon-high", "Gemini 4 Carbon (High)"),
    ("gemini-4-carbon-low", "Gemini 4 Carbon (Low)"),
    ("gemini-4-hydrogen-high", "Gemini 4 Hydrogen (High)"),
    ("gemini-4-hydrogen-xhigh", "Gemini 4 Hydrogen (XHigh)"),
    ("gemini-4-hydrogen-medium", "Gemini 4 Hydrogen (Medium)"),
    ("gemini-4-hydrogen-low", "Gemini 4 Hydrogen (Low)"),
    ("gemini-pro-orchestrator-neon", "Orchestrator (Neon)"),
    ("gemini-pro-orchestrator", "Orchestrator (Carbon)"),
    ("gemini-pro-orchestrator-argon", "Orchestrator (Argon)"),
    ("claude-opus-5-5-low", "Claude Opus 5.5 (Low)"),
    ("claude-opus-5-5-medium", "Claude Opus 5.5 (Medium)"),
    ("claude-opus-5-5-high", "Claude Opus 5.5 (High)"),
    ("claude-sonnet-5-5-low", "Claude Sonnet 5.5 (Low)"),
    ("claude-sonnet-5-5-medium", "Claude Sonnet 5.5 (Medium)"),
    ("claude-sonnet-5-5-high", "Claude Sonnet 5.5 (High)"),
]

HELP_TEXT = """Usage of agy:
  --add-dir                       Add a directory to the workspace (repeatable) (default [])
  --agent                         Agent for the current CLI session
  -c                              Short alias for --continue
  --continue                      Continue the most recent conversation
  --conversation                  Resume a previous conversation by ID
  --dangerously-skip-permissions  Auto-approve all tool permission requests without prompting
  --disable-slash-commands        Disable slash command and skill expansion in print mode
  --effort                        Reasoning effort for the current CLI session (low|medium|high|xhigh|max)
  -i                              Short alias for --prompt-interactive
  --input-format                  Input format for print mode (text, stream-json) (default text)
  --json-schema                   Optional JSON schema string or path to a schema file to enforce structured output
  --log-file                      Override CLI log file path
  --mode                          Set the agent execution mode for this session (accept-edits, auto, plan)
  --model                         Model for the current CLI session
  --new-project                   Create a new project for this session
  --output-format                 Output format for print mode (text, json, stream-json) (default text)
  -p                              Short alias for --print
  --print                         Run a single prompt non-interactively and print the response
  --print-timeout                 Optional time limit for print mode; 0 waits until the turn completes (default 0s)
  --project                       Project ID or project name for the current CLI session
  --prompt                        Alias for --print
  --prompt-interactive            Run an initial prompt interactively and continue the session
  -r                              Short alias for --conversation
  --resume                        Alias for --conversation
  --sandbox                       Run in sandboxed mode
  --settings                      Settings for this session only, never saved: a JSON object of settings.json keys, inline or as a file path

Subcommands:
  models                          List available models
  help                            Help about any command
"""


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="agy", add_help=False)
    parser.add_argument("-h", "--help", action="store_true", dest="help_flag")
    parser.add_argument("--output-format", default="text", dest="output_format")
    parser.add_argument("--model", default="gemini-4-carbon-medium", dest="model")
    parser.add_argument("--add-dir", action="append", default=[], dest="add_dirs")
    parser.add_argument("--json-schema", default=None, dest="json_schema")
    parser.add_argument("--disable-slash-commands", action="store_true", dest="disable_slash_commands")
    parser.add_argument("--print-timeout", default="0s", dest="print_timeout")
    parser.add_argument("-p", "--print", "--prompt", default=None, dest="prompt")
    parser.add_argument("--effort", default=None, dest="effort")
    parser.add_argument("--mode", default=None, dest="mode")
    parser.add_argument("--agent", default=None, dest="agent")
    parser.add_argument("--project", default=None, dest="project")
    parser.add_argument("--conversation", "-r", "--resume", default=None, dest="conversation")
    parser.add_argument("--input-format", default="text", dest="input_format")
    parser.add_argument("--log-file", default=None, dest="log_file")
    parser.add_argument("-c", "--continue", action="store_true", dest="continue_flag")
    parser.add_argument("--dangerously-skip-permissions", action="store_true", dest="skip_perms")
    parser.add_argument("--sandbox", action="store_true", dest="sandbox")
    parser.add_argument("--new-project", action="store_true", dest="new_project")
    parser.add_argument("--settings", default=None, dest="settings")
    return parser


def _load_schema(raw_schema: str | None) -> dict[str, Any] | None:
    if not raw_schema:
        return None
    text = raw_schema.strip()
    if not text:
        return None
    p = Path(text)
    if not text.startswith("{") and p.is_file():
        try:
            text = p.read_text(encoding="utf-8")
        except OSError:
            return None
    try:
        parsed = json.loads(text)
        return parsed if isinstance(parsed, dict) else None
    except json.JSONDecodeError:
        return None


def _collect_add_dir_files(add_dirs: list[str]) -> list[str]:
    files: list[str] = []
    for d in add_dirs:
        dp = Path(d)
        if not dp.is_dir():
            continue
        for child in sorted(dp.iterdir(), key=lambda x: x.name):
            if child.is_file() and child.suffix.lower() in IMAGE_EXTS:
                files.append(child.name)
    return files


def _load_scenario() -> tuple[str, dict[str, Any]]:
    raw = ""
    scen_file = os.environ.get("TEO_FAKE_AGY_SCENARIO_FILE", "").strip()
    if scen_file:
        p = Path(scen_file)
        if p.is_file():
            raw = p.read_text(encoding="utf-8").strip()
    if not raw:
        raw = os.environ.get("TEO_FAKE_AGY_SCENARIO", "default").strip()
    if not raw:
        return "default", {}
    if raw.startswith("{"):
        try:
            obj = json.loads(raw)
            if isinstance(obj, dict):
                return str(obj.get("scenario") or "default"), obj
        except json.JSONDecodeError:
            pass
    return raw, {}


def _log_invocation(
    argv: list[str],
    subcommand: str | None,
    args: argparse.Namespace,
    add_dir_files: list[str],
    schema: dict[str, Any] | None,
    prompt: str,
    scenario: str,
) -> None:
    log_path = os.environ.get("TEO_FAKE_AGY_LOG", "").strip()
    if not log_path:
        return
    p = Path(log_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    record = {
        "ts": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "argv": argv,
        "subcommand": subcommand,
        "model": args.model,
        "output_format": args.output_format,
        "add_dirs": list(args.add_dirs),
        "add_dir_files": add_dir_files,
        "has_json_schema": schema is not None,
        "schema_required": list(schema.get("required") or []) if isinstance(schema, dict) else [],
        "prompt_len": len(prompt),
        "prompt_sha256": hashlib.sha256(prompt.encode("utf-8")).hexdigest(),
        "prompt_excerpt": prompt[:800],
        "scenario": scenario,
    }
    line = json.dumps(record, ensure_ascii=False) + "\n"
    with open(p, "a", encoding="utf-8") as fh:
        fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
        try:
            fh.write(line)
            fh.flush()
        finally:
            fcntl.flock(fh.fileno(), fcntl.LOCK_UN)


def _extract_notation_symbols(prompt: str) -> list[str]:
    symbols: list[str] = []
    for m in re.finditer(r"`([^`\n]{1,40})`", prompt):
        sym = m.group(1).strip()
        if any(ch in sym for ch in ("\\", "_", "^", "{", "}", "=")) and sym not in symbols:
            symbols.append(sym)
    for m in re.finditer(r"\$([^$\n]{1,40})\$", prompt):
        sym = m.group(1).strip()
        if sym and sym not in symbols:
            symbols.append(sym)
    return symbols[:6]


def _extract_existing_titles(prompt: str) -> list[str]:
    titles: list[str] = []
    for m in re.finditer(r"\[\[([^\]|#\n]+)(?:\|[^\]]+)?\]\]", prompt):
        t = m.group(1).strip()
        if t and t not in titles:
            titles.append(t)
    # Also look for bulleted existing note titles in prompt sections
    m_sec = re.search(r"Note già presenti[^\n]*\n((?:\s*[-*].*\n?)+)", prompt, re.IGNORECASE)
    if m_sec:
        for line in m_sec.group(1).splitlines():
            clean = re.sub(r"^\s*[-*]\s*", "", line).strip().strip("`\"'")
            if clean and clean not in titles:
                titles.append(clean)
    return titles[:5]


def _make_note(
    title: str,
    markdown_body: str,
    summary: str = "Sintesi della lezione acquisita.",
    figures: list[dict[str, Any]] | None = None,
    links: list[dict[str, Any]] | None = None,
    confidence: float = 0.92,
    warnings: list[str] | None = None,
    tags: list[str] | None = None,
) -> dict[str, Any]:
    return {
        "title": title,
        "tags": tags or ["appunti", "universita"],
        "aliases": [title],
        "summary": summary,
        "extractedText": "Testo estratto dagli appunti universitari.",
        "keyConcepts": ["Conservazione", "Equazione fondamentale"],
        "conceptRelations": [{"from": "Stato iniziale", "to": "Stato finale", "label": "evolve secondo"}],
        "figures": figures or [],
        "markdown": markdown_body,
        "links": links or [],
        "confidence": confidence,
        "warnings": warnings or [],
    }


def _build_vision_payload(
    prompt: str,
    add_dir_files: list[str],
    scenario: str,
    scenario_cfg: dict[str, Any],
) -> dict[str, Any]:
    n_images = len(add_dir_files)
    analyzed = list(range(n_images)) if n_images > 0 else []
    symbols = _extract_notation_symbols(prompt)
    sym_expr = symbols[0] if symbols else r"\underline{r}"
    sym_extra = symbols[1] if len(symbols) > 1 else r"\mathcal{E}"
    existing_titles = _extract_existing_titles(prompt)
    existing_link = f"[[{existing_titles[0]}]]" if existing_titles else "[[001 Introduzione]]"

    warnings: list[str] = []
    confidence = 0.93

    # Handle omit_image_once:<marker_path>
    if scenario.startswith("omit_image_once:"):
        marker_path = Path(scenario.split(":", 1)[1].strip())
        if not marker_path.exists():
            marker_path.parent.mkdir(parents=True, exist_ok=True)
            marker_path.write_text("seen\n", encoding="utf-8")
            analyzed = []
        else:
            analyzed = list(range(n_images))

    # Multi-note splits
    note_count = 1
    if scenario in ("multi_note_split", "split_3"):
        note_count = 3
    elif scenario == "split_6":
        note_count = 6
    elif scenario == "split_8_clamped":
        note_count = 8
    else:
        m_cnt = re.search(r"\[CUE:NOTE_COUNT=(\d+)\]", prompt)
        if m_cnt:
            note_count = max(1, int(m_cnt.group(1)))
        elif "[CUE:MULTI_NOTE]" in prompt:
            note_count = 3

    if note_count > 1:
        topic_names = [
            "Dinamica del punto materiale",
            "Momento angolare e forze centrali",
            "Leggi di Keplero ed orbite",
            "Energia meccanica specifica",
            "Equazione della traiettoria conica",
            "Anomalia eccentrica e tempo di volo",
            "Perturbazioni orbitali del primo ordine",
            "Trasferimenti di Hohmann",
        ]
        notes = []
        for idx in range(note_count):
            title = topic_names[idx] if idx < len(topic_names) else f"Argomento {idx + 1}"
            next_title = topic_names[idx + 1] if idx + 1 < note_count and idx + 1 < len(topic_names) else None
            rel_link = f"\n\nCollegamento successivo: [[{next_title}]]." if next_title else ""
            body = (
                f"# {title}\n\n"
                f"Analisi formale con grandezza fondamentale ${sym_expr}$ e bilancio energetico:\n\n"
                f"$$\n{sym_extra} = \\frac{{v^2}}{{2}} - \\frac{{\\mu}}{{\\|{sym_expr}\\|}}\n$$\n\n"
                f"Riferimento al corso: {existing_link}.{rel_link}\n"
            )
            links = [{"target": next_title, "reason": "Proseguimento naturale", "exists": True}] if next_title else []
            notes.append(_make_note(title=title, markdown_body=body, links=links))
        return {
            "course": "Meccanica Orbitale",
            "subject": "Meccanica Orbitale",
            "subjectPath": "Meccanica Orbitale",
            "date": "2026-12-01",
            "summary": f"Acquisizione suddivisa in {note_count} note atomiche.",
            "confidence": confidence,
            "warnings": warnings,
            "analyzedImageIndexes": analyzed,
            "notes": notes,
        }

    if scenario == "figures_norm_and_px" or "[CUE:FIGURES]" in prompt or "[CUE:BBOX=" in prompt:
        figs = [
            {
                "id": "fig1",
                "sourceImageIndex": 0,
                "bbox": [0.10, 0.25, 0.35, 0.30],
                "caption": "Diagramma vettoriale della forza centrale",
                "kind": "diagramma",
            },
            {
                "id": "fig2",
                "sourceImageIndex": 0,
                "bbox": [550, 200, 350, 240],
                "caption": "Profilo energetico radiale",
                "kind": "grafico",
            },
        ]
        body = (
            "# Analisi grafica delle traiettorie\n\n"
            f"Si considera il vettore posizione ${sym_expr}$ e l'energia specifica ${sym_extra}$.\n\n"
            "{{fig1}}\n\n"
            "Il potenziale efficace determina i punti di inversione:\n\n"
            "{{fig2}}\n\n"
            f"Si veda anche {existing_link}.\n"
        )
        notes = [_make_note(title="Analisi grafica delle traiettorie", markdown_body=body, figures=figs)]
        return {
            "course": "Meccanica Orbitale",
            "subject": "Meccanica Orbitale",
            "subjectPath": "Meccanica Orbitale",
            "date": "2026-12-01",
            "summary": "Nota con due figure estratte (coordinate normalizzate e pixel).",
            "confidence": confidence,
            "warnings": warnings,
            "analyzedImageIndexes": analyzed,
            "notes": notes,
        }

    if scenario == "illegible_warning":
        confidence = 0.45
        warnings = ["Immagine 0 parzialmente illeggibile: contrasto insufficiente nella sezione inferiore."]
        body = (
            "# Appunti parzialmente illeggibili\n\n"
            "> [!warning] Parte illeggibile\n"
            "> Alcuni passaggi algebrici risultano sfocati nella sorgente originale.\n\n"
            "Espressione leggibile: $F = m a$, seguito da [illeggibile].\n"
        )
        notes = [_make_note(title="Appunti parzialmente illeggibili", markdown_body=body, confidence=confidence, warnings=warnings)]
        return {
            "course": "Meccanica Orbitale",
            "subject": "Meccanica Orbitale",
            "subjectPath": "Meccanica Orbitale",
            "date": "2026-12-01",
            "summary": "Trascrizione parziale con segnalazione di tratti illeggibili.",
            "confidence": confidence,
            "warnings": warnings,
            "analyzedImageIndexes": analyzed,
            "notes": notes,
        }

    # Default single note
    body = (
        "# Moto nel campo centrale\n\n"
        f"Sia ${sym_expr}$ il vettore posizione rispetto al fuoco. L'energia meccanica specifica vale:\n\n"
        f"$$\n{sym_extra} = \\frac{{1}}{{2}}\\|\\dot{{{sym_expr}}}\\|^2 - \\frac{{\\mu}}{{\\|{sym_expr}\\|}}\n$$\n\n"
        f"Collegamento alle note esistenti: {existing_link}.\n"
    )
    notes = [
        _make_note(
            title="Moto nel campo centrale",
            markdown_body=body,
            links=[{"target": existing_titles[0], "reason": "Richiamo", "exists": True}] if existing_titles else [],
        )
    ]
    return {
        "course": "Meccanica Orbitale",
        "subject": "Meccanica Orbitale",
        "subjectPath": "Meccanica Orbitale",
        "date": "2026-12-01",
        "summary": "Trascrizione strutturata degli appunti sul moto centrale.",
        "confidence": confidence,
        "warnings": warnings,
        "analyzedImageIndexes": analyzed,
        "notes": notes,
    }


def _build_json_payload(
    prompt: str,
    schema: dict[str, Any] | None,
    add_dir_files: list[str],
    scenario: str,
    scenario_cfg: dict[str, Any],
) -> Any:
    if isinstance(scenario_cfg.get("payload"), (dict, list)):
        return scenario_cfg["payload"]

    props = schema.get("properties", {}) if isinstance(schema, dict) else {}

    # 1. Quiz schema
    if "questions" in props:
        m = re.search(r"Numero esatto di domande:\s*(\d+)", prompt)
        count = int(m.group(1)) if m else 3
        questions = []
        for i in range(max(1, count)):
            questions.append(
                {
                    "question": f"Domanda {i + 1}: Quale grandezza si conserva in un campo centrale?",
                    "options": [
                        "Il momento angolare specifico",
                        "La sola velocità radiale",
                        "L'accelerazione tangenziale",
                        "La massa ridotta variabile",
                    ],
                    "correct_index": 0,
                    "explanation": "Poiché la forza è centrale, il momento delle forze rispetto al polo è nullo.",
                    "topic": "Campi centrali",
                }
            )
        return {"title": "Quiz di verifica", "questions": questions}

    # 2. Syllabus schema
    if "lessons" in props:
        return {
            "lessons": [
                {
                    "number_prefix": "001",
                    "title": "Introduzione al problema dei due corpi",
                    "summary": "Formulazione lagrangiana e riduzione al moto relativo.",
                },
                {
                    "number_prefix": "002",
                    "title": "Leggi di Keplero ed orbite coniche",
                    "summary": "Derivazione dell'equazione polare dell'orbita.",
                },
            ]
        }

    # 3. Fonti OCR or compact markdown schema (must precede `or add_dir_files` Vision fallback)
    if (
        scenario == "fonti_ocr"
        or (("extracted_md" in props or "markdown" in props) and "notes" not in props)
    ):
        symbols = _extract_notation_symbols(prompt)
        sym = symbols[0] if symbols else r"\underline{r}"
        md = (
            "## Trascrizione fonte acquisita\n\n"
            f"Contenuto estratto dalla fonte con simbolo ${sym}$ e formula $E = T + V$.\n"
        )
        out: dict[str, Any] = {}
        for k, spec in props.items():
            if k in ("extracted_md", "markdown", "text", "content_md"):
                out[k] = md
            elif k == "summary":
                out[k] = "Trascrizione OCR della fonte."
            elif k == "warnings":
                out[k] = []
            elif k == "confidence":
                out[k] = 0.9
            elif isinstance(spec, dict) and spec.get("type") == "array":
                out[k] = []
            elif isinstance(spec, dict) and spec.get("type") == "number":
                out[k] = 1.0
            elif isinstance(spec, dict) and spec.get("type") == "integer":
                out[k] = 1
            elif isinstance(spec, dict) and spec.get("type") == "boolean":
                out[k] = True
            else:
                out[k] = "ok"
        if not out:
            out = {"extracted_md": md, "summary": "Trascrizione OCR della fonte."}
        return out

    # 4. Vision capture schema
    if (
        "notes" in props
        or add_dir_files
        or "analyzedImageIndexes" in prompt
        or '"notes"' in prompt
        or scenario in (
            "multi_note_split",
            "split_3",
            "split_6",
            "split_8_clamped",
            "figures_norm_and_px",
            "illegible_warning",
        )
        or scenario.startswith("omit_image_once:")
    ):
        return _build_vision_payload(prompt, add_dir_files, scenario, scenario_cfg)

    # 5. Generic schema fallback
    if props:
        out = {}
        for k, spec in props.items():
            t = spec.get("type") if isinstance(spec, dict) else "string"
            if t == "boolean":
                out[k] = True
            elif t == "integer":
                out[k] = 1
            elif t == "number":
                out[k] = 1.0
            elif t == "array":
                out[k] = []
            elif t == "object":
                out[k] = {}
            else:
                out[k] = "ok"
        return out

    return {"ok": True}


def _build_text_response(prompt: str, scenario: str, scenario_cfg: dict[str, Any]) -> str:
    if isinstance(scenario_cfg.get("text"), str):
        return scenario_cfg["text"]

    symbols = _extract_notation_symbols(prompt)
    sym = symbols[0] if symbols else r"\underline{r}"

    # Echo any custom marker present in prompt (useful to assert extracted_md / _Notazione propagation)
    marker_hits = re.findall(r"MARKER_[A-Z0-9_]+", prompt)
    marker_note = f"\n\nRiferimenti rilevati nelle fonti: {', '.join(marker_hits)}." if marker_hits else ""

    lower = prompt.lower()
    if "nota di notazione ufficiale" in lower:
        return (
            "## Convenzioni tipografiche\n\n"
            f"- Vettori espressi come ${sym}$.\n"
            "- Unità SI coerenti per energia e momento angolare.\n"
        )
    if "chiarimenti e punti critici" in lower:
        return (
            "## Chiarimento sui dubbi evidenziati\n\n"
            f"Considerando la definizione di ${sym}$, la derivazione segue dalla conservazione "
            f"del momento angolare specifico $\\mathbf{{h}} = {sym} \\times \\mathbf{{v}}$.{marker_note}\n"
        )
    if "tutor personale" in lower or "domanda dello studente" in lower:
        return (
            f"Ottima domanda! Partendo dalla grandezza ${sym}$, l'equazione di bilancio energetico "
            f"mostra che $\\mathcal{{E}} = \\frac{{v^2}}{{2}} - \\frac{{\\mu}}{{\\|{sym}\\|}}$ rimane costante "
            f"lungo l'orbita.{marker_note}\n"
        )
    if scenario == "fonti_ocr":
        return (
            "## Trascrizione fonte acquisita\n\n"
            f"Contenuto estratto con successo: grandezza ${sym}$ ed equazione $\\mathcal{{E}} = T + V$.{marker_note}\n"
        )
    return (
        "# Lezione elaborata\n\n"
        f"In questa sezione analizziamo la dinamica mediante il vettore ${sym}$ e l'energia specifica:\n\n"
        f"$$\n\\mathcal{{E}} = \\frac{{1}}{{2}}v^2 - \\frac{{\\mu}}{{\\|{sym}\\|}}\n$$\n"
        f"{marker_note}\n"
    )


def main(argv: list[str] | None = None) -> int:
    raw_argv = list(sys.argv[1:] if argv is None else argv)

    # Detect positional subcommand before flag parsing
    subcommand: str | None = None
    if raw_argv and not raw_argv[0].startswith("-"):
        subcommand = raw_argv[0]

    parser = _build_parser()
    args, _unknown = parser.parse_known_args(raw_argv)

    scenario, scenario_cfg = _load_scenario()

    if args.help_flag or subcommand == "help":
        _log_invocation(raw_argv, subcommand or "help", args, [], None, "", scenario)
        sys.stdout.write(HELP_TEXT)
        sys.stdout.flush()
        return 0

    if subcommand == "models":
        _log_invocation(raw_argv, "models", args, [], None, "", scenario)
        lines = [f"{mid}\t{label}" for mid, label in BUILTIN_MODELS]
        extra = os.environ.get("TEO_FAKE_AGY_EXTRA_MODELS", "").strip()
        if extra:
            for item in extra.splitlines():
                item = item.strip()
                if not item:
                    continue
                if "\t" in item:
                    lines.append(item)
                else:
                    lines.append(f"{item}\t{item}")
        sys.stdout.write("\n".join(lines) + "\n")
        sys.stdout.flush()
        return 0

    # Quota statusLine probe: --settings without -p exits 0 immediately so PTY never hangs
    if args.settings is not None and args.prompt is None:
        _log_invocation(raw_argv, subcommand, args, [], None, "", scenario)
        return 0

    prompt = args.prompt
    if prompt is None and not sys.stdin.isatty():
        prompt = sys.stdin.read()
    prompt = prompt or ""

    schema = _load_schema(args.json_schema)
    add_dir_files = _collect_add_dir_files(args.add_dirs)
    _log_invocation(raw_argv, subcommand, args, add_dir_files, schema, prompt, scenario)

    if scenario == "timeout_hang":
        time.sleep(300)
        return 0

    if scenario == "error_exit":
        sys.stderr.write("Errore simulato agy CLI (exit 2)\n")
        sys.stderr.flush()
        return 2

    if scenario == "invalid_json" and args.output_format == "json":
        sys.stdout.write("non json {{{ \n")
        sys.stdout.flush()
        return 0

    cid = str(uuid.uuid4())
    usage = {
        "input_tokens": 1200 + len(prompt) // 4,
        "output_tokens": 320,
        "thinking_tokens": 0,
        "cache_read_tokens": 0,
        "total_tokens": 1520 + len(prompt) // 4,
    }

    if scenario == "error_result":
        if args.output_format == "stream-json":
            events = [
                {"event": "init", "conversation_id": cid, "init": {"model": args.model, "cwd": os.getcwd(), "tools": [], "permission_mode": "request-review"}},
                {"event": "result", "result": {"conversation_id": cid, "status": "ERROR", "is_error": True, "error": "Errore simulato dal modello", "response": "", "duration_seconds": 0.02, "num_turns": 1, "usage": usage}},
            ]
            for ev in events:
                sys.stdout.write(json.dumps(ev, ensure_ascii=False) + "\n")
            sys.stdout.flush()
            return 1
        err_env = {
            "conversation_id": cid,
            "status": "ERROR",
            "is_error": True,
            "error": "Errore simulato dal modello",
            "response": "",
            "duration_seconds": 0.02,
            "num_turns": 1,
            "usage": usage,
        }
        sys.stdout.write(json.dumps(err_env, ensure_ascii=False) + "\n")
        sys.stdout.flush()
        return 1

    if args.output_format == "json":
        payload = _build_json_payload(prompt, schema, add_dir_files, scenario, scenario_cfg)
        envelope = {
            "conversation_id": cid,
            "status": "SUCCESS",
            "response": json.dumps(payload, ensure_ascii=False) + "\n",
            "duration_seconds": 0.05,
            "num_turns": 1,
            "structured_output": payload,
            "json_schema": schema,
            "usage": usage,
        }
        sys.stdout.write(json.dumps(envelope, ensure_ascii=False) + "\n")
        sys.stdout.flush()
        return 0

    full_text = _build_text_response(prompt, scenario, scenario_cfg)

    if args.output_format == "stream-json":
        mid = max(1, len(full_text) // 2)
        chunks = [full_text[:mid], full_text[mid:]] if full_text[mid:] else [full_text]
        events: list[dict[str, Any]] = [
            {
                "event": "init",
                "conversation_id": cid,
                "init": {
                    "model": args.model,
                    "cwd": os.getcwd(),
                    "tools": [],
                    "permission_mode": "request-review",
                },
            },
            {
                "event": "step_update",
                "step_update": {
                    "conversation_id": cid,
                    "step_index": 0,
                    "state": "DONE",
                    "step_type": "user_input",
                },
            },
        ]
        for idx, chunk in enumerate(chunks, start=1):
            events.append(
                {
                    "event": "step_update",
                    "step_update": {
                        "conversation_id": cid,
                        "step_index": idx,
                        "state": "DONE",
                        "step_type": "agent_response",
                        "text_delta": chunk,
                        "duration_seconds": 0.02,
                        "usage": usage,
                    },
                }
            )
        events.append(
            {
                "event": "result",
                "result": {
                    "conversation_id": cid,
                    "status": "SUCCESS",
                    "response": full_text,
                    "duration_seconds": 0.05,
                    "num_turns": 1,
                    "usage": usage,
                },
            }
        )
        for ev in events:
            sys.stdout.write(json.dumps(ev, ensure_ascii=False) + "\n")
            sys.stdout.flush()
        return 0

    # Default text mode
    sys.stdout.write(full_text)
    sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
