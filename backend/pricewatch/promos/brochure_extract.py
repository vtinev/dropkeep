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
import statistics
from collections import deque
from datetime import datetime
from typing import Any

import httpx
import numpy as np
import sqlalchemy as sa
from loguru import logger
from PIL import Image, ImageDraw, ImageFont

from pricewatch.config import settings
from pricewatch.core.db import session_scope
from pricewatch.core.models import Brochure, Promotion, Source, utcnow
from pricewatch.core.text import normalize
from pricewatch.llm.client import llm, llm_purpose
from pricewatch.promos import service
from pricewatch.promos.activity import activity
from pricewatch.promos.chains import CHAINS
from pricewatch.promos.schemas import PromoItem
from pricewatch.scraping.fetcher import default_headers
from pricewatch.scraping.ratelimit import gate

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


# --------------------------------------------------------------------------
# Product pictures: the page is a grid of tiles
# --------------------------------------------------------------------------
Box = tuple[float, float, float, float]


def content_box(image: Image.Image, threshold: float = 12.0) -> Box:
    """The page minus its uniform margins (the leaflet's plain border), in
    pixels: rows/columns whose grey-level spread is tiny are border."""
    grey = np.asarray(image.convert("L"), dtype=np.float32)
    height, width = grey.shape
    cols = grey.std(axis=0) < threshold
    rows = grey.std(axis=1) < threshold

    def run(flags: np.ndarray) -> int:
        n = 0
        while n < len(flags) and flags[n]:
            n += 1
        return n

    left, top = run(cols), run(rows)
    right, bottom = width - run(cols[::-1]), height - run(rows[::-1])
    if right - left < width * 0.3 or bottom - top < height * 0.3:
        return 0.0, 0.0, float(width), float(height)  # not a bordered page; keep it all
    return float(left), float(top), float(right), float(bottom)


def _cluster(values: list[float], tolerance: float) -> list[float]:
    groups: list[list[float]] = []
    for value in sorted(values):
        if groups and value - groups[-1][-1] <= tolerance:
            groups[-1].append(value)
        else:
            groups.append([value])
    return [sum(g) / len(g) for g in groups]


def grid_tiles(boxes: list[Box], content: Box) -> list[Box]:
    """Pixel tiles for the model's boxes, trusting only their layout.

    Rows are the clusters of box top edges; a box spans the rows its height
    covers. Each row is split evenly among the boxes in it, in left-to-right
    order, and the rows share the content height evenly - leaflet pages are
    laid out on just such a grid, so this survives the model's unreliable
    coordinate scale.
    """
    if not boxes:
        return []
    cx1, cy1, cx2, cy2 = content
    unit = min(b[3] - b[1] for b in boxes)
    tops = _cluster([b[1] for b in boxes], 0.35 * unit)
    rows = len(tops)
    row_height = (cy2 - cy1) / rows

    def row_of(y: float) -> int:
        return min(range(rows), key=lambda i: abs(tops[i] - y))

    spans = [(row_of(b[1]), max(row_of(b[1]), row_of(b[3] - unit))) for b in boxes]
    tiles: list[Box] = []
    for box, (first, last) in zip(boxes, spans, strict=True):
        peers = sorted(
            (o for o, (s1, s2) in zip(boxes, spans, strict=True) if s1 <= first <= s2),
            key=lambda o: o[0],
        )
        column_width = (cx2 - cx1) / len(peers)
        k = peers.index(box)
        tiles.append(
            (
                cx1 + k * column_width,
                cy1 + first * row_height,
                cx1 + (k + 1) * column_width,
                cy1 + (last + 1) * row_height,
            )
        )
    return tiles


# Every product tile carries exactly one price badge, in a colour the page
# repeats: green on most Burlex pages, purple on the bakery page, blue now and
# then. Red is left out: that is the "-33%" discount ovals. Each is (hue from,
# hue to, least saturation 0-255): the green must stand out from olive page
# backgrounds, the bakery page's lavender is pale.
BADGE_HUES: tuple[tuple[float, float, int], ...] = (
    (65.0, 110.0, 140),
    (235.0, 290.0, 60),
    (190.0, 235.0, 115),
)
_BADGE_STEP = 4  # find badges on a 1/4-size mask; they are ~130 px wide


