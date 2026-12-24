import asyncio
import heapq
import inspect
import json
import math
import re
import shutil
import time
import weakref
from pathlib import Path
from typing import Any, AsyncIterator, Callable, Sequence

from . import config
from .config import BASE_DIR
from .usage import record_usage

_INTERACTIVE_AGY_PURPOSES = frozenset({
    "chat",
    "chiarimenti",
    "quiz_domande",
    "esame_scritto_qa",
    "esame_orale_colloquio",
    "esame_correzione",
    "esame_orale_valutazione",
    "esame_strategia",
    "esame_soluzione_singola",
    "planner_chat",
})
_NORMAL_AGY_PURPOSES = frozenset({
    "esame_scritto_genera",
    "esame_scritto_tracce",
    "esame_orale_schede",
    "esame_profilo",
    "esame_playbook",
    "quiz",
    "syllabus",
    "notazione",
})


def _infer_agy_priority(purpose: str, explicit_priority: int | None = None) -> int:
    """Return queue priority (0=interactive, 1=user waiting exam/sync, 2=background batch)."""
    if explicit_priority is not None:
        return int(explicit_priority)
    p = (purpose or "").strip().lower()
    if p in _INTERACTIVE_AGY_PURPOSES:
        return 0
    if p in _NORMAL_AGY_PURPOSES:
        return 1
    return 2


class _AgyPriorityLimiter:
    """Per-event-loop priority concurrency limiter for `agy` subprocess calls."""

    def __init__(self) -> None:
        self.active: int = 0
        self.seq: int = 0
        self._waiters: list[tuple[int, int, asyncio.Future[None]]] = []

    def _limit(self) -> int:
        return max(1, int(getattr(config, "MAX_CONCURRENT_AGY", 2)))

    def _prune_cancelled(self) -> None:
        if not self._waiters:
            return
        self._waiters = [w for w in self._waiters if not w[2].done()]
        heapq.heapify(self._waiters)

    def try_acquire_now(self) -> bool:
        if self.active < self._limit():
            self.active += 1
            return True
        return False

    def enqueue(self, priority: int) -> tuple[int, asyncio.Future[None]]:
        loop = asyncio.get_running_loop()
        self.seq += 1
        seq_id = self.seq
        fut: asyncio.Future[None] = loop.create_future()
        heapq.heappush(self._waiters, (int(priority), seq_id, fut))
        return seq_id, fut

    def queue_position(self, seq_id: int) -> int:
        target: tuple[int, int] | None = None
        for prio, s, fut in self._waiters:
            if s == seq_id and not fut.done():
                target = (prio, s)
                break
        if target is None:
            return 0
        ahead = 0
        for prio, s, fut in self._waiters:
            if not fut.done() and (prio, s) < target:
                ahead += 1
        return ahead + 1

    def cancel_waiter(self, fut: asyncio.Future[None]) -> None:
        if fut.done() and not fut.cancelled():
            # Slot was already transferred to us; release it so it is never leaked.
            self.release()
            return
        if not fut.done():
            fut.cancel()
        self._prune_cancelled()

    def release(self) -> None:
        while self._waiters:
            _, _, fut = heapq.heappop(self._waiters)
            if not fut.done():
                fut.set_result(None)
                return
        self.active = max(0, self.active - 1)

    def stats(self) -> dict[str, int]:
        queued = sum(1 for _, _, fut in self._waiters if not fut.done())
        return {
            "active": self.active,
            "queued": queued,
            "limit": self._limit(),
        }


_AGY_LIMITERS: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, _AgyPriorityLimiter] = (
    weakref.WeakKeyDictionary()
)


def get_agy_limiter() -> _AgyPriorityLimiter:
    loop = asyncio.get_running_loop()
    lim = _AGY_LIMITERS.get(loop)
    if lim is None:
        lim = _AgyPriorityLimiter()
        _AGY_LIMITERS[loop] = lim
    return lim


def get_agy_concurrency_stats() -> dict[str, int]:
    try:
        return get_agy_limiter().stats()
    except RuntimeError:
        return {"active": 0, "queued": 0, "limit": max(1, int(getattr(config, "MAX_CONCURRENT_AGY", 2)))}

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


class _AgyStallTimeoutError(asyncio.TimeoutError):
    """Internal marker for stream inactivity timeout."""


