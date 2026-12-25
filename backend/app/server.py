"""
Conversa Ai — single-process server.

Starts the Pipecat runner (WebRTC signalling at /start + /sessions/*, phone
media streams at /ws) with the REST API mounted at /api/*.

    uv run python -m app.server              # web demo + API on :7860
    TWILIO_PUBLIC_HOST=voice.example.org uv run python -m app.server   # phone calls
"""
from __future__ import annotations

import asyncio
import logging
import os
import sys
from contextlib import asynccontextmanager

import structlog

# Importing the Pipecat runner loads .env with override=True, which would
# replace variables set in the shell (e.g. PROVIDER_MODE=mock for a keyless
# run). Put the shell's values back, so the shell wins as it does elsewhere.
_shell_env = dict(os.environ)
from pipecat.runner.run import app as runner_app
from pipecat.runner.run import main as runner_main

os.environ.update(_shell_env)

from app.api.inbound import router as inbound_router
from app.api.routes import router
from app.bot import bot  # noqa: F401  — the runner discovers `bot` on __main__
from app.config import get_app_config
from app.recording.retention import prune_forever

runner_app.include_router(router)
runner_app.include_router(inbound_router)

_runner_lifespan = runner_app.router.lifespan_context


@asynccontextmanager
async def _lifespan(app):
    """The runner's own lifespan, plus deleting expired call recordings."""
    async with _runner_lifespan(app):
        pruner = asyncio.create_task(prune_forever())
        try:
            yield
        finally:
            pruner.cancel()


runner_app.router.lifespan_context = _lifespan


def main() -> None:
    level_name = str(os.getenv("LOG_LEVEL") or get_app_config().logging.get("level", "INFO")).upper()
    level = getattr(logging, level_name, logging.INFO)
    # Pipecat logs through loguru at DEBUG by default, printing the whole prompt on
    # every turn; that much console I/O can stall the audio loop and cause choppy voice.
    from loguru import logger as loguru_logger

    # The Pipecat runner re-adds its own DEBUG handler at startup; keep our level.
    _add = loguru_logger.add

    def _add_at_our_level(sink, *args, **kwargs):
        if kwargs.get("level") in ("DEBUG", "TRACE") and level_name not in ("DEBUG", "TRACE"):
            kwargs["level"] = level_name
        return _add(sink, *args, **kwargs)

    loguru_logger.add = _add_at_our_level
    loguru_logger.remove()
    loguru_logger.add(sys.stderr, level=level_name)
    structlog.configure(
        processors=[
            structlog.processors.add_log_level,
            structlog.processors.TimeStamper(fmt="%H:%M:%S"),
            structlog.dev.ConsoleRenderer(colors=True),
        ],
        wrapper_class=structlog.make_filtering_bound_logger(level),
    )
    runner_main()


if __name__ == "__main__":
    main()
