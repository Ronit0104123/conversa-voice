"""
Per-call background writer.

Logging writes (session row, transcript lines, turns, metrics, usage, outcome)
must never make a caller wait on a database round trip. They go into an ordered
queue drained by one background task per call, so writes still happen in order
(the session row exists before its transcript) without blocking the pipeline.
Reads the agent needs to answer (patient lookup, availability, booking) stay
awaited in the tools.
"""
from __future__ import annotations

import asyncio
from typing import Any, Awaitable, Callable

import structlog

logger = structlog.get_logger(__name__)


class CallWriter:
    def __init__(self) -> None:
        self._queue: asyncio.Queue = asyncio.Queue()
        self._task = asyncio.create_task(self._run())

    def submit(self, fn: Callable[..., Awaitable[Any]], *args: Any, **kwargs: Any) -> None:
        self._queue.put_nowait((fn, args, kwargs))

    async def _run(self) -> None:
        while True:
            fn, args, kwargs = await self._queue.get()
            if fn is None:
                return
            try:
                await fn(*args, **kwargs)
            except Exception:
                logger.exception("db.write_failed", fn=getattr(fn, "__qualname__", str(fn)))

    async def close(self) -> None:
        """Flush every pending write, then stop."""
        self._queue.put_nowait((None, (), {}))
        await self._task
