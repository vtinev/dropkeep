"""Tiered fetching.

Always use the cheapest strategy that works, and escalate only when a site
actually pushes back:

    0 FEED             sitemap / RSS / official JSON API      (httpx)
    1 HTTP             plain HTML behind TLS fingerprinting   (curl_cffi -> httpx)
    2 STEALTH_HTTP     light JS / basic bot checks            (Scrapling)
    3 BROWSER          JS-heavy pages                         (Obscura, CDP)
    4 HARDENED_BROWSER strongest fingerprinting               (Camoufox)

Every tier above 1 is an optional dependency. When one is missing the fetcher
reports it as unavailable and skips to the next tier rather than crashing, so a
minimal install still runs every adapter that does not truly need a browser.
"""

from __future__ import annotations

import asyncio
import importlib.util
import random
import re
from dataclasses import dataclass, field
from typing import Any

import httpx
from loguru import logger

from dropkeep.config import settings
from dropkeep.core.enums import TIER_ORDER, FetchTier
from dropkeep.scraping.cache import cache
from dropkeep.scraping.ratelimit import gate

# Body markers that mean "you were challenged", not "here is your page".
BLOCK_MARKERS = (
    "captcha",
    "are you a robot",
    "robot check",
    "enter the characters you see below",
    "access denied",
    "cf-browser-verification",
    "just a moment...",
    "checking your browser",
    "unusual traffic",
    "bot detection",
    "заявката ви беше блокирана",
)
BLOCK_STATUSES = {401, 403, 407, 429, 503}


def accept_languages(locale: str) -> list[str]:
    """Return the Accept-Language variants rotated between requests for a display locale."""
    language = locale.split("-")[0].lower()
    if language == "en":
        return [f"{locale},en;q=0.9", "en-US,en;q=0.9"]
    return [f"{locale},{language};q=0.9,en-US;q=0.8,en;q=0.7", f"en-US,en;q=0.9,{language};q=0.8"]


@dataclass
class FetchResult:
    url: str
    status: int
    text: str
    tier: FetchTier
    from_cache: bool = False
    blocked: bool = False
    error: str | None = None
    headers: dict[str, str] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return 200 <= self.status < 300 and not self.blocked and bool(self.text)

    def json(self) -> Any:
        import json as _json

        return _json.loads(self.text)


def looks_blocked(status: int, body: str) -> bool:
    if status in BLOCK_STATUSES:
        return True
    if status >= 500:
        return False  # server trouble, not a challenge - retrying the same tier is right
    # Drop tag markup so a reCAPTCHA <script src> on a normal page is not a "challenge".
    head = re.sub(r"<[^>]+>", " ", body[:4000]).lower()
    return any(marker in head for marker in BLOCK_MARKERS)


_META_CHARSET = re.compile(rb'<meta[^>]+charset=["\']?([\w-]+)', re.IGNORECASE)


def decode_body(content: bytes, headers: dict[str, str]) -> str:
    """The response text in the page's own encoding: the Content-Type charset,
    else the `<meta charset>` (imot.bg declares windows-1251 only there), else
    UTF-8. Decoding as UTF-8 regardless would turn such pages into U+FFFD."""
    ctype = next((v for k, v in headers.items() if k.lower() == "content-type"), "")
    m = re.search(r"charset=([\w-]+)", ctype, re.IGNORECASE)
    charset = m.group(1) if m else None
    if not charset and (meta := _META_CHARSET.search(content[:4096])):
        charset = meta.group(1).decode("ascii", "ignore")
    try:
        return content.decode(charset or "utf-8", errors="replace")
    except LookupError:
        return content.decode("utf-8", errors="replace")


# httpx can only decode brotli with the optional `brotli` package; asking for it
# without one gets compressed bytes back as the "text".
_ENCODINGS = "gzip, deflate, br" if importlib.util.find_spec("brotli") else "gzip, deflate"


def default_headers(referer: str | None = None) -> dict[str, str]:
    headers = {
        "User-Agent": settings.user_agent,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,"
        "image/webp,*/*;q=0.8",
        "Accept-Language": random.choice(accept_languages(settings.locale or "en-GB")),
        "Accept-Encoding": _ENCODINGS,
        "Upgrade-Insecure-Requests": "1",
        "Sec-Fetch-Dest": "document",
        "Sec-Fetch-Mode": "navigate",
        "Sec-Fetch-Site": "none" if not referer else "same-origin",
        "Sec-Fetch-User": "?1",
        "Connection": "keep-alive",
    }
    if referer:
        headers["Referer"] = referer
    return headers


# --------------------------------------------------------------------------
# Tier implementations
# --------------------------------------------------------------------------
class TierUnavailableError(RuntimeError):
    """The backing library or binary for this tier is not installed."""


