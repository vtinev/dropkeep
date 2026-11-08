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
from typing import TYPE_CHECKING, ClassVar, Literal

from pricewatch.adapters.base import BaseAdapter
from pricewatch.promos.schemas import BrochureItem, PromoItem

if TYPE_CHECKING:
    from pricewatch.core.models import Brochure


class ChainAdapter(BaseAdapter):
    # Chain slugs (promos.chains.CHAINS) this adapter can produce.
    chains: ClassVar[tuple[str, ...]] = ()
    # Opt in to `promos.brochure_extract`: read products out of the brochure
    # PDFs with the vision model. Only for chains whose web offers are a small
    # subset of the brochure; chains with full online catalogues (Lidl,
    # Kaufland...) would just get duplicates.
    extract_brochure_items: ClassVar[bool] = False
    # How the PDFs are read: "vision" renders pages for the multimodal model;
    # "text" hands the PDF to `brochure_text_items`, for brochures with a real
    # text layer (METRO). Text reading needs no model and takes seconds.
    brochure_reader: ClassVar[Literal["vision", "text"]] = "vision"
    # Download cap for this chain's PDFs (None: the extractor's default).
    brochure_pdf_max_bytes: ClassVar[int | None] = None
    # `search` and `crawl` stay the base class's empty ones: chain sources take
    # no part in product search or watches.

    async def promotions(self) -> AsyncIterator[PromoItem]:
        return
        yield  # pragma: no cover

    async def brochures(self) -> AsyncIterator[BrochureItem]:
        return
        yield  # pragma: no cover

    def brochure_text_items(self, brochure: Brochure, pdf: bytes) -> tuple[list[PromoItem], int]:
        """(items, page count) from a brochure PDF's text layer, for
        `brochure_reader = "text"`. CPU-bound; the extractor runs it in a thread."""
        raise NotImplementedError

    def handles_url(self, url: str) -> bool:
        # Never claim product URLs: the chain's retailer adapter (if any) owns them.
        return False
