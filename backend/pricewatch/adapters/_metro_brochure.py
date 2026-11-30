"""Read METRO's brochure products from the PDF text layer.

METRO's Publitas brochures are real PDFs: every product tile has a small,
stacked name block (brand in capitals, name lines, ``МЕ=1 бр. х 500 г``) and,
below it, past the photo, a price block: one to three prices with their
"/МЕ с ДДС" labels and the "buy more" tiers (``-10% за ≥3 МЕ``). The text comes
out of the PDF in drawing order, not reading order, so the two halves are
paired by position: each price block goes to the closest name block above it.

Size tables ("артикул / регулярна цена / промо цена", one row per size) are
skipped; their product keeps the headline price shown beside the name.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from pricewatch.core.text import normalize
from pricewatch.promos.schemas import PromoItem

# Text taller than this is a heading or a banner, never part of a name.
MAX_NAME_HEIGHT = 11.5
# How far below its name block a price block may sit (the photo is between).
MAX_PAIR_DY = 330.0
MAX_PAIR_DX = 170.0
MAX_TITLE = 200

_PRICE = re.compile(r"^(\d{1,4}),(\d{2})(?:\s*€)?$")
_PCT = re.compile(r"^-\s?(\d{1,2})\s?%$")
_QTY = re.compile(r"^\d{1,3}$")
# Labels that belong to a price block.
_PRICE_LABEL = re.compile(
    r"^(?:/\s*(?:МЕ|БР\.?|КГ|Л|ОП\.?)\s*с\s*ДДС|за\s*(?:кг|брой|бр\.?|л|опаковка)|за\s*≥?|≥|МЕ|"
    r"с\s*ДДС|€)$",
    re.I,
)
_PACK = re.compile(r"^\d*\s*МЕ\s*=\s*(.+)$")
_BULLET = re.compile(r"^[•·]\s*")
_TABLE_HEAD = re.compile(r"^(?:артикул|размер|регулярна|промо|цена\s*в)$", re.I)
_LATIN_CAPS = re.compile(r"[A-Z0-9&'.\- ]{2,40}")
_LETTER = re.compile(r"[^\W\d_]")
_SPEC = re.compile(r"^[^\W\d_][\w ]{1,30}:\s*\S")


@dataclass
class Seg:
    """A run of text on the page, in top-down coordinates (points)."""

    text: str
    x0: float
    y0: float
    x1: float
    y1: float

    @property
    def h(self) -> float:
        return self.y1 - self.y0

    @property
    def cx(self) -> float:
        return (self.x0 + self.x1) / 2

    @property
    def cy(self) -> float:
        return (self.y0 + self.y1) / 2


@dataclass
class Block:
    segs: list[Seg] = field(default_factory=list)

    @property
    def x0(self) -> float:
        return min(s.x0 for s in self.segs)

    @property
    def x1(self) -> float:
        return max(s.x1 for s in self.segs)

    @property
    def y0(self) -> float:
        return min(s.y0 for s in self.segs)

    @property
    def y1(self) -> float:
        return max(s.y1 for s in self.segs)

    @property
    def cx(self) -> float:
        return (self.x0 + self.x1) / 2


@dataclass
class PriceBlock:
    block: Block
    prices: list[tuple[float, float]]  # (value, type height)
    tiers: list[int]  # "buy more" quantities, ascending
    per_kg: bool
    old_price: float | None = None


# --------------------------------------------------------------------------
# PDF -> segments
# --------------------------------------------------------------------------
def page_segments(textpage: Any, height: float) -> list[Seg]:
    """pypdfium2 text page -> segments (one per text rectangle)."""
    out: list[Seg] = []
    for i in range(textpage.count_rects()):
        left, bottom, right, top = textpage.get_rect(i)
        text = " ".join(textpage.get_text_bounded(left, bottom, right, top).split())
        if text:
            out.append(Seg(text, left, height - top, right, height - bottom))
    return out


def pdf_pages(pdf: bytes) -> list[list[Seg]]:
    """Every page's text segments. CPU-bound; call via `asyncio.to_thread`."""
    import pypdfium2 as pdfium

    doc = pdfium.PdfDocument(pdf)
    try:
        pages = []
        for index in range(len(doc)):
            page = doc[index]
            try:
                textpage = page.get_textpage()
                try:
                    pages.append(page_segments(textpage, page.get_size()[1]))
                finally:
                    textpage.close()
            finally:
                page.close()
        return pages
    finally:
        doc.close()


