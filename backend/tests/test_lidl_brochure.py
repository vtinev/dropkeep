"""Lidl brochure products from the PDF text layer, and the fixes that keep the
web offers complete. Segment coordinates are copied from Lidl's 02.11 and
09.11.2026 flyers."""

from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import date, timedelta

import sqlalchemy as sa

import pricewatch.promos.brochure_extract as bx
from pricewatch.adapters import _lidl_brochure as lb
from pricewatch.adapters.promo_lidl import parse_campaign_links
from pricewatch.core.models import Brochure, Promotion, Source
from pricewatch.promos import service
from pricewatch.promos.schemas import PromoItem
from tests.test_metro_brochure import _blank_pdf
from tests.test_regressions import _database


def seg(text: str, x: float, y: float, w: float, h: float, bold: bool = False) -> lb.Seg:
    return lb.Seg(text, x, y, x + w, y + h, bold=bold)


HEADER = seg("От понеделник 09.11. до 06.12.", 100.6, 15.0, 261.2, 16.8, bold=True)

# Price under the name block (photo on the left), old price and badges.
UNDER = [
    HEADER,
    seg("FRESHONA", 147.7, 96.2, 43.1, 7.1, True),
    seg("Замразен", 147.2, 108.0, 40.9, 9.2, True),
    seg("зеленчуков микс", 147.1, 118.3, 71.8, 9.4, True),
    seg("По китайски", 147.7, 130.3, 40.4, 5.9),
    seg("750 g/onakoвka", 147.3, 140.5, 47.6, 7.9),
    seg(". Акция", 150.6, 157.9, 37.7, 10.9, True),
    seg("2.04", 195.4, 159.9, 14.6, 5.7),
    seg("€", 212.7, 159.8, 4.0, 5.8),
    seg("1.69 ц", 147.0, 168.2, 46.9, 34.7, True),
    seg("FUZE TEA", 369.8, 97.3, 35.6, 7.0, True),
    seg("Студен чай", 369.6, 109.0, 48.3, 9.2, True),
    seg("Праскова и хибискус", 369.9, 120.6, 64.5, 7.5),
    seg("или Горски плодове", 369.7, 129.7, 60.4, 7.6),
    seg("1.5 l/onakoвka", 369.3, 140.0, 42.7, 7.5),
    seg(". -27﹪", 372.6, 156.7, 32.4, 11.5, True),
    seg("1.29€ ﹪", 369.1, 168.2, 67.6, 34.7, True),
    seg("Виж повече на www.lidl.bg", 52.1, 769.1, 100.9, 7.8),
    seg("46/2026", 51.9, 780.4, 20.5, 5.6),
]

# Price beside the name block (photo above); a Lidl Plus offer; non-food article.
BESIDE = [
    seg("От понеделник 02.11. до 08.11.", 102.2, 15.0, 258.0, 16.8, bold=True),
    seg("TOFFIFEE", 20.5, 362.5, 37.0, 7.1, True),
    seg("Бонбони", 20.9, 374.1, 34.6, 7.4, True),
    seg("375 g/onakoвka", 20.6, 385.6, 46.7, 7.9),
    seg("5.11€* ц", 81.4, 357.6, 68.0, 34.7, True),
    seg("SONDEY", 306.2, 352.0, 32.8, 7.1, True),
    seg("Карамелени", 306.5, 363.9, 51.5, 9.0, True),
    seg("вафли", 306.3, 374.1, 25.6, 9.3, True),
    seg("400 g/опаковка", 306.1, 385.6, 48.8, 7.9),
    seg("С Lidl Plus", 360.6, 330.3, 28.0, 4.5, True),
    seg("22%", 360.8, 336.8, 27.0, 11.5, True),
    seg("по-евтино", 360.6, 349.2, 52.5, 7.4, True),
    seg("2.69€", 358.4, 357.6, 68.3, 34.7, True),
    seg("3.47", 430.5, 364.1, 13.0, 5.7),
    seg("€", 445.5, 364.1, 4.0, 5.7),
    seg("LIVARNO", 20.5, 531.6, 36.7, 7.1, True),
    seg("Свещи", 20.2, 543.2, 27.1, 8.6, True),
    seg("Цена за комплект", 20.5, 555.2, 56.4, 7.5),
    seg("№ 552259", 20.5, 566.0, 28.8, 5.8),
    seg("6.99€*", 110.4, 543.2, 78.1, 28.9, True),
    seg("6 бр.", 88.9, 523.5, 18.6, 7.9),  # a size tag on the photo
    seg("46/2026", 51.9, 780.4, 20.5, 5.6),
]


def test_price_under_the_name_with_old_price_and_badge() -> None:
    rows = {r["title"]: r for r in lb.parse_page(UNDER)}
    veg = rows["FRESHONA Замразен зеленчуков микс"]
    assert (veg["brand"], veg["unit"], veg["description"]) == (
        "FRESHONA",
        "750 g/опаковка",
        "По китайски",
    )
    assert (veg["price"], veg["old_price"]) == (1.69, 2.04)
    tea = rows["FUZE TEA Студен чай"]
    assert tea["price"] == 1.29 and tea["unit"] == "1.5 l/опаковка"
    assert tea["discount_pct"] == 27.0 and tea["old_price"] is None
    # Photo on the left of the text: the tile reaches the page edge.
    assert veg["box"][0] < 10


