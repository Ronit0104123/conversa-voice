"""
Campaign endpoints for the Studio.

Campaign lists and progress are readable by viewers (a public Studio shows
them). Contacts hold people's numbers and order details, so reading them,
uploading them and exporting results all need the admin token.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, Field

from app import telephony
from app.agents.repo import AgentRepo
from app.api.auth import is_admin, require_admin, require_viewer
from app.campaigns import service
from app.campaigns.export import contacts_csv
from app.campaigns.importer import MAX_FILE_BYTES, ImportFailed
from app.campaigns.models import CampaignSettings
from app.campaigns.phones import mask_phone
from app.campaigns.repo import Campaign, CampaignRepo, ContactRepo
from app.core.store import Doc, init_db

router = APIRouter(prefix="/api/campaigns", tags=["campaigns"])


async def _db_ready() -> None:
    await init_db()


admin = [Depends(require_admin), Depends(_db_ready)]
viewer = [Depends(require_viewer), Depends(_db_ready)]


def _iso(dt: Optional[datetime]) -> Optional[str]:
    return dt.isoformat() if dt else None


def _campaign_view(c: Campaign, stats: Dict[str, Any], agent_names: Dict[str, str]) -> Dict[str, Any]:
    return {
        "id": c.id,
        "name": c.name,
        "agent_id": c.agent_id,
        "agent_name": agent_names.get(c.agent_id),
        "status": c.status,
        "settings": c.settings.model_dump(mode="json"),
        "created_at": _iso(c.created_at),
        "updated_at": _iso(c.updated_at),
        "started_at": _iso(c.started_at),
        "finished_at": _iso(c.finished_at),
        "stats": stats,
    }


def _contact_view(c: Doc) -> Dict[str, Any]:
    return {
        "id": c.id,
        "row": c.row,
        "phone": c.phone,
        "variables": c.variables or {},
        "status": c.status,
        "attempts": c.attempts or 0,
        "next_attempt_at": _iso(c.next_attempt_at),
        "last_result": c.last_result,
        "last_error": c.last_error,
        "outcome": c.outcome,
        "analysis": c.analysis or {},
        "summary": c.summary,
        "last_call_id": c.last_call_id,
        "call_ids": c.call_ids or [],
        "updated_at": _iso(c.updated_at),
    }


async def _agent_names() -> Dict[str, str]:
    return {a.id: a.name for a in await AgentRepo.list(include_archived=True)}


async def _view(campaign: Campaign) -> Dict[str, Any]:
    stats = (await CampaignRepo.stats([campaign.id]))[campaign.id]
    return _campaign_view(campaign, stats, await _agent_names())


async def _get_or_404(campaign_id: str) -> Campaign:
    campaign = await CampaignRepo.get(campaign_id)
    if campaign is None:
        raise HTTPException(status_code=404, detail="Campaign not found")
    return campaign


async def _run(action):
    try:
        return await action
    except service.CampaignError as e:
        raise HTTPException(status_code=e.status_code, detail=str(e)) from e


class CampaignCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    agent_id: str = Field(min_length=1)
    settings: CampaignSettings = Field(default_factory=CampaignSettings)


class CampaignUpdate(BaseModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=120)
    agent_id: Optional[str] = None
    settings: Optional[CampaignSettings] = None


@router.get("/telephony", dependencies=[Depends(require_viewer)])
async def telephony_status():
    return telephony.status()


@router.get("", dependencies=viewer)
async def list_campaigns():
    campaigns = await CampaignRepo.list()
    stats = await CampaignRepo.stats([c.id for c in campaigns])
    names = await _agent_names()
    return {"campaigns": [_campaign_view(c, stats[c.id], names) for c in campaigns]}


@router.post("", status_code=201, dependencies=admin)
async def create_campaign(body: CampaignCreate):
    campaign = await _run(service.create(body.name.strip(), body.agent_id, body.settings))
    return await _view(campaign)


@router.get("/{campaign_id}", dependencies=viewer)
async def get_campaign(campaign_id: str):
    return await _view(await _get_or_404(campaign_id))


@router.put("/{campaign_id}", dependencies=admin)
async def update_campaign(campaign_id: str, body: CampaignUpdate):
    campaign = await _run(
        service.update(
            campaign_id,
            name=body.name.strip() if body.name else None,
            agent_id=body.agent_id,
            settings=body.settings,
        )
    )
    return await _view(campaign)


@router.delete("/{campaign_id}", dependencies=admin)
async def delete_campaign(campaign_id: str):
    await _run(service.delete(campaign_id))
    return {"ok": True}


@router.post("/{campaign_id}/start", dependencies=admin)
async def start_campaign(campaign_id: str):
    return await _view(await _run(service.start(campaign_id)))


@router.post("/{campaign_id}/pause", dependencies=admin)
async def pause_campaign(campaign_id: str):
    return await _view(await _run(service.pause(campaign_id)))


@router.post("/{campaign_id}/cancel", dependencies=admin)
async def cancel_campaign(campaign_id: str):
    return await _view(await _run(service.cancel(campaign_id)))


@router.post("/{campaign_id}/contacts", dependencies=admin)
async def upload_contacts(
    campaign_id: str,
    file: UploadFile = File(...),
    phone_column: Optional[str] = Form(default=None),
    default_country_code: str = Form(default="91", pattern=r"^\+?\d{1,4}$"),
):
    content = await file.read(MAX_FILE_BYTES + 1)
    try:
        result, added = await _run(
            service.import_contacts(
                campaign_id,
                file.filename or "",
                content,
                phone_column=phone_column or None,
                default_country_code=default_country_code,
            )
        )
    except ImportFailed as e:
        raise HTTPException(status_code=422, detail=str(e)) from e
    return {
        "added": added,
        "rejected": len(result.errors),
        "errors": [{"row": e.row, "reason": e.reason, "value": e.value} for e in result.errors[:100]],
        "columns": result.columns,
        "phone_column": result.phone_column,
        "variables": [c for c in result.columns if c != result.phone_column],
    }


@router.delete("/{campaign_id}/contacts", dependencies=admin)
async def clear_contacts(campaign_id: str):
    removed = await _run(service.clear_contacts(campaign_id))
    return {"removed": removed}


@router.get("/{campaign_id}/contacts", dependencies=viewer)
async def list_contacts(
    campaign_id: str, request: Request, status: Optional[str] = None, skip: int = 0, limit: int = 100
):
    await _get_or_404(campaign_id)
    contacts, total = await ContactRepo.list(campaign_id, status or None, max(0, skip), max(1, min(limit, 500)))
    rows = [_contact_view(c) for c in contacts]
    if not is_admin(request):
        # Read-only viewers see progress, not people's details.
        for row in rows:
            row["phone"] = mask_phone(row["phone"])
            row["variables"] = {}
            row["summary"] = None
    return {"contacts": rows, "total": total}


@router.get("/{campaign_id}/export", dependencies=admin)
async def export_results(campaign_id: str):
    campaign = await _get_or_404(campaign_id)
    body = contacts_csv(await ContactRepo.all(campaign_id))
    filename = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in campaign.name)[:60] or "campaign"
    return Response(
        content=body,
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{filename}-results.csv"'},
    )
