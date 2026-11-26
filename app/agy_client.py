import asyncio
import json
import re
import shutil
import time
from pathlib import Path
from typing import Any, AsyncIterator

from .config import BASE_DIR
from .usage import record_usage

FALLBACK_MODELS = [
    {"id": "gemini-4-neon-medium", "label": "Gemini 4 Neon (Medium)"},
    {"id": "gemini-4-neon-high", "label": "Gemini 4 Neon (High)"},
    {"id": "gemini-4-hydrogen-medium", "label": "Gemini 4 Hydrogen (Medium)"},
    {"id": "gemini-4-hydrogen-high", "label": "Gemini 4 Hydrogen (High)"},
    {"id": "gemini-3.8-flash-medium", "label": "Gemini 3.8 Flash (Medium)"},
    {"id": "gemini-3.8-flash-low", "label": "Gemini 3.8 Flash (Low)"},
    {"id": "claude-sonnet-5-5-medium", "label": "Claude Sonnet 5.5 (Medium)"},
]

_MODELS_CACHE: dict[str, Any] = {"ts": 0.0, "models": []}


def _schedule_quota_refresh() -> None:
    try:
        from .quota import schedule_refresh

        schedule_refresh()
    except Exception:
        pass


def get_agy_bin() -> str:
    found = shutil.which("agy")
    if found:
        return found
    candidates = [
        Path.home() / ".gemini" / "bin" / "agy",
        Path.home() / ".local" / "bin" / "agy",
        Path.home() / ".gemini" / "antigravity" / "bin" / "agy",
    ]
    for path in candidates:
        if path.is_file() and path.stat().st_mode & 0o111:
            return str(path)
    return str(candidates[0])


def truncate_prompt_bytes(prompt: str, max_bytes: int = 112000) -> str:
    """Keep CLI prompt argument safely below Linux MAX_ARG_STRLEN (128 KiB)."""
    encoded = prompt.encode("utf-8")
    if len(encoded) <= max_bytes:
        return prompt
    clipped = encoded[:max_bytes].decode("utf-8", errors="ignore")
    return clipped + "\n\n[Nota: alcune parti delle fonti sono state troncate per il limite di lunghezza del comando.]"


async def list_models(force: bool = False) -> list[dict[str, str]]:
    """Return available Antigravity CLI models, cached for 10 minutes."""
    now = time.time()
    if not force and _MODELS_CACHE["models"] and (now - _MODELS_CACHE["ts"] < 600):
        return _MODELS_CACHE["models"]

    try:
        proc = await asyncio.create_subprocess_exec(
            get_agy_bin(),
            "models",
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=20.0)
        lines = stdout.decode("utf-8", errors="replace").splitlines()
        parsed: list[dict[str, str]] = []
        for line in lines:
            if "\t" not in line:
                continue
            model_id, label = line.split("\t", 1)
            model_id = model_id.strip()
            label = label.strip()
            if model_id and label:
                parsed.append({"id": model_id, "label": label})
        if parsed:
            _MODELS_CACHE["ts"] = now
            _MODELS_CACHE["models"] = parsed
            return parsed
    except Exception:
        pass

    return FALLBACK_MODELS


