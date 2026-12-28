"""
Tools an agent can call: the built-in end_call plus one function per webhook
tool in the agent's config.

Webhook tools (see WebhookTool in app/agents/schema.py): the runtime sends the
arguments to the tool's URL and hands the JSON response back to the LLM.
  POST  body {"tool", "arguments", "call": {"id", "agent_id", "variables"}}
  GET   arguments as query parameters (plus tool / call_id / agent_id)
A non-JSON body is wrapped as {"result": text}. Timeouts, HTTP errors and
network errors become an {"error": ...} result so the agent can tell the
caller; a tool never raises into the pipeline.

What the agent says while a tool runs (speak_on_start, the filler) is
app/agent/fillers.py. What the browser sees is a short action card per call (tool name + a one-line
detail such as "200 · 180 ms"), never raw arguments or results.
"""
from __future__ import annotations

import json
import re
import time
from datetime import date
from typing import Any, Awaitable, Callable, Dict, List, Mapping, Optional, Tuple

import httpx
import structlog
from pipecat.adapters.schemas.function_schema import FunctionSchema
from pipecat.adapters.schemas.tools_schema import ToolsSchema
from pipecat.frames.frames import EndWorkerFrame, FunctionCallResultProperties, TTSSpeakFrame
from pipecat.processors.frameworks.rtvi.frames import RTVIServerMessageFrame
from pipecat.services.llm_service import FunctionCallParams

from app.agent.booking import BookingGuard
from app.agent.order_privacy import private_reply
from app.agent.order_replies import asks_about_arrival, explicitly_reconfirms, local_receipts, next_weekday, receipt, requested_weekday, unasked_delivery_day
from app.agent.state import CallState, OrderUpdates
from app.agents.schema import AgentConfig, WebhookTool

logger = structlog.get_logger(__name__)

ToolHandler = Callable[[FunctionCallParams], Awaitable[None]]

# Longest tool response (characters) passed back to the LLM; keeps a chatty API
# from flooding the context.
MAX_RESULT_CHARS = 4000

# The caller is signing off: only then may the agent hang up.
_CLOSING = re.compile(
    r"(?:^|[\s,.!।])(?:bye(?: bye)?|goodbye|thank(?:s| you)(?: so much| very much)?(?: for (?:your |the )?help)?|dhanyavaad|dhanyavad|"
    r"shukriya|धन्यवाद|शुक्रिया|बाय|अलविदा|that['’]?s (?:all|it|everything)|nothing else|बस इतना ही|"
    # "nothing more needed" and wishing the agent a good day back
    r"(?:कुछ और|और कुछ|कुछ)(?: मदद| भी)? (?:नहीं|नही) चाहिए|(?:kuch aur|aur kuch|kuch)(?: madad| bhi)? nahi?n? chahiye|"
    r"(?:धन्यवाद|शुक्रिया)[\s,.!।]+(?:नमस्ते|आपका भी(?: (?:शुभ दिन हो|दिन शुभ रहे))?)|"
    r"दिन शुभ हो|शुभ दिन|have a (?:good|nice|great|lovely) day(?: too)?|you too|take care|"
    r"फिर मिलते हैं|फिर मिलेंगे|फिर बात (?:करेंगे|होगी)|see you)"
    r"(?: जी| ji)?[\s.,!।]*$",
    re.I,
)
_STOP_CALL = re.compile(
    r"(?:^|[.,!।]\s*)(?:कृपया )?(?:(?:कॉल|call) (?:बंद|खत्म|ख़त्म) (?:करें|कर दो|कर दीजिए)|"
    r"(?:मुझे )?परेशान (?:मत|न) (?:करें|करो)|(?:please )?(?:end the call|hang up))[.!। ]*$", re.I,
)
_DECLINE = re.compile(r"(?:no|nope|nothing|nahi|नहीं|नही|और कुछ नहीं|बस)(?: जी| ji)?[\s.,!।]*", re.I)
_CALL_BACK_LATER = re.compile(
    r"(?:(?:thanks|thank you)[.,! ]+)?i(?:['’]ll| will) call (?:you )?back later"
    r"(?: when you have (?:more |the )?(?:details|information))?[.! ]*", re.I,
)
# An explicit thanks and a decision to ask in person can close a menu
# enquiry. Require the whole statement so an extra question keeps the call open.
_CHECK_IN_PERSON = re.compile(
    r"(?:(?:okay|ok|alright)[.,! ]+)?(?:thanks|thank you)(?: for (?:your |the )?help)?[.,! ]+"
    r"i(?:['’]ll| will) (?:ask(?: the (?:kitchen|staff|manager))?|check with the (?:kitchen|staff|manager)) (?:when I (?:visit|arrive)|in person)[.! ]*",
    re.I,
)
_FAREWELL = re.compile(
    r"\b(goodbye|bye|have a (great|wonderful|good|nice|lovely) (day|evening)|take care)\b|धन्यवाद|अलविदा|शुक्रिया",
    re.I,
)


