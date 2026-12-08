"""
Campaign storage: `campaigns` (one document per campaign) and
`campaign_contacts` (one per person to call).

Every state change on a contact is a single conditional update keyed on
its attempt number. The dialer, the bot and Twilio's status callback can
all report on the same attempt; only the first report settles it, and a
late report about an old attempt changes nothing.
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Dict, Iterable, List, Optional

from pymongo import ASCENDING, DESCENDING, ReturnDocument
from pymongo.asynchronous.database import AsyncDatabase

from app.campaigns.importer import ParsedContact
from app.campaigns.models import (
    ACTIVE_CONTACT_STATUSES,
    OPEN_CONTACT_STATUSES,
    CampaignSettings,
    CampaignStatus,
    ContactStatus,
)
from app.campaigns.policy import Decision
from app.core.store import Doc, db


def _now() -> datetime:
    return datetime.now(timezone.utc)


@dataclass
class Campaign:
    id: str
    name: str
    agent_id: str
    status: CampaignStatus
    settings: CampaignSettings
    created_at: datetime
    updated_at: datetime
    started_at: Optional[datetime] = None
    finished_at: Optional[datetime] = None


def _campaign(doc: Dict[str, Any]) -> Campaign:
    return Campaign(
        id=doc["_id"],
        name=doc["name"],
        agent_id=doc["agent_id"],
        status=doc["status"],
        settings=CampaignSettings.model_validate(doc.get("settings") or {}),
        created_at=doc["created_at"],
        updated_at=doc["updated_at"],
        started_at=doc.get("started_at"),
        finished_at=doc.get("finished_at"),
    )


async def ensure_indexes(database: AsyncDatabase) -> None:
    await database.campaigns.create_index([("status", ASCENDING)])
    await database.campaigns.create_index([("created_at", DESCENDING)])
    contacts = database.campaign_contacts
    await contacts.create_index([("campaign_id", ASCENDING), ("status", ASCENDING), ("next_attempt_at", ASCENDING)])
    await contacts.create_index([("campaign_id", ASCENDING), ("row", ASCENDING)])
    await contacts.create_index([("campaign_id", ASCENDING), ("phone", ASCENDING)], unique=True)
    await contacts.create_index("provider_call_id", sparse=True)
    await contacts.create_index([("status", ASCENDING), ("lease_until", ASCENDING)])


class CampaignRepo:
    @staticmethod
    async def create(name: str, agent_id: str, settings: CampaignSettings) -> Campaign:
        now = _now()
        doc = {
            "_id": uuid.uuid4().hex,
            "name": name,
            "agent_id": agent_id,
            "status": "draft",
            "settings": settings.model_dump(mode="json"),
            "created_at": now,
            "updated_at": now,
        }
        await db().campaigns.insert_one(doc)
        return _campaign(doc)

    @staticmethod
    async def get(campaign_id: str) -> Optional[Campaign]:
        doc = await db().campaigns.find_one({"_id": campaign_id})
        return _campaign(doc) if doc else None

    @staticmethod
    async def list(status: Optional[Iterable[str]] = None) -> List[Campaign]:
        query = {"status": {"$in": list(status)}} if status else {}
        cursor = db().campaigns.find(query).sort("created_at", DESCENDING)
        return [_campaign(d) async for d in cursor]

    @staticmethod
    async def update(
        campaign_id: str,
        *,
        name: Optional[str] = None,
        agent_id: Optional[str] = None,
        settings: Optional[CampaignSettings] = None,
    ) -> Optional[Campaign]:
        values: Dict[str, Any] = {"updated_at": _now()}
        if name is not None:
            values["name"] = name
        if agent_id is not None:
            values["agent_id"] = agent_id
        if settings is not None:
            values["settings"] = settings.model_dump(mode="json")
        doc = await db().campaigns.find_one_and_update(
            {"_id": campaign_id}, {"$set": values}, return_document=ReturnDocument.AFTER
        )
        return _campaign(doc) if doc else None

    @staticmethod
    async def transition(campaign_id: str, to: CampaignStatus, allowed_from: Iterable[str]) -> Optional[Campaign]:
        """Move to `to` only from one of `allowed_from`; None if it wasn't in one."""
        now = _now()
        values: Dict[str, Any] = {"status": to, "updated_at": now}
        if to == "running":
            values["started_at"] = now
        if to in ("completed", "cancelled"):
            values["finished_at"] = now
        doc = await db().campaigns.find_one_and_update(
            {"_id": campaign_id, "status": {"$in": list(allowed_from)}},
            {"$set": values},
            return_document=ReturnDocument.AFTER,
        )
        return _campaign(doc) if doc else None

    @staticmethod
    async def delete(campaign_id: str) -> bool:
        result = await db().campaigns.delete_one({"_id": campaign_id})
        await db().campaign_contacts.delete_many({"campaign_id": campaign_id})
        return result.deleted_count > 0

    @staticmethod
    async def stats(campaign_ids: List[str]) -> Dict[str, Dict[str, Any]]:
        """{campaign_id: {"total", "statuses": {status: n}, "outcomes": {outcome: n}}}."""
        out: Dict[str, Dict[str, Any]] = {cid: {"total": 0, "statuses": {}, "outcomes": {}} for cid in campaign_ids}
        pipeline = [
            {"$match": {"campaign_id": {"$in": campaign_ids}}},
            {"$group": {"_id": {"c": "$campaign_id", "s": "$status", "o": "$outcome"}, "n": {"$sum": 1}}},
        ]
        async for row in await db().campaign_contacts.aggregate(pipeline):
            stats = out[row["_id"]["c"]]
            status, outcome, n = row["_id"]["s"], row["_id"].get("o"), row["n"]
            stats["total"] += n
            stats["statuses"][status] = stats["statuses"].get(status, 0) + n
            if outcome:
                stats["outcomes"][outcome] = stats["outcomes"].get(outcome, 0) + n
        return out


