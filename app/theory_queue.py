from __future__ import annotations

import asyncio
import heapq
import weakref
from dataclasses import dataclass, field
from typing import Any

_DEFAULT_POSITION = 10**9


def _norm_position(raw: Any) -> int:
    if raw is None:
        return _DEFAULT_POSITION
    try:
        return int(raw)
    except (TypeError, ValueError):
        return _DEFAULT_POSITION


@dataclass
class _CourseSlot:
    active_token: int | None = None
    active_lesson: dict[str, Any] | None = None
    waiters: list[tuple[int, str, int, dict[str, Any], asyncio.Future[int]]] = field(
        default_factory=list
    )


class CourseTheoryQueue:
    """Per-course chronological FIFO/priority queue for theory generation.

    At most one theory generation runs at a time per ``course_id``. Waiting
    lessons for the same course are dispatched strictly in chronological order:
    ``(position ASC, created_at ASC, seq_id ASC)``. Different courses run in
    parallel (subject to the global ``agy`` concurrency limiter).
    """

    def __init__(self) -> None:
        self._slots: dict[str, _CourseSlot] = {}
        self._seq: int = 0

    def _next_seq(self) -> int:
        self._seq += 1
        return self._seq

    def _prune_slot(self, course_id: str) -> _CourseSlot | None:
        slot = self._slots.get(course_id)
        if slot is None:
            return None
        if slot.waiters:
            alive = [w for w in slot.waiters if not w[4].done()]
            if len(alive) != len(slot.waiters):
                heapq.heapify(alive)
                slot.waiters = alive
        if slot.active_token is None and not slot.waiters:
            self._slots.pop(course_id, None)
            return None
        return slot

    def try_acquire_now(self, course_id: str, lesson_info: dict[str, Any]) -> int | None:
        """Acquire the course slot immediately if idle, else return ``None``."""
        slot = self._slots.get(course_id)
        if slot is not None and slot.active_token is not None:
            return None
        token = self._next_seq()
        if slot is None:
            slot = _CourseSlot()
            self._slots[course_id] = slot
        slot.active_token = token
        slot.active_lesson = dict(lesson_info)
        return token

    def enqueue(
        self, course_id: str, lesson_info: dict[str, Any]
    ) -> tuple[int, asyncio.Future[int]]:
        """Enqueue a waiting lesson in chronological order for ``course_id``."""
        loop = asyncio.get_running_loop()
        seq_id = self._next_seq()
        pos = _norm_position(lesson_info.get("position"))
        created_at = str(lesson_info.get("created_at") or "")
        fut: asyncio.Future[int] = loop.create_future()
        slot = self._slots.get(course_id)
        if slot is None:
            slot = _CourseSlot()
            self._slots[course_id] = slot
        heapq.heappush(slot.waiters, (pos, created_at, seq_id, dict(lesson_info), fut))
        return seq_id, fut

    def waiter_status(self, course_id: str, seq_id: int) -> dict[str, Any]:
        """Return 1-based queue position, total waiters, and active lesson info."""
        slot = self._prune_slot(course_id)
        if slot is None:
            return {"queue_position": 0, "queue_total": 0, "active_lesson": None}

        target_key: tuple[int, str, int] | None = None
        live: list[tuple[int, str, int]] = []
        for pos, created_at, sid, _info, fut in slot.waiters:
            if fut.done():
                continue
            key = (pos, created_at, sid)
            live.append(key)
            if sid == seq_id:
                target_key = key

        queue_pos = 0
        if target_key is not None:
            ahead = sum(1 for k in live if k < target_key)
            queue_pos = ahead + 1

        active_copy = dict(slot.active_lesson) if slot.active_lesson else None
        return {
            "queue_position": queue_pos,
            "queue_total": len(live),
            "active_lesson": active_copy,
        }

    def cancel_waiter(self, course_id: str, fut: asyncio.Future[int]) -> None:
        """Cancel a queued waiter, releasing the slot if already transferred."""
        if fut.done() and not fut.cancelled():
            try:
                token = fut.result()
            except BaseException:
                token = None
            if token is not None:
                self.release(course_id, token)
            return
        if not fut.done():
            fut.cancel()
        self._prune_slot(course_id)

    def release(self, course_id: str, token: int) -> None:
        """Release ``token`` and hand the course slot to the earliest queued lesson."""
        slot = self._slots.get(course_id)
        if slot is None or slot.active_token != token:
            return

        while slot.waiters:
            _pos, _created_at, seq_id, info, fut = heapq.heappop(slot.waiters)
            if not fut.done():
                slot.active_token = seq_id
                slot.active_lesson = dict(info)
                fut.set_result(seq_id)
                return

        slot.active_token = None
        slot.active_lesson = None
        self._slots.pop(course_id, None)

    def stats(self, course_id: str | None = None) -> dict[str, Any]:
        """Return diagnostic counts of active and queued theory generations."""
        if course_id is not None:
            slot = self._prune_slot(course_id)
            if slot is None:
                return {"active": 0, "queued": 0, "active_lesson": None}
            return {
                "active": 1 if slot.active_token is not None else 0,
                "queued": len(slot.waiters),
                "active_lesson": dict(slot.active_lesson) if slot.active_lesson else None,
            }

        active_total = 0
        queued_total = 0
        for cid in list(self._slots.keys()):
            slot = self._prune_slot(cid)
            if slot is None:
                continue
            if slot.active_token is not None:
                active_total += 1
            queued_total += len(slot.waiters)
        return {"active": active_total, "queued": queued_total, "courses": len(self._slots)}


_QUEUES: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, CourseTheoryQueue] = (
    weakref.WeakKeyDictionary()
)


def get_course_theory_queue() -> CourseTheoryQueue:
    """Return the ``CourseTheoryQueue`` bound to the currently running event loop."""
    loop = asyncio.get_running_loop()
    q = _QUEUES.get(loop)
    if q is None:
        q = CourseTheoryQueue()
        _QUEUES[loop] = q
    return q
