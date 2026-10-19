"""Burlex supermarkets (burlex.bg): weekly offers and the current brochure.

Verified against the live site, 2026-10 (WordPress + WP Grid Builder):

* ``/бурлекс-оферти/`` renders the week's offers server-side as
  ``article.wpgb-card`` cards (``wpgb-post-<id>`` class): title in
  ``.caro_title``, the two dates (``15.10`` / ``21.10``, no year) in
  ``.wpgb-block-2`` / ``.wpgb-block-3``, regular price in ``.green-bubble``,
  promo price in ``.green-bubble-new`` (EUR, e.g. ``4.39 €``), unit in
  ``.description``, image as the lightbox ``href``. About ten offers a week.
* Brochures are a custom post type exposed by the public WP REST API,
  ``/wp-json/wp/v2/brochures``: the title carries the range
  (``Актуална брошура 15.10 – 21.10.2026``), the content embeds the dFlip PDF
  ``source`` and Yoast's ``og:image`` is the cover.
* robots.txt (Yoast default) disallows nothing.
"""

from __future__ import annotations

import html as htmllib
import json
import re
from collections.abc import AsyncIterator
from datetime import date
from urllib.parse import quote

from selectolax.parser import HTMLParser, Node

from pricewatch.adapters._promo import ChainAdapter
from pricewatch.adapters.base import SourceSpec
from pricewatch.core.enums import SourceKind
from pricewatch.promos.schemas import BrochureItem, PromoItem
from pricewatch.scraping import parse as P

BASE = "https://burlex.bg"
OFFERS_URL = f"{BASE}/{quote('бурлекс-оферти')}/"
BROCHURES_API = f"{BASE}/wp-json/wp/v2/brochures?per_page=10"

# "08.10. - 21.10.2026", "15.10 – 21.10.2026", "от 20.10 до 26.10", "20.10.2026 - 26.10.2026"
_RANGE_RE = re.compile(
    r"(\d{1,2})\.(\d{1,2})\.?(?:(\d{4})|(?=\D|$))\s*(?:г\.)?\s*(?:-|–|—|до)\s*"
    r"(\d{1,2})\.(\d{1,2})\.?(\d{4})?"
)
_PDF_RE = re.compile(r'"source":"([^"]+?\.pdf)"')
_OG_IMAGE_RE = re.compile(r'<meta property="og:image" content="([^"]+)"')


def nearest_date(day: int, month: int, ref: date) -> date | None:
    """A day.month without a year, placed in whichever year is closest to `ref`."""
    candidates = []
    for year in (ref.year - 1, ref.year, ref.year + 1):
        try:
            candidates.append(date(year, month, day))
        except ValueError:
            continue
    return min(candidates, key=lambda d: abs((d - ref).days)) if candidates else None


def parse_date_range(text: str | None, ref: date | None = None) -> tuple[date | None, date | None]:
    """Bulgarian brochure ranges; a missing year comes from the other end or `ref`."""
    m = _RANGE_RE.search(text or "")
    if not m:
        return None, None
    d1, m1, y1, d2, m2, y2 = m.groups()
    ref = ref or date.today()
    try:
        end = date(int(y2), int(m2), int(d2)) if y2 else nearest_date(int(d2), int(m2), ref)
        if end is None:
            return None, None
        if y1:
            start = date(int(y1), int(m1), int(d1))
        else:
            start = date(end.year, int(m1), int(d1))
            if start > end:  # "28.12 - 03.01.2027"
                start = date(end.year - 1, int(m1), int(d1))
    except ValueError:
        return None, None
    return start, end


def _post_id(card: Node) -> str | None:
    for cls in (card.attributes.get("class") or "").split():
        if cls.startswith("wpgb-post-"):
            return cls.removeprefix("wpgb-post-")
    return None


def parse_offers(html: str, ref: date | None = None) -> list[PromoItem]:
    ref = ref or date.today()
    tree = HTMLParser(html)
    out: list[PromoItem] = []
    seen: set[str] = set()
    for card in tree.css("article.wpgb-card"):
        post_id = _post_id(card)
        title = P.clean_text(P.select_text(card, ".caro_title"))
        new_price = P.select_text(card, ".green-bubble-new")
        if not post_id or not title or not new_price:
            continue  # recipes and other grids share the card markup but carry no price
        price, currency = P.parse_price(new_price)
        old_price, _ = P.parse_price(P.select_text(card, ".green-bubble"))
        start, end = parse_date_range(
            f"{P.select_text(card, '.wpgb-block-2')} - {P.select_text(card, '.wpgb-block-3')}", ref
        )
        external_id = f"{post_id}-{start.isoformat()}" if start else post_id
        if external_id in seen:
            continue
        seen.add(external_id)
        link = card.css_first("a.wpgb-card-layer-link")
        image = card.css_first(".wpgb-card-media-thumbnail a")
        out.append(
            PromoItem(
                chain="burlex",
                external_id=external_id,
                title=title,
                url=link.attributes.get("href") if link else None,
                image_url=image.attributes.get("href") if image else None,
                price=price,
                old_price=old_price,
                currency=currency or "EUR",
                unit=P.clean_text(P.select_text(card, ".description")) or None,
                valid_from=start,
                valid_to=end,
                raw={"post_id": post_id},
            )
        )
    return out


def parse_brochures_api(text: str, ref: date | None = None) -> list[BrochureItem]:
    try:
        posts = json.loads(text)
    except ValueError:
        return []
    out: list[BrochureItem] = []
    for post in posts if isinstance(posts, list) else []:
        title = htmllib.unescape((post.get("title") or {}).get("rendered") or "").strip()
        link = post.get("link")
        if not title or not link:
            continue
        content = ((post.get("content") or {}).get("rendered") or "").replace("\\/", "/")
        pdf = _PDF_RE.search(content)
        og = _OG_IMAGE_RE.search(post.get("yoast_head") or "")
        start, end = parse_date_range(title, ref)
        out.append(
            BrochureItem(
                chain="burlex",
                external_id=str(post.get("id")),
                title=title,
                url=link,
                pdf_url=pdf.group(1) if pdf else None,
                cover_url=og.group(1) if og else None,
                valid_from=start,
                valid_to=end,
            )
        )
    return out


class BurlexAdapter(ChainAdapter):
    spec = SourceSpec(
        slug="promo_burlex",
        name="Burlex promotions",
        kind=SourceKind.CHAIN,
        base_url=BASE,
        rate_limit_rps=0.3,
        schedule_minutes=360,
        cache_ttl_seconds=3600,
        notes="Weekly offers page (server-rendered WP Grid Builder cards) + brochures via the "
        "public WP REST API. 2 requests per run.",
    )
    chains = ("burlex",)

    async def promotions(self) -> AsyncIterator[PromoItem]:
        res = await self.fetch(OFFERS_URL)
        if not res.ok:
            raise RuntimeError(f"burlex offers: HTTP {res.status}{' blocked' if res.blocked else ''}")
        items = parse_offers(res.text)
        if not items:
            self.degraded = True
        for item in items:
            yield item

    async def brochures(self) -> AsyncIterator[BrochureItem]:
        res = await self.fetch(BROCHURES_API)
        if not res.ok:
            raise RuntimeError(f"burlex brochures: HTTP {res.status}{' blocked' if res.blocked else ''}")
        for item in parse_brochures_api(res.text):
            yield item
