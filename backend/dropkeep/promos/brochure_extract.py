"""Read products out of brochure PDFs with the vision model.

Some chains (Burlex) publish the week's full range only as a leaflet PDF whose
pages are flat images: no text layer, so there is nothing to parse. This module
renders each page, asks the multimodal model which products are on it, and
stores them as promotions tied to the brochure.

It runs as its own scheduled job (`tasks.scheduler`), not inside the chain's
refresh: a brochure is 20-30 pages and every page is one model call, far past
the per-run budget. Each PDF is read once; the brochure row records the result,
and a failed read is retried on later sweeps up to MAX_ATTEMPTS. Everything
degrades to "brochure stays a link" when there is no model.
"""

from __future__ import annotations

import asyncio
import hashlib
import io
import os
import shutil
from datetime import datetime
from typing import Any

import httpx
import sqlalchemy as sa
from loguru import logger
from PIL import Image

from dropkeep.config import settings
from dropkeep.core.db import session_scope
from dropkeep.core.models import Brochure, Promotion, Source, utcnow
from dropkeep.core.text import normalize
from dropkeep.llm.client import llm, llm_purpose
from dropkeep.promos import service
from dropkeep.promos.activity import activity
from dropkeep.promos.brochure_layout import Box, badge_sheet, item_tiles, price_badges
from dropkeep.promos.chains import CHAINS
from dropkeep.promos.schemas import PromoItem
from dropkeep.scraping.fetcher import default_headers
from dropkeep.scraping.ratelimit import gate

MAX_ATTEMPTS = 3
MAX_PDF_BYTES = 80 * 1024 * 1024
BROCHURES_PER_SWEEP = 2
# Text-layer brochures take seconds, not model minutes.
TEXT_BROCHURES_PER_SWEEP = 10
# A brochure product counts as a copy of a web offer at the same price when
# this share of the shorter title's words also appear in the other.
DUPLICATE_OVERLAP = 0.6
# A4-ish leaflet pages are ~600 pt wide; 2x gives ~1200 px, enough for the
# small "500 г / опаковка" lines without blowing up the request.
RENDER_SCALE = 2.0
JPEG_QUALITY = 85
MAX_TITLE = 200
# Each product's picture is its tile cut out of the page (photo + name + price),
# served token-free by api.app at {PW_BASE_PATH}{IMAGES_ROUTE}/<brochure id>/<digest>.jpg.
IMAGES_DIR = settings.data_dir / "brochure_images"
IMAGES_DIR.mkdir(parents=True, exist_ok=True)  # the static mount stats it on first request
IMAGES_ROUTE = "/brochure-images"
TILE_MAX_WIDTH = 480
TILE_QUALITY = 80
# Bumped when tiles are cut differently, so browsers drop the old pictures.
TILE_VERSION = 2

PAGE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "items": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "brand": {"type": ["string", "null"]},
                    "title": {"type": "string"},
                    "unit": {"type": ["string", "null"]},
                    "price": {"type": ["number", "null"]},
                    "old_price": {"type": ["number", "null"]},
                    "discount_pct": {"type": ["number", "null"]},
                    "currency": {"type": ["string", "null"]},
                    # The 8B model's coordinates come back in an inconsistent
                    # scale, but which row a tile is in, its left-to-right order
                    # and whether it spans two rows are reliable: `grid_tiles`
                    # uses only that.
                    "box": {
                        "type": "array",
                        "items": {"type": "number"},
                        "minItems": 4,
                        "maxItems": 4,
                    },
                },
                # Every key required (nullable): with only title/price required
                # the model skips brand and unit, and two "Крави кашкавал" from
                # different makers become one product.
                "required": [
                    "brand",
                    "title",
                    "unit",
                    "price",
                    "old_price",
                    "discount_pct",
                    "currency",
                    "box",
                ],
            },
        }
    },
    "required": ["items"],
}

