"""Adapter contract and registry.

An adapter's only job is to turn a site into `RawItem`s. Everything downstream -
normalisation, currency, upsert, price history, product matching, watch
evaluation, alerts - is shared pipeline code, so adding a source stays small.

Two ways to add one:
  1. A YAML file in `adapters/declarative/` for ordinary HTML sites (no code).
  2. A subclass of `BaseAdapter` here for anything with a real API or quirks.
"""

from __future__ import annotations

import importlib
import pkgutil
from collections.abc import AsyncIterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any, ClassVar

from loguru import logger

from dropkeep.core.enums import FetchTier, ListingKind, SourceKind
from dropkeep.core.schemas import Filters, RawItem
from dropkeep.packs.schema import SettingField
from dropkeep.scraping.fetcher import FetchResult, fetcher


@dataclass(slots=True)
class SourceSpec:
    """Static description of a store; installing a pack copies its defaults into `sources`."""

    slug: str
    name: str
    kind: SourceKind
    base_url: str
    country: str = ""
    default_tier: FetchTier = FetchTier.HTTP
    rate_limit_rps: float = 0.2
    schedule_minutes: int = 60
    cache_ttl_seconds: int = 3600
    enabled: bool = True
    # Sources that need explicit opt-in because scraping them carries account or
    # ToS risk (e.g. login-walled marketplaces).
    opt_in: bool = False
    notes: str = ""
    config: dict[str, Any] = field(default_factory=dict)
    # Values the person installing the source supplies (keys, cookies, options).
    settings: list[SettingField] = field(default_factory=list)
    # Sources sharing a group share their values (both Facebook sources use one cookie).
    settings_group: str | None = None


class BaseAdapter:
    """Subclass and implement `search` and/or `crawl`."""

    spec: ClassVar[SourceSpec]
    # Listing kind produced by this adapter; None means it produces offers.
    listing_kind: ClassVar[ListingKind | None] = None

    def __init__(self) -> None:
        self.fetcher = fetcher
        self.degraded = False  # set when selectors fail and a fallback was used
        self._runtime_tier: ContextVar[FetchTier] = ContextVar(
            f"{self.spec.slug}_tier", default=self.spec.default_tier
        )
        self._runtime_ttl: ContextVar[int] = ContextVar(
            f"{self.spec.slug}_ttl", default=self.spec.cache_ttl_seconds
        )

    # -- helpers ---------------------------------------------------------
    @property
    def slug(self) -> str:
        return self.spec.slug

    @property
    def settings_group(self) -> str:
        return self.spec.settings_group or self.spec.slug

    def setting(self, field_id: str) -> str:
        """A value this source declared in `spec.settings`, or '' when unset."""
        from dropkeep.core import source_settings

        for declared in self.spec.settings:
            if declared.id == field_id:
                return source_settings.value(self.settings_group, declared)
        raise KeyError(f"{self.slug} declares no setting {field_id!r}")

    def missing_settings(self) -> list[str]:
        """Labels of required settings still empty; such a source cannot run."""
        from dropkeep.core import source_settings

        return source_settings.missing(self.settings_group, self.spec.settings)

    @property
    def produces_listings(self) -> bool:
        return self.listing_kind is not None

    async def fetch(self, url: str, **kw) -> FetchResult:
        kw.setdefault("tier", self._runtime_tier.get())
        kw.setdefault("ttl", self._runtime_ttl.get())
        return await self.fetcher.fetch(url, **kw)

    @contextmanager
    def fetch_config(self, tier: FetchTier | str, ttl: int):
        """Apply DB-configured fetch settings to this async task only."""
        tier_token = self._runtime_tier.set(FetchTier(tier))
        ttl_token = self._runtime_ttl.set(ttl)
        try:
            yield
        finally:
            self._runtime_tier.reset(tier_token)
            self._runtime_ttl.reset(ttl_token)

    # -- contract --------------------------------------------------------
    async def search(self, query: str, filters: Filters) -> AsyncIterator[RawItem]:
        """Live federated search. Yield nothing if the site has no search."""
        return
        yield  # pragma: no cover - makes this an async generator

    async def crawl(self, query: str | None, filters: Filters) -> AsyncIterator[RawItem]:
        """Scheduled crawl. Defaults to `search` since for most classifieds a
        watch is exactly a saved search."""
        if query:
            async for item in self.search(query, filters):
                yield item

    async def fetch_item(self, url: str) -> RawItem | None:
        """Refresh a single offer/listing by URL. Required for product watches."""
        return None

    async def suggest_from_url(self, url: str) -> RawItem | None:
        """Used by `/watch <url>`: turn a pasted product URL into an item."""
        return await self.fetch_item(url)

    def handles_url(self, url: str) -> bool:
        from urllib.parse import urlparse

        host = urlparse(url).netloc.lower().removeprefix("www.")
        base = urlparse(self.spec.base_url).netloc.lower().removeprefix("www.")
        # Accept the registered host and its subdomains only. The inverse
        # suffix check would make a short hostname such as ``bg`` match
        # ``emag.bg`` and could turn URL tracking into an SSRF primitive.
        return bool(host) and (host == base or host.endswith("." + base))


# --------------------------------------------------------------------------
# Registry
# --------------------------------------------------------------------------
_REGISTRY: dict[str, BaseAdapter] = {}
_LOADED = False
_INSTALLED: dict[str, BaseAdapter] | None = None


def register(adapter: BaseAdapter) -> None:
    if adapter.slug in _REGISTRY:
        logger.debug("Adapter {} already registered, replacing", adapter.slug)
    _REGISTRY[adapter.slug] = adapter


def load_adapters(force: bool = False) -> dict[str, BaseAdapter]:
    """Import every adapter module and every declarative YAML file."""
    global _LOADED
    if _LOADED and not force:
        return _REGISTRY
    if force:
        _REGISTRY.clear()

    import dropkeep.adapters as pkg

    for mod in pkgutil.iter_modules(pkg.__path__):
        if mod.name in {"base", "declarative_engine"} or mod.name.startswith("_"):
            continue
        try:
            module = importlib.import_module(f"dropkeep.adapters.{mod.name}")
        except Exception as exc:  # noqa: BLE001 - load the remaining store adapters
            logger.error("Failed to import adapter module {}: {}", mod.name, exc)
            continue
        for attr in vars(module).values():
            if (
                isinstance(attr, type)
                and issubclass(attr, BaseAdapter)
                and attr is not BaseAdapter
                and getattr(attr, "spec", None) is not None
            ):
                try:
                    register(attr())
                except Exception as exc:  # noqa: BLE001 - load the remaining store adapters
                    logger.error("Failed to instantiate adapter {}: {}", attr.__name__, exc)

    from dropkeep.adapters.declarative_engine import load_declarative_adapters

    for adapter in load_declarative_adapters():
        register(adapter)

    _LOADED = True
    logger.info("Loaded {} adapters: {}", len(_REGISTRY), ", ".join(sorted(_REGISTRY)))
    return _REGISTRY


def get_adapter(slug: str) -> BaseAdapter | None:
    return all_adapters().get(slug)


def all_adapters() -> dict[str, BaseAdapter]:
    return load_adapters() if _INSTALLED is None else _INSTALLED


def set_installed_adapters(adapters: dict[str, BaseAdapter]) -> None:
    global _INSTALLED
    _INSTALLED = adapters


def adapter_for_url(url: str) -> BaseAdapter | None:
    for adapter in all_adapters().values():
        if adapter.handles_url(url):
            return adapter
    return None
