"""Demo CRM: stores the leads the lead-qualification agent captures."""
from __future__ import annotations

from typing import Any, Dict, List

from fastapi import APIRouter, Request

from app.api.demo_tools import common

router = APIRouter()

MAX_LEADS = 500
FIELDS = ("company", "need", "budget", "timeline", "decision_maker", "interest", "next_step", "email", "phone")
INTEREST = {"hot", "warm", "cold"}
NEXT_STEPS = {"meeting_booked", "send_info", "callback", "not_interested"}

leads: List[Dict[str, Any]] = []


def reset() -> None:
    leads.clear()


@router.post("/save_lead")
async def save_lead(request: Request):
    args = await common.arguments(request)
    name = common.text(args, "name")
    if not name:
        return common.error("missing_name", "Ask for the caller's name before saving the lead.")
    lead = {"name": name, **{k: v for k in FIELDS if (v := common.text(args, k))}}
    for key, allowed in (("interest", INTEREST), ("next_step", NEXT_STEPS)):
        if key in lead:
            lead[key] = lead[key].lower()
            if lead[key] not in allowed:
                return common.error(f"invalid_{key}", f"{key} must be one of: {', '.join(sorted(allowed))}.")
    leads.append(lead)
    del leads[:-MAX_LEADS]
    return {"saved": True}
