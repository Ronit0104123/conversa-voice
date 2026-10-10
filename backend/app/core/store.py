"""
Conversa — persistence layer (SQLAlchemy async, PostgreSQL via asyncpg).

Four tables:
  agents          — one row per voice agent; `config` is the AgentConfig JSON
                    document (app/agents/schema.py), `version` its current version
  agent_versions  — an immutable copy of every saved config (history / rollback)
  calls           — ONE row per call: which agent (and version) served it, stage
                    codes, outcome, full transcript, latency summary and usage,
                    as JSONB documents
  leads           — "book a demo" requests (website form + the save_lead demo tool)

A call is written twice (created at start, saved at the end) plus small
checkpoints after actions, instead of one row per transcript line.

PostgreSQL is the database (set DATABASE_URL). Without it a local SQLite file
is used as a dev fallback; JSON columns become JSONB on Postgres.
"""
from __future__ import annotations

import asyncio
import os
import uuid
from datetime import date, datetime, timezone
from typing import Any, Dict, List, Optional

import structlog
from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Float,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
    inspect,
    select,
    text,
    update,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase, Mapped, defer, mapped_column

from app.config import database_url

logger = structlog.get_logger(__name__)


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _new_id() -> str:
    return str(uuid.uuid4())


# JSON on SQLite, JSONB (binary, indexable) on Postgres.
JSONDoc = JSON().with_variant(JSONB(), "postgresql")


# ── ORM Models ────────────────────────────────────────────────────────────────

class Base(DeclarativeBase):
    pass


class Agent(Base):
    """A voice agent: its current config document plus deployment settings."""
    __tablename__ = "agents"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=lambda: uuid.uuid4().hex)
    name: Mapped[str] = mapped_column(String, nullable=False)
    description: Mapped[str] = mapped_column(Text, default="")
    # AgentConfig.model_dump() — validated on the way in and out (app/agents/repo.py).
    config: Mapped[Dict] = mapped_column(JSONDoc, default=dict)
    version: Mapped[int] = mapped_column(Integer, default=1)
    # Anyone may start a web call with a public agent (only the landing-page demo).
    is_public: Mapped[bool] = mapped_column(Boolean, default=False)
    # Inbound phone calls to these numbers are answered by this agent.
    phone_numbers: Mapped[List] = mapped_column(JSONDoc, default=list)
    archived: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, index=True)


class AgentVersion(Base):
    """Immutable snapshot of an agent's config at one version."""
    __tablename__ = "agent_versions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    agent_id: Mapped[str] = mapped_column(String, nullable=False, index=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    config: Mapped[Dict] = mapped_column(JSONDoc, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)

    __table_args__ = (UniqueConstraint("agent_id", "version", name="uq_agent_versions_agent_version"),)


class Call(Base):
    """One call = one document-style record (the "call report")."""
    __tablename__ = "calls"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=_new_id)
    agent_id: Mapped[Optional[str]] = mapped_column(String, nullable=True, index=True)
    agent_version: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, index=True)
    ended_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    duration_secs: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    channel: Mapped[str] = mapped_column(String, default="web")  # web | phone
    caller_number: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    # completed | tool_used | transferred | abandoned | idle_timeout | time_limit | error
    outcome: Mapped[Optional[str]] = mapped_column(String, nullable=True, index=True)
    # Stage codes in order, e.g. [{"code": "connected", "at": "..."}, {"code": "tool_called", ...}]
    stages: Mapped[List] = mapped_column(JSONDoc, default=list)
    # [{"role": "user"|"assistant"|"tool", "text": ..., "at": ..., "interrupted"?, "data"?}]
    transcript: Mapped[List] = mapped_column(JSONDoc, default=list)
    turn_count: Mapped[int] = mapped_column(Integer, default=0)
    # {"user_to_bot_ms": [...], "p50_ms", "p95_ms", "stages": {"llm_ttfb": median, ...}}
    metrics: Mapped[Dict] = mapped_column(JSONDoc, default=dict)
    # {"llm_prompt_tokens", "llm_completion_tokens", "tts_characters", "stt_seconds", "cost_usd"}
    usage: Mapped[Dict] = mapped_column(JSONDoc, default=dict)
    # Which providers/models served the call.
    stack: Mapped[Dict] = mapped_column(JSONDoc, default=dict)


