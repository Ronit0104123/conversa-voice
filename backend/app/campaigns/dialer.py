"""
The dialer: a background loop that places calls for running campaigns.

Every few seconds it settles attempts whose lease expired, then for each
running campaign whose call window is open it fills free call slots, up to
the campaign's concurrency and calls-per-minute limits. Contacts are claimed
atomically, so two server processes never dial the same contact.
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from typing import Callable, Optional

import structlog

from app import telephony
from app.campaigns import schedule, service
from app.campaigns.models import ACTIVE_CONTACT_STATUSES
from app.campaigns.repo import Campaign, CampaignRepo, ContactRepo
from app.core.store import Doc, init_db
from app.telephony import OutboundCall, TelephonyError, TelephonyProvider

logger = structlog.get_logger(__name__)

MAX_BACKOFF_SECS = 60.0

ProviderFactory = Callable[[], Optional[TelephonyProvider]]


def _now() -> datetime:
    return datetime.now(timezone.utc)


class Dialer:
    def __init__(
        self,
        provider_factory: ProviderFactory = telephony.get_provider,
        *,
        interval_secs: float = 5.0,
        clock: Callable[[], datetime] = _now,
    ) -> None:
        self._provider_factory = provider_factory
        self._interval = interval_secs
        self._clock = clock
        self._task: Optional[asyncio.Task] = None
        self._stop = asyncio.Event()

    async def tick(self) -> int:
        """One pass over every running campaign; returns how many calls it placed."""
        now = self._clock()
        await service.recover_expired(now)
        provider = self._provider_factory()
        if provider is None:
            return 0
        placed = 0
        for campaign in await CampaignRepo.list(status=["running"]):
            try:
                placed += await self._dial_campaign(provider, campaign, now)
            except Exception:
                logger.exception("dialer.campaign_failed", campaign_id=campaign.id)
        return placed

    async def _free_slots(self, campaign: Campaign, now: datetime) -> int:
        settings = campaign.settings
        active = await ContactRepo.count(campaign.id, ACTIVE_CONTACT_STATUSES)
        started_last_minute = await ContactRepo.dialed_since(campaign.id, now - timedelta(minutes=1))
        return max(0, min(settings.max_concurrent_calls - active, settings.calls_per_minute - started_last_minute))

    async def _dial_campaign(self, provider: TelephonyProvider, campaign: Campaign, now: datetime) -> int:
        if await service.complete_if_done(campaign.id):
            logger.info("campaign.completed", campaign_id=campaign.id)
            return 0
        if not schedule.is_open(campaign.settings.window, now):
            return 0
        placed = 0
        for _ in range(await self._free_slots(campaign, now)):
            contact = await ContactRepo.claim_next(campaign.id, now, now + service.DIAL_LEASE)
            if contact is None:
                break
            await self._place(provider, campaign, contact)
            placed += 1
        return placed

    async def _place(self, provider: TelephonyProvider, campaign: Campaign, contact: Doc) -> None:
        call = OutboundCall(
            to=contact.phone,
            from_number=campaign.settings.from_number or telephony.default_from_number(),
            stream_parameters={
                "contact_id": contact.id,
                "attempt": str(contact.attempts),
                "token": service.dial_token(contact.id, contact.attempts),
            },
            status_callback_url=telephony.status_callback_url(),
        )
        try:
            call_id = await provider.place_call(call)
        except TelephonyError as e:
            logger.warning("dialer.call_failed", contact_id=contact.id, error=str(e)[:200])
            await service.settle_attempt(contact, "failed", {"last_error": str(e)[:300]}, retryable=e.retryable)
            return
        await ContactRepo.set_provider_call(contact.id, contact.attempts, call_id)
        logger.info("dialer.call_placed", campaign_id=campaign.id, contact_id=contact.id, attempt=contact.attempts)

    async def run(self) -> None:
        delay = self._interval
        while not self._stop.is_set():
            try:
                await init_db()
                await self.tick()
                delay = self._interval
            except Exception:
                # Usually the database being unreachable: back off instead of
                # logging a traceback every few seconds.
                logger.exception("dialer.tick_failed", retry_in_secs=delay)
                delay = min(delay * 2, MAX_BACKOFF_SECS)
            try:
                await asyncio.wait_for(self._stop.wait(), timeout=delay)
            except asyncio.TimeoutError:
                pass

    def start(self) -> None:
        if self._task is None or self._task.done():
            self._stop.clear()
            self._task = asyncio.create_task(self.run(), name="campaign-dialer")

    async def stop(self) -> None:
        self._stop.set()
        if self._task is not None:
            await self._task
            self._task = None