SYSTEM = (
    "You read one page of a Bulgarian retail leaflet (брошура) and list every product "
    "offer printed on it. For each product: brand is the maker's name, usually printed in "
    "capitals above the product name (ВЕРЕЯ, MEGGLE, DANONE...) or on the pack - read it "
    "carefully, null only when no brand is printed; title is the product name as printed, "
    "in Bulgarian, without brand, price or percentage; unit is the pack size or weight line "
    "printed under the name ('500 мл', '400 г', '1 л', 'за кг') - always fill it when a "
    "size is printed, else null; price is the promotional price - the large highlighted "
    "number - as a plain "
    "number; old_price is the smaller crossed-out regular price, or null; discount_pct is "
    "the number in a badge like '-22%', or null; currency is 'EUR' when prices carry €, "
    "'BGN' when they carry лв. Only list products with a readable price. Never invent a "
    "product, price or unit - skip anything you cannot read. Ignore recipes, slogans, "
    "store information and page footers. One entry per product. box is the bounding box "
    "[x1, y1, x2, y2] of the product's whole tile (photo, name and price) as numbers 0-1000 "
    "relative to the page width and height; a tall tile that spans two rows gets a tall box."
)


# --------------------------------------------------------------------------
# PDF -> page images
# --------------------------------------------------------------------------
async def download_pdf(url: str, max_bytes: int = MAX_PDF_BYTES) -> bytes | None:
    """Fetch the PDF politely (same per-domain gate as page fetches)."""
    async with gate.slot(url):
        try:
            async with (
                httpx.AsyncClient(
                    follow_redirects=True, timeout=120.0, headers=default_headers()
                ) as client,
                client.stream("GET", url) as resp,
            ):
                if resp.status_code != 200:
                    logger.warning("brochure pdf {}: HTTP {}", url, resp.status_code)
                    return None
                buf = io.BytesIO()
                async for chunk in resp.aiter_bytes():
                    buf.write(chunk)
                    if buf.tell() > max_bytes:
                        logger.warning("brochure pdf {}: over {} bytes", url, max_bytes)
                        return None
        except (httpx.HTTPError, httpx.InvalidURL, OSError) as exc:
            logger.warning("brochure pdf {}: {!r}", url, exc)
            return None
    data = buf.getvalue()
    if not data.startswith(b"%PDF"):
        logger.warning("brochure pdf {}: not a PDF ({!r})", url, data[:16])
        return None
    return data


def render_pages(
    pdf: bytes, *, max_pages: int | None = None, scale: float = RENDER_SCALE
) -> tuple[int, list[tuple[int, bytes]]]:
    """(page count, [(1-based page number, JPEG bytes)]). CPU-bound; call via
    `asyncio.to_thread`."""
    import pypdfium2 as pdfium

    doc = pdfium.PdfDocument(pdf)
    try:
        count = len(doc)
        limit = count if max_pages is None else min(count, max_pages)
        out: list[tuple[int, bytes]] = []
        for index in range(limit):
            page = doc[index]
            try:
                image = page.render(scale=scale).to_pil().convert("RGB")
            finally:
                page.close()
            buf = io.BytesIO()
            image.save(buf, format="JPEG", quality=JPEG_QUALITY, optimize=True)
            out.append((index + 1, buf.getvalue()))
        return count, out
    finally:
        doc.close()


# --------------------------------------------------------------------------
# Model output -> PromoItem
# --------------------------------------------------------------------------
def _number(value: Any, *, lo: float = 0.0, hi: float = 100000.0) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if lo < number < hi else None


def brochure_key(brochure: Brochure) -> str:
    """The brochure's id within its chain ("burlex:14723" -> "14723")."""
    return brochure.external_id.removeprefix(f"{brochure.chain}:")


def items_from_page(
    brochure: Brochure, page_no: int, data: dict[str, Any] | None
) -> list[PromoItem]:
    """Turn one page's model output into items. Drops anything without a
    readable title and price; keeps `external_id` stable across re-reads by
    hashing the normalised title, unit and price rather than the page order
    (the price keeps two same-named products from different makers apart when
    the model misses a brand)."""
    rows = (data or {}).get("items")
    if not isinstance(rows, list):
        return []
    out: list[PromoItem] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        title = " ".join(str(row.get("title") or "").split())[:MAX_TITLE]
        price = _number(row.get("price"))
        if len(title) < 2 or price is None:
            continue
        brand = " ".join(str(row.get("brand") or "").split())[:128] or None
        if brand and brand.lower() not in title.lower():
            title = f"{brand} {title}"
        unit = " ".join(str(row.get("unit") or "").split())[:64] or None
        old_price = _number(row.get("old_price"))
        if old_price is not None and old_price <= price:
            old_price = None
        currency = "BGN" if str(row.get("currency") or "").upper() == "BGN" else "EUR"
        digest = hashlib.sha1(
            f"{normalize(title, drop_stopwords=False)}|{unit or ''}|{price:.2f}".encode(),
            usedforsecurity=False,
        ).hexdigest()[:12]
        raw: dict[str, Any] = {"brochure_id": brochure.id, "page": page_no, "extracted": "vision"}
        box = row.get("box")
        if isinstance(box, list) and len(box) == 4:
            try:
                x1, y1, x2, y2 = (float(v) for v in box)
                if x2 > x1 and y2 > y1:
                    raw["box"] = [x1, y1, x2, y2]
            except (TypeError, ValueError):
                pass
        out.append(
            PromoItem(
                chain=brochure.chain,
                external_id=f"brochure:{brochure_key(brochure)}:{digest}",
                title=title,
                url=brochure.url,
                price=price,
                old_price=old_price,
                currency=currency,
                discount_pct=_number(row.get("discount_pct"), hi=100.0),
                unit=unit,
                brand=brand,
                valid_from=brochure.valid_from,
                valid_to=brochure.valid_to,
                raw=raw,
            )
        )
    return out


