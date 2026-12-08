"""Bounded extraction for imported rules. Shared files never execute code."""

from __future__ import annotations

import asyncio
import hashlib
import ipaddress
import json
import re
import socket
from types import SimpleNamespace
from urllib.parse import quote_plus, urljoin, urlsplit

import httpx

from dropkeep.adapters._dates import posted_date
from dropkeep.adapters.base import BaseAdapter, SourceSpec
from dropkeep.adapters.declarative_engine import FieldResolver
from dropkeep.core.enums import Condition, FetchTier, ListingKind, SourceKind
from dropkeep.core.schemas import Filters, RawItem
from dropkeep.packs.schema import SourceDefinition, public_url
from dropkeep.scraping import parse as P
from dropkeep.scraping.ratelimit import gate

MAX_RESPONSE_BYTES = 3_000_000

_REFURBISHED_WORDS = ("refurb", "реновиран", "обновен")
_USED_WORDS = ("secondhand", "second-hand", "pre-owned", "втора ръка", "употребяван")


def parse_pack_condition(raw: object) -> Condition:
    """Infer an item condition from an extracted text or category URL."""
    if not isinstance(raw, str) or not raw.strip():
        return Condition.UNKNOWN
    text = raw.casefold()
    if any(word in text for word in _REFURBISHED_WORDS):
        return Condition.REFURBISHED
    if any(word in text for word in _USED_WORDS) or re.search(
        r"(?<![a-zа-я0-9])used(?![a-zа-я0-9])", text
    ):
        return Condition.USED
    if re.search(r"(?<![a-zа-я0-9])(?:new|нов(?:а|о|и)?)(?![a-zа-я0-9])", text):
        return Condition.NEW
    return Condition.UNKNOWN


def pointer(value, path: str):
    """Resolve a JSON Pointer, without expressions or wildcard evaluation."""
    try:
        for part in path.split("/")[1:]:
            part = part.replace("~1", "/").replace("~0", "~")
            value = value[int(part)] if isinstance(value, list) else value[part]
        return value
    except (KeyError, IndexError, TypeError, ValueError):
        return None


async def public_addresses(host: str, port: int) -> list[str]:
    addresses = await asyncio.get_running_loop().getaddrinfo(host, port, type=socket.SOCK_STREAM)
    ips = sorted({entry[4][0] for entry in addresses})
    if not ips or any(not ipaddress.ip_address(ip).is_global for ip in ips):
        raise ValueError("Source requests must resolve to public internet addresses")
    return ips


async def fetch_public(
    url: str,
    hosts: list[str],
    rps: float,
    record: dict | None = None,
    headers: dict[str, str] | None = None,
) -> str:
    """Pin the validated IP for each hop, retaining Host and TLS server name.

    This avoids a second DNS lookup after validation (DNS rebinding). Proxies and
    browser escalation are deliberately absent from the imported-rule transport.
    """
    async with asyncio.timeout(25), httpx.AsyncClient(trust_env=False, timeout=15) as client:
        for _ in range(5):
            public_url(url)
            parts = urlsplit(url)
            if parts.hostname not in hosts:
                raise ValueError("URL is outside this source's allowed_hosts")
            addresses = await public_addresses(
                parts.hostname, parts.port or (443 if parts.scheme == "https" else 80)
            )
            target = httpx.URL(url).copy_with(host=addresses[0])
            gate.configure(gate.domain_of(url), rps)
            async with (
                gate.slot(url),
                client.stream(
                    "GET",
                    target,
                    headers={
                        "User-Agent": "Dropkeep/0.1 (self-hosted price tracker)",
                        **(headers or {}),
                        "Host": parts.netloc,
                    },
                    extensions={"sni_hostname": parts.hostname},
                ) as response,
            ):
                if response.is_redirect:
                    location = response.headers.get("location")
                    if not location:
                        raise ValueError("Redirect has no destination")
                    url = urljoin(url, location)
                    continue
                if record is not None:
                    record["status"] = response.status_code
                response.raise_for_status()
                content = bytearray()
                async for chunk in response.aiter_bytes():
                    content.extend(chunk)
                    if len(content) > MAX_RESPONSE_BYTES:
                        raise ValueError("Source response exceeds 3 MB")
                return content.decode(response.encoding or "utf-8", errors="replace")
        raise ValueError("Too many redirects")