def _colour_blobs(
    hsv: np.ndarray, hue: tuple[float, float, int]
) -> list[tuple[int, int, int, int, int]]:
    """Connected blobs of one saturated colour: (x1, y1, x2, y2, pixels) in
    mask cells."""
    h = hsv[..., 0] * (360.0 / 255.0)
    mask = (h > hue[0]) & (h < hue[1]) & (hsv[..., 1] > hue[2]) & (hsv[..., 2] > 115)
    step = _BADGE_STEP
    rows, cols = mask.shape[0] // step, mask.shape[1] // step
    mask = (
        mask[: rows * step, : cols * step].reshape(rows, step, cols, step).mean(axis=(1, 3)) > 0.5
    )
    seen = np.zeros_like(mask)
    blobs = []
    for y, x in zip(*np.nonzero(mask), strict=True):
        if seen[y, x]:
            continue
        seen[y, x] = True
        queue, size = deque([(y, x)]), 0
        x1, y1, x2, y2 = x, y, x, y
        while queue:
            cy, cx = queue.popleft()
            size += 1
            x1, y1, x2, y2 = min(x1, cx), min(y1, cy), max(x2, cx), max(y2, cy)
            for ny, nx in ((cy + 1, cx), (cy - 1, cx), (cy, cx + 1), (cy, cx - 1)):
                if 0 <= ny < rows and 0 <= nx < cols and mask[ny, nx] and not seen[ny, nx]:
                    seen[ny, nx] = True
                    queue.append((ny, nx))
        blobs.append((int(x1), int(y1), int(x2) + 1, int(y2) + 1, size))
    return blobs


def price_badges(image: Image.Image, expected: int) -> list[Box]:
    """The page's price badges, in pixels: solid rounded rectangles of one
    colour, about a tenth of the page wide. Of the candidate colours, the one
    whose badge count is closest to the number of products the model read."""
    width, height = image.size
    hsv = np.asarray(image.convert("HSV"))
    best: list[Box] = []
    for hue in BADGE_HUES:
        found: list[Box] = []
        for x1, y1, x2, y2, size in _colour_blobs(hsv, hue):
            w, h = (x2 - x1) * _BADGE_STEP, (y2 - y1) * _BADGE_STEP
            if (
                0.06 * width <= w <= 0.3 * width
                and 0.025 * height <= h <= 0.1 * height
                and 0.8 <= w / h <= 3.5
                and size / ((x2 - x1) * (y2 - y1)) > 0.35  # white digits cut into it
            ):
                found.append(tuple(float(v * _BADGE_STEP) for v in (x1, y1, x2, y2)))  # type: ignore[misc]
        if abs(len(found) - expected) < abs(len(best) - expected) or not best:
            best = found
    return best if len(best) * 2 >= expected else []


def badge_tiles(badges: list[Box], content: Box) -> list[Box]:
    """One tile per badge. Leaflet tiles put the name at the top left, the
    price badge at the bottom left and the photo to the right, so a tile runs
    from its badge's left edge to the next badge on its right, and from the
    badge above it down to its own badge. A banner between two rows would make
    that too tall, so the height is capped at a few badge heights."""
    cx1, cy1, cx2, cy2 = content
    badge_height = statistics.median(b[3] - b[1] for b in badges)
    pad, cap = 0.15 * badge_height, 5.5 * badge_height
    tiles: list[Box] = []
    for x1, y1, x2, y2 in badges:
        bottom = min(cy2, y2 + pad)
        lowest_top = max(cy1, bottom - cap)
        left = max(cx1, x1 - pad)
        right = cx2
        for o in badges:  # the next price to the right, in the same row (give or take a badge)
            if o[0] > x1 + 0.5 * (x2 - x1) and o[1] < y2 and o[3] > y1 - (y2 - y1):
                right = min(right, o[0] - pad)
        top = lowest_top
        for o in badges:  # the row above, where it overlaps this column
            if o[3] <= y1 and o[0] < right and o[2] > left:
                top = max(top, o[3] + pad)
        tiles.append((left, top, max(right, x2), bottom))
    return tiles