# --------------------------------------------------------------------------
# Segments -> name blocks and price blocks
# --------------------------------------------------------------------------
def _price(text: str) -> float | None:
    m = _PRICE.match(text.strip())
    return float(f"{m.group(1)}.{m.group(2)}") if m else None


def _dedupe(segs: list[Seg]) -> list[Seg]:
    """Drop text drawn twice at the same place (outlines, shadows)."""
    seen: set[tuple[str, int, int]] = set()
    out = []
    for s in segs:
        key = (s.text, round(s.x0), round(s.y0))
        if key not in seen:
            seen.add(key)
            out.append(s)
    return out


def _is_price_part(s: Seg) -> bool:
    t = s.text.strip()
    return bool(
        _price(t) is not None
        or _PCT.match(t)
        or _PRICE_LABEL.match(t)
        or (_QTY.match(t) and s.h <= 12)
    )


def _cluster(segs: list[Seg], gap_x: float, gap_y: float) -> list[Block]:
    """Group segments whose boxes come within the gaps of each other."""
    blocks: list[Block] = []
    for s in sorted(segs, key=lambda s: (s.y0, s.x0)):
        near = [
            b
            for b in blocks
            if s.x0 <= b.x1 + gap_x
            and s.x1 >= b.x0 - gap_x
            and s.y0 <= b.y1 + gap_y
            and s.y1 >= b.y0 - gap_y
        ]
        if not near:
            blocks.append(Block([s]))
            continue
        target = near[0]
        target.segs.append(s)
        for other in near[1:]:
            target.segs.extend(other.segs)
            blocks.remove(other)
    return blocks


def _name_blocks(segs: list[Seg]) -> list[Block]:
    """Stack name lines: each next line sits right under the previous one and
    shares its left edge or its centre."""
    blocks: list[Block] = []
    for s in sorted(segs, key=lambda s: (s.y0, s.x0)):
        target = None
        for b in blocks:
            last = max(b.segs, key=lambda x: x.y1)
            block_cx = b.cx
            gap = s.y0 - last.y1
            if not -1.5 <= gap <= max(3.5, 0.9 * last.h):
                continue
            # Text boxes carry a little slack, so centred lines wobble a few points.
            aligned = (
                abs(s.x0 - last.x0) <= 4
                or abs(s.x1 - last.x1) <= 4
                or abs(s.cx - last.cx) <= 20
                or abs(s.cx - block_cx) <= 20
            )
            if aligned and s.x0 <= b.x1 and s.x1 >= b.x0:
                target = b
                break
        if target is None:
            blocks.append(Block([s]))
        else:
            target.segs.append(s)
    return blocks


def _near_above(top: Block, below: Block, max_gap: float, slack_x: float) -> bool:
    """`top` ends at most `max_gap` points above `below` and they share columns."""
    gap = below.y0 - top.y1
    return -2 <= gap <= max_gap and top.x0 <= below.x1 + slack_x and top.x1 >= below.x0 - slack_x