async def stream_prompt(
    prompt: str,
    model: str,
    cwd: str | None = None,
    purpose: str = "",
) -> AsyncIterator[dict[str, Any]]:
    """Stream text deltas and final metadata from `agy --output-format stream-json`."""
    cwd = cwd or str(BASE_DIR)
    safe_prompt = truncate_prompt_bytes(prompt)
    cmd = [
        get_agy_bin(),
        "--output-format",
        "stream-json",
        "--model",
        model,
        "--disable-slash-commands",
        "-p",
        safe_prompt,
    ]

    proc = await asyncio.create_subprocess_exec(
        *cmd,
        cwd=cwd,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        limit=16 * 1024 * 1024,
    )

    full_chunks: list[str] = []
    final_usage: dict[str, Any] = {}
    final_response = ""
    duration_seconds = 0.0
    got_result = False

    assert proc.stdout is not None
    try:
        async for raw_line in proc.stdout:
            line = raw_line.decode("utf-8", errors="replace").strip()
            if not line:
                continue
            try:
                event = json.loads(line)
            except json.JSONDecodeError:
                continue

            ev_type = event.get("event")
            if ev_type == "init":
                yield {"type": "init", "conversation_id": event.get("conversation_id", "")}
            elif ev_type == "step_update":
                su = event.get("step_update") or {}
                if su.get("step_type") == "agent_response":
                    delta = su.get("text_delta") or ""
                    if delta:
                        full_chunks.append(delta)
                        yield {"type": "delta", "text": delta}
                    if su.get("usage"):
                        final_usage = su["usage"]
            elif ev_type == "result":
                res = event.get("result") or {}
                got_result = True
                final_response = res.get("response") or "".join(full_chunks)
                final_usage = res.get("usage") or final_usage
                duration_seconds = float(res.get("duration_seconds") or 0.0)
                status = res.get("status") or "SUCCESS"
                if status != "SUCCESS":
                    record_usage(final_usage, model=model, purpose=purpose)
                    yield {
                        "type": "error",
                        "message": res.get("error") or f"Esecuzione terminata con stato: {status}",
                    }
                    await proc.wait()
                    return

        stderr_bytes = await proc.stderr.read() if proc.stderr else b""
        rc = await proc.wait()

        if rc != 0 and not got_result:
            err_msg = stderr_bytes.decode("utf-8", errors="replace").strip() or f"agy exit code {rc}"
            yield {"type": "error", "message": err_msg}
            return

        record_usage(final_usage, model=model, purpose=purpose)
        _schedule_quota_refresh()
        text_out = final_response or "".join(full_chunks)
        yield {
            "type": "done",
            "response": text_out,
            "usage": final_usage,
            "duration_seconds": duration_seconds,
        }
    finally:
        if proc.returncode is None:
            try:
                proc.terminate()
                await asyncio.wait_for(proc.wait(), timeout=2.0)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass


def _extract_json_from_text(raw: str) -> Any:
    """Parse JSON from raw text, stripping markdown code fences if present."""
    text = (raw or "").strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass

    fenced = re.search(r"```(?:json)?\s*([\s\S]*?)```", text, re.IGNORECASE)
    if fenced:
        try:
            return json.loads(fenced.group(1).strip())
        except json.JSONDecodeError:
            pass

    start_obj = text.find("{")
    end_obj = text.rfind("}")
    if start_obj != -1 and end_obj > start_obj:
        return json.loads(text[start_obj : end_obj + 1])

    raise ValueError("Impossibile estrarre JSON valido dalla risposta del modello.")


async def run_prompt_json(
    prompt: str,
    schema: dict[str, Any],
    model: str,
    cwd: str | None = None,
    purpose: str = "",
) -> tuple[Any, dict[str, Any]]:
    """Run agy in JSON output mode with schema enforcement and parse the structured payload."""
    cwd = cwd or str(BASE_DIR)
    safe_prompt = truncate_prompt_bytes(prompt)
    cmd = [
        get_agy_bin(),
        "--output-format",
        "json",
        "--model",
        model,
        "--disable-slash-commands",
        "--json-schema",
        json.dumps(schema, ensure_ascii=False),
        "-p",
        safe_prompt,
    ]

    proc = await asyncio.create_subprocess_exec(
        *cmd,
        cwd=cwd,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        limit=16 * 1024 * 1024,
    )
    stdout_bytes, stderr_bytes = await asyncio.wait_for(proc.communicate(), timeout=240.0)
    stdout_str = stdout_bytes.decode("utf-8", errors="replace").strip()
    stderr_str = stderr_bytes.decode("utf-8", errors="replace").strip()

    if proc.returncode != 0 and not stdout_str:
        raise RuntimeError(stderr_str or f"agy json mode exit code {proc.returncode}")

    outer = _extract_json_from_text(stdout_str)
    usage = {}
    if isinstance(outer, dict):
        usage = outer.get("usage") or {}
        record_usage(usage, model=model, purpose=purpose)
        _schedule_quota_refresh()
        if "response" in outer and isinstance(outer["response"], str):
            payload = _extract_json_from_text(outer["response"])
            return payload, usage
        if "structured_output" in outer and isinstance(outer["structured_output"], dict):
            return outer["structured_output"], usage
    return outer, usage
