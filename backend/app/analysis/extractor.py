"""
Post-call analysis: turn a transcript into the structured fields the agent
declares (AgentConfig.analysis), e.g. {"disposition": "rescheduled",
"new_delivery_date": "2026-12-12"}.

The model is asked for JSON, and everything it returns is checked against
the field definitions: unknown keys are dropped, a choice outside its list
becomes null, booleans and numbers are coerced. A field the model can't
fill is null, never a guess we can't tell apart from a real answer.
"""
from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Optional

import httpx
import structlog

from app import llm
from app.agents.schema import AgentConfig, AnalysisConfig, AnalysisField

logger = structlog.get_logger(__name__)

_MAX_TRANSCRIPT_CHARS = 12_000
_TRUE = {"true", "yes", "y", "1", "haan", "ha"}
_FALSE = {"false", "no", "n", "0", "nahi"}


def format_transcript(lines: List[Dict[str, Any]]) -> str:
    out = []
    for line in lines:
        role, text = line.get("role"), (line.get("text") or "").strip()
        if not text:
            continue
        if role == "user":
            out.append(f"Caller: {text}")
        elif role == "assistant":
            out.append(f"Agent: {text}{' [interrupted]' if line.get('interrupted') else ''}")
        elif role == "tool":
            data = line.get("data") or {}
            status = "ok" if data.get("ok", True) else f"failed ({data.get('error') or 'error'})"
            args = ", ".join(f"{k}={v}" for k, v in (data.get("arguments") or {}).items())
            out.append(f"[tool {text}{f'({args})' if args else ''}: {status}]")
    text = "\n".join(out)
    # Keep the end of very long calls: that's where the outcome is.
    return text if len(text) <= _MAX_TRANSCRIPT_CHARS else "…\n" + text[-_MAX_TRANSCRIPT_CHARS:]


def _describe(f: AnalysisField) -> str:
    kind = {
        "text": "string or null",
        "boolean": "true, false or null",
        "number": "number or null",
        "choice": "one of " + ", ".join(json.dumps(c) for c in f.choices) + ", or null",
    }[f.type]
    return f'- "{f.name}" ({kind}): {f.description or f.name}'


def build_messages(cfg: AnalysisConfig, transcript: str, variables: Dict[str, str]) -> List[Dict[str, str]]:
    keys = [_describe(f) for f in cfg.fields]
    if cfg.summary:
        keys.append('- "summary" (string): one or two plain sentences on what happened and what was agreed.')
    context = "\n".join(f"{k}: {v}" for k, v in variables.items() if k not in ("today", "now"))
    system = (
        "You read transcripts of phone calls made by a voice agent and extract facts as JSON.\n"
        "Return one JSON object with exactly these keys:\n" + "\n".join(keys) + "\n\n"
        "Rules: use only what the transcript says. If something wasn't said or settled, use null. "
        "The caller may speak Hindi, English or a mix; write text values in English. "
        "Dates as YYYY-MM-DD when the transcript gives a day."
    )
    if any({"wrong_person", "callback_requested"}.issubset(f.choices) for f in cfg.fields):
        system += (
            " First identify who answered. If someone else answered and offered a callback time, "
            "choose wrong_person. Only the intended customer can request a callback_requested outcome."
        )
    user = (f"Call context:\n{context}\n\n" if context else "") + f"Transcript:\n{transcript}"
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]


def _json_object(raw: str) -> Dict[str, Any]:
    raw = (raw or "").strip()
    try:
        value = json.loads(raw)
    except ValueError:
        match = re.search(r"\{.*\}", raw, re.S)
        if not match:
            return {}
        try:
            value = json.loads(match.group(0))
        except ValueError:
            return {}
    return value if isinstance(value, dict) else {}


def coerce(f: AnalysisField, value: Any) -> Any:
    if value is None:
        return None
    if f.type == "choice":
        wanted = str(value).strip().lower()
        return next((c for c in f.choices if c.lower() == wanted), None)
    if f.type == "boolean":
        if isinstance(value, bool):
            return value
        word = str(value).strip().lower()
        return True if word in _TRUE else False if word in _FALSE else None
    if f.type == "number":
        if isinstance(value, bool):
            return None
        try:
            return float(value) if "." in str(value) else int(str(value).replace(",", ""))
        except ValueError:
            return None
    text = str(value).strip()
    return text[:500] if text and text.lower() not in ("null", "none", "n/a") else None


def parse_result(cfg: AnalysisConfig, raw: str) -> Dict[str, Any]:
    data = _json_object(raw)
    result: Dict[str, Any] = {"fields": {f.name: coerce(f, data.get(f.name)) for f in cfg.fields}}
    if cfg.summary:
        summary = data.get("summary")
        result["summary"] = str(summary).strip()[:1000] if summary else None
    if cfg.outcome_field:
        result["outcome"] = result["fields"].get(cfg.outcome_field)
    return result


_ORDER_STATUSES = {
    "confirm": "confirmed",
    "cancel": "cancelled",
    "reschedule": "rescheduled",
    "update_address": "address_updated",
}


def _order_result(cfg: AnalysisConfig, transcript: List[Dict[str, Any]]) -> dict:
    """The last successful order action outranks model guesses and failed retries."""
    if cfg.outcome_field != "disposition":
        return {}
    fields = {f.name: f for f in cfg.fields}
    for line in reversed(transcript):
        data = line.get("data") or {}
        if line.get("role") != "tool" or data.get("ok") is not True:
            continue
        if (data.get("tool") or line.get("text")) != "update_order":
            continue
        args = data.get("arguments") or {}
        status = _ORDER_STATUSES.get(str(args.get("action", "")).strip().lower())
        if not status or status not in fields["disposition"].choices:
            return {}
        values = {"disposition": status}
        if status == "rescheduled" and "new_delivery_date" in fields and args.get("delivery_date"):
            values["new_delivery_date"] = coerce(fields["new_delivery_date"], args["delivery_date"])
        return values
    return {}


async def analyze_call(
    config: AgentConfig,
    transcript: List[Dict[str, Any]],
    variables: Optional[Dict[str, str]] = None,
    *,
    client: Optional[httpx.AsyncClient] = None,
) -> Optional[Dict[str, Any]]:
    """The analysis for one call, or None when it's off, there was no
    conversation, or neither the model nor the tool log provided a result."""
    cfg = config.analysis
    if not cfg.enabled or not (cfg.fields or cfg.summary):
        return None
    if not any(line.get("role") == "user" for line in transcript):
        return None
    order = _order_result(cfg, transcript)
    provider = config.llm.provider
    messages = build_messages(cfg, format_transcript(transcript), variables or {})
    try:
        reply = await llm.chat(
            messages,
            provider=provider,
            model=config.llm.model,
            max_tokens=1200,
            temperature=0,
            json_mode=True,
            client=client,
        )
    except llm.LLMUnavailable as e:
        logger.warning("analysis.failed", error=str(e)[:200])
        if not order:
            return None
        result = parse_result(cfg, "{}")
    else:
        result = parse_result(cfg, reply.content)
        result["model"] = f"{provider}:{config.llm.model or llm.default_model(provider)}"
        result["latency_ms"] = reply.latency_ms
    if order:
        result["fields"].update(order)
        result["outcome"] = order["disposition"]
    return result
