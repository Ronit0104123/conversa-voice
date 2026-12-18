"""Demo order system for cash-on-delivery confirmation calls.

The agent calls update_order once the customer decides. The order id comes
from the arguments, or from the call's variables (the order details passed
when the call starts), so the model can't update the wrong order by
mishearing a number.

No "say" in the responses: these calls are often in Hindi or Hinglish, so
the model words the reply in the customer's language.
"""
from __future__ import annotations

from datetime import timedelta
from typing import Any, Dict

import structlog
from fastapi import APIRouter, Request

from app.api.demo_tools import common

logger = structlog.get_logger(__name__)
router = APIRouter()

RESCHEDULE_WINDOW_DAYS = 7
MIN_ADDRESS_CHARS = 10
STATUS_FOR_ACTION = {
    "confirm": "confirmed",
    "cancel": "cancelled",
    "reschedule": "rescheduled",
    "update_address": "address_updated",
}

orders: Dict[str, Dict[str, Any]] = {}


def reset() -> None:
    orders.clear()


def _validate(action: str, args: Dict[str, Any]) -> Dict[str, Any]:
    """The changes `action` makes, or an error dict."""
    if action == "reschedule":
        raw = common.text(args, "delivery_date")
        day = common.parse_date(raw) if raw else None
        today = common.now().date()
        last = today + timedelta(days=RESCHEDULE_WINDOW_DAYS)
        if day is None:
            return common.error("missing_delivery_date", "Ask which day suits them and pass it as YYYY-MM-DD.")
        if not today < day <= last:
            return common.error(
                "date_out_of_range",
                f"Deliveries can be moved to any day from tomorrow to {common.spoken_day(last)}.",
            )
        return {"delivery_date": day.isoformat(), "delivery_spoken": common.spoken_day(day)}
    if action == "update_address":
        address = common.text(args, "address")
        if len(address) < MIN_ADDRESS_CHARS:
            return common.error("missing_address", "Ask for the full new address, including area and landmark.")
        return {"address": address[:300]}
    if action == "cancel":
        return {"cancel_reason": common.text(args, "reason")[:200]}
    return {}


@router.post("/update_order")
async def update_order(request: Request):
    body = await common.read_body(request)
    args = common.arguments_of(body)
    variables = common.call_variables(body)
    assigned = variables.get("order_id", "").strip()
    requested = common.text(args, "order_id")
    if assigned and requested and assigned.casefold() != requested.casefold():
        return common.error("wrong_order", "Only the order from the call details can be updated.")
    order_id = assigned or requested
    if not order_id:
        return common.error("missing_order_id", "Pass the order_id from the call details.")
    action = common.text(args, "action").lower()
    if action not in STATUS_FOR_ACTION:
        return common.error("invalid_action", "action must be confirm, cancel, reschedule or update_address.")

    changes = _validate(action, args)
    if "error" in changes:
        return changes

    if action == "reschedule":
        # Demo orders are shared across simulated calls. Use this call's
        # scheduled date unless the same caller has already changed it.
        scheduled = variables.get("delivery_date", "").strip().casefold()
        call_id = common.call_id(body)
        previous = orders.get(order_id, {})
        if call_id and call_id == previous.get("rescheduled_by"):
            scheduled = previous["delivery_date"]
        requested_day = common.parse_date(changes["delivery_date"])
        same_day = scheduled == changes["delivery_date"]
        if requested_day:
            today = common.now().date()
            same_day |= scheduled == "tomorrow" and requested_day == today + timedelta(days=1)
            same_day |= scheduled == requested_day.strftime("%A").casefold() and requested_day < today + timedelta(days=7)
        if same_day:
            return common.error(
                "unchanged_delivery_date",
                "Delivery is already scheduled for that day. If the caller accepted it, use confirm. "
                "Otherwise ask which different day they want.",
            )

    order = orders.setdefault(order_id, {"order_id": order_id, "history": []})
    if action == "reschedule":
        order["rescheduled_by"] = call_id
    order.update(changes)
    order["status"] = STATUS_FOR_ACTION[action]
    order["history"].append({"action": action, "at": common.now().isoformat(), **changes})
    logger.info("demo_order_updated", order_id=order_id, status=order["status"])

    result: Dict[str, Any] = {"updated": True, "order_id": order_id, "status": order["status"]}
    if "delivery_date" in changes:
        result["delivery_date"] = changes["delivery_date"]
        result["delivery_spoken"] = changes["delivery_spoken"]
        result["instruction"] = "The order is already confirmed for the new day. Tell them the date and thank them. Do not request another confirmation."
    return result