class ContactRepo:
    @staticmethod
    async def add(campaign_id: str, contacts: List[ParsedContact], first_attempt_at: datetime) -> int:
        if not contacts:
            return 0
        now = _now()
        docs = [
            {
                "_id": uuid.uuid4().hex,
                "campaign_id": campaign_id,
                "row": c.row,
                "phone": c.phone,
                "variables": c.variables,
                "status": "queued",
                "attempts": 0,
                "next_attempt_at": first_attempt_at,
                "call_ids": [],
                "created_at": now,
                "updated_at": now,
            }
            for c in contacts
        ]
        await db().campaign_contacts.insert_many(docs, ordered=False)
        return len(docs)

    @staticmethod
    async def phones(campaign_id: str) -> set[str]:
        cursor = db().campaign_contacts.find({"campaign_id": campaign_id}, {"phone": 1})
        return {d["phone"] async for d in cursor}

    @staticmethod
    async def get(contact_id: str) -> Optional[Doc]:
        doc = await db().campaign_contacts.find_one({"_id": contact_id})
        return Doc(doc) if doc else None

    @staticmethod
    async def list(
        campaign_id: str, status: Optional[str] = None, skip: int = 0, limit: int = 100
    ) -> tuple[List[Doc], int]:
        query: Dict[str, Any] = {"campaign_id": campaign_id}
        if status:
            query["status"] = status
        total = await db().campaign_contacts.count_documents(query)
        cursor = db().campaign_contacts.find(query).sort("row", ASCENDING).skip(skip).limit(limit)
        return [Doc(d) async for d in cursor], total

    @staticmethod
    async def all(campaign_id: str) -> List[Doc]:
        cursor = db().campaign_contacts.find({"campaign_id": campaign_id}).sort("row", ASCENDING)
        return [Doc(d) async for d in cursor]

    @staticmethod
    async def delete_queued(campaign_id: str) -> int:
        """Remove contacts that were never dialled (editing a draft's list)."""
        result = await db().campaign_contacts.delete_many(
            {"campaign_id": campaign_id, "status": "queued", "attempts": 0}
        )
        return result.deleted_count

    @staticmethod
    async def count(campaign_id: str, statuses: Iterable[str]) -> int:
        return await db().campaign_contacts.count_documents(
            {"campaign_id": campaign_id, "status": {"$in": list(statuses)}}
        )

    @staticmethod
    async def dialed_since(campaign_id: str, since: datetime) -> int:
        return await db().campaign_contacts.count_documents(
            {"campaign_id": campaign_id, "last_dialed_at": {"$gte": since}}
        )

    @staticmethod
    async def claim_next(campaign_id: str, now: datetime, lease_until: datetime) -> Optional[Doc]:
        """Atomically take the next due contact for dialling and count the attempt."""
        doc = await db().campaign_contacts.find_one_and_update(
            {"campaign_id": campaign_id, "status": "queued", "next_attempt_at": {"$lte": now}},
            {
                "$set": {"status": "dialing", "lease_until": lease_until, "last_dialed_at": now, "updated_at": now},
                "$unset": {"provider_call_id": ""},
                "$inc": {"attempts": 1},
            },
            sort=[("next_attempt_at", ASCENDING), ("row", ASCENDING)],
            return_document=ReturnDocument.AFTER,
        )
        return Doc(doc) if doc else None

    @staticmethod
    async def set_provider_call(contact_id: str, attempt: int, provider_call_id: str) -> None:
        await db().campaign_contacts.update_one(
            {"_id": contact_id, "attempts": attempt, "status": "dialing"},
            {"$set": {"provider_call_id": provider_call_id, "updated_at": _now()}},
        )

    @staticmethod
    async def by_provider_call(provider_call_id: str) -> Optional[Doc]:
        doc = await db().campaign_contacts.find_one({"provider_call_id": provider_call_id})
        return Doc(doc) if doc else None

    @staticmethod
    async def mark_in_call(contact_id: str, attempt: int, call_id: str, lease_until: datetime) -> bool:
        result = await db().campaign_contacts.update_one(
            {"_id": contact_id, "attempts": attempt, "status": {"$in": list(ACTIVE_CONTACT_STATUSES)}},
            {
                "$set": {"status": "in_call", "last_call_id": call_id, "lease_until": lease_until, "updated_at": _now()},
                "$addToSet": {"call_ids": call_id},
            },
        )
        return result.modified_count > 0

    @staticmethod
    async def settle(
        contact_id: str,
        attempt: int,
        decision: Decision,
        result: str,
        extra: Optional[Dict[str, Any]] = None,
    ) -> bool:
        """Record how attempt `attempt` ended. False if it was already settled."""
        values: Dict[str, Any] = {
            "status": decision.status,
            "last_result": result,
            "next_attempt_at": decision.next_attempt_at,
            "updated_at": _now(),
            **(extra or {}),
        }
        outcome = await db().campaign_contacts.update_one(
            {"_id": contact_id, "attempts": attempt, "status": {"$in": list(ACTIVE_CONTACT_STATUSES)}},
            {"$set": values, "$unset": {"lease_until": ""}},
        )
        return outcome.modified_count > 0

    @staticmethod
    async def expired_leases(now: datetime, limit: int = 100) -> List[Doc]:
        cursor = db().campaign_contacts.find(
            {"status": {"$in": list(ACTIVE_CONTACT_STATUSES)}, "lease_until": {"$lt": now}}
        ).limit(limit)
        return [Doc(d) async for d in cursor]

    @staticmethod
    async def cancel_open(campaign_id: str) -> int:
        """Cancel every contact still waiting for a call."""
        result = await db().campaign_contacts.update_many(
            {"campaign_id": campaign_id, "status": "queued"},
            {"$set": {"status": "cancelled", "next_attempt_at": None, "updated_at": _now()}},
        )
        return result.modified_count

    @staticmethod
    async def requeue(contact_id: str, statuses: Iterable[ContactStatus], at: datetime) -> bool:
        """Put a finished contact back in the queue (call again)."""
        result = await db().campaign_contacts.update_one(
            {"_id": contact_id, "status": {"$in": list(statuses)}},
            {"$set": {"status": "queued", "next_attempt_at": at, "updated_at": _now()}},
        )
        return result.modified_count > 0


__all__ = ["Campaign", "CampaignRepo", "ContactRepo", "ensure_indexes", "OPEN_CONTACT_STATUSES"]