def _price_blocks(segs: list[Seg], heads: list[Seg]) -> tuple[list[PriceBlock], list[Block]]:
    """(tile price blocks, size-table areas)."""
    # Tier prices stand side by side ~20 pt apart; neighbouring tiles are 40+ apart.
    clusters = _cluster(segs, gap_x=22.0, gap_y=7.0)
    priced = [b for b in clusters if any(_price(s.text) is not None for s in b.segs)]
    labels = [b for b in clusters if b not in priced]

    # A size table has its header ("размер", "регулярна цена в €") right above.
    tables = []
    for block in priced:
        head = [h for h in heads if _near_above(Block([h]), block, 20, 10)]
        if head or sum(_price(s.text) is not None for s in block.segs) > 3:
            tables.append(Block(block.segs + head))
    priced = [
        b for b in priced if not any(set(map(id, b.segs)) <= set(map(id, t.segs)) for t in tables)
    ]

    def big(block: Block) -> float:
        return max(s.h for s in block.segs if _price(s.text) is not None)

    # Non-food tiles: the regular price in small type sits just above the promo price.
    old: dict[int, float] = {}
    for block in list(priced):
        values = [p for s in block.segs if (p := _price(s.text)) is not None]
        if len(values) != 1 or big(block) >= 8:
            continue
        under = [
            b for b in priced if b is not block and big(b) >= 12 and _near_above(block, b, 30, 40)
        ]
        if under:
            target = min(under, key=lambda b: b.y0 - block.y1)
            old[id(target)] = values[0]
            priced.remove(block)

    # Loose labels ("за кг" above the price) join the closest price block.
    extra: dict[int, list[Seg]] = {}
    for label in labels:
        near = [b for b in priced if _near_above(label, b, 25, 20) or _near_above(b, label, 10, 20)]
        if near:
            extra.setdefault(id(near[0]), []).extend(label.segs)

    out = []
    for block in priced:
        segs_all = block.segs + extra.get(id(block), [])
        qtys = [s for s in block.segs if _QTY.match(s.text.strip())]
        tiers = set()
        for pct in (s for s in block.segs if _PCT.match(s.text.strip())):
            # "-10% за ≥ 3 МЕ": the quantity is the first number right of the percentage.
            right = [q for q in qtys if q.x0 >= pct.x1 - 1 and abs(q.cy - pct.cy) <= 6]
            if right:
                tiers.add(int(min(right, key=lambda q: q.x0).text))
        prices = [(p, s.h) for s in block.segs if (p := _price(s.text)) is not None]
        per_kg = any(re.search(r"кг", s.text, re.I) for s in segs_all)
        out.append(PriceBlock(block, prices, sorted(tiers), per_kg, old.get(id(block))))
    return out, tables


def _money(value: float) -> str:
    return f"{value:.2f}".replace(".", ",")


def _has_word(block: Block) -> bool:
    return any(re.search(r"[^\W\d_]{3,}", s.text) for s in block.segs)


def _title_parts(block: Block) -> tuple[str | None, str, str | None, list[str]] | None:
    """(brand, title, pack unit, spec lines) from a name block."""
    unit = None
    lines: list[str] = []
    specs: list[str] = []
    for seg in sorted(block.segs, key=lambda s: (s.y0, s.x0)):
        pack = _PACK.match(seg.text.strip())
        line = _BULLET.sub("", seg.text.strip())
        if pack:
            unit = pack.group(1).strip()
        elif specs or (lines and _SPEC.match(line)):
            # "размери: 105х26х157 см" and whatever follows it describe, not name.
            specs.append(line)
        elif line:
            lines.append(line)
    if not lines:
        return None
    # Food tiles put the brand ("CAPUTO", "METRO CHEF") on its own line.
    brand = lines[0] if len(lines) > 1 and _LATIN_CAPS.fullmatch(lines[0]) else None
    return brand, " ".join(lines), unit, specs


