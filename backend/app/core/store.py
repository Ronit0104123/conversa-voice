"""
Conversa — persistence layer (MongoDB via PyMongo's native async client).

Collections, each document shaped like the thing it stores:
  agents          — one document per voice agent: `config` is the AgentConfig
                    document (app/agents/schema.py), `version` its current version
  agent_versions  — an immutable copy of every saved config (history / rollback)
  calls           — ONE document per call: which agent (and version) served it,
                    stage codes, outcome, full transcript, latency summary, usage
  copilot_chats   — one document per agent (`_id` is the agent id): the Studio
                    Copilot's conversation about that agent
  eval_suites     — one per agent (`_id` is the agent id): its test suite as YAML
  eval_runs       — one per suite run: progress, then every simulated call and check

A call is written twice (created at start, saved at the end) plus coalesced
checkpoints in between, never one write per transcript line.

Set MONGODB_URI (Atlas: mongodb+srv://...) and optionally MONGODB_DB
(default "conversa").
"""
from __future__ import annotations

import asyncio
import os
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

import structlog
from pymongo import ASCENDING, DESCENDING, AsyncMongoClient
from pymongo.asynchronous.database import AsyncDatabase

logger = structlog.get_logger(__name__)


# Voice test calls (app/evals/voice/) are saved like calls, under this
# channel, and kept out of quality numbers, reviews and datasets: synthetic
# speech mustn't pass for callers.
TEST_CHANNEL = "test"
REAL_CALLS = {"channel": {"$ne": TEST_CHANNEL}}


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _new_id() -> str:
    return str(uuid.uuid4())


class Doc(dict):
    """A Mongo document with attribute access (`call.outcome`); missing keys read as None."""

    def __getattr__(self, name: str) -> Any:
        if name.startswith("__"):
            raise AttributeError(name)
        return self.get(name)

    @property
    def id(self) -> Any:  # Mongo's _id, exposed under the name the API uses
        return self.get("_id")


# ── Client ────────────────────────────────────────────────────────────────────

_client: Optional[AsyncMongoClient] = None
_db: Optional[AsyncDatabase] = None
_init_lock = asyncio.Lock()


def database_name() -> str:
    return os.getenv("MONGODB_DB", "conversa")


def db() -> AsyncDatabase:
    if _db is None:
        raise RuntimeError("Database not initialised — call init_db() first.")
    return _db


async def _ensure_indexes(database: AsyncDatabase) -> None:
    await database.agents.create_index([("updated_at", DESCENDING)])
    await database.agents.create_index("phone_keys")
    await database.agent_versions.create_index([("agent_id", ASCENDING), ("version", DESCENDING)], unique=True)
    await database.calls.create_index([("started_at", DESCENDING)])
    await database.calls.create_index([("agent_id", ASCENDING), ("started_at", DESCENDING)])
    await database.eval_runs.create_index([("agent_id", ASCENDING), ("started_at", DESCENDING)])


async def _seed() -> None:
    """Create the public demo agent (the one the landing page talks to) if missing."""
    from app.agents.repo import AgentRepo
    from app.agents.templates import DEMO_AGENT_DESCRIPTION, DEMO_AGENT_ID, DEMO_AGENT_NAME, demo_agent_config

    if await AgentRepo.get(DEMO_AGENT_ID) is None:
        try:
            await AgentRepo.create(
                DEMO_AGENT_NAME,
                DEMO_AGENT_DESCRIPTION,
                config=demo_agent_config(),
                is_public=True,
                agent_id=DEMO_AGENT_ID,
            )
            logger.info("seeded_demo_agent", agent_id=DEMO_AGENT_ID)
        except Exception as e:  # another instance seeded it first (duplicate _id)
            logger.info("demo_agent_seed_skipped", reason=str(e)[:120])


async def init_db() -> None:
    """Connect, create indexes (idempotent) and seed the demo agent. Safe to call repeatedly."""
    global _client, _db
    if _db is not None:
        return
    async with _init_lock:
        if _db is not None:
            return
        uri = os.getenv("MONGODB_URI", "").strip()
        if not uri:
            raise RuntimeError("MONGODB_URI is not set. Add your MongoDB Atlas connection string to .env.")
        client: AsyncMongoClient = AsyncMongoClient(
            uri,
            tz_aware=True,  # datetimes come back timezone-aware (UTC)
            serverSelectionTimeoutMS=10_000,
            appname="conversa",
        )
        database = client[database_name()]
        await _ensure_indexes(database)
        _client, _db = client, database
        await _seed()


