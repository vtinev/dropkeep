"""CBA Bulgaria (cba.bg): regional brochures only.

Verified against the live site, 2026-10:

* CBA is a franchise of regional operators (Коме in Sofia, Болеро in Burgas,
  Тим in Veliko Tarnovo). ``/brochures.php`` lists one ``div.brochure-card``
  per region: ``brochures_view.php?id=N`` (Adobe PDF viewer page), region and
  type badges, cover ``img`` and a direct PDF link (``a[download]``).
* No product data is published: the operators' own sites (e.g. kome.bg) only
  show offer images. Card PDFs keep the same path every week and state no
  dates, so ``external_id`` is the per-region slot id and validity is unknown.
"""

from __future__ import annotations

import re
from collections.abc import AsyncIterator
from urllib.parse import urljoin

from selectolax.lexbor import LexborHTMLParser as HTMLParser

from pricewatch.adapters._promo import ChainAdapter
from pricewatch.adapters.base import SourceSpec
from pricewatch.core.enums import SourceKind
from pricewatch.promos.schemas import BrochureItem
from pricewatch.scraping import parse as P

BASE = "https://cba.bg"
BROCHURES_URL = f"{BASE}/brochures.php"
_ID_RE = re.compile(r"brochures_view\.php\?id=(\d+)")


def parse_brochures(html: str) -> list[BrochureItem]:
    out: list[BrochureItem] = []
    seen: set[str] = set()
    for card in HTMLParser(html).css("div.brochure-card"):
        link = card.css_first("a[href*='brochures_view.php']")
        m = _ID_RE.search(link.attributes.get("href") or "") if link else None
        if not m or m.group(1) in seen:
            continue
        seen.add(m.group(1))
        region = P.clean_text(P.select_text(card, ".brochure-badge-region")) or P.clean_text(
            P.select_text(card, ".brochure-title")
        )
        kind = P.clean_text(P.select_text(card, ".brochure-badge-type")) or "Брошура"
        pdf = card.css_first("a[download][href$='.pdf']")
        img = card.css_first("img")
        out.append(
            BrochureItem(
                chain="cba",
                external_id=m.group(1),
                title=f"{kind} - {region}" if region else kind,
                url=urljoin(BASE + "/", link.attributes["href"]),
                pdf_url=urljoin(BASE + "/", pdf.attributes["href"]) if pdf else None,
                cover_url=urljoin(BASE + "/", img.attributes["src"])
                if img and img.attributes.get("src")
                else None,
            )
        )
    return out


class CbaPromoAdapter(ChainAdapter):
    spec = SourceSpec(
        country="BG",
        slug="promo_cba",
        name="CBA offers",
        kind=SourceKind.CHAIN,
        base_url=BASE,
        schedule_minutes=360,
        rate_limit_rps=0.3,
        cache_ttl_seconds=3600,
        notes=(
            "Brochures only: one PDF per regional operator from /brochures.php "
            "(no product list, no dates published). 1 request per run."
        ),
    )
    chains = ("cba",)

    async def brochures(self) -> AsyncIterator[BrochureItem]:
        res = await self.fetch(BROCHURES_URL)
        if not res.ok:
            return
        items = parse_brochures(res.text)
        if not items:
            self.degraded = True
        for item in items:
            yield item