def match_badges(
    boxes: list[Box],
    badges: list[Box],
    prices: list[float | None] | None = None,
    badge_prices: list[float | None] | None = None,
) -> list[int | None]:
    """Which badge belongs to each model box.

    A badge showing the product's price is the surest match; among badges
    with the same price, and for whatever is left, position decides. The
    model's coordinates are off in scale (and sometimes in columns) but keep
    the rough layout, so its boxes' bottom-left corners (where the price sits)
    are stretched onto the badges' spread and paired nearest-first. A box with
    no badge close enough gets None."""
    if not boxes or not badges:
        return [None] * len(boxes)

    def stretch(values: list[float], lo: float, hi: float) -> list[float]:
        vmin, vmax = min(values), max(values)
        if vmax - vmin < 1e-9:
            return [(lo + hi) / 2] * len(values)
        return [lo + (v - vmin) * (hi - lo) / (vmax - vmin) for v in values]

    xs = stretch([b[0] for b in boxes], min(b[0] for b in badges), max(b[0] for b in badges))
    ys = stretch([b[3] for b in boxes], min(b[3] for b in badges), max(b[3] for b in badges))
    unit_x = statistics.median(b[2] - b[0] for b in badges)
    unit_y = statistics.median(b[3] - b[1] for b in badges)
    pairs = sorted(
        (((xs[i] - bx[0]) / unit_x) ** 2 + ((ys[i] - bx[3]) / unit_y) ** 2, i, j)
        for i in range(len(boxes))
        for j, bx in enumerate(badges)
    )
    out: list[int | None] = [None] * len(boxes)
    taken: set[int] = set()

    def same_price(i: int, j: int) -> bool:
        if not prices or not badge_prices:
            return False
        a, b = prices[i], badge_prices[j]
        return a is not None and b is not None and abs(a - b) < 0.006

    for _distance, i, j in pairs:
        if out[i] is None and j not in taken and same_price(i, j):
            out[i] = j
            taken.add(j)
    for distance, i, j in pairs:
        if distance > 2.5**2:
            break
        if out[i] is None and j not in taken:
            out[i] = j
            taken.add(j)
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


def badge_sheet(image: Image.Image, badges: list[Box], height: int = 90, per_row: int = 4) -> bytes:
    """The badges side by side, each numbered, as one small JPEG for the model."""
    cells = []
    for box in badges:
        cell = image.crop(tuple(round(v) for v in box))  # type: ignore[arg-type]
        cells.append(cell.resize((max(1, round(cell.width * height / cell.height)), height)))
    width = max(c.width for c in cells) + 80
    rows = (len(cells) + per_row - 1) // per_row
    sheet = Image.new("RGB", (width * per_row + 20, (height + 30) * rows + 20), "white")
    draw = ImageDraw.Draw(sheet)
    font = ImageFont.load_default(size=44)
    for n, cell in enumerate(cells):
        x, y = 10 + (n % per_row) * width, 10 + (n // per_row) * (height + 30)
        draw.text((x, y + 20), str(n + 1), fill="black", font=font)
        sheet.paste(cell, (x + 70, y))
    buf = io.BytesIO()
    sheet.save(buf, format="JPEG", quality=90)
    return buf.getvalue()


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


def item_tiles(
    image: Image.Image,
    boxes: list[Box],
    prices: list[float | None] | None = None,
    badges: list[Box] | None = None,
    badge_prices: list[float | None] | None = None,
) -> list[Box | None]:
    """Pixel tiles for the model's boxes: cut around the page's price badges
    when it has them, else the even grid of `grid_tiles`."""
    content = content_box(image)
    if badges is None:
        badges = price_badges(image, len(boxes))
    if badge_prices is not None and len(badge_prices) == len(badges):
        # Badges the model could not read a price on are packaging, not tags.
        kept = [j for j, price in enumerate(badge_prices) if price is not None]
        badges, badge_prices = [badges[j] for j in kept], [badge_prices[j] for j in kept]
    else:
        badge_prices = None
    if not badges:
        return list(grid_tiles(boxes, content))
    tiles = badge_tiles(badges, content)
    matches = match_badges(boxes, badges, prices, badge_prices)
    return [None if j is None else tiles[j] for j in matches]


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
    from pricewatch.adapters.base import all_adapters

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
    from pricewatch.tasks.runner import _write_lock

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
    from pricewatch.adapters.base import all_adapters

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
