"""Politeness: per-domain token buckets plus a global concurrency ceiling.

This runs in-process because all scraping happens in the single worker process.
If the worker is ever split across machines, back the bucket state with Redis;
the interface here does not change.
"""

from __future__ import annotations

import asyncio
import random
import time
from collections import defaultdict
from urllib.parse import urlparse

from loguru import logger

from pricewatch.config import settings


class TokenBucket:
    """Classic leaky bucket. `rate` is sustained requests/second."""

    def __init__(self, rate: float, capacity: float | None = None):
        self.rate = max(rate, 0.01)
        self.capacity = capacity if capacity is not None else max(1.0, self.rate * 2)
        self._tokens = self.capacity
        self._last = time.monotonic()
        self._lock = asyncio.Lock()

    async def acquire(self, tokens: float = 1.0) -> float:
        """Block until `tokens` are available. Returns seconds actually waited."""
        waited = 0.0
        async with self._lock:
            while True:
                now = time.monotonic()
                self._tokens = min(self.capacity, self._tokens + (now - self._last) * self.rate)
                self._last = now
                if self._tokens >= tokens:
                    self._tokens -= tokens
                    return waited
                deficit = tokens - self._tokens
                sleep_for = deficit / self.rate
                waited += sleep_for
                await asyncio.sleep(sleep_for)


class PolitenessGate:
    """Gate every outbound request: per-domain pacing, jitter, global cap and
    per-domain cooldowns after a block."""

    def __init__(self) -> None:
        self._buckets: dict[str, TokenBucket] = {}
        self._rates: dict[str, float] = {}
        self._domain_locks: dict[str, asyncio.Lock] = defaultdict(asyncio.Lock)
        self._cooldowns: dict[str, float] = {}
        self._global = asyncio.Semaphore(settings.max_concurrent_domains)
        self._jitter = 0.4

    @staticmethod
    def domain_of(url: str) -> str:
        host = urlparse(url).netloc.lower()
        return host[4:] if host.startswith("www.") else host

    def configure(self, domain: str, rate_rps: float) -> None:
        """Set (or change) a domain's sustained rate. Safe to call repeatedly."""
        if self._rates.get(domain) == rate_rps:
            return
        self._rates[domain] = rate_rps
        self._buckets[domain] = TokenBucket(rate_rps)

    def _bucket(self, domain: str) -> TokenBucket:
        if domain not in self._buckets:
            self.configure(domain, settings.default_rate_limit_rps)
        return self._buckets[domain]

    def cooldown(self, domain: str, seconds: float) -> None:
        until = time.monotonic() + seconds
        self._cooldowns[domain] = max(self._cooldowns.get(domain, 0.0), until)
        logger.warning("Domain {} in cooldown for {:.0f}s", domain, seconds)

    def cooldown_remaining(self, domain: str) -> float:
        return max(0.0, self._cooldowns.get(domain, 0.0) - time.monotonic())

    class _Slot:
        def __init__(self, gate: PolitenessGate, url: str):
            self.gate = gate
            self.domain = gate.domain_of(url)

        async def __aenter__(self):
            gate = self.gate
            await gate._global.acquire()
            try:
                # Serialise per domain so one site never sees parallel requests.
                await gate._domain_locks[self.domain].acquire()
            except BaseException:
                gate._global.release()
                raise
            try:
                remaining = gate.cooldown_remaining(self.domain)
                if remaining > 0:
                    await asyncio.sleep(remaining)
                await gate._bucket(self.domain).acquire()
                # Jitter breaks the metronome pattern that trivially flags a bot.
                await asyncio.sleep(
                    random.uniform(0, gate._jitter / max(gate._rates.get(self.domain, 0.2), 0.01))
                )
            except BaseException:
                gate._domain_locks[self.domain].release()
                gate._global.release()
                raise
            return self

        async def __aexit__(self, *exc):
            self.gate._domain_locks[self.domain].release()
            self.gate._global.release()
            return False

    def slot(self, url: str) -> _Slot:
        """`async with gate.slot(url):` around every outbound request."""
        return PolitenessGate._Slot(self, url)


gate = PolitenessGate()