def test_price_beside_the_name_lidl_plus_and_article_number() -> None:
    rows = {r["title"]: r for r in lb.parse_page(BESIDE)}
    assert set(rows) == {"TOFFIFEE Бонбони", "SONDEY Карамелени вафли", "LIVARNO Свещи"}
    assert rows["TOFFIFEE Бонбони"]["price"] == 5.11
    wafers = rows["SONDEY Карамелени вафли"]
    assert (wafers["price"], wafers["old_price"], wafers["loyalty"]) == (2.69, 3.47, "Lidl Plus")
    candles = rows["LIVARNO Свещи"]
    assert (candles["price"], candles["unit"], candles["articles"]) == (
        6.99,
        "комплект",
        ["552259"],
    )
    # Photo above the text: the tile reaches up past the name.
    assert rows["TOFFIFEE Бонбони"]["box"][1] < 362.5 - 100


def test_page_header_dates_and_brochure_items() -> None:
    assert lb.page_dates(UNDER, 2026) == (date(2026, 11, 9), date(2026, 12, 6))
    assert lb.page_dates([seg("От понеделник 28.12. до 03.01.", 100, 15, 250, 16.8)], 2026) == (
        date(2026, 12, 28),
        date(2027, 1, 3),
    )
    items = lb.brochure_items(
        [UNDER, UNDER, BESIDE],
        chain="lidl",
        brochure_key="abc",
        brochure_id=3,
        url="u",
        valid_from=date(2026, 11, 2),
    )
    assert len(items) == 5  # page 2 repeats page 1
    by_title = {i.title: i for i in items}
    assert by_title["FUZE TEA Студен чай"].valid_to == date(2026, 12, 6)
    assert by_title["TOFFIFEE Бонбони"].valid_from == date(2026, 11, 2)
    assert by_title["LIVARNO Свещи"].raw["articles"] == ["552259"]
    assert all(i.external_id.startswith("brochure:abc:") for i in items)


def test_lookalike_letters_only_change_cyrillic_words() -> None:
    assert lb._fix_lookalikes("500 ml/onakoвka") == "500 ml/опаковка"
    assert lb._fix_lookalikes("1 kg") == "1 kg"


def test_fruit_and_vegetables_campaign_is_a_campaign() -> None:
    html = (
        '<a href="/c/store/plodove-i-zelenchutsi/a10074998">x</a>'
        '<a href="/c/plodove-i-zelenchutsi/s10103664">y</a>'
    )
    assert parse_campaign_links(html) == [
        "https://www.lidl.bg/c/store/plodove-i-zelenchutsi/a10074998"
    ]


async def test_brochure_products_already_on_the_website_are_skipped(tmp_path, monkeypatch) -> None:
    # Match the dated PDF fixtures so expiry does not change the duplicate counts.
    today = date(2026, 11, 2)
    monkeypatch.setattr(service, "today", lambda: today)
    engine, session = await _database(tmp_path / "lidl.db")
    try:
        source = Source(
            slug="promo_lidl", name="Lidl", kind="chain", base_url="https://www.lidl.bg", config={}
        )
        session.add(source)
        await session.flush()
        brochure = Brochure(
            source_id=source.id,
            chain="lidl",
            external_id="lidl:flyer-1",
            title="Седмични предложения",
            url="https://www.lidl.bg/l/bg/broshura/02-11-08-11/ar/0",
            pdf_url="https://x/f.pdf",
            valid_from=today,
            valid_to=today + timedelta(days=6),
        )
        # "Сваляме цените" prints some of the same offers as the weekly flyer.
        other = Brochure(
            source_id=source.id,
            chain="lidl",
            external_id="lidl:flyer-2",
            title="Сваляме цените",
            url="https://www.lidl.bg/l/bg/broshura/cena/ar/0",
            pdf_url="https://x/g.pdf",
            valid_from=today - timedelta(days=7),
            valid_to=today + timedelta(days=6),
        )
        session.add_all([brochure, other])
        await session.flush()
        # The web lists the candles (same article number, different title) and the tea.
        await service.ingest_promotions(
            session,
            source,
            [
                PromoItem(
                    chain="lidl",
                    external_id="1-x",
                    title="LIVARNO Комплект свещи",
                    price=6.99,
                    raw={"articles": ["552259"]},
                ),
                PromoItem(
                    chain="lidl",
                    external_id="2-x",
                    title="FUZE TEA Студен чай Праскова",
                    price=1.29,
                ),
            ],
            complete=True,
        )
        await session.commit()
        brochure_id = brochure.id

        @asynccontextmanager
        async def scope():
            yield session

        async def fake_download(url: str, max_bytes: int = 0) -> bytes:
            return _blank_pdf(pages=2)

        monkeypatch.setattr(bx, "session_scope", scope)
        monkeypatch.setattr(bx, "IMAGES_DIR", tmp_path / "tiles")
        monkeypatch.setattr(bx, "download_pdf", fake_download)
        monkeypatch.setattr(lb, "pdf_pages", lambda pdf: [UNDER, BESIDE])
        monkeypatch.setattr(bx.settings, "llm_enabled", False)

        assert await bx.pending_brochure_ids(reader="text") == [brochure_id, other.id]
        first, second = (await bx.extract_pending())["brochures"]
        assert first["reader"] == "text" and first["web_duplicates"] == 2
        assert second["items"] == 0 and second["web_duplicates"] == 5  # all in the first one

        rows = (
            (await session.execute(sa.select(Promotion).where(Promotion.brochure_id.is_not(None))))
            .scalars()
            .all()
        )
        assert sorted(r.title for r in rows) == [
            "FRESHONA Замразен зеленчуков микс",
            "SONDEY Карамелени вафли",
            "TOFFIFEE Бонбони",
        ]
        assert all(r.image_url for r in rows)
    finally:
        await session.close()
        await engine.dispose()