async def _fetch_httpx(url: str, **kw) -> tuple[int, str, dict[str, str]]:
    method = kw.get("method", "GET")
    async with httpx.AsyncClient(
        follow_redirects=True,
        timeout=settings.http_timeout_seconds,
        headers=kw.get("headers") or default_headers(kw.get("referer")),
        http2=False,
    ) as client:
        resp = await client.request(method, url, json=kw.get("json_body"), data=kw.get("data"))
        return resp.status_code, decode_body(resp.content, dict(resp.headers)), dict(resp.headers)


async def _fetch_curl_cffi(url: str, **kw) -> tuple[int, str, dict[str, str]]:
    """curl_cffi impersonates a real Chrome TLS/JA3 fingerprint, which is what
    most 'why does curl get 403 but my browser does not' sites are checking."""
    try:
        from curl_cffi.requests import AsyncSession  # type: ignore
    except ImportError as exc:
        raise TierUnavailableError("curl_cffi not installed (uv sync)") from exc

    # An adapter may ask for another browser profile. Our default headers describe
    # Chrome, so with any other profile curl_cffi sends that browser's own headers.
    impersonate = kw.get("impersonate") or "chrome131"
    headers = kw.get("headers") or (
        default_headers(kw.get("referer")) if impersonate.startswith("chrome") else None
    )
    async with AsyncSession() as session:
        resp = await session.request(
            kw.get("method", "GET"),
            url,
            headers=headers,
            json=kw.get("json_body"),
            data=kw.get("data"),
            impersonate=impersonate,
            timeout=settings.http_timeout_seconds,
            allow_redirects=True,
        )
        return resp.status_code, decode_body(resp.content, dict(resp.headers)), dict(resp.headers)


async def _fetch_scrapling(url: str, **kw) -> tuple[int, str, dict[str, str]]:
    try:
        from scrapling.fetchers import StealthyFetcher  # type: ignore
    except ImportError as exc:
        raise TierUnavailableError("scrapling not installed (uv sync --extra stealth)") from exc

    def _run():
        page = StealthyFetcher.fetch(
            url,
            headless=True,
            network_idle=kw.get("wait_for_network_idle", True),
            timeout=int(settings.http_timeout_seconds * 1000),
        )
        return page.status, page.html_content

    status, html = await asyncio.to_thread(_run)
    return status, html, {}


async def _fetch_obscura(url: str, **kw) -> tuple[int, str, dict[str, str]]:
    """Obscura is a Rust headless browser that speaks CDP, so it drives through
    the Playwright CDP client. Point PW_OBSCURA_CDP_URL at a running instance
    (`obscura serve --features stealth`), or let it be launched on demand."""
    import os

    cdp_url = os.environ.get("PW_OBSCURA_CDP_URL", "http://127.0.0.1:9222")
    try:
        from playwright.async_api import async_playwright  # type: ignore
    except ImportError as exc:
        raise TierUnavailableError(
            "playwright not installed (needed to drive Obscura over CDP)"
        ) from exc

    try:
        async with async_playwright() as pw:
            browser = await pw.chromium.connect_over_cdp(cdp_url, timeout=15_000)
            try:
                context = (
                    browser.contexts[0]
                    if browser.contexts
                    else await browser.new_context(extra_http_headers=kw.get("headers"))
                )
                if kw.get("headers"):
                    await context.set_extra_http_headers(kw["headers"])
                if kw.get("cookies"):
                    await context.add_cookies(kw["cookies"])
                page = await context.new_page()
                resp = await page.goto(
                    url,
                    wait_until="domcontentloaded",
                    timeout=int(settings.http_timeout_seconds * 1000),
                )
                if kw.get("wait_selector"):
                    with contextlib_suppress():
                        await page.wait_for_selector(kw["wait_selector"], timeout=10_000)
                else:
                    await page.wait_for_timeout(random.randint(600, 1600))
                html = await page.content()
                status = resp.status if resp else 200
                await page.close()
                return status, html, {}
            finally:
                await browser.close()
    except TierUnavailableError:
        raise
    except Exception as exc:
        raise TierUnavailableError(f"Obscura unreachable at {cdp_url}: {exc}") from exc


async def _fetch_camoufox(url: str, **kw) -> tuple[int, str, dict[str, str]]:
    """Camoufox patches the Firefox engine itself, so fingerprint leaks are
    prevented at the source. Slowest and heaviest tier - last resort only."""
    try:
        from camoufox.async_api import AsyncCamoufox  # type: ignore
    except ImportError as exc:
        raise TierUnavailableError("camoufox not installed (pip install camoufox[geoip])") from exc

    async with AsyncCamoufox(headless=True, humanize=True, locale=settings.locale) as browser:
        page = await browser.new_page()
        if kw.get("headers"):
            await page.set_extra_http_headers(kw["headers"])
        if kw.get("cookies"):
            await page.context.add_cookies(kw["cookies"])
        resp = await page.goto(
            url, wait_until="domcontentloaded", timeout=int(settings.http_timeout_seconds * 1000)
        )
        if kw.get("wait_selector"):
            with contextlib_suppress():
                await page.wait_for_selector(kw["wait_selector"], timeout=15_000)
        else:
            await page.wait_for_timeout(random.randint(800, 2000))
        html = await page.content()
        return (resp.status if resp else 200), html, {}


