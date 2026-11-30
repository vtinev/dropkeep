"""METRO brochure products from the PDF text layer: pairing names with prices
by position, and the extraction sweep that stores them without a model.

Segment coordinates are copied from METRO's 5-18.11.2026 brochures."""

from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import timedelta

import sqlalchemy as sa

import pricewatch.promos.brochure_extract as bx
from pricewatch.adapters import _metro_brochure as mb
from pricewatch.core.models import Brochure, Promotion, Source
from pricewatch.promos import service
from pricewatch.promos.schemas import PromoItem
from tests.test_regressions import _database

TODAY = service.today()


def _blank_pdf(pages: int) -> bytes:
    import io

    import pypdfium2 as pdfium

    doc = pdfium.PdfDocument.new()
    for _ in range(pages):
        doc.new_page(524, 780)  # METRO's page size in points
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def seg(text: str, x: float, y: float, w: float, h: float) -> mb.Seg:
    return mb.Seg(text, x, y, x + w, y + h)


# Food: centred name block, three tier prices far below (photo in between).
CAPUTO = [
    seg("CAPUTO", 145, 396, 28, 5),
    seg("Брашно", 147, 403, 27, 6),
    seg("Pizzeria 00", 138, 410, 36, 5),
    seg("МЕ=1 бр. х 1 кг", 121, 417, 53, 7),
    seg("/МЕ с ДДС", 60, 559, 16, 4),
    seg("/МЕ с ДДС", 151, 559, 16, 4),
    seg("/МЕ с ДДС", 110, 560, 18, 4),
    seg("1,50 €", 53, 547, 31, 11),
    seg("1,57 €", 106, 548, 27, 10),
    seg("1,68 €", 150, 551, 17, 6),
    seg("-10%", 48, 537, 19, 7),
    seg("за ≥", 69, 541, 6, 3),
    seg("3", 76, 537, 4, 7),
    seg("МЕ", 81, 540, 5, 4),
    seg("-6%", 101, 535, 17, 8),
    seg("за", 120, 540, 4, 3),
    seg("2", 125, 535, 4, 8),
    seg("МЕ", 131, 539, 6, 4),
]

# Fish: names top-left, prices bottom-right; the right tile's name is nearer
# to the left tile's price than the left tile's own name is.
FISH_ROW = [
    seg("METRO CHEF", 65, 136, 46, 5),
    seg("Пъстърва", 65, 143, 32, 6),
    seg("изчистена", 65, 151, 35, 4),
    seg("МЕ=теглова разфасовка", 65, 157, 83, 7),
    seg("Сьомгова пъстърва", 273, 136, 68, 7),
    seg("чистена", 273, 144, 27, 4),
    seg("1/2 кг", 273, 150, 20, 6),
    seg("МЕ=теглова разфасовка", 273, 157, 83, 7),
    seg("за кг", 188, 224, 12, 5),
    seg("6,89", 194, 244, 38, 17),
    seg("€", 232, 244, 10, 14),
    seg("за кг", 432, 225, 12, 5),
    seg("8,89", 438, 245, 38, 17),
    seg("€", 476, 245, 10, 14),
]

# Non-food: small regular price above the promo price; a size table beside.
VALEO = [
    seg("5,99", 358, 71, 40, 18),
    seg("€", 398, 71, 11, 15),
    seg("VALEO", 420, 14, 23, 5),
    seg("ЧИСТАЧКА", 420, 21, 37, 5),
    seg("• 35 см", 421, 28, 24, 5),
    seg("артикул", 352, 107, 25, 5),
    seg("регулярна", 390, 104, 28, 5),
    seg("промо", 439, 104, 17, 5),
    seg("38 см", 356, 120, 18, 5),
    seg("8,78 €", 389, 119, 30, 11),
    seg("5,99 €", 432, 119, 30, 11),
    seg("40 см", 356, 134, 18, 5),
    seg("8,78 €", 389, 132, 30, 11),
    seg("5,99 €", 432, 132, 30, 11),
    seg("МАСЛО", 185, 301, 26, 5),
    seg("• 10W-40", 185, 308, 28, 5),
    seg("• UNL Plus", 185, 315, 35, 5),
    seg("• 1 л", 185, 322, 15, 5),
    seg("7,98 €", 228, 452, 15, 5),
    seg("5,99", 193, 474, 40, 18),
    seg("€", 233, 474, 11, 15),
]


def test_food_tile_pairs_name_pack_and_buy_more_tiers() -> None:
    [row] = mb.parse_page(CAPUTO)
    assert row["brand"] == "CAPUTO"
    assert row["title"] == "CAPUTO Брашно Pizzeria 00"
    assert row["unit"] == "1 бр. х 1 кг"
    assert row["price"] == 1.68 and row["old_price"] is None
    assert row["description"] == "от 2 бр. 1,57 €, от 3 бр. 1,50 €"


def test_fish_row_gives_each_tile_its_own_price() -> None:
    rows = {r["title"]: r for r in mb.parse_page(FISH_ROW)}
    assert rows["METRO CHEF Пъстърва изчистена"]["price"] == 6.89
    assert rows["Сьомгова пъстърва чистена 1/2 кг"]["price"] == 8.89
    assert all(r["per_kg"] for r in rows.values())