class Lead(Base):
    """A 'book a demo' request from the landing page (or the save_lead demo tool)."""
    __tablename__ = "leads"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=_new_id)
    name: Mapped[str] = mapped_column(String, nullable=False)
    email: Mapped[str] = mapped_column(String, nullable=False)
    organization: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    role: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    call_volume: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    message: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


# ── Engine + session factory ──────────────────────────────────────────────────

_engine = None
_session_factory: Optional[async_sessionmaker] = None


def _add_missing_columns(sync_conn) -> None:
    """Tiny forward-only migration: add columns introduced after a DB was created."""
    insp = inspect(sync_conn)
    for table in Base.metadata.sorted_tables:
        if not insp.has_table(table.name):
            continue
        existing = {c["name"] for c in insp.get_columns(table.name)}
        for col in table.columns:
            if col.name in existing:
                continue
            col_type = col.type.compile(dialect=sync_conn.dialect)
            sync_conn.execute(text(f'ALTER TABLE {table.name} ADD COLUMN "{col.name}" {col_type}'))


_LEGACY_TABLES = ("metrics", "usage", "turns", "transcript", "sessions")
# Tables from before the platform pivot; nothing reads them any more.
# Order matters: appointments references patients.
_RETIRED_TABLES = ("appointments", "patients")


def _drop_retired_tables(sync_conn) -> None:
    insp = inspect(sync_conn)
    for table in _RETIRED_TABLES:
        if insp.has_table(table):
            sync_conn.execute(text(f"DROP TABLE {table}"))


def _migrate_legacy_schema(sync_conn) -> None:
    """One-time: fold the old 5-table call schema into `calls`, then drop it."""
    insp = inspect(sync_conn)
    if not insp.has_table("sessions"):
        return
    has_transcript = insp.has_table("transcript")
    sessions = sync_conn.execute(text("SELECT * FROM sessions")).mappings().all()
    existing = {r[0] for r in sync_conn.execute(text("SELECT id FROM calls"))}
    for s in sessions:
        if s["id"] in existing:
            continue
        lines = []
        if has_transcript:
            for t in sync_conn.execute(
                text("SELECT role, text, data, interrupted, created_at FROM transcript WHERE session_id = :i ORDER BY id"),
                {"i": s["id"]},
            ).mappings():
                at = t["created_at"]
                line = {"role": t["role"], "text": t["text"], "at": at.isoformat() if hasattr(at, "isoformat") else at}
                if t["interrupted"]:
                    line["interrupted"] = True
                if t["data"]:
                    line["data"] = t["data"]
                lines.append(line)
        sync_conn.execute(
            Call.__table__.insert().values(
                id=s["id"], started_at=s["started_at"], ended_at=s["ended_at"],
                duration_secs=s.get("duration_secs"), channel=s.get("channel") or "web",
                caller_number=s.get("caller"), outcome=s.get("outcome"),
                stages=[], transcript=lines, turn_count=s.get("turn_count") or 0,
                metrics={"p50_ms": s.get("latency_p50_ms"), "p95_ms": s.get("latency_p95_ms")},
                usage={"cost_usd": s.get("estimated_cost_usd")},
                stack={"stt": s.get("stt_provider"), "llm": s.get("llm_provider"), "tts": s.get("tts_provider"),
                       "llm_model": s.get("llm_model")},
            )
        )
    for table in _LEGACY_TABLES:
        if insp.has_table(table):
            sync_conn.execute(text(f"DROP TABLE {table}"))


