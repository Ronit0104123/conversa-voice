"""
Conversa Ai — persistence layer (SQLAlchemy async, PostgreSQL via asyncpg).

Schema:
  sessions      — one row per call (timing, channel, providers, outcome)
  turns         — one row per user→bot exchange (latency headline)
  metrics       — per-stage timing rows for each turn (TTFB, TTFA, …)
  usage         — token/character usage per turn per service
  transcript    — ordered call transcript: caller, agent and tool events
  patients      — demo practice-management records the agent can look up
  appointments  — bookings created / changed by the agent
  leads         — "book a demo" requests from the landing page

PostgreSQL is the database (set DATABASE_URL). Without it a local SQLite file
is used as a dev fallback; the models use no engine-specific types.
"""
from __future__ import annotations

import asyncio
import os
import statistics
import uuid
from datetime import date, datetime, timezone
from typing import Any, Dict, List, Optional

from sqlalchemy import (
    JSON,
    Boolean,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    func,
    inspect,
    select,
    text,
    update,
)
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from app.config import database_url


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _new_id() -> str:
    return str(uuid.uuid4())


# ── ORM Models ────────────────────────────────────────────────────────────────

class Base(DeclarativeBase):
    pass


class Session(Base):
    """One voice call session."""
    __tablename__ = "sessions"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=_new_id)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, index=True)
    ended_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    channel: Mapped[str] = mapped_column(String, default="web")  # web | phone
    caller: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    provider_mode: Mapped[str] = mapped_column(String, default="mock")
    stt_provider: Mapped[str] = mapped_column(String, default="mock")
    llm_provider: Mapped[str] = mapped_column(String, default="mock")
    tts_provider: Mapped[str] = mapped_column(String, default="mock")
    stt_model: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    llm_model: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    tts_model: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    live_confirmed: Mapped[bool] = mapped_column(Boolean, default=False)
    turn_count: Mapped[int] = mapped_column(Integer, default=0)
    # booked | rescheduled | cancelled | refill | transferred | info | abandoned
    outcome: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    duration_secs: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    estimated_cost_usd: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    latency_p50_ms: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    latency_p95_ms: Mapped[Optional[float]] = mapped_column(Float, nullable=True)


class Turn(Base):
    """One user→bot exchange."""
    __tablename__ = "turns"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=_new_id)
    session_id: Mapped[str] = mapped_column(String, ForeignKey("sessions.id"), nullable=False, index=True)
    turn_number: Mapped[int] = mapped_column(Integer, nullable=False)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    ended_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    user_text: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    bot_text: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    # Headline: user last word → first bot audio (ms). This is the main number.
    user_to_bot_latency_ms: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    was_interrupted: Mapped[bool] = mapped_column(Boolean, default=False)


class Metric(Base):
    """Per-stage timing metric for one turn (stt_ttfb, llm_ttfb, tts_ttfb, …)."""
    __tablename__ = "metrics"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=_new_id)
    turn_id: Mapped[str] = mapped_column(String, ForeignKey("turns.id"), nullable=False, index=True)
    stage: Mapped[str] = mapped_column(String, nullable=False)
    value_ms: Mapped[float] = mapped_column(Float, nullable=False)
    processor: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    model: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    extra: Mapped[Optional[Dict]] = mapped_column(JSON, nullable=True)


class Usage(Base):
    """Token/character/audio-second usage per turn per service."""
    __tablename__ = "usage"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=_new_id)
    turn_id: Mapped[str] = mapped_column(String, ForeignKey("turns.id"), nullable=False, index=True)
    service: Mapped[str] = mapped_column(String, nullable=False)  # stt | llm | tts
    processor: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    model: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    prompt_tokens: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    completion_tokens: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    total_tokens: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    cache_read_tokens: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    cache_creation_tokens: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    tts_characters: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    stt_audio_seconds: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    estimated_cost_usd: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class TranscriptEntry(Base):
    """One line of the call transcript (caller, agent, or tool event)."""
    __tablename__ = "transcript"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    session_id: Mapped[str] = mapped_column(String, ForeignKey("sessions.id"), nullable=False, index=True)
    role: Mapped[str] = mapped_column(String, nullable=False)  # user | assistant | tool
    text: Mapped[str] = mapped_column(Text, nullable=False)
    data: Mapped[Optional[Dict]] = mapped_column(JSON, nullable=True)
    interrupted: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class Patient(Base):
    """Demo patient record (stands in for the EHR / PM system)."""
    __tablename__ = "patients"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=_new_id)
    first_name: Mapped[str] = mapped_column(String, nullable=False)
    last_name: Mapped[str] = mapped_column(String, nullable=False)
    dob: Mapped[date] = mapped_column(Date, nullable=False)
    phone: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    insurance: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    primary_provider_id: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    medications: Mapped[Optional[List]] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class Appointment(Base):
    """A booked visit."""
    __tablename__ = "appointments"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=_new_id)
    patient_id: Mapped[str] = mapped_column(String, ForeignKey("patients.id"), nullable=False, index=True)
    provider_id: Mapped[str] = mapped_column(String, nullable=False)
    visit_type: Mapped[str] = mapped_column(String, nullable=False)
    reason: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    # Naive local clinic time (clinic.yaml timezone)
    starts_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, index=True)
    minutes: Mapped[int] = mapped_column(Integer, default=20)
    status: Mapped[str] = mapped_column(String, default="booked")  # booked | cancelled
    source: Mapped[str] = mapped_column(String, default="seed")  # seed | voice_agent
    session_id: Mapped[Optional[str]] = mapped_column(String, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)


class Lead(Base):
    """A 'book a demo' request from the landing page."""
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


