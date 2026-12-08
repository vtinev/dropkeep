"""Declarative (YAML) adapters.

A new ordinary HTML source needs no Python: drop a YAML file into
`adapters/declarative/` describing the search URL and a handful of selectors.
The UI's "Add source" wizard writes these files, which is what makes the
platform extensible by the user rather than only by a developer.

Schema (see docs/ADDING_A_SOURCE.md for the annotated version):

    slug: technomarket
    name: Technomarket
    kind: retailer            # retailer|marketplace|aggregator|real_estate
    listing_kind: null        # secondhand|real_estate -> produces listings
    base_url: https://www.technomarket.bg
    tier: http
    currency: BGN
    search:
      url: "https://www.technomarket.bg/search?q={query}&p={page}"
      page_start: 1
    list:
      item: "li.product"           # repeating container
      title: "h3 a"
      url: {selector: "h3 a", attr: href}
      price: ".price"
      image: {selector: "img", attr: "data-src||src"}
      id_pattern: "-(\\d+)\\.html"
    detail:                        # optional; used by fetch_item()
      title: "h1"
      price: ".final-price"

Every field may be a plain CSS selector string or a mapping with
`selector`, `attr`, `regex`, `const`, `default` and `multiple`.
"""

from __future__ import annotations

import re
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import yaml
from loguru import logger
from selectolax.lexbor import LexborHTMLParser as HTMLParser
from selectolax.lexbor import LexborNode as Node

from dropkeep.adapters._dates import posted_date
from dropkeep.adapters.base import BaseAdapter, SourceSpec
from dropkeep.core.enums import Condition, FetchTier, ListingKind, SourceKind
from dropkeep.core.schemas import Filters, RawItem
from dropkeep.scraping import parse as P

DECLARATIVE_DIR = Path(__file__).parent / "declarative"

_INT_FIELDS = {"rooms", "floor", "total_floors", "year_built"}
_FLOAT_FIELDS = {"area_m2", "lat", "lon"}


class FieldResolver:
    """Resolve one YAML field spec against a DOM node."""

    def __init__(self, spec: Any):
        if spec is None:
            self.selector = self.attr = self.regex = self.const = self.default = None
            self.multiple = False
            return
        if isinstance(spec, str):
            spec = {"selector": spec}
        self.selector: str | None = spec.get("selector")
        self.attr: str | None = spec.get("attr")
        self.regex: str | None = spec.get("regex")
        self.const: Any = spec.get("const")
        self.default: Any = spec.get("default")
        self.multiple: bool = bool(spec.get("multiple", False))

    def _one(self, node: Node, base_url: str) -> str | None:
        if self.attr:
            # `data-src||src` tries each attribute in order (lazy-loaded images).
            for attr in self.attr.split("||"):
                value = node.attributes.get(attr.strip())
                if value:
                    value = value.strip()
                    break
            else:
                value = None
        else:
            value = P.text_of(node) or None
        if value and self.attr in {"href", "src", "data-src"}:
            value = P.absolute_url(base_url, value)
        if value and self.regex:
            match = re.search(self.regex, value)
            value = (match.group(1) if match.groups() else match.group(0)) if match else None
        return value

    def resolve(self, root: HTMLParser | Node, base_url: str) -> Any:
        if self.const is not None:
            return self.const
        if not self.selector:
            return self.default
        for selector in [s.strip() for s in self.selector.split("||") if s.strip()]:
            nodes = root.css(selector)
            if not nodes:
                continue
            if self.multiple:
                values = [v for n in nodes if (v := self._one(n, base_url))]
                if values:
                    return values
            else:
                value = self._one(nodes[0], base_url)
                if value:
                    return value
        return self.default


