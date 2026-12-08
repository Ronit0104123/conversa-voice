"""
Agent storage: the `agents` document (current config + deployment settings) and
an immutable `agent_versions` document for every config that was ever saved.

Configs are validated with AgentConfig on the way in and on the way out, so the
runtime and the API only ever see a well-formed AgentConfig.
"""
from __future__ import annotations

import re
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from pymongo import DESCENDING, ReturnDocument

from app.agents.schema import AgentConfig
from app.core.store import db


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


def _record(doc: Dict[str, Any]) -> AgentRecord:
    return AgentRecord(
        id=doc["_id"],
        name=doc.get("name", ""),
        description=doc.get("description") or "",
        config=AgentConfig.model_validate(doc.get("config") or {}),
        version=doc.get("version") or 1,
        is_public=bool(doc.get("is_public")),
        phone_numbers=list(doc.get("phone_numbers") or []),
        archived=bool(doc.get("archived")),
        created_at=doc.get("created_at"),
        updated_at=doc.get("updated_at"),
    )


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
        doc = await db().agents.find_one({"_id": agent_id})
        return _record(doc) if doc else None

    @staticmethod
    async def by_phone_number(number: str) -> AgentRecord | None:
        """The non-archived agent that answers calls to `number` (last 10 digits match)."""
        key = phone_key(number)
        if not key:
            return None
        doc = await db().agents.find_one(
            {"phone_keys": key, "archived": {"$ne": True}}, sort=[("updated_at", DESCENDING)]
        )
        return _record(doc) if doc else None

    @staticmethod
    async def list(include_archived: bool = False) -> list[AgentRecord]:
        """Most recently updated first."""
        query = {} if include_archived else {"archived": {"$ne": True}}
        cursor = db().agents.find(query).sort("updated_at", DESCENDING)
        return [_record(d) async for d in cursor]

    @staticmethod
    async def create(
        name: str,
        description: str = "",
        config: AgentConfig | None = None,
        is_public: bool = False,
        phone_numbers: Optional[List[str]] = None,
        agent_id: Optional[str] = None,
    ) -> AgentRecord:
        """Insert the agent at version 1 together with its first version document."""
        config = config or AgentConfig()
        now = _now()
        numbers = clean_phone_numbers(phone_numbers)
        doc = {
            "_id": agent_id or uuid.uuid4().hex,
            "name": name,
            "description": description or "",
            "config": _dump(config),
            "version": 1,
            "is_public": is_public,
            "phone_numbers": numbers,
            "phone_keys": [phone_key(n) for n in numbers],
            "archived": False,
            "created_at": now,
            "updated_at": now,
        }
        await db().agents.insert_one(doc)  # duplicate _id raises before any version is written
        await db().agent_versions.insert_one(
            {"agent_id": doc["_id"], "version": 1, "config": doc["config"], "created_at": now}
        )
        return _record(doc)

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
        bumps `version` and stores a new agent_versions document; re-saving an
        identical config is a no-op for the version history."""
        current = await db().agents.find_one({"_id": agent_id})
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
            numbers = clean_phone_numbers(phone_numbers)
            values["phone_numbers"] = numbers
            values["phone_keys"] = [phone_key(n) for n in numbers]
        if archived is not None:
            values["archived"] = archived

        new_config = _dump(config) if config is not None else None
        changed = new_config is not None and new_config != _dump(AgentConfig.model_validate(current.get("config") or {}))
        update: Dict[str, Any] = {"$set": values}
        if changed:
            values["config"] = new_config
            update["$inc"] = {"version": 1}  # atomic: two concurrent saves get distinct versions
        doc = await db().agents.find_one_and_update({"_id": agent_id}, update, return_document=ReturnDocument.AFTER)
        if doc is None:
            return None
        if changed:
            await db().agent_versions.insert_one(
                {"agent_id": agent_id, "version": doc["version"], "config": new_config, "created_at": now}
            )
        return _record(doc)

    @staticmethod
    async def versions(agent_id: str) -> list[dict]:
        """[{version, created_at}] newest first."""
        cursor = db().agent_versions.find({"agent_id": agent_id}, {"version": 1, "created_at": 1}).sort(
            "version", DESCENDING
        )
        return [{"version": d["version"], "created_at": d["created_at"]} async for d in cursor]

    @staticmethod
    async def get_version(agent_id: str, version: int) -> AgentConfig | None:
        doc = await db().agent_versions.find_one({"agent_id": agent_id, "version": version})
        return AgentConfig.model_validate(doc["config"]) if doc else None

    @staticmethod
    async def delete(agent_id: str) -> bool:
        """Hard-delete the agent, its version history and its Copilot chat (its calls are kept)."""
        result = await db().agents.delete_one({"_id": agent_id})
        await db().agent_versions.delete_many({"agent_id": agent_id})
        await db().copilot_chats.delete_one({"_id": agent_id})
        return result.deleted_count > 0