def assign(cost: list[list[float | None]]) -> list[tuple[int, int]]:
    """Pairs (row, col) using as many allowed cells (not None) as possible at
    the lowest total cost: the Hungarian method on a padded square matrix."""
    rows = len(cost)
    cols = len(cost[0]) if rows else 0
    if not rows or not cols:
        return []
    n = max(rows, cols)
    reward = 1.0 + sum(c for r in cost for c in r if c is not None)
    a = [[0.0] * (n + 1) for _ in range(n + 1)]  # 1-based, padding/forbidden = 0
    for i, r in enumerate(cost):
        for j, c in enumerate(r):
            if c is not None:
                a[i + 1][j + 1] = c - reward
    inf = float("inf")
    u, v, match, way = [0.0] * (n + 1), [0.0] * (n + 1), [0] * (n + 1), [0] * (n + 1)
    for i in range(1, n + 1):
        match[0], j0 = i, 0
        minv, used = [inf] * (n + 1), [False] * (n + 1)
        while True:
            used[j0] = True
            i0, delta, j1 = match[j0], inf, 0
            for j in range(1, n + 1):
                if not used[j]:
                    cur = a[i0][j] - u[i0] - v[j]
                    if cur < minv[j]:
                        minv[j], way[j] = cur, j0
                    if minv[j] < delta:
                        delta, j1 = minv[j], j
            for j in range(n + 1):
                if used[j]:
                    u[match[j]] += delta
                    v[j] -= delta
                else:
                    minv[j] -= delta
            j0 = j1
            if match[j0] == 0:
                break
        while j0:
            j1 = way[j0]
            match[j0] = match[j1]
            j0 = j1
    pairs = []
    for j in range(1, n + 1):
        i = match[j]
        if i and i <= rows and j <= cols and cost[i - 1][j - 1] is not None:
            pairs.append((i - 1, j - 1))
    return sorted(pairs)


def parse_page(segs: list[Seg]) -> list[dict[str, Any]]:
    """One page -> [{brand, title, unit, price, description, per_kg}]."""
    segs = _dedupe(segs)
    price_segs = [s for s in segs if _is_price_part(s)]
    heads = [s for s in segs if _TABLE_HEAD.match(s.text.strip())]
    blocks, tables = _price_blocks(price_segs, heads)

    def in_table(s: Seg) -> bool:
        return any(
            t.x0 - 40 <= s.x0 and s.x1 <= t.x1 + 5 and t.y0 - 15 <= s.y0 and s.y1 <= t.y1 + 5
            for t in tables
        )

    price_ids = {id(s) for s in price_segs}
    name_segs = [
        s
        for s in segs
        if id(s) not in price_ids
        and s.h <= MAX_NAME_HEIGHT
        and _LETTER.search(s.text)
        and not _TABLE_HEAD.match(s.text)
        and not in_table(s)
    ]
    names = [b for b in _name_blocks(name_segs) if len(b.segs) <= 8 and _has_word(b)]
    # Food pages end every tile's name with its pack line; there, a block
    # without one is a banner or a slogan.
    packed = [b for b in names if any(_PACK.match(s.text.strip()) for s in b.segs)]
    if len(packed) >= 2:
        names = packed

    # Each price block to a name block above it: as many pairs as possible,
    # then the shortest total distance. Greedy nearest-first goes wrong on
    # tiles with the name top-left and the price bottom-right, where the
    # neighbour's name can be closer.
    titled = [(b, parts) for b in names if (parts := _title_parts(b)) is not None]
    cost: list[list[float | None]] = []
    for pb in blocks:
        row: list[float | None] = []
        for nb, _ in titled:
            dy = pb.block.y0 - nb.y1
            dx = abs(pb.block.cx - nb.cx)
            ok = -4 <= dy <= MAX_PAIR_DY and dx <= MAX_PAIR_DX
            row.append(dy + 1.2 * dx if ok else None)
        cost.append(row)
    out = []
    for pi, ni in assign(cost):
        name_block, parts = titled[ni]
        brand, title, unit, specs = parts
        pb = blocks[pi]
        values = sorted({v for v, _ in pb.prices}, reverse=True)
        old_price = pb.old_price
        description = " ".join(specs)[:500] or None
        if pb.tiers and len(values) > 1:
            # "Buy more": the single-unit price is the highest, each tier buys the next lower.
            price = values[0]
            steps = zip(pb.tiers, values[1:], strict=False)
            description = ", ".join(f"от {q} бр. {_money(v)} €" for q, v in steps)
        else:
            # Otherwise the headline is the price in the biggest type.
            price = max(pb.prices, key=lambda vh: vh[1])[0]
            if old_price is None and values[0] > price:
                old_price = values[0]
        out.append(
            {
                "brand": brand,
                "title": title,
                "unit": unit,
                "price": price,
                "old_price": old_price if old_price and old_price > price else None,
                "description": description,
                "per_kg": pb.per_kg,
                # The tile: the photo sits between the name and the price.
                "photo_right": _photo_right(name_block, pb.block),
                "box": (
                    min(name_block.x0, pb.block.x0),
                    min(name_block.y0, pb.block.y0),
                    max(name_block.x1, pb.block.x1),
                    max(name_block.y1, pb.block.y1),
                ),
            }
        )
    # The page edge is past the last text; the extractor clamps to the page.
    _widen_tiles(out, max((sg.x1 for sg in segs), default=0.0) + 30)
    return out