def contextlib_suppress():
    import contextlib

    return contextlib.suppress(Exception)


_TIER_IMPLS = {
    FetchTier.FEED: _fetch_httpx,
    FetchTier.HTTP: _fetch_curl_cffi,
    FetchTier.STEALTH_HTTP: _fetch_scrapling,
    FetchTier.BROWSER: _fetch_obscura,
    FetchTier.HARDENED_BROWSER: _fetch_camoufox,
}


# --------------------------------------------------------------------------
# Public fetcher
# --------------------------------------------------------------------------
class Fetcher:
    def __init__(self) -> None:
        self.requests_made = 0
        self._unavailable: set[FetchTier] = set()

    async def _attempt(self, url: str, tier: FetchTier, **kw) -> tuple[int, str, dict[str, str]]:
        impl = _TIER_IMPLS[tier]
        try:
            return await impl(url, **kw)
        except TierUnavailableError:
            # HTTP tier degrades to plain httpx rather than being lost entirely:
            # most sites do not actually check TLS fingerprints.
            if tier in (FetchTier.HTTP, FetchTier.FEED):
                return await _fetch_httpx(url, **kw)
            raise

    async def fetch(
        self,
        url: str,
        tier: FetchTier | str = FetchTier.HTTP,
        *,
        ttl: int | None = None,
        escalate: bool = True,
        max_tier: FetchTier | str = FetchTier.HARDENED_BROWSER,
        use_cache: bool = True,
        **kw,
    ) -> FetchResult:
        """Fetch `url`, escalating tiers on block. Returns a result even on
        failure - callers inspect `.ok` / `.blocked` rather than catching."""
        tier = FetchTier(tier)
        max_tier = FetchTier(max_tier)

        if use_cache and (cached := await asyncio.to_thread(cache.get, url, ttl)):
            return FetchResult(url, 200, cached, tier, from_cache=True)

        start = TIER_ORDER.index(tier)
        ceiling = TIER_ORDER.index(max_tier)
        # Lower tiers come last: they run only when every tier from the
        # configured one upwards is not installed here (the loop returns first
        # whenever some tier answers).
        floor = TIER_ORDER.index(FetchTier.HTTP)
        fallbacks = TIER_ORDER[floor:start][::-1] if start > floor else []
        last: FetchResult | None = None

        for current in [*TIER_ORDER[start : ceiling + 1], *fallbacks]:
            if last is not None and current in fallbacks:
                break
            if current in self._unavailable:
                continue
            attempt_result = await self._try_tier(url, current, ttl, use_cache, **kw)
            if attempt_result is None:  # tier unavailable
                self._unavailable.add(current)
                logger.debug("Tier {} unavailable, skipping", current.value)
                continue
            last = attempt_result
            if last.ok:
                return last
            if not escalate or not last.blocked:
                return last
            nxt = TIER_ORDER[TIER_ORDER.index(current) + 1 :]
            if nxt:
                logger.info("Blocked at tier {} for {}, escalating", current.value, url)

        return last or FetchResult(url, 0, "", tier, error="all tiers unavailable")

    async def _try_tier(
        self, url: str, tier: FetchTier, ttl: int | None, use_cache: bool, **kw
    ) -> FetchResult | None:
        backoff = 2.0
        for attempt in range(settings.max_retries):
            async with gate.slot(url):
                try:
                    self.requests_made += 1
                    status, body, headers = await self._attempt(url, tier, **kw)
                except TierUnavailableError:
                    return None
                except (TimeoutError, httpx.TimeoutException) as exc:
                    logger.debug("Timeout {} ({}): {}", url, tier.value, exc)
                    if attempt == settings.max_retries - 1:
                        return FetchResult(url, 0, "", tier, error=f"timeout: {exc}")
                    await asyncio.sleep(backoff)
                    backoff *= 2
                    continue
                except Exception as exc:  # noqa: BLE001 - isolate transport-specific failures
                    logger.warning("Fetch error {} ({}): {}", url, tier.value, exc)
                    return FetchResult(url, 0, "", tier, error=str(exc))

            blocked = looks_blocked(status, body)
            if blocked:
                gate.cooldown(gate.domain_of(url), random.uniform(30, 90))
                return FetchResult(url, status, body, tier, blocked=True, headers=headers)

            if status >= 500 and attempt < settings.max_retries - 1:
                await asyncio.sleep(backoff)
                backoff *= 2
                continue

            result = FetchResult(url, status, body, tier, headers=headers)
            if result.ok and use_cache:
                await asyncio.to_thread(cache.set, url, body, status)
            return result
        return FetchResult(url, 0, "", tier, error="retries exhausted")


fetcher = Fetcher()