def caller_is_done(text: str) -> bool:
    """A negative answer inside a correction is not permission to hang up."""
    text = (text or "").strip()
    return bool(
        _CLOSING.search(text) or _STOP_CALL.search(text) or _DECLINE.fullmatch(text)
        or _CALL_BACK_LATER.fullmatch(text) or _CHECK_IN_PERSON.fullmatch(text)
    )


def order_tool_selector(tools: ToolsSchema) -> Callable[[str], ToolsSchema]:
    """Avoid generating a hangup that the handler would reject during a write."""
    during_order = ToolsSchema(standard_tools=[t for t in tools.standard_tools if t.name != "end_call"])

    def select(caller: str) -> ToolsSchema:
        # "Please confirm my order, thanks" still requires a tool result.
        # The hangup handler would reject a simultaneous farewell and force
        # another round of generation. Offer it again on a separate sign-off.
        if not caller_is_done(caller) or re.search(
            r"\b(?:confirm|cancel|reschedule|change|update|address)\b|भेज|बदल|रद्द|पता|कन्फर्म", caller, re.I
        ):
            return during_order
        return tools

    return select


def closing_words(farewell: str, messages: list) -> str:
    """An English acknowledgment alone needn't switch a Hindi call to English."""
    caller = next((m.get("content") for m in reversed(messages) if m.get("role") == "user"), "")
    if not re.fullmatch(r"thank(?:s| you)[.!, ]*", str(caller).strip(), re.I):
        return farewell
    previous = next((m["content"] for m in reversed(messages)
                     if m.get("role") == "assistant" and m.get("content")), "")
    if re.search(r"[\u0900-\u097f]", str(previous)) and re.fullmatch(
        r"(?:goodbye|bye|thank you|you['’]re welcome|have a (?:great|nice|good) day|[!,. ])+", farewell, re.I
    ):
        return "धन्यवाद, अलविदा।"
    return farewell


def mutual_goodbye(reply: str, caller: str) -> bool:
    return caller_is_done(caller) and "?" not in reply and bool(_FAREWELL.search(reply))


# ── helpers ───────────────────────────────────────────────────────────────────

def _state(params: FunctionCallParams) -> CallState:
    return params.app_resources


async def _action(
    params: FunctionCallParams,
    title: str,
    detail: str = "",
    *,
    kind: str = "tool",
    outcome: Optional[str] = None,
    stage: Optional[str] = None,
    data: Optional[Dict[str, Any]] = None,
    **stage_detail: Any,
) -> None:
    """Record a sanitized action card on the call report + show it live in the web UI."""
    state = _state(params)
    card = {"type": "action", "kind": kind, "title": title, "detail": detail}
    state.actions.append(card)
    record = state.record
    if stage:
        record.mark_stage(stage, **stage_detail)
    if outcome:
        record.set_outcome(outcome)
    record.add_line("tool", title, data={**card, **(data or {})})
    if params.pipeline_worker is not None:
        await params.pipeline_worker.queue_frames([RTVIServerMessageFrame(data=card)])


