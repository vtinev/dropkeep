"""Kimbino.bg brochure aggregator: weekly leaflets for many chains at once.

Verified against the live site, 2026-10:

* One page per store, ``https://www.kimbino.bg/<store-slug>/``. Each carries a
  schema.org ``@graph`` whose ``ItemList`` (``@id`` ending ``#itemlist``) lists
  that store's current brochures: ``url`` (ends in ``-<numeric id>/``),
  ``name``, ``temporalCoverage`` (``<ISO start>/<ISO end>``) and
  ``primaryImageOfPage`` - either an inline ``ImageObject`` or an ``@id``
  reference to the page's ``#primaryimage`` node (the store's newest cover).
* Item URLs in the JSON-LD use a Cyrillic store slug for some stores
  (``/кауфланд/...``); they resolve, but are percent-encoded here.
* Cover images are signed thumbor URLs (the size is part of the signature), so
  they are used as given rather than resized.
* Store slugs are Kimbino's own, mapped to ours in ``STORES``; Kimbino lists
  ~70 stores, only those in our chain catalogue are fetched (one request each).
* robots.txt disallows ``/offers/``, ``/api/``, ``/ajax/`` and search - this
  adapter only reads the store pages, which are allowed. No per-item prices
  are scraped: Kimbino's product offers live under the disallowed ``/offers/``.
"""

from __future__ import annotations

import json
import re
from collections.abc import AsyncIterator, Iterator
from datetime import date
from typing import Any
from urllib.parse import quote

from loguru import logger
from selectolax.parser import HTMLParser

from pricewatch.adapters._promo import ChainAdapter
from pricewatch.adapters.base import SourceSpec
from pricewatch.core.enums import SourceKind
from pricewatch.promos.schemas import BrochureItem

BASE = "https://www.kimbino.bg"

# Kimbino store slug -> our chain slug (promos.chains.CHAINS).
STORES: dict[str, str] = {
    "aiko-xxxl": "aiko",
    "bauhaus": "bauhaus",
    "billa": "billa",
    "cba": "cba",
    "dm-drogeriemarkt": "dm",
    "fantastiko": "fantastico",
    "homemax": "homemax",
    "ikea": "ikea",
    "jysk": "jysk",
    "kaufland": "kaufland",
    "lidl": "lidl",
    "lilly-drogerie": "lilly",
    "metro": "metro",
    "mr-bricolage": "mrbricolage",
    "my-market": "mymarket",
    "pepco": "pepco",
    "praktiker": "praktiker",
    "supermarket-burleks": "burlex",
    "t-market": "tmarket",
    "tehnomarket": "technomarket",
    "tehnopolis": "technopolis",
    "zora": "zora",
}

_ID_RE = re.compile(r"-(\d+)/?$")


def _graph_nodes(tree: HTMLParser) -> Iterator[dict[str, Any]]:
    for script in tree.css('script[type="application/ld+json"]'):
        try:
            data = json.loads(script.text() or "")
        except ValueError:
            continue
        for node in data if isinstance(data, list) else [data]:
            if not isinstance(node, dict):
                continue
            graph = node.get("@graph")
            if isinstance(graph, list):
                yield from (n for n in graph if isinstance(n, dict))
            else:
                yield node


def _iso_date(raw: str | None) -> date | None:
    try:
        return date.fromisoformat(raw[:10]) if raw else None
    except ValueError:
        return None


def _image_url(ref: Any, nodes: dict[str, dict[str, Any]]) -> str | None:
    if not isinstance(ref, dict):
        return None
    if ref.get("url"):
        return ref["url"]
    target = nodes.get(ref.get("@id", ""))
    return (target or {}).get("url") or (target or {}).get("contentUrl")


def parse_store(html: str, chain: str) -> list[BrochureItem] | None:
    """Brochures on one Kimbino store page.

    Returns None when the page has no ``ItemList`` at all (markup drift), and
    an empty list when the store simply has no current brochure.
    """
    tree = HTMLParser(html)
    graph = list(_graph_nodes(tree))
    nodes = {n["@id"]: n for n in graph if isinstance(n.get("@id"), str)}
    lists = [n for n in graph if n.get("@type") == "ItemList"]
    if not lists:
        return None
    out: list[BrochureItem] = []
    seen: set[str] = set()
    for item_list in lists:
        for entry in item_list.get("itemListElement") or []:
            item = (entry or {}).get("item") or {}
            url = item.get("url") or item.get("@id")
            if not url:
                continue
            match = _ID_RE.search(url.split("?")[0])
            if not match or match.group(1) in seen:
                continue
            seen.add(match.group(1))
            start, _, end = (item.get("temporalCoverage") or "").partition("/")
            out.append(
                BrochureItem(
                    chain=chain,
                    external_id=match.group(1),
                    title=(item.get("name") or "").strip() or "Брошура",
                    url=quote(url, safe=":/?#=&%+"),
                    cover_url=_image_url(item.get("primaryImageOfPage"), nodes),
                    valid_from=_iso_date(start),
                    valid_to=_iso_date(end),
                )
            )
    return out


class KimbinoAdapter(ChainAdapter):
    spec = SourceSpec(
        slug="promo_kimbino",
        name="Kimbino brochures",
        kind=SourceKind.CHAIN,
        base_url=BASE,
        rate_limit_rps=0.4,
        schedule_minutes=720,
        cache_ttl_seconds=3600,
        notes=(
            "Brochure aggregator (Kimbino Green s.r.o.). One store page per chain in our "
            "catalogue (~22 requests), parsed from schema.org JSON-LD. robots.txt allows "
            "store pages; /offers/ and /api/ are disallowed and not used."
        ),
    )
    chains = tuple(dict.fromkeys(STORES.values()))

    async def brochures(self) -> AsyncIterator[BrochureItem]:
        failed: list[str] = []
        drifted = 0  # pages that loaded but carried no ItemList (selector drift)
        for store, chain in STORES.items():
            res = await self.fetch(f"{BASE}/{store}/")
            if not res.ok:
                failed.append(f"{store} ({'blocked' if res.blocked else res.status})")
                continue
            items = parse_store(res.text, chain)
            if items is None:
                drifted += 1
                failed.append(f"{store} (no ItemList)")
                logger.warning("kimbino: no ItemList on /{}/", store)
                continue
            for item in items:
                yield item
        if drifted:
            self.degraded = True
        if failed:
            # Raising after yielding keeps what was found but marks the run as
            # incomplete, so brochures of the failed stores are not retired.
            raise RuntimeError(f"kimbino: {len(failed)} store page(s) failed: {', '.join(failed)}")