async def stream_prompt(
    prompt: str,
    model: str,
    cwd: str | None = None,
    purpose: str = "",
    add_dirs: Sequence[Path | str] | None = None,
    timeout: int | float | None = 600.0,
    heartbeat_interval: float | None = 3.0,
    schema: dict[str, Any] | None = None,
    stall_timeout: float | None = None,
    priority: int | None = None,
) -> AsyncIterator[dict[str, Any]]:
    """Stream text deltas, progress/heartbeats, and final metadata from `agy --output-format stream-json`."""
    limiter = get_agy_limiter()
    eff_prio = _infer_agy_priority(purpose, priority)
    slot_acquired = limiter.try_acquire_now()
    if not slot_acquired:
        seq_id, slot_fut = limiter.enqueue(eff_prio)
        queued_at = time.monotonic()
        hb_q = float(heartbeat_interval) if (heartbeat_interval is not None and float(heartbeat_interval) > 0) else 2.5
        first_q = True
        try:
            while not slot_fut.done():
                ev_kind = "progress" if first_q else "heartbeat"
                first_q = False
                yield {
                    "type": ev_kind,
                    "phase": "queued",
                    "elapsed_seconds": round(max(0.0, time.monotonic() - queued_at), 1),
                    "chars": 0,
                    "thinking_tokens": 0,
                    "queue_position": limiter.queue_position(seq_id),
                }
                await asyncio.wait({slot_fut}, timeout=hb_q)
            if slot_fut.cancelled():
                raise asyncio.CancelledError()
            slot_acquired = True
        except BaseException:
            if not slot_acquired:
                limiter.cancel_waiter(slot_fut)
            raise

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
    if schema is not None:
        cmd.extend(["--json-schema", json.dumps(schema, ensure_ascii=False)])
    cmd.extend(["-p", safe_prompt])

    proc: asyncio.subprocess.Process | None = None
    read_task: asyncio.Task[bytes] | None = None
    stderr_task: asyncio.Task[bytes] | None = None
    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            cwd=cwd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            limit=16 * 1024 * 1024,
        )

        started_at = time.monotonic()
        last_activity_at = started_at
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
        final_structured_output: Any = None
        duration_seconds = 0.0
        got_result = False
        deadline = (started_at + float(timeout)) if has_timeout else None
        has_stall_timeout = stall_timeout is not None and float(stall_timeout) > 0
        stall_limit = float(stall_timeout) if has_stall_timeout else None
        stderr_task = asyncio.create_task(proc.stderr.read()) if proc.stderr else None

        assert proc.stdout is not None
        try:
            while True:
                if read_task is None:
                    read_task = asyncio.create_task(proc.stdout.readline())

                now_m = time.monotonic()
                total_rem = (deadline - now_m) if deadline is not None else None
                if total_rem is not None and total_rem <= 0:
                    raise asyncio.TimeoutError()
                stall_rem = (last_activity_at + stall_limit - now_m) if stall_limit is not None else None
                if stall_rem is not None and stall_rem <= 0:
                    raise _AgyStallTimeoutError()

                rem_candidates = [x for x in (total_rem, stall_rem) if x is not None]
                remaining: float | None = min(rem_candidates) if rem_candidates else None

                if heartbeat_interval is not None and float(heartbeat_interval) > 0:
                    hb = float(heartbeat_interval)
                    wait_timeout = min(hb, remaining) if remaining is not None else hb
                else:
                    wait_timeout = remaining

                done, _ = await asyncio.wait({read_task}, timeout=wait_timeout)
                if read_task not in done:
                    now_m = time.monotonic()
                    if deadline is not None and now_m >= deadline:
                        raise asyncio.TimeoutError()
                    if stall_limit is not None and now_m >= last_activity_at + stall_limit:
                        raise _AgyStallTimeoutError()
                    yield _progress_event("heartbeat")
                    continue

                raw_line = read_task.result()
                read_task = None
                if not raw_line:
                    break

                last_activity_at = time.monotonic()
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
                    final_structured_output = res.get("structured_output")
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
                "structured_output": final_structured_output,
                "usage": final_usage,
                "duration_seconds": duration_seconds,
            }
        except _AgyStallTimeoutError:
            yield {
                "type": "error",
                "error_kind": "stall_timeout",
                "message": f"Stallo esecuzione agy: nessuna attività per {max(1, int(math.ceil(float(stall_timeout or 0))))}s",
            }
        except asyncio.TimeoutError:
            yield {
                "type": "error",
                "error_kind": "timeout",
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
        if proc is not None:
            await _terminate_proc(proc)
        if slot_acquired:
            limiter.release()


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


def _parse_outer_payload(outer_obj: dict[str, Any]) -> Any:
    """Extract structured JSON from an agy JSON or stream-json result object."""
    so = outer_obj.get("structured_output")
    if isinstance(so, (dict, list)) and so:
        return so
    if isinstance(so, str) and so.strip():
        return _extract_json_from_text(so)
    resp = outer_obj.get("response")
    if isinstance(resp, str) and resp.strip():
        return _extract_json_from_text(resp)
    if so is not None:
        return so
    return outer_obj


async def run_prompt_json_streaming(
    prompt: str,
    schema: dict[str, Any],
    model: str,
    cwd: str | None = None,
    purpose: str = "",
    add_dirs: Sequence[Path | str] | None = None,
    timeout: int | float | None = 600.0,
    stall_timeout: float | None = 240.0,
    on_progress: Callable[[dict[str, Any]], Any] | None = None,
    priority: int | None = None,
) -> tuple[Any, dict[str, Any]]:
    """Run agy in stream-json mode with schema enforcement, reporting live progress."""
    from contextlib import aclosing

    done_event: dict[str, Any] | None = None
    async with aclosing(
        stream_prompt(
            prompt=prompt,
            model=model,
            cwd=cwd,
            purpose=purpose,
            add_dirs=add_dirs,
            timeout=timeout,
            heartbeat_interval=2.5,
            schema=schema,
            stall_timeout=stall_timeout,
            priority=priority,
        )
    ) as stream:
        async for ev in stream:
            ev_type = ev.get("type")
            if ev_type in ("progress", "heartbeat", "init"):
                if on_progress is not None:
                    res = on_progress(ev)
                    if inspect.isawaitable(res):
                        await res
            elif ev_type == "error":
                msg = ev.get("message") or "Errore durante l'esecuzione di agy."
                if ev.get("error_kind") in ("timeout", "stall_timeout"):
                    raise asyncio.TimeoutError(msg)
                raise RuntimeError(msg)
            elif ev_type == "done":
                done_event = ev

    if done_event is None:
        raise RuntimeError("Stream agy terminato senza risultato.")

    done_so = done_event.get("structured_output")
    done_resp = done_event.get("response") or ""
    if done_so is None and not str(done_resp).strip():
        raise ValueError("Risposta JSON vuota o mancante dal modello.")

    parsed = _parse_outer_payload(
        {
            "structured_output": done_so,
            "response": done_resp,
        }
    )
    return parsed, (done_event.get("usage") or {})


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

    limiter = get_agy_limiter()
    eff_prio = _infer_agy_priority(purpose)
    slot_acquired = limiter.try_acquire_now()
    if not slot_acquired:
        _, slot_fut = limiter.enqueue(eff_prio)
        try:
            await slot_fut
            slot_acquired = True
        except BaseException:
            if not slot_acquired:
                limiter.cancel_waiter(slot_fut)
            raise

    proc: asyncio.subprocess.Process | None = None
    try:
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
        except asyncio.TimeoutError as exc:
            raise asyncio.TimeoutError(
                f"Timeout esecuzione agy ({max(1, int(math.ceil(effective_timeout)))}s)"
            ) from exc
    finally:
        if proc is not None:
            await _terminate_proc(proc)
        if slot_acquired:
            limiter.release()

    stdout_str = stdout_bytes.decode("utf-8", errors="replace").strip()
    stderr_str = stderr_bytes.decode("utf-8", errors="replace").strip()

    if proc.returncode != 0:
        if stdout_str:
            try:
                outer = _extract_json_from_text(stdout_str)
                if isinstance(outer, dict):
                    status = outer.get("status")
                    if status and status != "SUCCESS":
                        usage = outer.get("usage") or {}
                        await asyncio.to_thread(record_usage, usage, model=model, purpose=purpose)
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


_DEFAULT_RUN_PROMPT_JSON = run_prompt_json
