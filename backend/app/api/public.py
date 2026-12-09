"""
Public, read-only data for the landing page: the voice stack, the starter
templates, and real latency numbers measured on recent calls (aggregates only).
"""
from __future__ import annotations

import statistics
from collections import defaultdict
from typing import Dict, List

from fastapi import APIRouter
from fastapi.concurrency import run_in_threadpool

from app.agents.catalog import build_catalog
from app.agents.templates import TEMPLATES
from app.core.store import db, init_db

router = APIRouter(prefix="/api")


@router.get("/public/catalog")
async def public_catalog():
    """The voice stack and its voices (no secrets)."""
    return await run_in_threadpool(build_catalog)


@router.get("/public/templates")
async def public_templates():
    """The starter templates (prompt, first message, tools, stack) — all public examples."""
    return {
        "templates": [
            {
                "id": t["id"],
                "name": t["name"],
                "description": t["description"],
                "category": t["category"],
                "config": t["config"].model_dump(mode="json"),
            }
            for t in TEMPLATES
        ]
    }


@router.get("/public/latency")
async def public_latency(limit: int = 50):
    """Median per-stage latency over the most recent calls (aggregates only)."""
    await init_db()
    cursor = (
        db().calls.find({"metrics.stages": {"$exists": True}}, {"metrics": 1})
        .sort("started_at", -1)
        .limit(max(1, min(limit, 200)))
    )
    stages: Dict[str, List[float]] = defaultdict(list)
    calls = 0
    async for doc in cursor:
        metrics = doc.get("metrics") or {}
        calls += 1
        if metrics.get("p50_ms") is not None:
            stages["user_to_bot"].append(metrics["p50_ms"])
        for name, value in (metrics.get("stages") or {}).items():
            if isinstance(value, (int, float)) and value > 0:  # 0 = stage skipped (typed input)
                stages[name].append(value)
    # The latest voice call's per-turn response times (numbers only, no transcript).
    latest = await db().calls.find_one(
        {"metrics.user_to_bot_ms.0": {"$exists": True}, "ended_at": {"$ne": None}},
        {"metrics": 1, "outcome": 1, "duration_secs": 1, "turn_count": 1, "started_at": 1},
        sort=[("started_at", -1)],
    )
    latest_call = None
    if latest:
        m = latest.get("metrics") or {}
        latest_call = {
            "turns_ms": [round(x) for x in m.get("user_to_bot_ms", [])],
            "stages_ms": {k: round(v) for k, v in (m.get("stages") or {}).items() if isinstance(v, (int, float)) and v > 0},
            "outcome": latest.get("outcome"),
            "duration_secs": latest.get("duration_secs"),
            "started_at": latest["started_at"].isoformat() if latest.get("started_at") else None,
        }
    return {
        "calls": calls,
        "median_ms": {k: round(statistics.median(v)) for k, v in stages.items() if v},
        "latest_call": latest_call,
    }
