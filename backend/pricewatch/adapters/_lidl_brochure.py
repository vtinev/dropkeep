"""Read Lidl's brochure products from the PDF text layer.

Lidl's flyers (Schwarz leaflet service) are real PDFs. Each product has a
left-aligned name block: brand in capitals, the name in bold, description
lines, the pack line (``400 g/опаковка``, ``Цена за бр.``) and, on non-food,
the article number (``№ 551100``). The big price sits either under the block
(photo to the left) or beside it, to the right (photo above), with a badge
(``Акция``, ``-30%``, ``С Lidl Plus 22% по-евтино``) and the crossed-out
regular price next to it. Name blocks and prices are paired by position with
the same min-cost assignment as METRO's reader.

Each page's header gives its own dates ("От понеделник 09.11. до 06.12."),
which can differ from the brochure's overall range.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from datetime import date
from typing import Any

from pricewatch.adapters._metro_brochure import Seg as _Seg
from pricewatch.adapters._metro_brochure import assign
from pricewatch.core.text import normalize
from pricewatch.promos.schemas import PromoItem

LOYALTY = "Lidl Plus"
MAX_TITLE = 200
# Page furniture: the dated header band and the footer notes.
TOP_MARGIN = 35.0
BOTTOM_MARGIN = 30.0
# Type sizes (points): product names are 7-9.5, the big price ~29-35.
MIN_PRICE_HEIGHT = 20.0
MAX_NAME_HEIGHT = 13.0
BOLD_WEIGHT = 600

_BIG_PRICE = re.compile(r"^(\d{1,4})[.,](\d{2})")
_SMALL_PRICE = re.compile(r"^(\d{1,4})[.,](\d{2})\s*€?$")
_BADGE_PCT = re.compile(r"^\.?\s*-\s*(\d{1,2})\b")
_PLUS_PCT = re.compile(r"^(\d{1,2})\s*[%﹪]$")
_ARTICLE = re.compile(r"^№\s*(\d{4,8}(?:\s*,\s*\d{4,8})*)$")
_PRICE_FOR = re.compile(r"^Цена\s+за\s+(.+?)\.?$", re.I)
_UNIT = re.compile(
    r"(\d\s*(?:g|kg|ml|l|бр\.?)\s*/|/\s*(?:опаковка|оп\.?|бр\.?|кг|kg)\b|^опаковка$)",
    re.I,
)
_BADGE_WORD = re.compile(r"^(?:\.\s*)?(?:\d\s*)?(?:Акция|по-евтино|﹪|%|ц)$", re.I)
_HEADER_DATES = re.compile(r"(\d{1,2})\.(\d{1,2})\.?(?:\s*(?:-|–|до)\s*(\d{1,2})\.(\d{1,2})\.?)?")
_LETTERS3 = re.compile(r"[^\W\d_]{3,}")
_CYR = re.compile(r"[а-яА-Я]")
_UPPER = re.compile(r"^[^a-zа-я]*[A-ZА-Я][^a-zа-я]*$")
# The flyers' fonts map some Cyrillic letters to Latin look-alikes ("onakoвka").
_LOOKALIKE = str.maketrans("acekmnopxyACEKHMOPTXB", "асектпорхуАСЕКНМОРТХВ")


@dataclass
class Seg(_Seg):
    """A text run; `bold` marks the product name (Lidl's -Bold font)."""

    bold: bool = False


def page_segments(textpage: Any, height: float) -> list[Seg]:
    """pypdfium2 text page -> segments, each with its font weight."""
    import pypdfium2.raw as pdfium_c

    out: list[Seg] = []
    for i in range(textpage.count_rects()):
        left, bottom, right, top = textpage.get_rect(i)
        text = " ".join(textpage.get_text_bounded(left, bottom, right, top).split())
        if not text:
            continue
        index = pdfium_c.FPDFText_GetCharIndexAtPos(
            textpage.raw, min(left + 2, right), (bottom + top) / 2, 2.0, 2.0
        )
        weight = pdfium_c.FPDFText_GetFontWeight(textpage.raw, index) if index >= 0 else -1
        out.append(
            Seg(text, left, height - top, right, height - bottom, bold=weight >= BOLD_WEIGHT)
        )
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


@dataclass
class Block:
    segs: list[Seg]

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


def _fix_lookalikes(text: str) -> str:
    """'400 g/onakoвka' -> '400 g/опаковка': only words that already hold Cyrillic."""
    parts = re.split(r"([\s/]+)", text)
    return "".join(w.translate(_LOOKALIKE) if _CYR.search(w) else w for w in parts)


def _value(match: re.Match[str]) -> float:
    return float(f"{match.group(1)}.{match.group(2)}")


def _is_big_price(s: Seg) -> bool:
    return s.h >= MIN_PRICE_HEIGHT and bool(_BIG_PRICE.match(s.text))


def _is_name_line(s: Seg) -> bool:
    text = s.text.strip()
    return (
        s.h <= MAX_NAME_HEIGHT
        and not text.startswith(".")
        and not _SMALL_PRICE.match(text)
        and not _BADGE_WORD.match(text)
        and "Lidl Plus" not in text
        and text not in ("€", "*")
    )


def _name_blocks(segs: list[Seg]) -> list[Block]:
    """Stack left-aligned lines into blocks (a line joins the block whose last
    line starts at the same x, just above it)."""
    blocks: list[Block] = []
    for s in sorted(segs, key=lambda s: (s.y0, s.x0)):
        for b in blocks:
            last = b.segs[-1]
            if abs(s.x0 - last.x0) <= 2.5 and -1.5 <= s.y0 - last.y1 <= 6.5:
                b.segs.append(s)
                break
        else:
            blocks.append(Block([s]))
    return [b for b in blocks if _is_product_block(b)]


def _is_product_block(b: Block) -> bool:
    """Two lines or more with a word in them; size tags ('6 бр.', '30 cm') and
    one-line notes are not products."""
    if len(b.segs) < 2 or len(b.segs) > 12:
        return False
    return any(
        _LETTERS3.search(s.text)
        and not _UNIT.search(s.text)
        and not _PRICE_FOR.match(s.text.strip())
        and not s.text.strip().startswith("№")
        for s in b.segs
    )


def _pair_cost(b: Block, p: Seg) -> float | None:
    """Price under the block (same left edge), or beside it on the right."""
    dx = p.x0 - b.x0
    dy = p.y0 - b.y1
    if abs(dx) <= 15 and -3 <= dy <= 70:
        return dy + abs(dx)
    if 30 <= dx <= 170 and p.y0 <= b.y1 + 10 and p.y1 >= b.y0 - 10:
        mid = abs((p.y0 + p.y1) / 2 - (b.y0 + b.y1) / 2)
        return 20 + 0.5 * mid + 0.3 * max(0.0, p.x0 - b.x1)
    return None


def _near_price(segs: list[Seg], p: Seg) -> tuple[float | None, float | None, bool]:
    """(old price, badge percent, Lidl Plus) from the small print around a price."""
    old = pct = None
    plus = False
    best = None
    for s in segs:
        text = s.text.strip()
        if not (p.y0 - 32 <= s.y0 <= p.y0 + 15 and p.x0 - 15 <= s.x0 <= p.x1 + 35):
            continue
        if s.h < 8 and (m := _SMALL_PRICE.match(text)):
            dist = abs(s.y0 - p.y0) + abs(s.x0 - p.x0) * 0.1
            if best is None or dist < best:
                best, old = dist, _value(m)
        elif m := _BADGE_PCT.match(text):
            pct = float(m.group(1))
        elif "Lidl Plus" in text:
            plus = True
        elif pct is None and (m := _PLUS_PCT.match(text)):
            pct = float(m.group(1))
    return old, pct, plus


def _title_parts(b: Block) -> dict[str, Any]:
    brand: list[str] = []
    name: list[str] = []
    desc: list[str] = []
    unit: list[str] = []
    price_for = None
    articles: list[str] = []
    for s in sorted(b.segs, key=lambda s: s.y0):
        line = _fix_lookalikes(s.text.strip())
        if m := _ARTICLE.match(line):
            articles = [a.strip().lstrip("0") for a in m.group(1).split(",")]
        elif (m := _PRICE_FOR.match(line)) and not re.search(r"\d[.,]\d\d", line):
            price_for = m.group(1)  # "Цена за kg": what the price buys
        elif unit and unit[-1].endswith("/") and len(unit) == 1:
            unit.append(line)  # "270 – 300 g/" wraps onto "опаковка"
        elif not unit and _UNIT.search(line):
            unit.append(line)
        elif not name and not desc and not unit and _UPPER.match(line) and len(b.segs) > 2:
            brand.append(line)
        elif getattr(s, "bold", False) and not desc and not unit:
            name.append(line)
        else:
            desc.append(line)
    if not name:  # no bold line: the whole block names the product
        name, desc = desc, []
    unit_text = re.sub(r"/\s+", "/", " ".join(unit)).strip().rstrip(".") or None
    if price_for:
        # Sold by weight or by the piece: the pack line only describes it.
        if unit_text:
            desc.insert(0, unit_text)
        unit_text = "кг" if price_for.lower() in ("kg", "кг", "1 kg") else price_for.rstrip(".")
    return {
        "brand": " ".join(brand) or None,
        "title": " ".join(brand + name),
        "description": " ".join(desc) or None,
        "unit": unit_text,
        "articles": articles,
    }


def page_dates(segs: list[Seg], year: int) -> tuple[date | None, date | None]:
    """The page header's 'От понеделник 09.11. до 06.12.' -> dates in `year`
    (a 'to' month before the 'from' month rolls into the next year)."""
    for s in segs:
        if s.y0 > TOP_MARGIN or s.h < 12:
            continue
        m = _HEADER_DATES.search(s.text)
        if not m:
            continue
        try:
            start = date(year, int(m.group(2)), int(m.group(1)))
            end = None
            if m.group(3):
                end_year = year + 1 if int(m.group(4)) < start.month else year
                end = date(end_year, int(m.group(4)), int(m.group(3)))
        except ValueError:
            return None, None
        return start, end
    return None, None


def parse_page(segs: list[Seg]) -> list[dict[str, Any]]:
    """One page -> [{brand, title, description, unit, article, price, old_price,
    articles, discount_pct, loyalty, box}]."""
    if not segs:
        return []
    bottom = max(s.y1 for s in segs) - BOTTOM_MARGIN
    body = [s for s in segs if s.y0 >= TOP_MARGIN and s.y0 <= bottom and not s.text.startswith("*")]
    prices = [s for s in body if _is_big_price(s)]
    price_ids = {id(s) for s in prices}
    blocks = _name_blocks([s for s in body if id(s) not in price_ids and _is_name_line(s)])

    cost = [[_pair_cost(b, p) for p in prices] for b in blocks]
    out = []
    for bi, pi in assign(cost):
        b, p = blocks[bi], prices[pi]
        parts = _title_parts(b)
        if len(parts["title"]) < 3:
            continue
        price = _value(_BIG_PRICE.match(p.text))  # type: ignore[arg-type]
        old, pct, plus = _near_price(body, p)
        has_old = old is not None and old > price
        out.append(
            parts
            | {
                "price": price,
                "old_price": old if has_old else None,
                "discount_pct": None if has_old else pct,
                "loyalty": LOYALTY if plus else None,
                "photo_left": abs(p.x0 - b.x0) <= 15,  # price under the name: photo on the left
                "box": (min(b.x0, p.x0), min(b.y0, p.y0), max(b.x1, p.x1), max(b.y1, p.y1)),
            }
        )
    _widen_tiles(out, top=TOP_MARGIN)
    return out


def _widen_tiles(rows: list[dict[str, Any]], top: float) -> None:
    """Grow each tile over its photo: leftwards to the neighbouring text (price
    under the name), or upwards to it (price beside the name)."""
    boxes = [row["box"] for row in rows]
    for row, box in zip(rows, boxes, strict=True):
        x0, y0, x1, y1 = box
        others = [b for b in boxes if b is not box]
        if row.pop("photo_left"):
            left = [b[2] for b in others if b[1] < y1 and b[3] > y0 and b[2] <= x0 + 2]
            x0 = max(left, default=0.0) + 4
            above = [b[3] + 4 for b in others if b[0] < x1 and b[2] > x0 and b[3] <= y0 + 2]
            y0 = max([y0 - 60, *above, top])
        else:
            above = [b[3] + 4 for b in others if b[0] < x1 - 5 and b[2] > x0 + 5 and b[3] <= y0 + 2]
            y0 = max([y0 - 260, *above, top])
            x0 -= 8
        row["box"] = (x0, y0, x1 + 8, y1 + 6)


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
    year = (valid_from or valid_to or date.today()).year
    out: list[PromoItem] = []
    seen: set[str] = set()
    for page_no, segs in enumerate(pages, start=1):
        start, end = page_dates(segs, year)
        for row in parse_page(segs):
            title = " ".join(row["title"].split())[:MAX_TITLE]
            unit = row["unit"]
            digest = hashlib.sha1(
                f"{normalize(title, drop_stopwords=False)}|{unit or ''}|{row['price']:.2f}".encode(),
                usedforsecurity=False,
            ).hexdigest()[:12]
            if digest in seen:  # the same offer on two pages
                continue
            seen.add(digest)
            raw: dict[str, Any] = {
                "brochure_id": brochure_id,
                "page": page_no,
                "extracted": "pdf-text",
                "tile": [round(v, 1) for v in row["box"]],
            }
            if row["articles"]:
                raw["articles"] = row["articles"]
            out.append(
                PromoItem(
                    chain=chain,
                    external_id=f"brochure:{brochure_key}:{digest}",
                    title=title,
                    url=url,
                    price=row["price"],
                    old_price=row["old_price"],
                    discount_pct=row["discount_pct"],
                    currency="EUR",
                    unit=unit[:64] if unit else None,
                    brand=row["brand"][:128] if row["brand"] else None,
                    description=row["description"][:500] if row["description"] else None,
                    loyalty=row["loyalty"],
                    valid_from=start or valid_from,
                    valid_to=end or valid_to,
                    raw=raw,
                )
            )
    return out