class DeclarativeAdapter(BaseAdapter):
    """Generic adapter driven entirely by a YAML config."""

    def __init__(self, config: dict[str, Any], path: Path | None = None):
        self.config = config
        self.path = path
        kind = SourceKind(config.get("kind", "retailer"))
        lk = config.get("listing_kind")
        self.listing_kind = (
            ListingKind(lk)
            if lk
            else (ListingKind.REAL_ESTATE if kind is SourceKind.REAL_ESTATE else None)
        )
        self.spec = SourceSpec(
            slug=config["slug"],
            name=config.get("name", config["slug"].title()),
            kind=kind,
            base_url=config["base_url"].rstrip("/"),
            country=config.get("country", ""),
            default_tier=FetchTier(config.get("tier", "http")),
            rate_limit_rps=float(config.get("rate_limit_rps", 0.2)),
            schedule_minutes=int(config.get("schedule_minutes", 60)),
            cache_ttl_seconds=int(config.get("cache_ttl_seconds", 3600)),
            enabled=bool(config.get("enabled", True)),
            opt_in=bool(config.get("opt_in", False)),
            notes=config.get("notes", ""),
            config={"declarative": True, "path": str(path) if path else None},
        )
        self.default_currency = config.get("currency", "EUR")
        super().__init__()

    # -- internals -------------------------------------------------------
    def _fields(self, section: str) -> dict[str, FieldResolver]:
        return {k: FieldResolver(v) for k, v in (self.config.get(section) or {}).items()}

    def search_urls(self, query: str, filters: Filters) -> list[str]:
        search = self.config.get("search") or {}
        template = search.get("url")
        if not template:
            return []
        from urllib.parse import quote_plus

        page_start = int(search.get("page_start", 1))
        pages = max(1, min(filters.max_pages, int(search.get("max_pages", 5))))
        urls = []
        for offset in range(pages):
            page = page_start + offset
            urls.append(
                template.format(
                    query=quote_plus(query or ""),
                    query_raw=query or "",
                    page=page,
                    min_price=filters.min_price_eur or "",
                    max_price=filters.max_price_eur or "",
                    city=quote_plus(filters.city or ""),
                )
            )
            if not re.search(r"\{page\}", template):
                break
        return urls

    def _item_from_node(self, node: Node, base_url: str, page_url: str) -> RawItem | None:
        fields = self._fields("list")
        return self._build(fields, node, base_url, page_url)

    def _build(
        self,
        fields: dict[str, FieldResolver],
        root: HTMLParser | Node,
        base_url: str,
        page_url: str,
        fallback: dict[str, Any] | None = None,
    ) -> RawItem | None:
        fallback = fallback or {}
        raw: dict[str, Any] = {}
        for name, resolver in fields.items():
            if name in {"item", "id_pattern", "next_page"}:
                continue
            raw[name] = resolver.resolve(root, base_url)

        title = raw.get("title") or fallback.get("title")
        url = raw.get("url") or fallback.get("url") or page_url
        if not title or not url:
            return None
        url = P.canonical_url(P.absolute_url(base_url, url) or url)

        price, currency = P.parse_price(
            raw.get("price") if raw.get("price") is not None else fallback.get("price"),
            raw.get("currency") or self.default_currency,
        )

        id_pattern = (self.config.get("list") or {}).get("id_pattern") or self.config.get(
            "id_pattern"
        )
        external_id = raw.get("external_id") or P.id_from_url(url, id_pattern)

        images = raw.get("images") or []
        if isinstance(images, str):
            images = [images]
        image = raw.get("image") or fallback.get("image") or (images[0] if images else None)

        item = RawItem(
            external_id=str(external_id),
            url=url,
            title=str(title),
            price=price,
            currency=currency,
            image_url=image,
            images=[i for i in images if i],
            description=P.clean_text(raw.get("description") or fallback.get("description"), 8000),
            seller=raw.get("seller"),
            condition=self._condition(raw.get("condition")),
            in_stock=self._in_stock(raw.get("availability"), fallback),
            location=raw.get("location"),
            posted_at=posted_date(raw.get("posted")),
            city=raw.get("city"),
            district=raw.get("district"),
            property_type=raw.get("property_type"),
            brand=raw.get("brand") or fallback.get("brand"),
            model=raw.get("model"),
            category=raw.get("category"),
            attrs={
                k: v
                for k, v in raw.items()
                if k not in RawItem.model_fields and k != "posted" and v not in (None, "", [])
            },
        )
        for name in _INT_FIELDS:
            if raw.get(name) is not None:
                setattr(item, name, P.to_int(raw[name]))
        for name in _FLOAT_FIELDS:
            if raw.get(name) is not None:
                setattr(item, name, P.to_float(raw[name]))
        return item

    def _condition(self, raw: Any) -> Condition:
        default = self.config.get("default_condition")
        if not raw:
            return Condition(default) if default else Condition.UNKNOWN
        text = str(raw).lower()
        if any(w in text for w in ("нов", "new", "чисто")):
            return Condition.NEW
        if any(w in text for w in ("втора употреба", "употребяван", "used", "втора ръка")):
            return Condition.USED
        if any(w in text for w in ("реновиран", "refurb", "възстановен")):
            return Condition.REFURBISHED
        return Condition(default) if default else Condition.UNKNOWN

    def _in_stock(self, raw: Any, fallback: dict[str, Any]) -> bool:
        if raw is None:
            avail = fallback.get("availability")
            return P.jsonld_in_stock(str(avail)) if avail else True
        text = str(raw).lower()
        return not any(
            w in text
            for w in ("изчерпан", "няма наличност", "out of stock", "unavailable", "изчерпана")
        )

    # -- contract --------------------------------------------------------
    async def search(self, query: str, filters: Filters) -> AsyncIterator[RawItem]:
        item_selector = (self.config.get("list") or {}).get("item")
        if not item_selector:
            return
        seen: set[str] = set()
        count = 0
        for url in self.search_urls(query, filters):
            result = await self.fetch(url)
            if not result.ok:
                if result.blocked:
                    logger.warning("{}: blocked fetching {}", self.slug, url)
                break
            tree = P.parse_html(result.text)
            nodes = tree.css(item_selector)
            if not nodes:
                # No matches usually means the site changed, not that there are
                # zero results - flag it so the UI can prompt a selector fix.
                self.degraded = True
                logger.warning(
                    "{}: selector '{}' matched nothing on {}", self.slug, item_selector, url
                )
                break
            for node in nodes:
                item = self._item_from_node(node, self.spec.base_url, url)
                if item is None or item.external_id in seen:
                    continue
                seen.add(item.external_id)
                yield item
                count += 1
                if count >= filters.limit:
                    return

    async def crawl(self, query: str | None, filters: Filters) -> AsyncIterator[RawItem]:
        if query:
            async for item in self.search(query, filters):
                yield item
            return
        # No query: walk the configured category URLs (breadth for price history).
        item_selector = (self.config.get("list") or {}).get("item")
        for url in self.config.get("categories") or []:
            if not item_selector:
                break
            result = await self.fetch(url)
            if not result.ok:
                continue
            tree = P.parse_html(result.text)
            for node in tree.css(item_selector):
                item = self._item_from_node(node, self.spec.base_url, url)
                if item:
                    yield item

    async def fetch_item(self, url: str) -> RawItem | None:
        result = await self.fetch(url, ttl=0)
        if not result.ok:
            return None
        tree = P.parse_html(result.text)

        # Structured data first: it survives redesigns that break selectors.
        fallback: dict[str, Any] = {}
        if jsonld := P.extract_jsonld_product(tree):
            fallback = {
                "title": jsonld.get("title"),
                "price": jsonld.get("price"),
                "image": jsonld.get("image"),
                "description": jsonld.get("description"),
                "brand": jsonld.get("brand"),
                "availability": jsonld.get("availability"),
                "url": url,
            }
        elif meta := P.extract_meta(tree):
            fallback = {
                "title": meta.get("og:title"),
                "image": meta.get("og:image"),
                "description": meta.get("og:description"),
                "price": meta.get("product:price:amount"),
                "url": url,
            }

        detail = self._fields("detail")
        item = self._build(detail, tree, self.spec.base_url, url, fallback)
        if item is None and fallback.get("title"):
            self.degraded = True
        return item


