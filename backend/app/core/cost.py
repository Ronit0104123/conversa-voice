"""
Conversa Ai — cost estimation from pricing.yaml.

Rules:
  - Only show a cost when a verified rate exists in pricing.yaml.
  - If any rate is missing/null, return None (UI shows "cost unknown").
  - Never guess or extrapolate rates.
"""
from __future__ import annotations

from typing import Optional

from app.config import get_pricing_config


def _lookup(tree: dict, *keys: str) -> Optional[dict]:
    """Traverse a nested dict safely, returning None at first missing key."""
    node = tree
    for k in keys:
        if not isinstance(node, dict):
            return None
        node = node.get(k)
    return node


def estimate_llm_cost(
    provider: str,
    model: str,
    prompt_tokens: int,
    completion_tokens: int,
) -> Optional[float]:
    """Return estimated USD cost for an LLM call, or None if rate unknown."""
    cfg = get_pricing_config()
    # Normalise model name to yaml key (e.g. "claude-haiku-4-5" → "claude_haiku_4_5")
    model_key = model.replace("-", "_").replace(".", "_")
    provider_key = provider.lower()

    input_block = _lookup(cfg.llm, provider_key, model_key, "input")
    output_block = _lookup(cfg.llm, provider_key, model_key, "output")

    if not input_block or not output_block:
        return None

    input_price = input_block.get("price_usd")
    output_price = output_block.get("price_usd")
    input_unit = input_block.get("unit", "1M tokens")
    output_unit = output_block.get("unit", "1M tokens")

    if input_price is None or output_price is None:
        return None

    # Parse unit — only "1M tokens" supported right now
    def tokens_per_unit(unit: str) -> int:
        u = unit.lower()
        if "1m" in u or "million" in u:
            return 1_000_000
        if "1k" in u or "thousand" in u:
            return 1_000
        return 1

    input_cost = (prompt_tokens / tokens_per_unit(input_unit)) * input_price
    output_cost = (completion_tokens / tokens_per_unit(output_unit)) * output_price
    return round(input_cost + output_cost, 8)


def estimate_tts_cost(provider: str, model: str, characters: int) -> Optional[float]:
    """Return estimated USD cost for TTS, or None if rate unknown."""
    cfg = get_pricing_config()
    model_key = model.replace("-", "_").replace(".", "_")
    provider_key = provider.lower()

    block = _lookup(cfg.tts, provider_key, model_key)
    if not block:
        return None

    price = block.get("price_usd")
    unit = block.get("unit", "1M chars")
    if price is None:
        return None

    def chars_per_unit(unit: str) -> int:
        u = unit.lower()
        if "1m" in u or "million" in u:
            return 1_000_000
        if "1k" in u or "thousand" in u:
            return 1_000
        return 1

    return round((characters / chars_per_unit(unit)) * price, 8)


def estimate_stt_cost(provider: str, model: str, audio_seconds: float) -> Optional[float]:
    """Return estimated USD cost for STT, or None if rate unknown."""
    cfg = get_pricing_config()
    model_key = model.replace("-", "_").replace(".", "_")
    provider_key = provider.lower()

    block = _lookup(cfg.stt, provider_key, model_key)
    if not block:
        return None

    price = block.get("price_usd")
    unit = block.get("unit", "minute")
    if price is None:
        return None

    if "minute" in unit.lower():
        return round((audio_seconds / 60.0) * price, 8)
    return None


def format_cost(cost_usd: Optional[float]) -> str:
    """Format cost for display. Returns 'cost unknown' when not verified."""
    if cost_usd is None:
        return "cost unknown"
    if cost_usd < 0.000001:
        return "< $0.000001"
    return f"${cost_usd:.6f}"
