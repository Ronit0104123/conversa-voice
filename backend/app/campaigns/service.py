"""
Campaign lifecycle and the hooks calls report into.

    draft ──start──▶ running ──pause──▶ paused ──start──▶ running
      │                 │ (no contacts left)                │
      └──cancel──▶ cancelled ◀──cancel──┴──▶ completed      │
                                       ◀──cancel────────────┘

The dialer (app/campaigns/dialer.py) places calls for running campaigns.
The bot reports when a call connects and ends; Twilio's status callback
reports calls that never connected.
"""
from __future__ import annotations

import hashlib
import hmac
import os
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Optional, Tuple

import structlog

from app import telephony
from app.agents.repo import AgentRepo
from app.campaigns import policy
from app.campaigns.importer import ImportResult, parse_contacts
from app.campaigns.models import (
    EDITABLE_CAMPAIGN_STATUSES,
    OPEN_CONTACT_STATUSES,
    AttemptResult,
    CampaignSettings,
)
from app.campaigns.repo import Campaign, CampaignRepo, ContactRepo
from app.core.store import Doc

logger = structlog.get_logger(__name__)

# How long a contact may sit in "dialing" before we assume the status
# callback was lost, and the slack added to the agent's max call length.
DIAL_LEASE = timedelta(minutes=3)
CALL_LEASE_SLACK = timedelta(minutes=2)


class CampaignError(Exception):
    def __init__(self, message: str, status_code: int = 409) -> None:
        super().__init__(message)
        self.status_code = status_code


def _now() -> datetime:
    return datetime.now(timezone.utc)


# ── dial tokens ───────────────────────────────────────────────────────────────

_process_secret = secrets.token_bytes(32)


def _signing_key() -> bytes:
    configured = os.getenv("CAMPAIGN_SIGNING_SECRET") or os.getenv("ADMIN_TOKEN")
    return configured.encode() if configured else _process_secret


def dial_token(contact_id: str, attempt: int) -> str:
    message = f"{contact_id}:{attempt}".encode()
    return hmac.new(_signing_key(), message, hashlib.sha256).hexdigest()[:40]


def verify_dial_token(contact_id: str, attempt: int, token: str) -> bool:
    return bool(token) and hmac.compare_digest(dial_token(contact_id, attempt), token)


# ── campaigns ─────────────────────────────────────────────────────────────────

async def _campaign_or_404(campaign_id: str) -> Campaign:
    campaign = await CampaignRepo.get(campaign_id)
    if campaign is None:
        raise CampaignError("Campaign not found", 404)
    return campaign


async def _check_agent(agent_id: str) -> None:
    agent = await AgentRepo.get(agent_id)
    if agent is None or agent.archived:
        raise CampaignError("That agent doesn't exist or is archived.", 422)


def _require_editable(campaign: Campaign) -> None:
    if campaign.status not in EDITABLE_CAMPAIGN_STATUSES:
        raise CampaignError(f"A {campaign.status} campaign can't be changed. Pause it first.")


async def create(name: str, agent_id: str, settings: CampaignSettings) -> Campaign:
    await _check_agent(agent_id)
    return await CampaignRepo.create(name, agent_id, settings)


async def update(
    campaign_id: str,
    *,
    name: Optional[str] = None,
    agent_id: Optional[str] = None,
    settings: Optional[CampaignSettings] = None,
) -> Campaign:
    campaign = await _campaign_or_404(campaign_id)
    _require_editable(campaign)
    if agent_id is not None and agent_id != campaign.agent_id:
        await _check_agent(agent_id)
    updated = await CampaignRepo.update(campaign_id, name=name, agent_id=agent_id, settings=settings)
    if updated is None:
        raise CampaignError("Campaign not found", 404)
    return updated


async def import_contacts(
    campaign_id: str,
    filename: str,
    content: bytes,
    *,
    phone_column: Optional[str] = None,
    default_country_code: str = "91",
) -> Tuple[ImportResult, int]:
    campaign = await _campaign_or_404(campaign_id)
    _require_editable(campaign)
    result = parse_contacts(
        filename,
        content,
        phone_column=phone_column,
        default_country_code=default_country_code,
        existing_phones=await ContactRepo.phones(campaign_id),
    )
    added = await ContactRepo.add(campaign_id, result.contacts, first_attempt_at=_now())
    logger.info("campaign.contacts_imported", campaign_id=campaign_id, added=added, rejected=len(result.errors))
    return result, added


async def clear_contacts(campaign_id: str) -> int:
    campaign = await _campaign_or_404(campaign_id)
    _require_editable(campaign)
    return await ContactRepo.delete_queued(campaign_id)


async def start(campaign_id: str) -> Campaign:
    campaign = await _campaign_or_404(campaign_id)
    if campaign.status not in EDITABLE_CAMPAIGN_STATUSES:
        raise CampaignError(f"A {campaign.status} campaign can't be started.")
    missing = telephony.missing_settings()
    if missing:
        raise CampaignError("Phone calls aren't set up on this server. Missing: " + ", ".join(missing), 422)
    if not (campaign.settings.from_number or telephony.default_from_number()):
        raise CampaignError("Set a caller ID: the campaign's from number or TWILIO_FROM_NUMBER.", 422)
    if await ContactRepo.count(campaign_id, ["queued"]) == 0:
        raise CampaignError("There's nobody left to call. Upload contacts first.", 422)
    await _check_agent(campaign.agent_id)
    started = await CampaignRepo.transition(campaign_id, "running", EDITABLE_CAMPAIGN_STATUSES)
    if started is None:
        raise CampaignError("The campaign changed while starting it; reload and try again.")
    logger.info("campaign.started", campaign_id=campaign_id)
    return started