def _photo_right(name: Block, price: Block) -> bool:
    """Whether the tile's photo is right of its text: names set flush left with
    the price under them (non-food). Flush-right names (food) and names with
    the price far to their right (fish) have the photo on the left."""
    if len(name.segs) > 1:
        lefts = max(s.x0 for s in name.segs) - name.x0
        rights = name.x1 - min(s.x1 for s in name.segs)
        if rights < lefts:
            return False
    return price.x1 <= name.x1 + 40


def _widen_tiles(rows: list[dict[str, Any]], page_right: float) -> None:
    """Grow each tile to its neighbour on the photo's side (`_photo_right`)."""
    boxes = [row["box"] for row in rows]
    for row, (x0, y0, x1, y1) in zip(rows, boxes, strict=True):
        same_row = [b for b in boxes if b[1] < y1 and b[3] > y0 and b != (x0, y0, x1, y1)]
        if row.pop("photo_right"):
            right = [b[0] for b in same_row if b[0] >= x1 - 2]
            x1 = min(right, default=page_right) - 4
        else:
            left = [b[2] for b in same_row if b[2] <= x0 + 2]
            x0 = max(left, default=0.0) + 4
        row["box"] = (x0, y0 - 4, x1 + 6, y1 + 6)


def brochure_items(
    pages: list[list[Seg]],
    *,
    chain: str,
    brochure_key: str,
    brochure_id: int | None,
    url: str | None,
    valid_from: date | None = None,
    valid_to: date | None = None,
) -> list[PromoItem]:
    """All pages -> promotions, ids stable across re-reads (title|unit|price hash)."""
    out: list[PromoItem] = []
    seen: set[str] = set()
    for page_no, segs in enumerate(pages, start=1):
        for row in parse_page(segs):
            title = " ".join(row["title"].split())[:MAX_TITLE]
            if len(title) < 3:
                continue
            unit = row["unit"]
            if (unit and unit.lower().startswith("теглов")) or (not unit and row["per_kg"]):
                unit = "кг"
            digest = hashlib.sha1(
                f"{normalize(title, drop_stopwords=False)}|{unit or ''}|{row['price']:.2f}".encode(),
                usedforsecurity=False,
            ).hexdigest()[:12]
            if digest in seen:  # a product shown on two pages
                continue
            seen.add(digest)
            out.append(
                PromoItem(
                    chain=chain,
                    external_id=f"brochure:{brochure_key}:{digest}",
                    title=title,
                    url=url,
                    price=row["price"],
                    old_price=row["old_price"],
                    currency="EUR",
                    unit=unit[:64] if unit else None,
                    brand=row["brand"][:128] if row["brand"] else None,
                    description=row["description"],
                    valid_from=valid_from,
                    valid_to=valid_to,
                    raw={
                        "brochure_id": brochure_id,
                        "page": page_no,
                        "extracted": "pdf-text",
                        "tile": [round(v, 1) for v in row["box"]],
                    },
                )
            )
    return out
