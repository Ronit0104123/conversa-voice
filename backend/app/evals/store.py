"""Eval suites and runs in MongoDB (collections eval_suites and eval_runs)."""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from pymongo import DESCENDING

from app.core.store import _new_id, _utcnow, db

# A run's list view leaves out the simulated calls themselves.
_SUMMARY = {"report.runs": 0, "candidate": 0}


def _public(doc: Dict[str, Any]) -> Dict[str, Any]:
    out = {k: v for k, v in doc.items() if k != "_id"}
    out["id"] = doc["_id"]
    for key in ("started_at", "finished_at", "updated_at"):
        if out.get(key):
            out[key] = out[key].isoformat()
    return out


class EvalSuiteRepo:
    @staticmethod
    async def get(agent_id: str) -> Optional[Dict[str, Any]]:
        doc = await db().eval_suites.find_one({"_id": agent_id})
        return _public(doc) if doc else None

    @staticmethod
    async def save(agent_id: str, yaml_text: str) -> None:
        await db().eval_suites.replace_one(
            {"_id": agent_id}, {"_id": agent_id, "yaml": yaml_text, "updated_at": _utcnow()}, upsert=True
        )


async def delete_for_agent(agent_id: str) -> None:
    await db().eval_suites.delete_one({"_id": agent_id})
    await db().eval_runs.delete_many({"agent_id": agent_id})


class EvalRunRepo:
    @staticmethod
    async def create(agent_id: str, agent_version: int, total: int, **fields: Any) -> str:
        run_id = _new_id()
        await db().eval_runs.insert_one(
            {
                "_id": run_id,
                "agent_id": agent_id,
                "agent_version": agent_version,
                "status": "running",
                "progress": {"done": 0, "passed": 0, "total": total},
                "started_at": _utcnow(),
                **fields,
            }
        )
        return run_id

    @staticmethod
    async def progress(run_id: str, done: int, passed: int) -> None:
        # $max: concurrent scenarios can land their updates out of order.
        await db().eval_runs.update_one({"_id": run_id}, {"$max": {"progress.done": done, "progress.passed": passed}})

    @staticmethod
    async def update(run_id: str, **fields: Any) -> None:
        await db().eval_runs.update_one({"_id": run_id}, {"$set": fields})

    @staticmethod
    async def finish(run_id: str, **fields: Any) -> None:
        await EvalRunRepo.update(run_id, **fields, finished_at=_utcnow())

    @staticmethod
    async def get(run_id: str) -> Optional[Dict[str, Any]]:
        doc = await db().eval_runs.find_one({"_id": run_id})
        return _public(doc) if doc else None

    @staticmethod
    async def recent(agent_id: str, limit: int = 20) -> List[Dict[str, Any]]:
        cursor = db().eval_runs.find({"agent_id": agent_id}, _SUMMARY).sort("started_at", DESCENDING).limit(limit)
        return [_public(doc) async for doc in cursor]
