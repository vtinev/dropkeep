"""Products read out of brochure PDFs: rendering, model-output cleaning, and
the brochure-scoped storage that keeps them apart from web offers."""

from __future__ import annotations

import io
from contextlib import asynccontextmanager
from datetime import timedelta

import numpy as np
import sqlalchemy as sa
from PIL import Image

import dropkeep.promos.brochure_extract as bx
import dropkeep.promos.brochure_layout as layout
from dropkeep.core.models import Brochure, Promotion, Source
from dropkeep.promos import service
from dropkeep.promos.schemas import PromoItem
from tests.test_regressions import _database

TODAY = service.today()


def _brochure(source_id: int = 1, **kw) -> Brochure:
    values = dict(
        source_id=source_id,
        chain="burlex",
        external_id="burlex:14723",
        title="Актуална брошура",
        url="https://burlex.bg/brochure/14723",
        pdf_url="https://burlex.bg/wp-content/uploads/b.pdf",
        valid_from=TODAY,
        valid_to=TODAY + timedelta(days=6),
    )
    values.update(kw)
    return Brochure(**values)


def _two_page_pdf() -> bytes:
    import pypdfium2 as pdfium

    doc = pdfium.PdfDocument.new()
    doc.new_page(200, 300)
    doc.new_page(200, 300)
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def test_render_pages_yields_jpeg_per_page_up_to_the_cap() -> None:
    count, pages = bx.render_pages(_two_page_pdf(), max_pages=1, scale=0.5)
    assert count == 2
    assert [no for no, _ in pages] == [1]
    assert pages[0][1].startswith(b"\xff\xd8")  # JPEG magic


def test_items_from_page_cleans_model_output_and_keys_stably() -> None:
    brochure = _brochure(id=7)
    data = {
        "items": [
            {
                "brand": "Верея",
                "title": "Прясно мляко 1,5%",
                "unit": "1 л",
                "price": 1.39,
                "old_price": 1.79,
                "discount_pct": 22,
                "currency": "EUR",
            },
            {
                "brand": "Lesidren",
                "title": "Lesidren кисело мляко",
                "unit": None,
                "price": "0.65",
                "old_price": 0.5,
                "discount_pct": 150,
                "currency": None,
            },
            {"brand": None, "title": "Без цена", "unit": "1 бр", "price": None},
            {"brand": None, "title": "X", "unit": None, "price": 1.0},
            "garbage",
        ]
    }
    items = bx.items_from_page(brochure, 2, data)
    assert [i.title for i in items] == ["Верея Прясно мляко 1,5%", "Lesidren кисело мляко"]
    first, second = items
    assert first.external_id.startswith("brochure:14723:")
    assert (first.price, first.old_price, first.discount_pct) == (1.39, 1.79, 22)
    assert first.url == brochure.url and first.valid_to == brochure.valid_to
    assert first.raw == {"brochure_id": 7, "page": 2, "extracted": "vision"}
    # A "was" price not above the price and a nonsense percentage are dropped.
    assert second.old_price is None and second.discount_pct is None
    assert second.currency == "EUR"
    # The same product on another page gets the same id, so re-reads do not
    # look like new promotions.
    again = bx.items_from_page(brochure, 5, {"items": [data["items"][0]]})
    assert again[0].external_id == first.external_id
    assert bx.items_from_page(brochure, 1, None) == []
    assert bx.items_from_page(brochure, 1, {"items": "nope"}) == []


def _page_image(width: int = 600, height: int = 800, margin: int = 40) -> Image.Image:
    """A plain green border around a noisy content area, like a leaflet page."""
    rng = np.random.default_rng(0)
    page = np.full((height, width, 3), (90, 180, 50), dtype=np.uint8)
    page[margin:-margin, margin:-margin] = rng.integers(
        0, 255, (height - 2 * margin, width - 2 * margin, 3)
    )
    return Image.fromarray(page)


def test_content_box_trims_uniform_margins() -> None:
    assert layout.content_box(_page_image()) == (40.0, 40.0, 560.0, 760.0)
    # A page with no plain border is used whole.
    noisy = Image.fromarray(np.random.default_rng(1).integers(0, 255, (80, 60, 3), dtype=np.uint8))
    assert layout.content_box(noisy) == (0.0, 0.0, 60.0, 80.0)