async def warm_pool(connections: int = 2) -> None:
    """Open connections ahead of need (TLS to Atlas costs ~0.5 s), so the first
    tool call or save in a conversation doesn't pay for it."""
    if _db is None:
        return
    try:
        await asyncio.gather(*(_db.command("ping") for _ in range(connections)))
    except Exception:
        pass


async def close_db() -> None:
    global _client, _db
    if _client is not None:
        await _client.close()
    _client, _db = None, None


# ── Calls ─────────────────────────────────────────────────────────────────────

_CALL_FIELDS = frozenset(
    {
        "agent_id", "agent_version", "started_at", "ended_at", "duration_secs", "channel", "caller_number",
        "outcome", "stages", "transcript", "turn_count", "metrics", "usage", "stack",
        "analysis", "recording", "turn_log", "flags", "quality", "labels", "asr_check",
    }
)


def _call_fields(fields: Dict[str, Any]) -> Dict[str, Any]:
    """Keep only known fields, so a stray kwarg can't pollute call documents."""
    unknown = set(fields) - _CALL_FIELDS
    if unknown:
        logger.warning("call_fields_ignored", fields=sorted(unknown))
    return {k: v for k, v in fields.items() if k in _CALL_FIELDS}


class CallRepo:
    """The call record: created at call start, checkpointed, finished at hang-up."""

    @staticmethod
    async def create(call_id: str, **fields: Any) -> None:
        doc = {"started_at": _utcnow(), **_call_fields(fields)}
        # Upsert with $setOnInsert: idempotent if the runner retries the start.
        await db().calls.update_one({"_id": call_id}, {"$setOnInsert": doc}, upsert=True)

    @staticmethod
    async def save(call_id: str, **fields: Any) -> None:
        """Overwrite the given fields (transcript/stages/... are whole documents)."""
        values = _call_fields(fields)
        if values:
            await db().calls.update_one({"_id": call_id}, {"$set": values})

    @staticmethod
    async def get(call_id: str) -> Optional[Doc]:
        doc = await db().calls.find_one({"_id": call_id})
        return Doc(doc) if doc else None

    @staticmethod
    async def recent(limit: int = 50, agent_id: Optional[str] = None) -> List[Doc]:
        """Newest first, without transcripts or turn logs (list views never need them)."""
        query = {"agent_id": agent_id} if agent_id else {}
        cursor = db().calls.find(query, {"transcript": 0, "turn_log": 0}).sort("started_at", DESCENDING).limit(limit)
        return [Doc(d) async for d in cursor]

    @staticmethod
    async def all_for_stats(agent_id: Optional[str] = None) -> List[Doc]:
        """Lightweight fields only (no transcripts) for dashboard stats; adds `p50` and `cost`."""
        query = {"agent_id": agent_id} if agent_id else {}
        projection = {"started_at": 1, "ended_at": 1, "outcome": 1, "duration_secs": 1, "metrics.p50_ms": 1, "usage.cost_usd": 1}
        out = []
        async for d in db().calls.find(query, projection):
            row = Doc(d)
            row["p50"] = (d.get("metrics") or {}).get("p50_ms")
            row["cost"] = (d.get("usage") or {}).get("cost_usd")
            out.append(row)
        return out

    @staticmethod
    async def ids_worth_keeping(call_ids: List[str]) -> set:
        """Of these calls, the ones whose audio must be kept: a turn was
        flagged or labelled."""
        query = {"_id": {"$in": call_ids}, "$or": [{"flags.0": {"$exists": True}}, {"labels.0": {"$exists": True}}]}
        return {d["_id"] async for d in db().calls.find(query, {"_id": 1})}

    @staticmethod
    async def quality_rows(agent_id: str, limit: int = 200) -> List[Dict[str, Any]]:
        """Newest first: the per-call numbers behind an agent's quality page."""
        projection = {"agent_version": 1, "started_at": 1, "quality": 1, "flags": 1}
        cursor = db().calls.find({"agent_id": agent_id, "quality": {"$exists": True}, **REAL_CALLS}, projection)
        cursor = cursor.sort("started_at", DESCENDING).limit(limit)
        return [{"id": d["_id"], **{k: v for k, v in d.items() if k != "_id"}} async for d in cursor]

    @staticmethod
    async def recorded_rows(
        agent_id: Optional[str] = None, limit: int = 200, flag_types: Optional[List[str]] = None, labelled_only: bool = False
    ) -> List[Dict[str, Any]]:
        """Newest first: recorded calls (optionally only those with one of
        these flags, or with labels), with what the review queue and the
        dataset export need (no transcript)."""
        query: Dict[str, Any] = {"recording": {"$type": "object"}, "turn_log": {"$exists": True}, **REAL_CALLS}
        if flag_types:
            query["flags.type"] = {"$in": flag_types}
        if agent_id:
            query["agent_id"] = agent_id
        if labelled_only:
            query["labels.0"] = {"$exists": True}
        projection = {"agent_id": 1, "agent_version": 1, "started_at": 1, "flags": 1, "labels": 1, "turn_log": 1, "recording": 1, "asr_check": 1}
        cursor = db().calls.find(query, projection).sort("started_at", DESCENDING).limit(limit)
        return [{"id": d["_id"], **{k: v for k, v in d.items() if k != "_id"}} async for d in cursor]

    @staticmethod
    async def labelled_rows(agent_id: str, limit: int = 500) -> List[Dict[str, Any]]:
        """Newest first: an agent's calls with review answers (labels only)."""
        query = {"agent_id": agent_id, "labels.0": {"$exists": True}, **REAL_CALLS}
        cursor = db().calls.find(query, {"labels": 1, "asr_check": 1}).sort("started_at", DESCENDING).limit(limit)
        return [{"id": d["_id"], "labels": d.get("labels") or [], "asr_check": d.get("asr_check")} async for d in cursor]

    @staticmethod
    async def counts_by_agent() -> Dict[str, int]:
        """{agent_id: number of calls} for the agent list."""
        pipeline = [{"$match": {"agent_id": {"$ne": None}}}, {"$group": {"_id": "$agent_id", "n": {"$sum": 1}}}]
        cursor = await db().calls.aggregate(pipeline)
        return {d["_id"]: d["n"] async for d in cursor}


