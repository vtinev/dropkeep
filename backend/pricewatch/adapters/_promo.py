"""Base class for store-chain promotion adapters.

A chain adapter does not search; it enumerates the chain's current offers and
brochures. `promos.service.run_chain_source` drives it on a schedule and owns
storage, EUR conversion, discounts, categorisation and expiry.

Conventions for implementers:
* Yield only what the site states. Leave `old_price`/`valid_to` as None rather
  than guessing; the UI handles missing values.
* `external_id` must be stable across runs for the same offer in the same
  campaign, otherwise every run looks like brand-new promotions.
* Set `self.degraded = True` when the page loaded but parsing found nothing
  where items were expected (selector drift), so Sources shows "needs attention".
* Stay polite: these pages change weekly. A handful of requests per run.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import ClassVar

from pricewatch.adapters.base import BaseAdapter
from pricewatch.core.schemas import Filters, RawItem
from pricewatch.promos.schemas import BrochureItem, PromoItem


class ChainAdapter(BaseAdapter):
    # Chain slugs (promos.chains.CHAINS) this adapter can produce.
    chains: ClassVar[tuple[str, ...]] = ()

    async def promotions(self) -> AsyncIterator[PromoItem]:
        return
        yield  # pragma: no cover

    async def brochures(self) -> AsyncIterator[BrochureItem]:
        return
        yield  # pragma: no cover

    # Chain sources take no part in product search or watches.
    async def search(self, query: str, filters: Filters) -> AsyncIterator[RawItem]:
        return
        yield  # pragma: no cover

    async def crawl(self, query: str | None, filters: Filters) -> AsyncIterator[RawItem]:
        return
        yield  # pragma: no cover

    def handles_url(self, url: str) -> bool:
        # Never claim product URLs: the chain's retailer adapter (if any) owns them.
        return False
