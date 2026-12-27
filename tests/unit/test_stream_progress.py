"""Unit tests for agy_client.stream_prompt progress/heartbeats and SSE forwarding."""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

TEO_ROOT = Path(__file__).resolve().parent.parent.parent
if str(TEO_ROOT) not in sys.path:
    sys.path.insert(0, str(TEO_ROOT))

_BOOT_TMP_DIR = Path(tempfile.mkdtemp(dir="/tmp", prefix="teo_stream_boot_"))
os.environ.setdefault("TEO_DB_PATH", str(_BOOT_TMP_DIR / "boot.db"))

import app.agy_client as agy_client  # noqa: E402
import app.config as app_config  # noqa: E402
import app.db as app_db  # noqa: E402
import app.main as app_main  # noqa: E402


class _FakeStreamReader:
    """Async line reader yielding pre-scheduled chunks without losing buffered lines on wait."""

    def __init__(self, script: list[tuple[float, bytes]]) -> None:
        self._items = list(script)
        self._idx = 0

    async def readline(self) -> bytes:
        if self._idx >= len(self._items):
            return b""
        delay, data = self._items[self._idx]
        self._idx += 1
        if delay > 0:
            await asyncio.sleep(delay)
        return data

    async def read(self) -> bytes:
        return b""


class _FakeSubprocess:
    def __init__(self, stdout_script: list[tuple[float, bytes]], returncode: int = 0) -> None:
        self.stdout = _FakeStreamReader(stdout_script)
        self.stderr = _FakeStreamReader([])
        self.returncode: int | None = None
        self._final_rc = returncode
        self.terminated = False
        self.killed = False

    def terminate(self) -> None:
        self.terminated = True
        self.returncode = -15

    def kill(self) -> None:
        self.killed = True
        self.returncode = -9

    async def wait(self) -> int:
        if self.returncode is None:
            self.returncode = self._final_rc
        return self.returncode


class StreamProgressTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp_dir = Path(tempfile.mkdtemp(dir="/tmp", prefix="teo_stream_test_"))
        self.db_path = self.tmp_dir / "study.db"
        self.vault_dir = self.tmp_dir / "vault"
        self.vault_dir.mkdir(parents=True, exist_ok=True)
        self._orig_cfg_db = app_config.DB_PATH
        self._orig_db_db = app_db.DB_PATH
        app_config.DB_PATH = self.db_path
        app_db.DB_PATH = self.db_path
        app_db.init_db()
        with app_db.get_db() as conn:
            app_db.set_setting(conn, "vault_path", str(self.vault_dir))

    def tearDown(self) -> None:
        app_config.DB_PATH = self._orig_cfg_db
        app_db.DB_PATH = self._orig_db_db
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def test_stream_prompt_emits_heartbeats_and_preserves_subsequent_lines(self) -> None:
        script = [
            (0.0, (json.dumps({"event": "init", "conversation_id": "c1"}) + "\n").encode()),
            (
                0.14,
                (
                    json.dumps(
                        {
                            "event": "step_update",
                            "step_update": {
                                "step_type": "agent_response",
                                "text_delta": "Ciao ",
                            },
                        }
                    )
                    + "\n"
                ).encode(),
            ),
            (
                0.0,
                (
                    json.dumps(
                        {
                            "event": "step_update",
                            "step_update": {
                                "step_type": "agent_response",
                                "text_delta": "mondo",
                            },
                        }
                    )
                    + "\n"
                ).encode(),
            ),
            (
                0.0,
                (
                    json.dumps(
                        {
                            "event": "result",
                            "result": {
                                "status": "SUCCESS",
                                "response": "Ciao mondo",
                                "usage": {"total_tokens": 12, "thinking_tokens": 4},
                                "duration_seconds": 0.15,
                            },
                        }
                    )
                    + "\n"
                ).encode(),
            ),
        ]
        proc = _FakeSubprocess(script)

        async def _fake_exec(*args, **kwargs):
            return proc

        async def _collect():
            events = []
            with mock.patch("asyncio.create_subprocess_exec", side_effect=_fake_exec), \
                 mock.patch.object(agy_client, "record_usage") as rec_mock, \
                 mock.patch.object(agy_client, "_schedule_quota_refresh"):
                async for ev in agy_client.stream_prompt(
                    "prompt", model="gemini-4-neon-high", heartbeat_interval=0.04
                ):
                    events.append(ev)
            return events, rec_mock

        events, rec_mock = asyncio.run(_collect())
        types = [e["type"] for e in events]
        self.assertIn("init", types)
        self.assertIn("progress", types)
        self.assertGreaterEqual(types.count("heartbeat"), 2)
        self.assertEqual([e["text"] for e in events if e["type"] == "delta"], ["Ciao ", "mondo"])
        done_ev = [e for e in events if e["type"] == "done"][0]
        self.assertEqual(done_ev["response"], "Ciao mondo")
        rec_mock.assert_called_once()

    def test_stream_prompt_tracks_thinking_phase_and_tokens(self) -> None:
        script = [
            (0.0, (json.dumps({"event": "init", "conversation_id": "c2"}) + "\n").encode()),
            (
                0.0,
                (
                    json.dumps(
                        {
                            "event": "step_update",
                            "step_update": {
                                "step_type": "agent_thought",
                                "thinking_delta": "ragiono...",
                                "usage": {"thinking_tokens": 350},
                            },
                        }
                    )
                    + "\n"
                ).encode(),
            ),
            (
                0.0,
                (
                    json.dumps(
                        {
                            "event": "step_update",
                            "step_update": {
                                "step_type": "agent_response",
                                "text_delta": "Testo finale",
                            },
                        }
                    )
                    + "\n"
                ).encode(),
            ),
            (
                0.0,
                (
                    json.dumps(
                        {
                            "event": "result",
                            "result": {
                                "status": "SUCCESS",
                                "response": "Testo finale",
                                "usage": {"total_tokens": 500, "thinking_tokens": 350},
                            },
                        }
                    )
                    + "\n"
                ).encode(),
            ),
        ]
        proc = _FakeSubprocess(script)

        async def _fake_exec(*args, **kwargs):
            return proc

        async def _collect():
            events = []
            with mock.patch("asyncio.create_subprocess_exec", side_effect=_fake_exec), \
                 mock.patch.object(agy_client, "record_usage"), \
                 mock.patch.object(agy_client, "_schedule_quota_refresh"):
                async for ev in agy_client.stream_prompt(
                    "prompt", model="gemini-4-neon-high", heartbeat_interval=1.0
                ):
                    events.append(ev)
            return events

        events = asyncio.run(_collect())
        progress_evs = [e for e in events if e["type"] == "progress"]
        self.assertGreaterEqual(len(progress_evs), 2)
        self.assertEqual(progress_evs[0]["phase"], "thinking")
        self.assertEqual(progress_evs[-1]["thinking_tokens"], 350)
        self.assertEqual([e["text"] for e in events if e["type"] == "delta"], ["Testo finale"])

    def test_stream_prompt_enforces_timeout_with_heartbeats(self) -> None:
        script = [
            (0.0, (json.dumps({"event": "init", "conversation_id": "c3"}) + "\n").encode()),
            (1.0, b""),
        ]
        proc = _FakeSubprocess(script)

        async def _fake_exec(*args, **kwargs):
            return proc

        async def _collect():
            events = []
            with mock.patch("asyncio.create_subprocess_exec", side_effect=_fake_exec), \
                 mock.patch.object(agy_client, "record_usage"), \
                 mock.patch.object(agy_client, "_schedule_quota_refresh"):
                async for ev in agy_client.stream_prompt(
                    "prompt", model="gemini-4-neon-high", timeout=0.12, heartbeat_interval=0.04
                ):
                    events.append(ev)
            return events

        events = asyncio.run(_collect())
        self.assertTrue(any(e["type"] == "heartbeat" for e in events))
        self.assertEqual(events[-1]["type"], "error")
        self.assertIn("Timeout", events[-1]["message"])
        self.assertTrue(proc.terminated or proc.killed)

    def test_generate_sse_forwards_progress_and_heartbeat_events(self) -> None:
        cid = app_db.new_id()
        lid = app_db.new_id()
        now = app_db.now_iso()
        with app_db.get_db() as conn:
            conn.execute(
                "INSERT INTO courses (id, name, obsidian_folder, description, created_at) VALUES (?, ?, ?, ?, ?)",
                (cid, "Scienza", "Uni/Scienza", "", now),
            )
            conn.execute(
                "INSERT INTO lessons (id, course_id, position, number_prefix, title, status, obsidian_rel_path, content_md, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (lid, cid, 1, "001", "Cerchio di Mohr", "da_fare", "", "", now, now),
            )

        async def _fake_stream_prompt(*args, **kwargs):
            yield {"type": "init", "conversation_id": "x"}
            yield {"type": "progress", "phase": "thinking", "elapsed_seconds": 0.1, "chars": 0, "thinking_tokens": 0}
            yield {"type": "heartbeat", "phase": "thinking", "elapsed_seconds": 3.1, "chars": 0, "thinking_tokens": 120}
            yield {"type": "delta", "text": "# Cerchio di Mohr\n\nContenuto."}
            yield {"type": "done", "response": "# Cerchio di Mohr\n\nContenuto.", "usage": {"total_tokens": 42}}

        async def _run_sse():
            resp = await app_main.api_generate_lesson_theory(
                lid,
                app_main.GenerateTheoryRequest(
                    model="gemini-4-neon-high",
                    mode="generate",
                    save_to_obsidian=False,
                ),
            )
            chunks = []
            async for chunk in resp.body_iterator:
                chunks.append(chunk.decode("utf-8") if isinstance(chunk, bytes) else chunk)
            return resp.status_code, "".join(chunks)

        with mock.patch.object(app_main.agy_client, "stream_prompt", side_effect=_fake_stream_prompt), \
             mock.patch.object(app_main.sync_client, "schedule_push"):
            status_code, body_text = asyncio.run(_run_sse())

        self.assertEqual(status_code, 200)
        sse_events = []
        for line in body_text.splitlines():
            if line.startswith("data: "):
                sse_events.append(json.loads(line[6:]))

        progress_events = [e for e in sse_events if e.get("type") == "progress"]
        self.assertEqual(len(progress_events), 2)
        self.assertEqual(progress_events[0]["phase"], "thinking")
        self.assertEqual(progress_events[1]["thinking_tokens"], 120)
        self.assertTrue(any(e.get("type") == "delta" for e in sse_events))
        self.assertEqual(sse_events[-1]["type"], "done")

    def test_course_theory_queue_serializes_chronologically_and_refreshes_prior_context(self) -> None:
        from app import theory_queue

        cid = app_db.new_id()
        l1 = app_db.new_id()
        l2 = app_db.new_id()
        l3 = app_db.new_id()
        now = app_db.now_iso()
        with app_db.get_db() as conn:
            conn.execute(
                "INSERT INTO courses (id, name, obsidian_folder, description, created_at) VALUES (?, ?, ?, ?, ?)",
                (cid, "Meccanica Orbitale", "Uni/MO", "", now),
            )
            for pos, lid, pref, title in (
                (1, l1, "001", "Problema dei due corpi"),
                (2, l2, "002", "Leggi di Keplero"),
                (3, l3, "003", "Orbita di Hohmann"),
            ):
                conn.execute(
                    "INSERT INTO lessons (id, course_id, position, number_prefix, title, status, obsidian_rel_path, content_md, created_at, updated_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (lid, cid, pos, pref, title, "da_fare", "", "", now, now),
                )

        async def _consume(lesson_id: str, on_event=None) -> list[dict]:
            resp = await app_main.api_generate_lesson_theory(
                lesson_id,
                app_main.GenerateTheoryRequest(
                    model="gemini-4-neon-high",
                    mode="generate",
                    save_to_obsidian=False,
                ),
            )
            events: list[dict] = []
            async for chunk in resp.body_iterator:
                text = chunk.decode("utf-8") if isinstance(chunk, bytes) else chunk
                for line in text.splitlines():
                    if line.startswith("data: "):
                        ev = json.loads(line[6:])
                        events.append(ev)
                        if on_event is not None:
                            on_event(lesson_id, ev)
            return events

        async def _run():
            l1_started = asyncio.Event()
            l1_release = asyncio.Event()
            execution_order: list[str] = []
            captured_prompts: dict[str, str] = {}
            in_flight = 0
            max_in_flight = 0

            async def _fake_stream(prompt: str, *args, **kwargs):
                nonlocal in_flight, max_in_flight
                cur_lid = None
                for line in prompt.splitlines():
                    if line.startswith("Lezione corrente:"):
                        if "Problema dei due corpi" in line:
                            cur_lid = l1
                        elif "Leggi di Keplero" in line:
                            cur_lid = l2
                        elif "Orbita di Hohmann" in line:
                            cur_lid = l3
                        break
                assert cur_lid is not None, f"Impossibile identificare la lezione dal prompt: {prompt[:200]}"

                execution_order.append(cur_lid)
                captured_prompts[cur_lid] = prompt
                in_flight += 1
                max_in_flight = max(max_in_flight, in_flight)
                try:
                    if cur_lid == l1:
                        l1_started.set()
                        await asyncio.wait_for(l1_release.wait(), timeout=2.0)
                        resp_md = "# Problema dei due corpi\n\nMARKER_LEZ_001_PRIMO_OUTPUT"
                    elif cur_lid == l2:
                        await asyncio.sleep(0.02)
                        resp_md = "# Leggi di Keplero\n\nMARKER_LEZ_002_SECONDO_OUTPUT"
                    else:
                        await asyncio.sleep(0.01)
                        resp_md = "# Orbita di Hohmann\n\nMARKER_LEZ_003_TERZO_OUTPUT"
                    yield {"type": "delta", "text": resp_md}
                    yield {"type": "done", "response": resp_md, "usage": {"total_tokens": 10}}
                finally:
                    in_flight -= 1

            with mock.patch.object(app_main.agy_client, "stream_prompt", side_effect=_fake_stream), \
                 mock.patch.object(app_main.sync_client, "schedule_push"):
                t1 = asyncio.create_task(_consume(l1))
                await asyncio.wait_for(l1_started.wait(), timeout=2.0)

                # Intentionally launch Lesson 3 BEFORE Lesson 2!
                t3 = asyncio.create_task(_consume(l3))
                await asyncio.sleep(0.03)
                t2 = asyncio.create_task(_consume(l2))
                await asyncio.sleep(0.03)

                # Release Lesson 1 so queued lessons run strictly in chronological order (2 then 3)
                l1_release.set()
                ev1, ev2, ev3 = await asyncio.gather(t1, t2, t3)

            self.assertEqual(max_in_flight, 1)
            self.assertEqual(execution_order, [l1, l2, l3])

            q2 = [e for e in ev2 if e.get("type") == "progress" and e.get("phase") == "course_queued"]
            q3 = [e for e in ev3 if e.get("type") == "progress" and e.get("phase") == "course_queued"]
            self.assertTrue(len(q2) >= 1)
            self.assertTrue(len(q3) >= 1)
            self.assertIn("001 Problema dei due corpi", q2[0]["active_lesson_label"])
            self.assertIn("001 Problema dei due corpi", q3[0]["active_lesson_label"])

            # Verify prior context was refreshed AFTER Lesson 1 and Lesson 2 finished
            self.assertIn("MARKER_LEZ_001_PRIMO_OUTPUT", captured_prompts[l2])
            self.assertIn("MARKER_LEZ_001_PRIMO_OUTPUT", captured_prompts[l3])
            self.assertIn("MARKER_LEZ_002_SECONDO_OUTPUT", captured_prompts[l3])

            self.assertEqual(ev1[-1]["type"], "done")
            self.assertEqual(ev2[-1]["type"], "done")
            self.assertEqual(ev3[-1]["type"], "done")
            self.assertEqual(theory_queue.get_course_theory_queue().stats(), {"active": 0, "queued": 0, "courses": 0})

        asyncio.run(_run())

    def test_course_theory_queue_allows_parallel_different_courses(self) -> None:
        from app import theory_queue

        ca = app_db.new_id()
        cb = app_db.new_id()
        la = app_db.new_id()
        lb = app_db.new_id()
        now = app_db.now_iso()
        with app_db.get_db() as conn:
            conn.execute(
                "INSERT INTO courses (id, name, obsidian_folder, description, created_at) VALUES (?, ?, ?, ?, ?)",
                (ca, "Corso A", "Uni/A", "", now),
            )
            conn.execute(
                "INSERT INTO courses (id, name, obsidian_folder, description, created_at) VALUES (?, ?, ?, ?, ?)",
                (cb, "Corso B", "Uni/B", "", now),
            )
            conn.execute(
                "INSERT INTO lessons (id, course_id, position, number_prefix, title, status, obsidian_rel_path, content_md, created_at, updated_at) "
                "VALUES (?, ?, 1, '001', 'Lezione Alfa', 'da_fare', '', '', ?, ?)",
                (la, ca, now, now),
            )
            conn.execute(
                "INSERT INTO lessons (id, course_id, position, number_prefix, title, status, obsidian_rel_path, content_md, created_at, updated_at) "
                "VALUES (?, ?, 1, '001', 'Lezione Beta', 'da_fare', '', '', ?, ?)",
                (lb, cb, now, now),
            )

        async def _consume(lesson_id: str) -> list[dict]:
            resp = await app_main.api_generate_lesson_theory(
                lesson_id,
                app_main.GenerateTheoryRequest(model="gemini-4-neon-high", mode="generate", save_to_obsidian=False),
            )
            events: list[dict] = []
            async for chunk in resp.body_iterator:
                text = chunk.decode("utf-8") if isinstance(chunk, bytes) else chunk
                for line in text.splitlines():
                    if line.startswith("data: "):
                        events.append(json.loads(line[6:]))
            return events

        async def _run():
            both_entered = asyncio.Event()
            entered_count = 0

            async def _fake_stream(prompt: str, *args, **kwargs):
                nonlocal entered_count
                entered_count += 1
                if entered_count == 2:
                    both_entered.set()
                await asyncio.wait_for(both_entered.wait(), timeout=2.0)
                yield {"type": "done", "response": "# Ok\n\nTesto.", "usage": {"total_tokens": 5}}

            with mock.patch.object(app_main.agy_client, "stream_prompt", side_effect=_fake_stream), \
                 mock.patch.object(app_main.sync_client, "schedule_push"):
                eva, evb = await asyncio.gather(_consume(la), _consume(lb))

            self.assertEqual(entered_count, 2)
            self.assertEqual(eva[-1]["type"], "done")
            self.assertEqual(evb[-1]["type"], "done")
            self.assertFalse(any(e.get("phase") == "course_queued" for e in eva + evb))
            self.assertEqual(theory_queue.get_course_theory_queue().stats(), {"active": 0, "queued": 0, "courses": 0})

        asyncio.run(_run())

    def test_course_theory_queue_handles_cancel_and_error_without_deadlock(self) -> None:
        from app import theory_queue

        cid = app_db.new_id()
        l1 = app_db.new_id()
        l2 = app_db.new_id()
        l3 = app_db.new_id()
        now = app_db.now_iso()
        with app_db.get_db() as conn:
            conn.execute(
                "INSERT INTO courses (id, name, obsidian_folder, description, created_at) VALUES (?, ?, ?, ?, ?)",
                (cid, "Corso Cancellazione", "Uni/C", "", now),
            )
            for pos, lid, pref, title in (
                (1, l1, "001", "Prima"),
                (2, l2, "002", "Seconda"),
                (3, l3, "003", "Terza"),
            ):
                conn.execute(
                    "INSERT INTO lessons (id, course_id, position, number_prefix, title, status, obsidian_rel_path, content_md, created_at, updated_at) "
                    "VALUES (?, ?, ?, ?, ?, 'da_fare', '', '', ?, ?)",
                    (lid, cid, pos, pref, title, now, now),
                )

        async def _consume(lesson_id: str) -> list[dict]:
            resp = await app_main.api_generate_lesson_theory(
                lesson_id,
                app_main.GenerateTheoryRequest(model="gemini-4-neon-high", mode="generate", save_to_obsidian=False),
            )
            events: list[dict] = []
            async for chunk in resp.body_iterator:
                text = chunk.decode("utf-8") if isinstance(chunk, bytes) else chunk
                for line in text.splitlines():
                    if line.startswith("data: "):
                        events.append(json.loads(line[6:]))
            return events

        async def _run():
            l1_started = asyncio.Event()
            l1_release = asyncio.Event()

            async def _fake_stream(prompt: str, *args, **kwargs):
                is_first = False
                for line in prompt.splitlines():
                    if line.startswith("Lezione corrente:"):
                        is_first = "Prima" in line
                        break
                if is_first:
                    l1_started.set()
                    await asyncio.wait_for(l1_release.wait(), timeout=2.0)
                    yield {"type": "error", "message": "Errore simulato lezione 1"}
                    return
                yield {"type": "done", "response": "# Terza\n\nCompletata dopo errore.", "usage": {"total_tokens": 9}}

            with mock.patch.object(app_main.agy_client, "stream_prompt", side_effect=_fake_stream), \
                 mock.patch.object(app_main.sync_client, "schedule_push"):
                t1 = asyncio.create_task(_consume(l1))
                await asyncio.wait_for(l1_started.wait(), timeout=2.0)

                t2 = asyncio.create_task(_consume(l2))
                t3 = asyncio.create_task(_consume(l3))
                await asyncio.sleep(0.03)

                # Cancel Lesson 2 while queued, then let Lesson 1 fail
                t2.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await t2

                l1_release.set()
                ev1, ev3 = await asyncio.gather(t1, t3)

            self.assertEqual(ev1[-1]["type"], "error")
            self.assertEqual(ev3[-1]["type"], "done")
            self.assertEqual(theory_queue.get_course_theory_queue().stats(), {"active": 0, "queued": 0, "courses": 0})

        asyncio.run(_run())


def tearDownModule() -> None:
    shutil.rmtree(_BOOT_TMP_DIR, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