# ── Copilot chats ─────────────────────────────────────────────────────────────

COPILOT_CHAT_LIMIT = 200  # messages kept per agent; older ones are dropped


class CopilotChatRepo:
    """The Studio Copilot's saved conversation about one agent."""

    @staticmethod
    async def get(agent_id: str) -> List[Dict[str, Any]]:
        doc = await db().copilot_chats.find_one({"_id": agent_id})
        return list((doc or {}).get("messages") or [])

    @staticmethod
    async def append(agent_id: str, messages: List[Dict[str, Any]]) -> None:
        now = _utcnow()
        await db().copilot_chats.update_one(
            {"_id": agent_id},
            {
                "$push": {"messages": {"$each": [{**m, "at": now} for m in messages], "$slice": -COPILOT_CHAT_LIMIT}},
                "$set": {"updated_at": now},
            },
            upsert=True,
        )

    @staticmethod
    async def clear(agent_id: str) -> None:
        await db().copilot_chats.delete_one({"_id": agent_id})


# ── Turn tuning ───────────────────────────────────────────────────────────────


class TurnTuningRepo:
    """The latest turn-settings replay of each agent (app/quality/turn_tuning.py)."""

    @staticmethod
    async def get(agent_id: str) -> Optional[Dict[str, Any]]:
        doc = await db().turn_tuning.find_one({"_id": agent_id})
        return {k: v for k, v in doc.items() if k != "_id"} if doc else None

    @staticmethod
    async def save(agent_id: str, **fields: Any) -> None:
        await db().turn_tuning.replace_one({"_id": agent_id}, {"_id": agent_id, **fields, "updated_at": _utcnow()}, upsert=True)