BADGE_PROMPT = (
    "This image shows {n} numbered price tags cut from a supermarket leaflet. For each "
    "number, give the big promotional price printed on that tag as a decimal number (a tag "
    "showing a big 2 and a raised 99 is 2.99). Ignore the small crossed-out old price. Use "
    "null when the picture is not a price tag or the price is unreadable."
)
BADGE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "prices": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"n": {"type": "integer"}, "price": {"type": ["number", "null"]}},
                "required": ["n", "price"],
            },
        }
    },
    "required": ["prices"],
}


async def read_badge_prices(image: Image.Image, badges: list[Box]) -> list[float | None] | None:
    """The price on each badge, read by the vision model in one call. None
    when the model is unavailable; a None price marks a false badge (green
    packaging, a logo)."""
    if not badges:
        return None
    sheet = await asyncio.to_thread(badge_sheet, image, badges)
    data = None
    for attempt in range(2):  # LM Studio now and then drops a call while it reloads the model
        if attempt:
            await asyncio.sleep(5)
        data = await llm.generate_json_vision(
            BADGE_PROMPT.format(n=len(badges)), BADGE_SCHEMA, [sheet], max_tokens=1024
        )
        if data is not None:
            break
    rows = (data or {}).get("prices")
    if not isinstance(rows, list):
        return None
    read: dict[int, float | None] = {}
    for row in rows:
        if isinstance(row, dict) and isinstance(row.get("n"), int):
            read[row["n"]] = _number(row.get("price"))
    return [read.get(n + 1) for n in range(len(badges))]


def image_url(brochure_id: int, digest: str) -> str:
    base = os.environ.get("PW_BASE_PATH", "").rstrip("/")
    return f"{base}{IMAGES_ROUTE}/{brochure_id}/{digest}.jpg?v={TILE_VERSION}"


def attach_images(
    brochure_id: int,
    page: bytes | Image.Image,
    items: list[PromoItem],
    *,
    badges: list[Box] | None = None,
    badge_prices: list[float | None] | None = None,
) -> int:
    """Cut each item's tile out of the rendered page, save it, and point the
    item's `image_url` at it. Items without a usable box keep no image."""
    boxed = [item for item in items if "box" in item.raw]
    if not boxed:
        return 0
    image = page if isinstance(page, Image.Image) else _page_image(page)
    tiles = item_tiles(
        image,
        [tuple(item.raw["box"]) for item in boxed],
        [item.price for item in boxed],
        badges,
        badge_prices,
    )
    saved = 0
    for item, box in zip(boxed, tiles, strict=True):
        if box is None:
            continue  # no price badge of its own: better no picture than a neighbour's
        save_tile(brochure_id, image, box, item)
        saved += 1
    return saved


def save_tile(brochure_id: int, image: Image.Image, box: Box, item: PromoItem) -> None:
    """Cut `box` (pixels) out of the page, save it and point the item at it."""
    folder = IMAGES_DIR / str(brochure_id)
    folder.mkdir(parents=True, exist_ok=True)
    x1, y1, x2, y2 = box
    tile = image.crop(
        (
            max(0, round(x1)),
            max(0, round(y1)),
            min(image.width, round(x2)),
            min(image.height, round(y2)),
        )
    )
    if tile.width > TILE_MAX_WIDTH:
        tile = tile.resize(
            (TILE_MAX_WIDTH, round(tile.height * TILE_MAX_WIDTH / tile.width)),
            Image.Resampling.LANCZOS,
        )
    digest = item.external_id.rsplit(":", 1)[-1]
    tile.save(folder / f"{digest}.jpg", format="JPEG", quality=TILE_QUALITY, optimize=True)
    item.image_url = image_url(brochure_id, digest)