# Page 2 of the 2026-10-22 Burlex leaflet, as qwen3-vl-8b reported it: five rows,
# four columns in the top two rows (the first tile spans both), three below.
PAGE2_BOXES = [
    (60, 130, 240, 410),
    (260, 130, 440, 240),
    (460, 130, 640, 240),
    (660, 130, 840, 240),
    (260, 250, 440, 360),
    (460, 250, 640, 360),
    (660, 250, 840, 360),
    (60, 370, 240, 480),
    (460, 370, 640, 480),
    (660, 370, 840, 480),
    (60, 490, 240, 600),
    (260, 490, 440, 600),
    (660, 490, 840, 600),
    (60, 610, 240, 720),
    (260, 610, 440, 720),
    (660, 610, 840, 720),
]


def test_grid_tiles_follow_layout_not_scale() -> None:
    tiles = layout.grid_tiles(PAGE2_BOXES, (0.0, 0.0, 1000.0, 1000.0))
    assert len(tiles) == 16
    assert tiles[0] == (0.0, 0.0, 250.0, 400.0)  # tall tile: two rows, a quarter wide
    assert tiles[3] == (750.0, 0.0, 1000.0, 200.0)
    assert tiles[6] == (750.0, 200.0, 1000.0, 400.0)  # row 2 shares the tall tile
    # Rows 3-5 have three products, so thirds - whatever x the model gave them.
    assert tiles[7] == (0.0, 400.0, 1000.0 / 3, 600.0)
    assert tiles[8][0] == 1000.0 / 3 and tiles[9][2] == 1000.0
    assert tiles[15] == (2000.0 / 3, 800.0, 1000.0, 1000.0)
    assert layout.grid_tiles([], (0.0, 0.0, 10.0, 10.0)) == []