def _last_caller_text(params: FunctionCallParams) -> Optional[str]:
    """The caller's latest message, lower-cased; None without a conversation."""
    if params.context is None:
        return None
    try:
        messages = params.context.get_messages()
    except Exception:
        return ""
    return next((str(m.get("content", "")) for m in reversed(messages) if m.get("role") == "user"), "").lower()


def agent_turns(messages: List[Dict[str, Any]]) -> int:
    """How many times the agent has spoken: assistant messages with text
    (a tool-call message on its own doesn't count)."""
    return sum(1 for m in messages if m.get("role") == "assistant" and m.get("content"))


def too_early(tool: WebhookTool, turns: int) -> Optional[Dict[str, str]]:
    """The refusal for a tool called before its `min_agent_turns`, else None."""
    if turns >= tool.min_agent_turns:
        return None
    return {
        "error": "too_early",
        "instruction": f"Don't call {tool.name} yet. First tell the caller what you're about to do and wait for their answer.",
    }


# ── built-in: end_call ────────────────────────────────────────────────────────

END_CALL_SCHEMA = FunctionSchema(
    name="end_call",
    description="End the call once its purpose is done and you've said goodbye, or the caller wants to go.",
    properties={
        "farewell": {
            "type": "string",
            "description": "A short, warm goodbye to speak before hanging up, in the language you've been speaking.",
        }
    },
    required=["farewell"],
)


def _tools_still_running(params: FunctionCallParams) -> List[str]:
    """The other tools from the same reply that haven't finished. Pipecat
    starts every call in a reply at once, so they're all registered by the
    time any of them runs."""
    running = getattr(params.llm, "_function_call_tasks", None) or {}
    me = getattr(params, "tool_call_id", None)
    return [item.function_name for task, item in running.items() if not task.done() and item.tool_call_id != me]


async def end_call(params: FunctionCallParams) -> None:
    """Hang up, but only once the caller has signalled they're done.

    Models sometimes call end_call mid-conversation; the guard sends them back
    to ask whether there's anything else instead of cutting the caller off.
    Nor does it hang up alongside another tool: the farewell was written
    before that tool's result, so "your order is cancelled" could be a lie.
    """
    farewell = str(params.arguments.get("farewell") or "Thanks for calling. Goodbye!").strip()
    busy = _tools_still_running(params)
    if busy:
        await params.result_callback(
            {
                "error": "tool_still_running",
                "instruction": f"Do not hang up yet. Wait for the {busy[0]} result, tell the caller how it went, then end the call.",
            }
        )
        return
    last = _last_caller_text(params)
    if last is not None and not caller_is_done(last):
        await params.result_callback(
            {
                "error": "caller_not_done",
                "instruction": "Do not hang up yet. Respond briefly to the last request. If the task is finished, thank them and pause without asking more questions.",
            }
        )
        return
    if params.context is not None:
        farewell = closing_words(farewell, params.context.get_messages())
    state = _state(params)
    state.ending = True
    await _action(params, "Call ended", "", kind="end", stage="ended_by_agent")
    await params.result_callback({"ended": True}, properties=FunctionCallResultProperties(run_llm=False))
    if params.llm is not None:
        await params.llm.push_frame(TTSSpeakFrame(farewell))
        await params.llm.push_frame(EndWorkerFrame(reason="agent ended the call"))


# ── webhook tools ─────────────────────────────────────────────────────────────

def _schema(tool: WebhookTool) -> FunctionSchema:
    params = tool.parameters or {}
    properties = params.get("properties") if isinstance(params.get("properties"), dict) else {}
    required = [r for r in params.get("required") or [] if r in properties]
    return FunctionSchema(name=tool.name, description=tool.description or tool.name, properties=properties, required=required)


def _query_value(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (dict, list)):
        return json.dumps(value, separators=(",", ":"))
    return str(value)


def _parse_body(response: httpx.Response) -> Any:
    text = response.text
    try:
        body = response.json()
    except ValueError:
        return {"result": text[:MAX_RESULT_CHARS]}
    if len(text) > MAX_RESULT_CHARS:
        return {"result": text[:MAX_RESULT_CHARS], "truncated": True}
    return body if isinstance(body, dict) else {"result": body}