def attach_text_tiles(brochure_id: int, pdf: bytes, items: list[PromoItem]) -> int:
    """Pictures for text-read items: each carries its tile in PDF points
    (`raw["tile"]`, top-down) and page; render only the pages that have
    items and cut the tiles. CPU-bound; call via `asyncio.to_thread`."""
    import pypdfium2 as pdfium

    by_page: dict[int, list[PromoItem]] = {}
    for item in items:
        if item.raw.get("tile") and item.raw.get("page"):
            by_page.setdefault(int(item.raw["page"]), []).append(item)
    if not by_page:
        return 0
    doc = pdfium.PdfDocument(pdf)
    saved = 0
    try:
        for page_no, page_items in sorted(by_page.items()):
            if not 1 <= page_no <= len(doc):
                continue
            page = doc[page_no - 1]
            try:
                image = page.render(scale=RENDER_SCALE).to_pil().convert("RGB")
            finally:
                page.close()
            for item in page_items:
                x1, y1, x2, y2 = (v * RENDER_SCALE for v in item.raw["tile"])
                if x2 - x1 >= 20 and y2 - y1 >= 20:
                    save_tile(brochure_id, image, (x1, y1, x2, y2), item)
                    saved += 1
    finally:
        doc.close()
    return saved


def prune_images(kept_brochure_ids: set[int]) -> int:
    """Delete tile folders of brochures that no longer exist. Returns the count."""
    if not IMAGES_DIR.exists():
        return 0
    removed = 0
    for folder in IMAGES_DIR.iterdir():
        if folder.is_dir() and folder.name.isdigit() and int(folder.name) not in kept_brochure_ids:
            shutil.rmtree(folder, ignore_errors=True)
            removed += 1
    return removed


def _prompt(brochure: Brochure, page_no: int, page_count: int) -> str:
    chain = CHAINS[brochure.chain].name if brochure.chain in CHAINS else brochure.chain
    span = ""
    if brochure.valid_from and brochure.valid_to:
        span = f", valid {brochure.valid_from:%d.%m} - {brochure.valid_to:%d.%m.%Y}"
    return (
        f"Page {page_no} of {page_count} of the {chain} leaflet{span}. "
        "List every product offer on this page."
    )


def _page_image(page: bytes) -> Image.Image:
    return Image.open(io.BytesIO(page)).convert("RGB")


async def cut_page(brochure_id: int, page: bytes, items: list[PromoItem]) -> int:
    """Find the page's price badges, have the model read them, and cut each
    item's picture around the badge with its price."""
    boxed = sum("box" in item.raw for item in items)
    if not boxed:
        return 0
    image = await asyncio.to_thread(_page_image, page)
    badges = await asyncio.to_thread(price_badges, image, boxed)
    badge_prices = await read_badge_prices(image, badges)
    return await asyncio.to_thread(
        attach_images, brochure_id, image, items, badges=badges, badge_prices=badge_prices
    )


async def read_brochure(brochure: Brochure, pdf: bytes) -> tuple[list[PromoItem], int, int, int]:
    """(items, page count, pages read, pages the model failed on)."""
    page_count, pages = await asyncio.to_thread(
        render_pages, pdf, max_pages=settings.brochure_extract_max_pages
    )

    items: list[PromoItem] = []
    seen: set[str] = set()
    failed = 0
    # One page at a time: a single local model serves requests in turn anyway,
    # and a queue of 26 page images is just 26 ways to hit its limits at once.
    chain = CHAINS[brochure.chain].name if brochure.chain in CHAINS else brochure.chain
    for page_no, image in pages:
        activity.brochure_page(page_no, len(pages), len(items))
        purpose = llm_purpose.set(f"{chain} brochure, page {page_no}/{len(pages)}")
        try:
            data = await llm.generate_json_vision(
                _prompt(brochure, page_no, page_count), PAGE_SCHEMA, [image], system=SYSTEM
            )
            if data is None:
                failed += 1
                continue
            page_items = []
            for item in items_from_page(brochure, page_no, data):
                if item.external_id not in seen:  # a product shown on two pages
                    seen.add(item.external_id)
                    page_items.append(item)
            try:
                await cut_page(brochure.id, image, page_items)
            except Exception:  # noqa: BLE001 - a bad crop must not cost the page's products
                logger.exception("brochure {} page {}: tile images failed", brochure.id, page_no)
            items.extend(page_items)
        finally:
            llm_purpose.reset(purpose)
    activity.brochure_page(len(pages), len(pages), len(items))
    return items, page_count, len(pages), failed