def _ensure_indexes(sync_conn) -> None:
    """create_all only builds indexes for new tables; add ones introduced later."""
    for table in Base.metadata.sorted_tables:
        for index in table.indexes:
            try:
                index.create(sync_conn, checkfirst=True)
            except Exception:  # e.g. existing duplicate data; never block startup
                pass


async def _seed() -> None:
    """Create the public demo agent (the one the landing page talks to) if missing."""
    from app.agents.repo import AgentRepo
    from app.agents.templates import DEMO_AGENT_ID, DEMO_AGENT_DESCRIPTION, DEMO_AGENT_NAME, demo_agent_config

    if await AgentRepo.get(DEMO_AGENT_ID) is None:
        await AgentRepo.create(
            DEMO_AGENT_NAME,
            DEMO_AGENT_DESCRIPTION,
            config=demo_agent_config(),
            is_public=True,
            agent_id=DEMO_AGENT_ID,
        )
        logger.info("seeded_demo_agent", agent_id=DEMO_AGENT_ID)


_init_lock = asyncio.Lock()
_SCHEMA_LOCK_ID = 727_274  # pg_advisory_lock key: one instance migrates/seeds at a time


async def init_db() -> None:
    """Connect, create tables (idempotent) and seed the demo agent. Safe to call repeatedly."""
    global _engine, _session_factory
    if _engine is not None:
        return
    async with _init_lock:
        if _engine is not None:
            return
        url, connect_args = database_url()
        is_pg = url.startswith("postgresql")
        engine_kwargs: dict = {"echo": False, "connect_args": connect_args}
        if is_pg:
            engine_kwargs.update(
                pool_size=int(os.getenv("DB_POOL_SIZE", "10")),
                max_overflow=int(os.getenv("DB_MAX_OVERFLOW", "20")),
                # No pre-ping (it costs a network round trip per query). Instead,
                # replace connections older than 4 min: Neon's free compute sleeps
                # after 5 idle minutes, so a recycled connection is never stale.
                pool_recycle=240,
                # Every repo call is one short statement (or a few independent ones),
                # so autocommit avoids BEGIN/ROLLBACK round trips on each call.
                isolation_level="AUTOCOMMIT",
                pool_reset_on_return=None,
            )
        engine = create_async_engine(url, **engine_kwargs)
        factory = async_sessionmaker(engine, expire_on_commit=False)

        # Session-level advisory locks don't survive a transaction-mode pooler
        # (PgBouncer / Neon "-pooler"), so take the schema lock on a direct connection.
        direct = engine
        if is_pg and "-pooler." in url:
            from sqlalchemy.pool import NullPool

            direct_args = {k: v for k, v in connect_args.items() if k != "statement_cache_size"}
            direct = create_async_engine(url.replace("-pooler.", ".", 1), poolclass=NullPool, connect_args=direct_args)

        async with direct.connect() as lock_conn:
            if is_pg:
                await lock_conn.execute(text(f"SELECT pg_advisory_lock({_SCHEMA_LOCK_ID})"))
            try:
                async with engine.begin() as conn:
                    await conn.run_sync(_drop_retired_tables)
                    await conn.run_sync(Base.metadata.create_all)
                    await conn.run_sync(_add_missing_columns)
                    await conn.run_sync(_migrate_legacy_schema)
                    await conn.run_sync(_ensure_indexes)
                _engine, _session_factory = engine, factory
                await _seed()
            finally:
                if is_pg:
                    await lock_conn.execute(text(f"SELECT pg_advisory_unlock({_SCHEMA_LOCK_ID})"))
                    await lock_conn.commit()
        if direct is not engine:
            await direct.dispose()


async def warm_pool(connections: int = 2) -> None:
    """Open pooled connections ahead of need (TLS to cloud Postgres costs ~0.5 s),
    so the first tool call in a conversation doesn't pay for it."""
    if _engine is None:
        return

    async def touch() -> None:
        async with _engine.connect() as conn:
            await conn.execute(text("SELECT 1"))

    try:
        await asyncio.gather(*(touch() for _ in range(connections)))
    except Exception:
        pass