async def call_webhook(
    tool: WebhookTool,
    arguments: Mapping[str, Any],
    call: Dict[str, Any],
    *,
    transport: Optional[httpx.AsyncBaseTransport] = None,
) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """Run one webhook tool. Returns (result for the LLM, meta for the call log).

    Never raises: every failure is an {"error": ...} result.
    """
    args = dict(arguments or {})
    headers = {"Accept": "application/json", **tool.headers}
    started = time.perf_counter()
    meta: Dict[str, Any] = {"ok": False, "status": None}
    try:
        async with httpx.AsyncClient(timeout=tool.timeout_secs, transport=transport, follow_redirects=True) as client:
            if tool.method == "GET":
                query = {k: _query_value(v) for k, v in args.items() if v is not None}
                query.setdefault("tool", tool.name)
                query.setdefault("call_id", str(call.get("id") or ""))
                if call.get("agent_id"):
                    query.setdefault("agent_id", str(call["agent_id"]))
                response = await client.get(tool.url, params=query, headers=headers)
            else:
                body = {"tool": tool.name, "arguments": args, "call": call}
                response = await client.post(tool.url, json=body, headers=headers)
        meta["status"] = response.status_code
        result = _parse_body(response)
        if response.is_success:
            # Demo tools return actionable validation errors in a 200 body.
            # Keep the result for a retry, but never report a rejected action as done.
            if result.get("error") or result.get("ok") is False or result.get("success") is False:
                meta["error"] = "tool_rejected"
            else:
                meta["ok"] = True
        else:
            result = {"error": f"The tool returned HTTP {response.status_code}.", "response": result}
            meta["error"] = f"http_{response.status_code}"
    except httpx.TimeoutException:
        result = {"error": f"The tool timed out after {tool.timeout_secs:g} seconds."}
        meta["error"] = "timeout"
    except httpx.HTTPError as e:
        result = {"error": "The tool could not be reached."}
        meta["error"] = type(e).__name__
    except Exception as e:  # bad URL, invalid header values, …
        logger.exception("tool.webhook_failed", tool=tool.name)
        result = {"error": "The tool failed."}
        meta["error"] = type(e).__name__
    meta["duration_ms"] = round((time.perf_counter() - started) * 1000)
    return result, meta