def load_declarative_adapters(directory: Path | None = None) -> list[DeclarativeAdapter]:
    directory = directory or DECLARATIVE_DIR
    if not directory.exists():
        return []
    adapters: list[DeclarativeAdapter] = []
    for path in sorted(directory.glob("*.y*ml")):
        try:
            config = yaml.safe_load(path.read_text())
            if not config or not config.get("slug"):
                logger.error("Declarative adapter {} has no slug, skipping", path.name)
                continue
            adapters.append(DeclarativeAdapter(config, path))
        except Exception as exc:  # noqa: BLE001 - load the remaining store definitions
            logger.error("Failed to load declarative adapter {}: {}", path.name, exc)
    return adapters


def validate_declarative(config: dict[str, Any]) -> list[str]:
    """Return human-readable problems with a YAML config (used by the UI wizard)."""
    problems = []
    for required in ("slug", "base_url"):
        if not config.get(required):
            problems.append(f"missing required field: {required}")
    if config.get("kind") and config["kind"] not in {k.value for k in SourceKind}:
        problems.append(f"kind must be one of {[k.value for k in SourceKind]}")
    if config.get("tier") and config["tier"] not in {t.value for t in FetchTier}:
        problems.append(f"tier must be one of {[t.value for t in FetchTier]}")
    search = config.get("search") or {}
    if search.get("url") and "{query}" not in search["url"] and "{page}" not in search["url"]:
        problems.append("search.url should contain {query} and/or {page}")
    listing = config.get("list") or {}
    if search.get("url") and not listing.get("item"):
        problems.append("list.item selector is required when search.url is set")
    if listing.get("item") and not listing.get("title"):
        problems.append("list.title selector is required")
    return problems
