"""
Conversa Ai — single-process server.

Starts the Pipecat runner (WebRTC signalling at /start + /sessions/*, phone
media streams at /ws) with the REST API mounted at /api/*.

    uv run python -m app.server              # web demo + API on :7860
    uv run python -m app.server -t twilio -x <your-ngrok-host>   # phone calls
"""
from __future__ import annotations

import logging

import structlog
from pipecat.runner.run import app as runner_app
from pipecat.runner.run import main as runner_main

from app.api.routes import router
from app.bot import bot  # noqa: F401  — the runner discovers `bot` on __main__
from app.config import get_app_config

runner_app.include_router(router)


def main() -> None:
    level = getattr(logging, str(get_app_config().logging.get("level", "INFO")).upper(), logging.INFO)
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
