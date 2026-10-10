"""
Agent storage: the `agents` row (current config + deployment settings) and an
immutable `agent_versions` row for every config that was ever saved.

Configs are validated with AgentConfig on the way in and on the way out, so the
runtime and the API only ever see a well-formed AgentConfig.
"""
from __future__ import annotations

import re
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from sqlalchemy import delete, select, update

from app.agents.schema import AgentConfig
from app.core.store import Agent, AgentVersion, get_session


@dataclass
class AgentRecord:
    id: str
    name: str
    description: str
    config: AgentConfig
    version: int
    is_public: bool
    phone_numbers: list[str]
    archived: bool
    created_at: datetime
    updated_at: datetime


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _record(row: Agent) -> AgentRecord:
    return AgentRecord(
        id=row.id,
        name=row.name,
        description=row.description or "",
        config=AgentConfig.model_validate(row.config or {}),
        version=row.version or 1,
        is_public=bool(row.is_public),
        phone_numbers=list(row.phone_numbers or []),
        archived=bool(row.archived),
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


async def _transaction(db) -> None:
    """Run the session's statements in one transaction. The Postgres engine is in
    autocommit mode (one round trip per statement); writes that must land
    together (agent + version row) opt back into a real transaction here."""
    if db.bind.dialect.name == "postgresql":
        await db.connection(execution_options={"isolation_level": "READ COMMITTED"})


def _dump(config: AgentConfig) -> Dict[str, Any]:
    return config.model_dump(mode="json")


def phone_key(number: str) -> str:
    """Comparable form of a phone number: its last 10 digits.

    "+91 98765 43210", "098765-43210" and "9876543210" all match, so carriers'
    differing country-code / trunk-prefix formats don't break inbound routing.
    """
    return re.sub(r"\D", "", number or "")[-10:]


def clean_phone_numbers(numbers: Optional[List[str]]) -> list[str]:
    """Trimmed, non-empty, de-duplicated (by phone_key), original order kept."""
    out: list[str] = []
    seen: set[str] = set()
    for raw in numbers or []:
        number = str(raw).strip()
        key = phone_key(number)
        if number and key and key not in seen:
            seen.add(key)
            out.append(number)
    return out


class AgentRepo:
    @staticmethod
    async def get(agent_id: str) -> AgentRecord | None:
        """The agent, archived or not."""
        async with get_session() as db:
            row = await db.get(Agent, agent_id)
            return _record(row) if row else None

    @staticmethod
    async def by_phone_number(number: str) -> AgentRecord | None:
        """The non-archived agent that answers calls to `number` (last 10 digits match)."""
        key = phone_key(number)
        if not key:
            return None
        async with get_session() as db:
            rows = await db.execute(
                select(Agent).where(Agent.archived.is_(False)).order_by(Agent.updated_at.desc())
            )
            for row in rows.scalars():
                if any(phone_key(n) == key for n in row.phone_numbers or []):
                    return _record(row)
        return None

    @staticmethod
    async def list(include_archived: bool = False) -> list[AgentRecord]:
        """Most recently updated first."""
        query = select(Agent).order_by(Agent.updated_at.desc())
        if not include_archived:
            query = query.where(Agent.archived.is_(False))
        async with get_session() as db:
            return [_record(r) for r in (await db.execute(query)).scalars()]

    @staticmethod
    async def create(
        name: str,
        description: str = "",
        config: AgentConfig | None = None,
        is_public: bool = False,
        phone_numbers: Optional[List[str]] = None,
        agent_id: Optional[str] = None,
    ) -> AgentRecord:
        """Insert the agent at version 1 together with its first version row."""
        config = config or AgentConfig()
        now = _now()
        row = Agent(
            id=agent_id or uuid.uuid4().hex,
            name=name,
            description=description or "",
            config=_dump(config),
            version=1,
            is_public=is_public,
            phone_numbers=clean_phone_numbers(phone_numbers),
            archived=False,
            created_at=now,
            updated_at=now,
        )
        async with get_session() as db:
            await _transaction(db)
            db.add(row)
            await db.flush()  # the agent first, so a duplicate id fails before the version row
            db.add(AgentVersion(agent_id=row.id, version=1, config=row.config, created_at=now))
            await db.commit()
        return _record(row)

    @staticmethod
    async def update(
        agent_id: str,
        *,
        name: Optional[str] = None,
        description: Optional[str] = None,
        config: AgentConfig | None = None,
        is_public: Optional[bool] = None,
        phone_numbers: Optional[List[str]] = None,
        archived: Optional[bool] = None,
    ) -> AgentRecord | None:
        """Change the given fields. A config that differs from the current one
        bumps `version` and stores a new agent_versions row; re-saving an
        identical config is a no-op for the version history."""
        async with get_session() as db:
            await _transaction(db)
            current = await db.get(Agent, agent_id)
            if current is None:
                return None
            now = _now()
            values: Dict[str, Any] = {"updated_at": now}
            if name is not None:
                values["name"] = name
            if description is not None:
                values["description"] = description
            if is_public is not None:
                values["is_public"] = is_public
            if phone_numbers is not None:
                values["phone_numbers"] = clean_phone_numbers(phone_numbers)
            if archived is not None:
                values["archived"] = archived

            new_config = _dump(config) if config is not None else None
            if new_config is not None and new_config != _dump(AgentConfig.model_validate(current.config or {})):
                values["config"] = new_config
                # Atomic increment: two concurrent saves get distinct versions.
                result = await db.execute(
                    update(Agent)
                    .where(Agent.id == agent_id)
                    .values(version=Agent.version + 1, **values)
                    .returning(Agent.version)
                )
                version = result.scalar_one()
                db.add(AgentVersion(agent_id=agent_id, version=version, config=new_config, created_at=now))
            else:
                await db.execute(update(Agent).where(Agent.id == agent_id).values(**values))
            await db.commit()
            db.expunge_all()
            row = await db.get(Agent, agent_id)
            return _record(row) if row else None

    @staticmethod
    async def versions(agent_id: str) -> list[dict]:
        """[{version, created_at}] newest first."""
        async with get_session() as db:
            rows = await db.execute(
                select(AgentVersion.version, AgentVersion.created_at)
                .where(AgentVersion.agent_id == agent_id)
                .order_by(AgentVersion.version.desc())
            )
            return [{"version": v, "created_at": at} for v, at in rows.all()]

    @staticmethod
    async def get_version(agent_id: str, version: int) -> AgentConfig | None:
        async with get_session() as db:
            row = (
                await db.execute(
                    select(AgentVersion.config).where(
                        AgentVersion.agent_id == agent_id, AgentVersion.version == version
                    )
                )
            ).scalar_one_or_none()
            return AgentConfig.model_validate(row) if row is not None else None

    @staticmethod
    async def delete(agent_id: str) -> bool:
        """Hard-delete the agent and its version history (its calls are kept)."""
        async with get_session() as db:
            await _transaction(db)
            result = await db.execute(delete(Agent).where(Agent.id == agent_id))
            await db.execute(delete(AgentVersion).where(AgentVersion.agent_id == agent_id))
            await db.commit()
            return (result.rowcount or 0) > 0