async def guarded_webhook(
    tool: WebhookTool, arguments: Mapping[str, Any], call: Dict[str, Any],
    booking: BookingGuard, order: OrderUpdates, messages: list, *, transport: Optional[httpx.AsyncBaseTransport] = None,
) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    if tool.name == "update_order":
        variables = call.get("variables") or {}
        assigned = str(variables.get("order_id") or "").strip().casefold()
        requested = str(arguments.get("order_id") or "").strip().casefold()
        customer = variables.get("customer_name") if assigned else None
        action = str(arguments.get("action") or "").strip().lower()
        async with order.lock:
            # A tool may have been queued just before a denial or while a
            # previous decision was still being written to the order system.
            if customer and private_reply(messages, customer):
                refusal = {"error": "unverified_recipient", "instruction": "Do not discuss or change this order."}
                return refusal, {"ok": False, "error": refusal["error"], "status": None, "duration_ms": 0}
            same_order = bool(assigned) and requested in ("", assigned)
            if (order.today and order.last_action == "cancel" and action != "cancel"
                    and not (action == "confirm" and same_order and explicitly_reconfirms(messages))):
                refusal = {
                    "error": "order_cancelled",
                    "instruction": "The order remains cancelled. Do not reopen it without an explicit request to confirm.",
                }
                return refusal, {"ok": False, "error": refusal["error"], "status": None, "duration_ms": 0}
            if action == "reschedule" and order.today and asks_about_arrival(messages):
                refusal = {
                    "error": "delivery_question",
                    "instruction": "No change made. Answer with the scheduled day and clarify before changing delivery.",
                }
                return refusal, {"ok": False, "error": refusal["error"], "status": None, "duration_ms": 0}
            if action == "reschedule" and order.today and unasked_delivery_day(messages, arguments.get("delivery_date")):
                refusal = {
                    "error": "delivery_day_unclear",
                    "instruction": "No change made. The caller said to confirm and never mentioned this date. "
                                   "Ask whether to keep the scheduled day or which other day they want, then wait.",
                }
                return refusal, {"ok": False, "error": refusal["error"], "status": None, "duration_ms": 0}
            if action == "reschedule" and order.today and (day := requested_weekday(messages)):
                try:
                    delivery = date.fromisoformat(str(arguments.get("delivery_date")))
                except ValueError:
                    delivery = None
                expected = next_weekday(day, order.today)
                if delivery != expected:
                    target = f"{day} ({expected.isoformat()})"
                    refusal = {
                        "error": "delivery_day_mismatch",
                        "instruction": f"No change made. Retry with {target}, the requested delivery day. Never substitute a different day.",
                    }
                    return refusal, {"ok": False, "error": refusal["error"], "status": None, "duration_ms": 0}
            if same_order and action == "confirm" and order.last_action == "reschedule":
                # A reschedule already commits the order for the new day.
                # A plain confirmation cannot describe a different date.
                return {
                    "already_applied": True,
                    "status": "rescheduled",
                    "delivery_date": order.delivery_date,
                    "instruction": "Delivery is already confirmed for this date. Do not update it again.",
                }, {"ok": True, "reused": True}
            if same_order and action in ("confirm", "cancel") and order.last_action == action:
                # Keep the original successful tool log and its reason intact.
                return {
                    "already_applied": True,
                    "action": action,
                    "instruction": "This action already succeeded. Do not repeat it.",
                }, {"ok": True, "reused": True}
            result, meta = await call_webhook(tool, arguments, call, transport=transport)
            if meta["ok"] and same_order:
                order.last_action = action
                if action == "reschedule":
                    order.delivery_date = str(result.get("delivery_date") or arguments.get("delivery_date") or "")
            return result, meta
    if tool.name != "book_appointment":
        return await call_webhook(tool, arguments, call, transport=transport)
    if str(arguments.get("name", "")).strip().casefold() in {"unknown", "n/a", "not provided", "tbd"}:
        refusal = {"error": "missing_name", "instruction": "Ask the caller for their name before booking."}
        return refusal, {"ok": False, "error": refusal["error"], "status": None, "duration_ms": 0}
    refusal = booking.begin(messages)
    if refusal:
        return refusal, {"ok": False, "error": refusal["error"], "status": None, "duration_ms": 0}
    result, meta = await call_webhook(tool, arguments, call, transport=transport)
    # Only a definitive rejection permits retry. A timeout or cancellation
    # may still have committed the appointment on the remote calendar.
    if meta.get("error") == "tool_rejected":
        booking.locked = False
    return result, meta


def transcript_arguments(arguments: Any) -> Dict[str, Any]:
    """A tool call's arguments as kept on the transcript: scalars only, long
    values cut short. Post-call analysis reads them to know what was done."""
    if not isinstance(arguments, dict):
        return {}
    kept: Dict[str, Any] = {}
    for key, value in list(arguments.items())[:12]:
        if isinstance(value, str):
            kept[str(key)] = value[:200]
        elif isinstance(value, (int, float, bool)) or value is None:
            kept[str(key)] = value
    return kept


def _card_detail(meta: Dict[str, Any]) -> str:
    ms = f"{meta['duration_ms']} ms"
    if meta["ok"]:
        return f"{meta['status']} · {ms}"
    if meta.get("error") == "tool_rejected":
        return f"Rejected · {ms}"
    if meta.get("error") == "timeout":
        return f"Timed out · {ms}"
    if meta.get("status"):
        return f"Failed ({meta['status']}) · {ms}"
    return f"Failed · {ms}"