def test_attach_images_saves_tiles_and_sets_urls(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(bx, "IMAGES_DIR", tmp_path / "img")
    monkeypatch.setenv("PW_BASE_PATH", "/tracker/")
    buf = io.BytesIO()
    _page_image().save(buf, format="JPEG")
    brochure = _brochure(id=5)
    items = bx.items_from_page(
        brochure,
        1,
        {
            "items": [
                {
                    "brand": None,
                    "title": "Сирене",
                    "unit": None,
                    "price": 5.0,
                    "box": [0, 0, 500, 500],
                },
                {
                    "brand": None,
                    "title": "Хляб",
                    "unit": None,
                    "price": 1.0,
                    "box": [500, 0, 1000, 500],
                },
                {"brand": None, "title": "Без кутия", "unit": None, "price": 2.0},
            ]
        },
    )
    assert bx.attach_images(5, buf.getvalue(), items) == 2
    digest = items[0].external_id.rsplit(":", 1)[-1]
    assert items[0].image_url == f"/tracker/brochure-images/5/{digest}.jpg?v={bx.TILE_VERSION}"
    tile = Image.open(tmp_path / "img" / "5" / f"{digest}.jpg")
    assert tile.size == (260, 720)  # half of the 520x720 content area
    assert items[2].image_url is None
    # Folders of brochures that no longer exist are swept; the rest stay.
    (tmp_path / "img" / "9").mkdir()
    assert bx.prune_images({5}) == 1
    assert (tmp_path / "img" / "5").exists() and not (tmp_path / "img" / "9").exists()


def _badge_page() -> Image.Image:
    """A 1000x1400 white leaflet page: two rows of green price badges (white
    digits cut into them) on an olive band, plus a green packaging blob."""
    page = np.full((1400, 1000, 3), 255, dtype=np.uint8)
    page[650:1000] = (145, 155, 95)  # olive section background, like Burlex's
    for x, y in ((60, 400), (560, 400), (60, 900), (400, 900), (740, 900)):
        page[y : y + 80, x : x + 130] = (125, 187, 50)
        page[y + 15 : y + 65, x + 20 : x + 50] = 255  # a digit
    page[1150:1300, 300:700] = (125, 187, 50)  # a big green bag, not a badge
    return Image.fromarray(page)


def test_price_badges_found_by_colour_and_shape() -> None:
    badges = layout.price_badges(_badge_page(), expected=5)
    assert sorted((round(b[0]), round(b[1])) for b in badges) == [
        (60, 400),
        (60, 900),
        (400, 900),
        (560, 400),
        (740, 900),
    ]
    # Too few badges for what the model read: no badge layout on this page.
    assert layout.price_badges(Image.new("RGB", (1000, 1400), "white"), expected=4) == []


def test_badge_tiles_run_from_the_row_above_to_the_next_badge() -> None:
    badges = [
        (60.0, 400.0, 190.0, 480.0),
        (560.0, 400.0, 690.0, 480.0),
        (60.0, 900.0, 190.0, 980.0),
        (400.0, 900.0, 530.0, 980.0),
    ]
    first, second, low_left, low_mid = layout.badge_tiles(badges, (0.0, 0.0, 1000.0, 1400.0))
    assert first == (48.0, 52.0, 548.0, 492.0)  # to the next badge; 5.5 badge heights up
    assert second[2] == 1000.0  # last in its row: to the page edge
    assert low_left[2] == 388.0  # up to its neighbour
    # Row one ends at 492, but a banner could fill the gap: capped at 552.
    assert low_left[1] == low_mid[1] == 552.0
    near = layout.badge_tiles(
        [(60.0, 400.0, 190.0, 480.0), (60.0, 650.0, 190.0, 730.0)], (0.0, 0.0, 1000.0, 1400.0)
    )
    assert near[1][1] == 492.0  # a close row above sets the top


def test_badges_match_by_price_before_position() -> None:
    badges = [(0.0, 0.0, 100.0, 50.0), (500.0, 0.0, 600.0, 50.0)]
    # The model put both products on the left; the prices say otherwise.
    boxes = [(0.0, 0.0, 10.0, 10.0), (0.0, 0.0, 10.0, 10.0)]
    assert layout.match_badges(boxes, badges, [2.99, 1.29], [1.29, 2.99]) == [1, 0]
    # Without prices, position decides, and a far-off box gets nothing.
    assert layout.match_badges([(0, 0, 10, 10), (90, 0, 100, 10)], badges) == [0, 1]
    assert layout.match_badges([(0, 0, 10, 10)], []) == [None]


def test_item_tiles_drop_badges_the_model_could_not_read() -> None:
    page = _badge_page()
    badges = layout.price_badges(page, 5)
    prices = [None if b[0] == 400 else 1.0 + i for i, b in enumerate(badges)]
    boxes = [(0.0, 0.0, 10.0, 10.0)] * len(badges)
    tiles = layout.item_tiles(page, boxes, prices, badges, prices)
    unread = [i for i, price in enumerate(prices) if price is None]
    assert [i for i, tile in enumerate(tiles) if tile is None] == unread
    assert all(tile[0] != 388.0 for tile in tiles if tile)  # the unread badge cuts nobody


async def test_brochure_rows_and_web_rows_retire_independently(tmp_path) -> None:
    engine, session = await _database(tmp_path / "scope.db")
    try:
        source = Source(
            slug="promo_burlex",
            name="Burlex",
            kind="chain",
            base_url="https://burlex.bg",
            config={},
        )
        session.add(source)
        await session.flush()
        brochure = _brochure(source.id)
        session.add(brochure)
        await session.flush()

        web = [PromoItem(chain="burlex", external_id="w1", title="Хляб", price=1)]
        leaflet = [
            PromoItem(chain="burlex", external_id="brochure:14723:a", title="Сирене", price=5),
            PromoItem(chain="burlex", external_id="brochure:14723:b", title="Кашкавал", price=8),
        ]
        await service.ingest_promotions(session, source, web, complete=True)
        stats = await service.ingest_promotions(
            session, source, leaflet, complete=True, brochure=brochure
        )
        assert stats["new"] == 2 and stats["retired"] == 0
        # A complete web run lists only web offers; it must not retire the leaflet.
        stats = await service.ingest_promotions(session, source, web, complete=True)
        assert stats["retired"] == 0
        # A complete re-read of the brochure retires its own stale rows only.
        stats = await service.ingest_promotions(
            session, source, leaflet[:1], complete=True, brochure=brochure
        )
        assert stats["retired"] == 1
        await session.commit()

        rows = (await session.execute(sa.select(Promotion))).scalars().all()
        state = {r.external_id: (r.is_active, r.brochure_id) for r in rows}
        assert state == {
            "burlex:w1": (True, None),
            "burlex:brochure:14723:a": (True, brochure.id),
            "burlex:brochure:14723:b": (False, brochure.id),
        }
    finally:
        await session.close()
        await engine.dispose()


async def test_extract_brochure_stores_items_and_retries_partial_reads(
    tmp_path, monkeypatch
) -> None:
    engine, session = await _database(tmp_path / "extract.db")
    try:
        source = Source(
            slug="promo_burlex",
            name="Burlex",
            kind="chain",
            base_url="https://burlex.bg",
            config={},
        )
        session.add(source)
        await session.flush()
        brochure = _brochure(source.id)
        session.add(brochure)
        await session.commit()
        brochure_id = brochure.id

        @asynccontextmanager
        async def scope():
            yield session

        monkeypatch.setattr(bx, "session_scope", scope)

        async def fake_download(url: str, **kw) -> bytes:
            assert url == "https://burlex.bg/wp-content/uploads/b.pdf"
            return b"%PDF-fake"

        monkeypatch.setattr(bx, "download_pdf", fake_download)
        monkeypatch.setattr(bx, "render_pages", lambda pdf, **kw: (2, [(1, b"img1"), (2, b"img2")]))

        pages = {
            "Page 1": {
                "items": [
                    {
                        "brand": "Верея",
                        "title": "Прясно мляко",
                        "unit": "1 л",
                        "price": 1.39,
                        "old_price": 1.79,
                    }
                ]
            },
            "Page 2": None,  # the model failed on this page
        }

        async def fake_vision(prompt, schema, images, **kw):
            assert images and schema is bx.PAGE_SCHEMA
            return pages[prompt[:6]]

        monkeypatch.setattr(bx.llm, "generate_json_vision", fake_vision)

        assert await bx.pending_brochure_ids() == [brochure_id]
        result = await bx.extract_brochure(brochure_id)
        assert result["items"] == 1 and result["pages_failed"] == 1 and not result["final"]
        row = await session.get(Brochure, brochure_id)
        assert row.items_extracted_at is None and row.extract_attempts == 1 and row.page_count == 2
        # Still pending: the partial read is retried on the next sweep.
        assert await bx.pending_brochure_ids() == [brochure_id]

        pages["Page 2"] = {
            "items": [
                {
                    "brand": None,
                    "title": "Кашкавал",
                    "unit": "за кг",
                    "price": 7.99,
                    "old_price": 9.98,
                    "discount_pct": 20,
                }
            ]
        }
        result = await bx.extract_brochure(brochure_id)
        assert result["final"] and result["items"] == 2 and result["pages_failed"] == 0
        row = await session.get(Brochure, brochure_id)
        assert row.items_extracted_at is not None and row.items_found == 2
        assert await bx.pending_brochure_ids() == []

        promos = (
            (await session.execute(sa.select(Promotion).order_by(Promotion.id))).scalars().all()
        )
        assert [p.title for p in promos] == ["Верея Прясно мляко", "Кашкавал"]
        assert all(p.brochure_id == brochure_id and p.is_active for p in promos)
        assert promos[1].discount_pct == 19.9 and promos[1].url == brochure.url
        assert promos[0].valid_to == TODAY + timedelta(days=6)
    finally:
        await session.close()
        await engine.dispose()


async def test_extract_pending_skips_when_disabled_or_no_model(monkeypatch) -> None:
    monkeypatch.setattr(bx.settings, "llm_enabled", True)
    monkeypatch.setattr(bx.settings, "brochure_extract_enabled", False)
    assert await bx.extract_pending() == {"skipped": "disabled"}
    monkeypatch.setattr(bx.settings, "brochure_extract_enabled", True)

    async def ids(limit=2, reader=None):
        return [1] if reader == "vision" else []

    async def unavailable(force=False):
        return False

    monkeypatch.setattr(bx, "pending_brochure_ids", ids)
    monkeypatch.setattr(bx.llm, "available", unavailable)
    assert await bx.extract_pending() == {"skipped": "model unavailable", "pending": 1}