# --------------------------------------------------------------------------
# Orchestration
# --------------------------------------------------------------------------
def _adapter(slug: str) -> Any:
    from dropkeep.adapters.base import all_adapters

    return all_adapters().get(slug)


def _reader(adapter: Any) -> str:
    return getattr(type(adapter), "brochure_reader", "vision") if adapter is not None else "vision"


async def read_brochure_text(
    adapter: Any, brochure: Brochure, pdf: bytes
) -> tuple[list[PromoItem], int, int, int]:
    """(items, page count, pages read, pages failed) via the adapter's text reader."""
    items, page_count = await asyncio.to_thread(adapter.brochure_text_items, brochure, pdf)
    try:
        await asyncio.to_thread(attach_text_tiles, brochure.id, pdf, items)
    except Exception:  # noqa: BLE001 - a bad render must not cost the brochure's products
        logger.exception("brochure {}: tile images failed", brochure.id)
    return items, page_count, page_count, 0


def _words(text: str) -> set[str]:
    return set(normalize(text).split())


async def drop_web_duplicates(
    session: Any, source: Source, items: list[PromoItem], brochure_id: int | None = None
) -> tuple[list[PromoItem], int]:
    """Leave out brochure products the chain already lists at the same price,
    or under the same article number, so the offer shows once: on its web
    feed (with the web row's photo and link) or in another of its brochures
    (Lidl prints the same offer in the weekly flyer and in "Сваляме цените")."""
    rows = (
        await session.execute(
            sa.select(Promotion.title, Promotion.price, Promotion.raw).where(
                Promotion.source_id == source.id,
                sa.or_(Promotion.brochure_id.is_(None), Promotion.brochure_id != brochure_id),
                Promotion.is_active.is_(True),
            )
        )
    ).all()
    web = [(_words(title), price) for title, price, _ in rows if price is not None]
    articles = {a for *_, raw in rows for a in ((raw or {}).get("articles") or [])}
    keep: list[PromoItem] = []
    for item in items:
        if articles & set((item.raw or {}).get("articles") or []):
            continue
        words = _words(item.title)
        duplicate = bool(words) and any(
            abs(price - item.price) <= 0.011
            and len(words & other) >= DUPLICATE_OVERLAP * min(len(words), len(other))
            for other, price in web
            if other
        )
        if not duplicate:
            keep.append(item)
    return keep, len(items) - len(keep)


async def extract_brochure(brochure_id: int) -> dict[str, Any]:
    """Read one brochure's PDF and store its products. Never raises."""
    result: dict[str, Any] = {"brochure": brochure_id, "error": "interrupted"}
    try:
        result = await _extract_brochure(brochure_id)
        return result
    finally:
        activity.brochure_finished(result)