async def pause(campaign_id: str) -> Campaign:
    paused = await CampaignRepo.transition(campaign_id, "paused", ["running"])
    if paused is None:
        await _campaign_or_404(campaign_id)
        raise CampaignError("Only a running campaign can be paused.")
    # Calls already ringing or in progress finish normally.
    return paused


async def cancel(campaign_id: str) -> Campaign:
    cancelled = await CampaignRepo.transition(campaign_id, "cancelled", ["draft", "running", "paused"])
    if cancelled is None:
        await _campaign_or_404(campaign_id)
        raise CampaignError("This campaign has already finished.")
    await ContactRepo.cancel_open(campaign_id)
    return cancelled


async def delete(campaign_id: str) -> None:
    campaign = await _campaign_or_404(campaign_id)
    if campaign.status == "running" or await ContactRepo.count(campaign_id, ["dialing", "in_call"]):
        raise CampaignError("Pause the campaign and let its live calls finish before deleting it.")
    await CampaignRepo.delete(campaign_id)


async def complete_if_done(campaign_id: str) -> bool:
    if await ContactRepo.count(campaign_id, OPEN_CONTACT_STATUSES):
        return False
    return await CampaignRepo.transition(campaign_id, "completed", ["running"]) is not None


# ── attempts ──────────────────────────────────────────────────────────────────

async def settle_attempt(
    contact: Doc,
    result: AttemptResult,
    extra: Optional[Dict[str, Any]] = None,
    *,
    now: Optional[datetime] = None,
    retryable: bool = True,
) -> bool:
    campaign = await CampaignRepo.get(contact.campaign_id)
    if campaign is None:
        return False
    now = now or _now()
    decision = policy.decide(result, contact.attempts, campaign.settings, now)
    if decision.status == "queued" and not retryable:
        decision = policy.Decision("failed")
    if decision.status == "queued" and campaign.status == "cancelled":
        decision = policy.Decision("cancelled")
    settled = await ContactRepo.settle(contact.id, contact.attempts, decision, result, extra)
    if settled:
        logger.info(
            "campaign.attempt_settled",
            campaign_id=campaign.id,
            contact_id=contact.id,
            attempt=contact.attempts,
            result=result,
            status=decision.status,
        )
        await complete_if_done(campaign.id)
    return settled


async def contact_for_call(contact_id: str, attempt: Any, token: Any) -> Optional[Tuple[Campaign, Doc]]:
    """The campaign and contact behind an outbound call's stream parameters,
    or None if the token doesn't check out or the attempt isn't live."""
    try:
        attempt = int(attempt)
    except (TypeError, ValueError):
        return None
    if not isinstance(token, str) or not verify_dial_token(contact_id, attempt, token):
        return None
    contact = await ContactRepo.get(contact_id)
    if contact is None or contact.attempts != attempt or contact.status not in ("dialing", "in_call"):
        return None
    campaign = await CampaignRepo.get(contact.campaign_id)
    return (campaign, contact) if campaign else None


async def call_started(contact: Doc, call_id: str, max_duration_secs: int) -> None:
    lease = _now() + timedelta(seconds=max_duration_secs) + CALL_LEASE_SLACK
    await ContactRepo.mark_in_call(contact.id, contact.attempts, call_id, lease)


async def call_finished(
    contact: Doc,
    call_id: str,
    *,
    outcome: Optional[str],
    caller_turns: int,
    analysis: Optional[Dict[str, Any]],
) -> None:
    result = policy.result_from_call(outcome, caller_turns)
    extra: Dict[str, Any] = {"last_call_id": call_id}
    if analysis:
        extra["outcome"] = analysis.get("outcome")
        extra["analysis"] = analysis.get("fields") or {}
        extra["summary"] = analysis.get("summary")
    await settle_attempt(contact, result, extra)


async def provider_status(provider_call_id: str, status: str) -> None:
    """A status callback from the carrier for a call we placed."""
    contact = await ContactRepo.by_provider_call(provider_call_id)
    if contact is None:
        return
    result = policy.PROVIDER_RESULTS.get(status)
    if result:
        await settle_attempt(contact, result)
    elif status == "completed" and contact.status == "dialing":
        # Answered and hung up, but our media stream never started.
        await settle_attempt(contact, "failed")


async def recover_expired(now: Optional[datetime] = None) -> int:
    """Settle attempts whose lease ran out (a lost callback or a crashed call)."""
    now = now or _now()
    recovered = 0
    for contact in await ContactRepo.expired_leases(now):
        result: AttemptResult = "no_answer" if contact.status == "dialing" else "failed"
        if await settle_attempt(contact, result, now=now):
            recovered += 1
    return recovered