class PackAdapter(BaseAdapter):
    def __init__(
        self, slug: str, definition: SourceDefinition, overrides: dict[str, str] | None = None
    ):
        self.definition = definition
        # Values typed for a test run, used before anything saved for the source.
        self.overrides = {key: value for key, value in (overrides or {}).items() if value}
        self.spec = SourceSpec(
            slug=slug,
            name=definition.name,
            kind=SourceKind(definition.kind),
            base_url=definition.base_url,
            country=definition.country,
            default_tier=FetchTier.HTTP,
            rate_limit_rps=definition.rate_limit_rps,
            schedule_minutes=definition.schedule_minutes,
            settings=list(definition.settings),
        )
        self.listing_kind = (
            ListingKind(definition.listing_kind)
            if definition.listing_kind
            else (ListingKind.REAL_ESTATE if definition.kind == "real_estate" else None)
        )
        # What the last fetched page looked like, for explaining an empty preview.
        self.diagnostics: dict = {"status": None, "cards_matched": 0, "empty_fields": []}
        super().__init__()

    def setting(self, field_id: str) -> str:
        return self.overrides.get(field_id) or super().setting(field_id)

    def missing_settings(self) -> list[str]:
        return [
            field.label
            for field in self.spec.settings
            if field.required and not self.setting(field.id)
        ]

    def _values(self) -> SimpleNamespace:
        return SimpleNamespace(**{field.id: self.setting(field.id) for field in self.spec.settings})

    def _headers(self) -> dict[str, str]:
        rule = self.definition.adapter.search
        values = self._values()
        filled = {name: template.format(settings=values) for name, template in rule.headers.items()}
        # A header whose settings are all empty is left out rather than sent blank.
        return {name: text for name, text in filled.items() if text.strip()}

    async def read(self, url: str) -> str:
        headers = self._headers() if self.definition.adapter.type != "builtin" else {}
        return await fetch_public(
            url, self.definition.allowed_hosts, self.spec.rate_limit_rps, self.diagnostics, headers
        )

    def parse(self, body: str, url: str, *, detail: bool = False) -> list[RawItem]:
        rules = self.definition.adapter
        fields = rules.detail if detail else rules.fields
        if rules.type == "json":
            root = json.loads(body)
            nodes = [root] if detail else pointer(root, rules.items)
            if not isinstance(nodes, list):
                raise ValueError("JSON items pointer must resolve to an array")
            values = [
                {key: pointer(node, path) for key, path in fields.items()} for node in nodes[:200]
            ]
        else:
            tree = P.parse_html(body)
            nodes = [tree] if detail else tree.css(rules.item)[:200]
            values = [
                {
                    key: FieldResolver(rule.model_dump(exclude_none=True)).resolve(node, url)
                    for key, rule in fields.items()
                }
                for node in nodes
            ]
            if detail:
                fallback = P.extract_jsonld_product(tree) or {}
                values = [{**fallback, **{k: v for k, v in values[0].items() if v is not None}}]
        self.diagnostics["cards_matched"] = len(nodes)
        self.diagnostics["empty_fields"] = (
            sorted(key for key, value in values[0].items() if value in (None, "")) if values else []
        )
        items = [item for value in values if (item := self.item(value, url)) is not None]
        self.degraded = not items
        return items

    def item(self, values: dict, page_url: str) -> RawItem | None:
        title = values.get("title")
        if not isinstance(title, str) or not title.strip():
            return None
        url = urljoin(page_url, str(values.get("url") or page_url))
        if urlsplit(url).hostname not in self.definition.allowed_hosts:
            return None
        public_url(url)
        raw_price = values.get("price")
        # The source defines separators; avoid interpreting 1.299 as 1.30 EUR.
        if isinstance(raw_price, str):
            grouping = "." if self.definition.decimal_separator == "," else ","
            raw_price = raw_price.replace(grouping, "").replace(
                self.definition.decimal_separator, "."
            )
        price, _ = P.parse_price(
            str(raw_price) if raw_price is not None else None, self.definition.currency
        )
        currency = values.get("currency") or self.definition.currency
        image = values.get("image")
        availability = str(values.get("availability", "")).casefold()
        return RawItem(
            external_id=str(
                values.get("external_id")
                or hashlib.sha256(P.canonical_url(url).encode()).hexdigest()
            ),
            title=title,
            url=P.canonical_url(url),
            price=price,
            currency=currency,
            image_url=urljoin(page_url, str(image)) if image else None,
            description=values.get("description"),
            seller=values.get("seller"),
            condition=parse_pack_condition(values.get("condition")),
            in_stock=not any(
                word.casefold() in availability for word in self.definition.unavailable
            ),
            city=values.get("city"),
            district=values.get("district"),
            posted_at=posted_date(values.get("posted")),
            area_m2=P.to_float(values.get("area_m2")),
            rooms=P.to_int(values.get("rooms")),
            property_type=values.get("property_type"),
        )

    def _quoted(self) -> SimpleNamespace:
        values = self._values()
        return SimpleNamespace(**{k: quote_plus(v) for k, v in vars(values).items()})

    async def search(self, query: str, filters: Filters):
        rule = self.definition.adapter.search
        seen = set()
        for page in range(
            rule.page_start, rule.page_start + min(rule.max_pages, filters.max_pages)
        ):
            url = rule.url.format(query=quote_plus(query), page=page, settings=self._quoted())
            for item in self.parse(await self.read(url), url):
                if item.external_id not in seen:
                    seen.add(item.external_id)
                    yield item
                    if len(seen) >= filters.limit:
                        return
            if "{page}" not in rule.url:
                break

    async def fetch_item(self, url: str) -> RawItem | None:
        if self.definition.adapter.type == "json" and not self.definition.adapter.detail:
            return None
        items = self.parse(await self.read(url), url, detail=True)
        return items[0] if items else None