async def close_db() -> None:
    global _engine, _session_factory
    if _engine is not None:
        await _engine.dispose()
    _engine, _session_factory = None, None


def get_session() -> AsyncSession:
    """Return a new async database session."""
    if _session_factory is None:
        raise RuntimeError("Database not initialised — call init_db() first.")
    return _session_factory()


def to_dict(row: Base) -> Dict[str, Any]:
    """Plain-dict view of an ORM row (column attributes only)."""
    out: Dict[str, Any] = {}
    for col in row.__table__.columns:
        val = getattr(row, col.name)
        out[col.name] = val.isoformat() if isinstance(val, (datetime, date)) else val
    return out


# ── Repository helpers ────────────────────────────────────────────────────────

_CALL_COLUMNS = frozenset(c.name for c in Call.__table__.columns)


def _call_fields(fields: Dict[str, Any]) -> Dict[str, Any]:
    """Keep only real columns, so a caller passing a retired field (e.g. the old
    `patient_id`) can't crash the save that records a finished call."""
    unknown = set(fields) - _CALL_COLUMNS
    if unknown:
        logger.warning("call_fields_ignored", fields=sorted(unknown))
    return {k: v for k, v in fields.items() if k in _CALL_COLUMNS}


class CallRepo:
    """The call record: created at call start, checkpointed, finished at hang-up."""

    @staticmethod
    async def create(call_id: str, **fields: Any) -> None:
        async with get_session() as db:
            if await db.get(Call, call_id) is None:
                db.add(Call(id=call_id, **_call_fields(fields)))
                await db.commit()

    @staticmethod
    async def save(call_id: str, **fields: Any) -> None:
        """Overwrite the given fields (transcript/stages/... are whole documents)."""
        values = _call_fields(fields)
        if not values:
            return
        async with get_session() as db:
            await db.execute(update(Call).where(Call.id == call_id).values(**values))
            await db.commit()

    @staticmethod
    async def get(call_id: str) -> Optional[Call]:
        async with get_session() as db:
            return await db.get(Call, call_id)

    @staticmethod
    async def recent(limit: int = 50, agent_id: Optional[str] = None) -> List[Call]:
        """Newest first, without transcripts (list views never need them)."""
        query = select(Call).options(defer(Call.transcript)).order_by(Call.started_at.desc()).limit(limit)
        if agent_id:
            query = query.where(Call.agent_id == agent_id)
        async with get_session() as db:
            return list((await db.execute(query)).scalars())

    @staticmethod
    async def all_for_stats(agent_id: Optional[str] = None) -> List[Any]:
        """Lightweight columns only (no transcripts) for dashboard stats."""
        query = select(
            Call.started_at,
            Call.ended_at,
            Call.outcome,
            Call.duration_secs,
            Call.metrics["p50_ms"].as_float().label("p50"),
            Call.usage["cost_usd"].as_float().label("cost"),
        )
        if agent_id:
            query = query.where(Call.agent_id == agent_id)
        async with get_session() as db:
            return list((await db.execute(query)).all())

    @staticmethod
    async def counts_by_agent() -> Dict[str, int]:
        """{agent_id: number of calls} for the agent list."""
        async with get_session() as db:
            rows = await db.execute(
                select(Call.agent_id, func.count(Call.id)).where(Call.agent_id.is_not(None)).group_by(Call.agent_id)
            )
            return {agent_id: count for agent_id, count in rows.all()}


class LeadRepo:
    @staticmethod
    async def create(**fields: Any) -> Lead:
        async with get_session() as db:
            lead = Lead(**fields)
            db.add(lead)
            await db.commit()
            return lead

    @staticmethod
    async def count() -> int:
        async with get_session() as db:
            return (await db.execute(select(func.count(Lead.id)))).scalar() or 0