def make_webhook_handler(
    tool: WebhookTool, *, transport: Optional[httpx.AsyncBaseTransport] = None, direct_receipt: bool = False,
) -> ToolHandler:
    async def handler(params: FunctionCallParams) -> None:
        state = _state(params)
        if tool.min_agent_turns and params.context is not None:
            refusal = too_early(tool, agent_turns(params.context.get_messages()))
            if refusal:
                logger.info("tool.too_early", tool=tool.name)
                await params.result_callback(refusal)
                return
        call = {"id": state.session_id, "agent_id": state.agent_id, "variables": dict(state.variables)}
        result, meta = await guarded_webhook(
            tool, params.arguments, call, state.booking, state.order,
            params.context.get_messages() if params.context is not None else [], transport=transport,
        )
        if meta.get("reused"):
            await params.result_callback(result)
            return
        log = {
            "tool": tool.name,
            "ok": meta["ok"],
            "status": meta["status"],
            "duration_ms": meta["duration_ms"],
            "arguments": transcript_arguments(params.arguments),
        }
        if meta["ok"]:
            await _action(params, tool.name, _card_detail(meta), outcome="tool_used", stage="tool_called", data=log, name=tool.name)
        else:
            logger.warning("tool.webhook_error", tool=tool.name, error=meta.get("error"), status=meta["status"])
            await _action(
                params, tool.name, _card_detail(meta), stage="tool_failed", data={**log, "error": meta.get("error")},
                name=tool.name, error=meta.get("error"),
            )
        say = result.get("say") if meta["ok"] and isinstance(result, dict) else None
        if (direct_receipt and not say and meta["ok"] and result.get("updated") is True
                and params.context is not None and not _tools_still_running(params)):
            action = params.arguments.get("action")
            statuses = {"confirm": "confirmed", "cancel": "cancelled", "reschedule": "rescheduled"}
            if (action in statuses and result.get("status") == statuses[action]
                    and (action != "reschedule" or result.get("delivery_date") == params.arguments.get("delivery_date"))):
                say = receipt(params.context.get_messages(), action, result.get("delivery_date"))
        if isinstance(say, str) and say.strip() and params.llm is not None:
            # The endpoint wrote the reply itself: speak it now and skip a second
            # LLM round (saves ~1 s on every tool turn). It still joins the context.
            await params.result_callback(result, properties=FunctionCallResultProperties(run_llm=False))
            await params.llm.push_frame(TTSSpeakFrame(say.strip()[:500]))
            return
        await params.result_callback(result)

    handler.__name__ = f"webhook_{tool.name}"
    return handler


# ── assembly ──────────────────────────────────────────────────────────────────

def build_tools(
    config: AgentConfig, *, transport: Optional[httpx.AsyncBaseTransport] = None
) -> Tuple[Optional[ToolsSchema], Dict[str, ToolHandler]]:
    """(tools advertised to the LLM, name → handler to register) for an agent.

    Returns (None, {}) when the agent has no tools at all.
    """
    schemas: list[FunctionSchema] = []
    handlers: Dict[str, ToolHandler] = {}
    for tool in config.tools:
        if not tool.enabled:
            continue
        schemas.append(_schema(tool))
        handlers[tool.name] = make_webhook_handler(tool, transport=transport, direct_receipt=local_receipts(config))
    if config.call.end_call_enabled:
        schemas.append(END_CALL_SCHEMA)
        handlers["end_call"] = end_call
    return (ToolsSchema(standard_tools=schemas) if schemas else None), handlers


def register_tools(llm: Any, config: AgentConfig, handlers: Dict[str, ToolHandler]) -> None:
    """Register handlers on the LLM service with per-tool call options."""
    timeouts = {t.name: t.timeout_secs for t in config.tools}
    for name, handler in handlers.items():
        if name == "end_call":
            # Must finish (and say goodbye) even if the caller talks over it.
            llm.register_function(name, handler, cancel_on_interruption=False)
        else:
            # A little over the HTTP timeout, so the request's own timeout
            # produces the (friendlier) error result first.
            llm.register_function(name, handler, timeout_secs=timeouts.get(name, 10) + 5)