def test_non_food_old_price_and_size_table_rows_are_not_products() -> None:
    rows = {r["title"]: r for r in mb.parse_page(VALEO)}
    assert set(rows) == {"VALEO ЧИСТАЧКА 35 см", "МАСЛО 10W-40 UNL Plus 1 л"}
    assert rows["VALEO ЧИСТАЧКА 35 см"]["price"] == 5.99
    assert rows["МАСЛО 10W-40 UNL Plus 1 л"]["price"] == 5.99
    assert rows["МАСЛО 10W-40 UNL Plus 1 л"]["old_price"] == 7.98


def test_spec_lines_go_to_the_description() -> None:
    page = [
        seg("440 MICROLED СКАЧАЩ ЕЛЕН", 20, 100, 90, 6),
        seg("размери: 105х26х157 см", 20, 107, 80, 5),
        seg("топлобяла светлина", 20, 113, 60, 5),
        seg("84,99", 30, 200, 40, 17),
        seg("€", 70, 200, 10, 14),
    ]
    [row] = mb.parse_page(page)
    assert row["title"] == "440 MICROLED СКАЧАЩ ЕЛЕН"
    assert row["description"] == "размери: 105х26х157 см топлобяла светлина"


def test_assign_prefers_more_pairs_then_lower_cost() -> None:
    # Greedy would take (0, 1) at 1.0 and strand row 1.
    assert mb.assign([[2.0, 1.0], [None, 5.0]]) == [(0, 0), (1, 1)]
    assert mb.assign([[None, None]]) == []
    assert mb.assign([]) == []


def test_brochure_items_key_stably_and_weight_units() -> None:
    items = mb.brochure_items(
        [FISH_ROW, FISH_ROW], chain="metro", brochure_key="3487965", brochure_id=4, url="u"
    )
    assert len(items) == 2  # the same products on two pages count once
    assert {i.unit for i in items} == {"кг"}
    assert all(i.external_id.startswith("brochure:3487965:") for i in items)
    again = mb.brochure_items(
        [FISH_ROW], chain="metro", brochure_key="3487965", brochure_id=4, url="u"
    )
    assert {i.external_id for i in again} == {i.external_id for i in items}


async def test_text_brochure_is_read_without_a_model_and_skips_web_duplicates(
    tmp_path, monkeypatch
) -> None:
    engine, session = await _database(tmp_path / "metro.db")
    try:
        source = Source(
            slug="promo_metro",
            name="METRO",
            kind="chain",
            base_url="https://www.metro.bg",
            config={},
        )
        session.add(source)
        await session.flush()
        brochure = Brochure(
            source_id=source.id,
            chain="metro",
            external_id="metro:3487613",
            title="Хранителни стоки",
            url="https://catalogues.metro.bg/food-2623/page/1",
            pdf_url="https://view.publitas.com/576/3487613/pdfs/x.pdf",
            valid_from=TODAY,
            valid_to=TODAY + timedelta(days=13),
        )
        session.add(brochure)
        await session.flush()
        # The shop feed already lists the trout at the brochure price.
        await service.ingest_promotions(
            session,
            source,
            [
                PromoItem(
                    chain="metro",
                    external_id="BTY-1-promo",
                    title="METRO Chef Пъстърва изчистена",
                    price=6.89,
                    currency="EUR",
                )
            ],
            complete=True,
        )
        await session.commit()
        brochure_id = brochure.id

        @asynccontextmanager
        async def scope():
            yield session

        async def fake_download(url: str, max_bytes: int = 0) -> bytes:
            assert max_bytes > bx.MAX_PDF_BYTES  # METRO's own, larger cap
            return _blank_pdf(pages=2)

        async def no_model(force=False):
            raise AssertionError("text brochures need no model")

        monkeypatch.setattr(bx, "session_scope", scope)
        monkeypatch.setattr(bx, "IMAGES_DIR", tmp_path / "tiles")
        monkeypatch.setattr(bx, "download_pdf", fake_download)
        monkeypatch.setattr(mb, "pdf_pages", lambda pdf: [FISH_ROW, CAPUTO])
        monkeypatch.setattr(bx.llm, "available", no_model)
        monkeypatch.setattr(bx.settings, "llm_enabled", False)

        assert await bx.pending_brochure_ids(reader="text") == [brochure_id]
        result = await bx.extract_pending()
        [one] = result["brochures"]
        assert one["reader"] == "text" and one["final"] and one["web_duplicates"] == 1
        assert one["items"] == 2 and one["pages"] == 2

        rows = (
            (
                await session.execute(
                    sa.select(Promotion).where(Promotion.brochure_id == brochure_id)
                )
            )
            .scalars()
            .all()
        )
        assert sorted(r.title for r in rows) == [
            "CAPUTO Брашно Pizzeria 00",
            "Сьомгова пъстърва чистена 1/2 кг",
        ]
        # Each product gets its tile cut out of the rendered page.
        for r in rows:
            digest = r.external_id.rsplit(":", 1)[-1]
            assert r.image_url and r.image_url.split("?")[0].endswith(
                f"/{brochure_id}/{digest}.jpg"
            )
            assert (tmp_path / "tiles" / str(brochure_id) / f"{digest}.jpg").exists()
        assert await bx.pending_brochure_ids(reader="text") == []
    finally:
        await session.close()
        await engine.dispose()
