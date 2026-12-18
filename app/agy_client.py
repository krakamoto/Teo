import asyncio
import json
import math
import re
import shutil
import time
from pathlib import Path
from typing import Any, AsyncIterator, Sequence

from .config import BASE_DIR
from .usage import record_usage

FALLBACK_MODELS = [
    {"id": "gemini-4-neon-medium", "label": "Gemini 4 Neon (Medium)"},
    {"id": "gemini-4-neon-high", "label": "Gemini 4 Neon (High)"},
    {"id": "gemini-4-hydrogen-medium", "label": "Gemini 4 Hydrogen (Medium)"},
    {"id": "gemini-4-hydrogen-high", "label": "Gemini 4 Hydrogen (High)"},
    {"id": "gemini-4-carbon-medium", "label": "Gemini 4 Carbon (Medium)"},
    {"id": "gemini-4-carbon-high", "label": "Gemini 4 Carbon (High)"},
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
    """Keep CLI prompt argument safely below Linux MAX_ARG_STRLEN (128 KiB), preserving head and tail."""
    encoded = prompt.encode("utf-8")
    if len(encoded) <= max_bytes:
        return prompt
    notice = "\n\n[... parte centrale delle fonti troncata per limite di lunghezza del comando ...]\n\n"
    notice_bytes = len(notice.encode("utf-8"))
    budget = max(512, max_bytes - notice_bytes)
    head_bytes = int(budget * 0.72)
    tail_bytes = budget - head_bytes
    head = encoded[:head_bytes].decode("utf-8", errors="ignore")
    tail = encoded[-tail_bytes:].decode("utf-8", errors="ignore") if tail_bytes > 0 else ""
    return head + notice + tail


async def list_models(force: bool = False) -> list[dict[str, str]]:
    """Return available Antigravity CLI models, cached for 10 minutes."""
    now = time.time()
    if not force and _MODELS_CACHE["models"] and (now - _MODELS_CACHE["ts"] < 600):
        return _MODELS_CACHE["models"]

    proc: asyncio.subprocess.Process | None = None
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
    finally:
        if proc is not None and proc.returncode is None:
            await _terminate_proc(proc)

    return FALLBACK_MODELS


def _normalize_add_dirs(add_dirs: Sequence[Path | str] | None) -> list[str]:
    """Normalize and deduplicate --add-dir paths while preserving order."""
    if not add_dirs:
        return []
    seen: set[str] = set()
    result: list[str] = []
    for item in add_dirs:
        if item is None:
            continue
        raw = str(item).strip()
        if not raw:
            continue
        normalized = str(Path(raw))
        if normalized not in seen:
            seen.add(normalized)
            result.append(normalized)
    return result


async def _terminate_proc(proc: asyncio.subprocess.Process) -> None:
    """Ensure subprocess is terminated/killed cleanly."""
    if proc.returncode is not None:
        return
    try:
        proc.terminate()
        await asyncio.wait_for(proc.wait(), timeout=2.0)
    except Exception:
        try:
            proc.kill()
            await asyncio.wait_for(proc.wait(), timeout=2.0)
        except Exception:
            pass


async def stream_prompt(
    prompt: str,
    model: str,
    cwd: str | None = None,
    purpose: str = "",
    add_dirs: Sequence[Path | str] | None = None,
    timeout: int | float | None = 600.0,
    heartbeat_interval: float | None = 3.0,
) -> AsyncIterator[dict[str, Any]]:
    """Stream text deltas, progress/heartbeats, and final metadata from `agy --output-format stream-json`."""
    cwd = cwd or str(BASE_DIR)
    safe_prompt = truncate_prompt_bytes(prompt)
    cmd = [
        get_agy_bin(),
        "--output-format",
        "stream-json",
        "--model",
        model,
        "--disable-slash-commands",
    ]
    for d in _normalize_add_dirs(add_dirs):
        cmd.extend(["--add-dir", d])
    has_timeout = timeout is not None and float(timeout) > 0
    if has_timeout:
        cmd.extend(["--print-timeout", f"{max(1, int(math.ceil(float(timeout))))}s"])
    cmd.extend(["-p", safe_prompt])

    proc = await asyncio.create_subprocess_exec(
        *cmd,
        cwd=cwd,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        limit=16 * 1024 * 1024,
    )

    started_at = time.monotonic()
    phase = "starting"
    total_chars = 0
    thinking_tokens = 0
    last_emitted_phase = ""
    last_emitted_thinking_tokens = 0
    last_progress_at = 0.0

    def _progress_event(ev_type: str) -> dict[str, Any]:
        return {
            "type": ev_type,
            "phase": phase,
            "elapsed_seconds": round(max(0.0, time.monotonic() - started_at), 1),
            "chars": total_chars,
            "thinking_tokens": thinking_tokens,
        }

    def _should_emit_progress(now: float) -> bool:
        return (
            phase != last_emitted_phase
            or thinking_tokens != last_emitted_thinking_tokens
            or now - last_progress_at >= 1.5
        )

    full_chunks: list[str] = []
    final_usage: dict[str, Any] = {}
    final_response = ""
    duration_seconds = 0.0
    got_result = False
    deadline = (started_at + float(timeout)) if has_timeout else None
    read_task: asyncio.Task[bytes] | None = None
    stderr_task: asyncio.Task[bytes] | None = (
        asyncio.create_task(proc.stderr.read()) if proc.stderr else None
    )

    assert proc.stdout is not None
    try:
        while True:
            if read_task is None:
                read_task = asyncio.create_task(proc.stdout.readline())

            remaining: float | None = None
            if deadline is not None:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise asyncio.TimeoutError()

            if heartbeat_interval is not None and float(heartbeat_interval) > 0:
                hb = float(heartbeat_interval)
                wait_timeout = min(hb, remaining) if remaining is not None else hb
            else:
                wait_timeout = remaining

            done, _ = await asyncio.wait({read_task}, timeout=wait_timeout)
            if read_task not in done:
                if deadline is not None and time.monotonic() >= deadline:
                    raise asyncio.TimeoutError()
                yield _progress_event("heartbeat")
                continue

            raw_line = read_task.result()
            read_task = None
            if not raw_line:
                break

            line = raw_line.decode("utf-8", errors="replace").strip()
            if not line:
                continue
            try:
                event = json.loads(line)
            except json.JSONDecodeError:
                continue

            ev_type = event.get("event")
            if ev_type == "init":
                phase = "thinking"
                yield {"type": "init", "conversation_id": event.get("conversation_id", "")}
                last_emitted_phase = phase
                last_progress_at = time.monotonic()
                yield _progress_event("progress")
            elif ev_type == "step_update":
                su = event.get("step_update") or {}
                step_type = str(su.get("step_type") or "").lower()
                if isinstance(su.get("usage"), dict):
                    final_usage = su["usage"]
                    thinking_tokens = int(su["usage"].get("thinking_tokens") or thinking_tokens)
                has_thinking_delta = bool(su.get("thinking_delta") or su.get("thought_delta"))

                if step_type == "agent_response":
                    delta = su.get("text_delta") or ""
                    if delta:
                        phase = "writing"
                        full_chunks.append(delta)
                        total_chars += len(delta)
                        yield {"type": "delta", "text": delta}
                    elif has_thinking_delta or (
                        phase != "writing"
                        and str(su.get("state") or "").upper() in {"RUNNING", "PENDING", "IN_PROGRESS"}
                    ):
                        phase = "thinking"
                        now = time.monotonic()
                        if _should_emit_progress(now):
                            last_emitted_phase = phase
                            last_emitted_thinking_tokens = thinking_tokens
                            last_progress_at = now
                            yield _progress_event("progress")
                elif (
                    step_type == "user_input"
                    or has_thinking_delta
                    or any(k in step_type for k in ("think", "thought", "reason"))
                ):
                    if phase != "writing":
                        phase = "thinking"
                        now = time.monotonic()
                        if _should_emit_progress(now):
                            last_emitted_phase = phase
                            last_emitted_thinking_tokens = thinking_tokens
                            last_progress_at = now
                            yield _progress_event("progress")
                elif "tool" in step_type:
                    phase = "working"
                    now = time.monotonic()
                    if _should_emit_progress(now):
                        last_emitted_phase = phase
                        last_emitted_thinking_tokens = thinking_tokens
                        last_progress_at = now
                        yield _progress_event("progress")
            elif ev_type == "result":
                res = event.get("result") or {}
                got_result = True
                final_response = res.get("response") or "".join(full_chunks)
                final_usage = res.get("usage") or final_usage
                duration_seconds = float(res.get("duration_seconds") or 0.0)
                status = res.get("status") or "SUCCESS"
                if status != "SUCCESS":
                    await asyncio.to_thread(record_usage, final_usage, model=model, purpose=purpose)
                    yield {
                        "type": "error",
                        "message": res.get("error") or f"Esecuzione terminata con stato: {status}",
                    }
                    try:
                        await asyncio.wait_for(proc.wait(), timeout=2.0)
                    except asyncio.TimeoutError:
                        pass
                    return

        if deadline is not None:
            remaining = max(0.5, deadline - time.monotonic())
            stderr_bytes = (
                await asyncio.wait_for(stderr_task, timeout=remaining)
                if stderr_task is not None
                else b""
            )
            rc = await asyncio.wait_for(proc.wait(), timeout=remaining)
        else:
            stderr_bytes = await stderr_task if stderr_task is not None else b""
            rc = await proc.wait()

        if rc != 0 and not got_result:
            err_msg = stderr_bytes.decode("utf-8", errors="replace").strip() or f"agy exit code {rc}"
            yield {"type": "error", "message": err_msg}
            return

        await asyncio.to_thread(record_usage, final_usage, model=model, purpose=purpose)
        _schedule_quota_refresh()
        text_out = final_response or "".join(full_chunks)
        yield {
            "type": "done",
            "response": text_out,
            "usage": final_usage,
            "duration_seconds": duration_seconds,
        }
    except asyncio.TimeoutError:
        yield {
            "type": "error",
            "message": f"Timeout esecuzione agy ({max(1, int(math.ceil(float(timeout or 0))))}s)",
        }
    finally:
        if read_task is not None and not read_task.done():
            read_task.cancel()
            try:
                await read_task
            except (asyncio.CancelledError, Exception):
                pass
        if stderr_task is not None and not stderr_task.done():
            stderr_task.cancel()
            try:
                await stderr_task
            except (asyncio.CancelledError, Exception):
                pass
        await _terminate_proc(proc)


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
    add_dirs: Sequence[Path | str] | None = None,
    timeout: int | float | None = None,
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
    ]
    for d in _normalize_add_dirs(add_dirs):
        cmd.extend(["--add-dir", d])
    has_timeout = timeout is not None and float(timeout) > 0
    if has_timeout:
        cmd.extend(["--print-timeout", f"{max(1, int(math.ceil(float(timeout))))}s"])
    cmd.extend([
        "--json-schema",
        json.dumps(schema, ensure_ascii=False),
        "-p",
        safe_prompt,
    ])

    effective_timeout = float(timeout) if has_timeout else 240.0
    if not has_timeout:
        # Ensure agy CLI has the same ceiling as Python wait_for
        idx_p = cmd.index("-p")
        cmd[idx_p:idx_p] = ["--print-timeout", f"{max(1, int(math.ceil(effective_timeout)))}s"]

    proc = await asyncio.create_subprocess_exec(
        *cmd,
        cwd=cwd,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        limit=16 * 1024 * 1024,
    )
    try:
        stdout_bytes, stderr_bytes = await asyncio.wait_for(
            proc.communicate(), timeout=effective_timeout
        )
    finally:
        await _terminate_proc(proc)

    stdout_str = stdout_bytes.decode("utf-8", errors="replace").strip()
    stderr_str = stderr_bytes.decode("utf-8", errors="replace").strip()

    def _parse_outer_payload(outer_obj: dict[str, Any]) -> Any:
        so = outer_obj.get("structured_output")
        if isinstance(so, (dict, list)) and so:
            return so
        resp = outer_obj.get("response")
        if isinstance(resp, str) and resp.strip():
            return _extract_json_from_text(resp)
        if so is not None:
            return so
        return outer_obj

    if proc.returncode != 0:
        if stdout_str:
            try:
                outer = _extract_json_from_text(stdout_str)
                if isinstance(outer, dict):
                    status = outer.get("status")
                    if status and status != "SUCCESS":
                        raise RuntimeError(outer.get("error") or f"Esecuzione terminata con stato: {status}")
                    if "response" in outer or "structured_output" in outer:
                        usage = outer.get("usage") or {}
                        await asyncio.to_thread(record_usage, usage, model=model, purpose=purpose)
                        _schedule_quota_refresh()
                        return _parse_outer_payload(outer), usage
            except RuntimeError:
                raise
            except Exception:
                pass
        raise RuntimeError(stderr_str or stdout_str or f"agy json mode exit code {proc.returncode}")

    outer = _extract_json_from_text(stdout_str)
    usage = {}
    if isinstance(outer, dict):
        status = outer.get("status")
        if status and status != "SUCCESS":
            usage = outer.get("usage") or {}
            await asyncio.to_thread(record_usage, usage, model=model, purpose=purpose)
            raise RuntimeError(outer.get("error") or f"Esecuzione terminata con stato: {status}")
        usage = outer.get("usage") or {}
        await asyncio.to_thread(record_usage, usage, model=model, purpose=purpose)
        _schedule_quota_refresh()
        if "response" in outer or "structured_output" in outer:
            return _parse_outer_payload(outer), usage
    return outer, usage
