"""
Conversa Ai — async in-process TTL cache.

Simple async-safe LRU cache with per-entry TTL.  The interface is kept
minimal so a Redis backend can slot in later without touching call sites.

Hit/miss counts are tracked for the debug drawer.
"""
from __future__ import annotations

import asyncio
import time
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Any, Optional


@dataclass
class _CacheEntry:
    value: Any
    expires_at: float  # unix timestamp


@dataclass
class CacheStats:
    hits: int = 0
    misses: int = 0
    evictions: int = 0

    @property
    def total(self) -> int:
        return self.hits + self.misses

    @property
    def hit_rate(self) -> float:
        return self.hits / self.total if self.total else 0.0


class AsyncTTLCache:
    """
    In-process async LRU cache with TTL.

    Thread-safety: asyncio-safe (single event loop assumed).
    Not safe for multi-process or multi-thread use — use Redis for that.
    """

    def __init__(self, max_size: int = 256, default_ttl_secs: float = 3600.0) -> None:
        self._max_size = max_size
        self._default_ttl = default_ttl_secs
        # OrderedDict gives us LRU ordering (most recently used at end)
        self._store: OrderedDict[str, _CacheEntry] = OrderedDict()
        self._lock = asyncio.Lock()
        self.stats = CacheStats()

    async def get(self, key: str) -> Optional[Any]:
        """Return cached value or None on miss/expiry."""
        async with self._lock:
            entry = self._store.get(key)
            if entry is None:
                self.stats.misses += 1
                return None
            if time.monotonic() > entry.expires_at:
                # Expired — evict
                del self._store[key]
                self.stats.misses += 1
                self.stats.evictions += 1
                return None
            # Move to end (most recently used)
            self._store.move_to_end(key)
            self.stats.hits += 1
            return entry.value

    async def set(self, key: str, value: Any, ttl_secs: Optional[float] = None) -> None:
        """Store a value with optional TTL (falls back to default_ttl_secs)."""
        ttl = ttl_secs if ttl_secs is not None else self._default_ttl
        expires_at = time.monotonic() + ttl
        async with self._lock:
            if key in self._store:
                self._store.move_to_end(key)
            self._store[key] = _CacheEntry(value=value, expires_at=expires_at)
            # Evict oldest entries if over capacity
            while len(self._store) > self._max_size:
                self._store.popitem(last=False)
                self.stats.evictions += 1

    async def delete(self, key: str) -> None:
        async with self._lock:
            self._store.pop(key, None)

    async def clear(self) -> None:
        async with self._lock:
            self._store.clear()

    def stats_dict(self) -> dict:
        return {
            "hits": self.stats.hits,
            "misses": self.stats.misses,
            "evictions": self.stats.evictions,
            "size": len(self._store),
            "max_size": self._max_size,
            "hit_rate": round(self.stats.hit_rate, 3),
        }


# ── Singleton cache instances ─────────────────────────────────────────────────
# One shared cache for now; add named caches as needed for Stage 3+ tool results.

_default_cache: Optional[AsyncTTLCache] = None


def get_cache() -> AsyncTTLCache:
    """Return the singleton application cache (created on first call)."""
    global _default_cache
    if _default_cache is None:
        _default_cache = AsyncTTLCache(max_size=256, default_ttl_secs=3600.0)
    return _default_cache