_init_lock = asyncio.Lock()
_SCHEMA_LOCK_ID = 727_274  # pg_advisory_lock key: one instance migrates/seeds at a time


async def init_db() -> None:
    """Connect, create tables (idempotent) and seed demo data. Safe to call repeatedly."""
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
                    await conn.run_sync(Base.metadata.create_all)
                    await conn.run_sync(_add_missing_columns)
                _engine, _session_factory = engine, factory
                from app.clinic.seed import seed_demo_data

                await seed_demo_data()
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

class SessionRepo:
    """CRUD helpers for Session rows."""

    @staticmethod
    async def create(session_id: str, **fields: Any) -> Session:
        async with get_session() as db:
            existing = await db.get(Session, session_id)
            if existing:
                return existing
            s = Session(id=session_id, **fields)
            db.add(s)
            await db.commit()
            return s

    @staticmethod
    async def set_outcome(session_id: str, outcome: str) -> None:
        # Earlier outcomes win over weaker ones (a booking beats "info").
        priority = ["transferred", "booked", "rescheduled", "cancelled", "refill", "info"]
        async with get_session() as db:
            s = await db.get(Session, session_id)
            if not s:
                return
            current = s.outcome
            if current is None or priority.index(outcome) < priority.index(current):
                s.outcome = outcome
                await db.commit()

    @staticmethod
    async def end(session_id: str) -> None:
        async with get_session() as db:
            s = await db.get(Session, session_id)
            if not s or s.ended_at:
                return
            latencies = list(
                (
                    await db.execute(
                        select(Turn.user_to_bot_latency_ms).where(
                            Turn.session_id == session_id,
                            Turn.user_to_bot_latency_ms.is_not(None),
                        )
                    )
                ).scalars()
            )
            cost = (
                await db.execute(
                    select(func.sum(Usage.estimated_cost_usd))
                    .join(Turn, Turn.id == Usage.turn_id)
                    .where(Turn.session_id == session_id)
                )
            ).scalar()
            now = _utcnow()
            started = s.started_at if s.started_at.tzinfo else s.started_at.replace(tzinfo=timezone.utc)
            s.ended_at = now
            s.duration_secs = round((now - started).total_seconds(), 1)
            s.latency_p50_ms = statistics.median(latencies) if latencies else None
            s.latency_p95_ms = (
                sorted(latencies)[min(len(latencies) - 1, int(len(latencies) * 0.95))]
                if latencies
                else None
            )
            s.estimated_cost_usd = cost
            if s.outcome is None:
                s.outcome = "info" if s.turn_count else "abandoned"
            await db.commit()

    @staticmethod
    async def get_all(limit: int = 50) -> List[Session]:
        async with get_session() as db:
            result = await db.execute(
                select(Session).order_by(Session.started_at.desc()).limit(limit)
            )
            return list(result.scalars().all())

    @staticmethod
    async def get(session_id: str) -> Optional[Session]:
        async with get_session() as db:
            return await db.get(Session, session_id)


class TurnRepo:
    """CRUD helpers for Turn rows."""

    @staticmethod
    async def create(session_id: str, turn_number: int, turn_id: Optional[str] = None) -> Turn:
        async with get_session() as db:
            t = Turn(id=turn_id or _new_id(), session_id=session_id, turn_number=turn_number)
            db.add(t)
            await db.execute(
                update(Session)
                .where(Session.id == session_id)
                .values(turn_count=Session.turn_count + 1)
            )
            await db.commit()
            return t

    @staticmethod
    async def update(turn_id: str, **values: Any) -> None:
        values = {k: v for k, v in values.items() if v is not None}
        values["ended_at"] = _utcnow()
        async with get_session() as db:
            await db.execute(update(Turn).where(Turn.id == turn_id).values(**values))
            await db.commit()

    @staticmethod
    async def list_for_session(session_id: str) -> List[Turn]:
        async with get_session() as db:
            result = await db.execute(
                select(Turn).where(Turn.session_id == session_id).order_by(Turn.turn_number)
            )
            return list(result.scalars().all())


class MetricRepo:
    @staticmethod
    async def record(turn_id: str, stage: str, value_ms: float, **fields: Any) -> None:
        async with get_session() as db:
            db.add(Metric(turn_id=turn_id, stage=stage, value_ms=value_ms, **fields))
            await db.commit()

    @staticmethod
    async def list_for_session(session_id: str) -> List[Metric]:
        async with get_session() as db:
            result = await db.execute(
                select(Metric)
                .join(Turn, Turn.id == Metric.turn_id)
                .where(Turn.session_id == session_id)
                .order_by(Metric.recorded_at)
            )
            return list(result.scalars().all())


class UsageRepo:
    @staticmethod
    async def record(turn_id: str, service: str, **fields: Any) -> None:
        async with get_session() as db:
            db.add(Usage(turn_id=turn_id, service=service, **fields))
            await db.commit()


class TranscriptRepo:
    @staticmethod
    async def add(
        session_id: str,
        role: str,
        text_: str,
        data: Optional[Dict] = None,
        interrupted: bool = False,
    ) -> None:
        async with get_session() as db:
            db.add(
                TranscriptEntry(
                    session_id=session_id, role=role, text=text_, data=data, interrupted=interrupted
                )
            )
            await db.commit()

    @staticmethod
    async def list_for_session(session_id: str) -> List[TranscriptEntry]:
        async with get_session() as db:
            result = await db.execute(
                select(TranscriptEntry)
                .where(TranscriptEntry.session_id == session_id)
                .order_by(TranscriptEntry.id)
            )
            return list(result.scalars().all())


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