async def _extract_brochure(brochure_id: int) -> dict[str, Any]:
    from dropkeep.tasks.runner import _write_lock

    async with session_scope() as session:
        brochure = await session.get(Brochure, brochure_id)
        if brochure is None or not brochure.pdf_url:
            return {"brochure": brochure_id, "skipped": "no pdf"}
        source_id, pdf_url = brochure.source_id, brochure.pdf_url
        source_row = await session.get(Source, source_id)
        adapter = _adapter(source_row.slug) if source_row is not None else None
        session.expunge(brochure)  # a detached snapshot for the long read

    text = _reader(adapter) == "text"
    chain_name = CHAINS[brochure.chain].name if brochure.chain in CHAINS else brochure.chain
    activity.brochure_started(
        brochure_id, chain_name, f"{chain_name}: {brochure.title}", "text" if text else "vision"
    )
    max_bytes = getattr(type(adapter), "brochure_pdf_max_bytes", None) or MAX_PDF_BYTES
    pdf = await download_pdf(pdf_url, max_bytes=max_bytes)
    error: str | None = None
    if pdf is None:
        items, page_count, read, failed = [], None, 0, 0
        error = "download failed"
    else:
        try:
            if text:
                items, page_count, read, failed = await read_brochure_text(adapter, brochure, pdf)
                activity.brochure_page(page_count, page_count, len(items))
            else:
                items, page_count, read, failed = await read_brochure(brochure, pdf)
        except Exception as exc:  # noqa: BLE001 - a corrupt PDF, a renderer crash
            logger.exception("brochure {} ({}): read failed", brochure_id, pdf_url)
            items, page_count, read, failed, error = [], None, 0, 0, repr(exc)
    clean = error is None and failed == 0 and read > 0

    async with _write_lock, session_scope() as session:
        row = await session.get(Brochure, brochure_id)
        source = await session.get(Source, source_id)
        if row is None or source is None:
            return {"brochure": brochure_id, "skipped": "gone"}
        row.extract_attempts = (row.extract_attempts or 0) + 1
        if page_count:
            row.page_count = page_count
        # A partial read still stores what it got (complete=False keeps rows an
        # earlier, better read produced) and is retried on the next sweep.
        # After the last allowed try, whatever was read is final.
        duplicates = 0
        if text:
            items, duplicates = await drop_web_duplicates(session, source, items, row.id)
        stats = await service.ingest_promotions(
            session, source, items, complete=clean, brochure=row
        )
        final = clean or row.extract_attempts >= MAX_ATTEMPTS
        if final:
            row.items_extracted_at = utcnow()
            row.items_found = stats["found"]
        await session.flush()
        attempts = row.extract_attempts

    result = {
        "brochure": brochure_id,
        "pages": page_count,
        "pages_read": read,
        "pages_failed": failed,
        "items": stats["found"],
        "new": stats["new"],
        "web_duplicates": duplicates,
        "reader": "text" if text else "vision",
        "attempt": attempts,
        "final": final,
        "error": error,
    }
    logger.info("brochure extraction: {}", result)
    return result


def _opted_in_slugs(reader: str | None = None) -> list[str]:
    from dropkeep.adapters.base import all_adapters

    return [
        slug
        for slug, adapter in all_adapters().items()
        if getattr(type(adapter), "extract_brochure_items", False)
        and (reader is None or _reader(adapter) == reader)
    ]


async def pending_brochure_ids(
    limit: int = BROCHURES_PER_SWEEP, reader: str | None = None
) -> list[int]:
    """Newest unread, still-valid brochures of chains that opted in (with
    `reader`, only chains read that way)."""
    slugs = _opted_in_slugs(reader)
    if not slugs:
        return []
    async with session_scope() as session:
        rows = await session.execute(
            sa.select(Brochure.id)
            .join(Source, Source.id == Brochure.source_id)
            .where(
                Source.slug.in_(slugs),
                Brochure.is_active.is_(True),
                Brochure.pdf_url.is_not(None),
                Brochure.items_extracted_at.is_(None),
                Brochure.extract_attempts < MAX_ATTEMPTS,
                sa.or_(Brochure.valid_to.is_(None), Brochure.valid_to >= service.today()),
            )
            .order_by(Brochure.valid_from.desc().nulls_last(), Brochure.id.desc())
            .limit(limit)
        )
        return list(rows.scalars())


# The scheduled sweep and the read after a manual refresh must not take the
# same brochure at once.
_sweep_lock = asyncio.Lock()


async def extract_pending(limit: int = BROCHURES_PER_SWEEP) -> dict[str, Any]:
    """Scheduled sweep: read the newest unread brochures of opted-in chains.
    Text-layer brochures need no model; the rest wait for one."""
    if not settings.brochure_extract_enabled:
        return {"skipped": "disabled"}
    if _sweep_lock.locked():
        return {"skipped": "already running"}
    async with _sweep_lock:
        return await _extract_pending(limit)


async def _extract_pending(limit: int) -> dict[str, Any]:
    text_ids = await pending_brochure_ids(max(limit, TEXT_BROCHURES_PER_SWEEP), reader="text")
    vision_ids = await pending_brochure_ids(limit, reader="vision") if settings.llm_enabled else []
    model_up = bool(vision_ids) and await llm.available()
    activity.brochures_queued(len(text_ids) + (len(vision_ids) if model_up else 0))
    results = [await extract_brochure(brochure_id) for brochure_id in text_ids]
    if vision_ids:
        if model_up:
            results += [await extract_brochure(brochure_id) for brochure_id in vision_ids]
        elif not results:
            activity.event(
                f"{len(vision_ids)} brochures wait for the AI model (not reachable)", "warn"
            )
            return {"skipped": "model unavailable", "pending": len(vision_ids)}
    if not results:
        return {"brochures": []}
    return {"brochures": results, "checked_at": datetime.now().isoformat(timespec="seconds")}
