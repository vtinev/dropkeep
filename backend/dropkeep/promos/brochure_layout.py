"""Where each product sits on a rendered brochure page.

Pure image geometry, no model and no database: find the page's content box,
its coloured price badges, and the tile around each product, so
`brochure_extract` can cut a picture per item.
"""

from __future__ import annotations

import io
import statistics
from collections import deque

import numpy as np
from PIL import Image, ImageDraw, ImageFont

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
