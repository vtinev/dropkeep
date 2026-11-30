"""ЧСИ public auctions (sales.bcpea.org): parsing, filtering, and keeping
starting bids out of market prices."""

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from pricewatch.adapters import bcpea
from pricewatch.analytics.queries import score_listing_deal
from pricewatch.core.enums import FetchTier
from pricewatch.core.models import Base, Listing, Notification, Source
from pricewatch.core.schemas import Filters, RawItem
from pricewatch.notify import telegram
from pricewatch.scraping import parse as P
from pricewatch.scraping.fetcher import FetchResult
from tests.conftest import FIXTURES

LIST_HTML = (FIXTURES / "bcpea_list.html").read_text(encoding="utf-8")
DETAIL_HTML = (FIXTURES / "bcpea_detail.html").read_text(encoding="utf-8")


def _cards() -> list[RawItem]:
    return [
        i for i in (bcpea.parse_card(c) for c in P.parse_html(LIST_HTML).css(".item__group")) if i
    ]


def test_list_cards_become_listings():
    shop, land, house, plot = _cards()
    assert shop.external_id == "93613" and shop.url == "https://sales.bcpea.org/properties/93613"
    assert (shop.price, shop.currency, shop.area_m2) == (10268.0, "EUR", 20.82)
    assert shop.property_type == "shop" and shop.city == "Варна"
    assert shop.title.startswith("Търговски имот, 20.82 кв.м, гр. Варна, ул.")
    assert (
        shop.image_url == "https://sales.bcpea.org/upload/93613/465932/1.png"
    )  # full size, no resize query
    assert shop.seller == "Людмил Станев Станев"
    assert shop.posted_at.isoformat() == "2026-10-27T12:37:00+02:00"
    assert shop.attrs["auction"] is True and shop.attrs["price_basis"] == "starting_price"
    assert (shop.attrs["bidding_from"], shop.attrs["bidding_to"]) == ("2026-11-02", "2026-12-02")
    assert land.city == "Садово" and land.area_m2 == 12996.0 and land.property_type == "land"
    assert land.image_url is None  # the "no photo" placeholder is dropped
    assert house.district == "Аспарухово" and plot.district == "Приморски"


def test_detail_page_adds_photos_description_and_share():
    item = bcpea.parse_detail(DETAIL_HTML, "https://sales.bcpea.org/properties/93613")
    assert item.property_type == "shop" and item.floor == 1 and item.area_m2 == 20.82
    assert len(item.images) == 2 and item.description.startswith("1/2")
    # Only half of the property is sold: the title and attrs must say so.
    assert item.attrs["partial_share"] == "1/2"
    assert item.title.startswith("1/2 ид. ч. от търговски имот")


@pytest.mark.parametrize(
    ("address", "district"),
    [
        ("гр. Варна, ж.к. Младост, бл. 5", "Младост"),
        ("гр. Варна, кв. „Галата“, ул. 5", "Галата"),
        ("гр. Варна, район Приморски, С.О. АЛЕН МАК", "АЛЕН МАК"),  # finer area beats the район
        ("гр. Варна, ул. Ропотамо №9А, район Аспарухово", "Аспарухово"),
        ("гр. Варна, 52 кв.м. идеални части", None),  # square metres, not a quarter
    ],
)
def test_district_from_address(address, district):
    assert bcpea.district_from_address(address) == district


def test_type_and_room_filters_pick_site_categories():
    assert bcpea.type_ids_for(Filters()) == [None]
    assert bcpea.type_ids_for(Filters(property_types=["plot", "house"])) == [15, 10, 28, 29, 30]
    assert bcpea.type_ids_for(Filters(property_type="apartment", min_rooms=2, max_rooms=3)) == [
        2,
        3,
    ]
    assert bcpea.type_ids_for(Filters(property_type="apartment", min_rooms=3)) == [3, 4]


def test_city_and_price_filters():
    _, land, house, _ = _cards()
    assert bcpea.BcpeaAdapter.matches(house, Filters(city="Варна", max_price_eur=80_000))
    assert not bcpea.BcpeaAdapter.matches(land, Filters(city="Варна"))  # same court, other village
    bgn = house.model_copy(update={"price": 195583.0, "currency": "BGN"})
    assert not bcpea.BcpeaAdapter.matches(bgn, Filters(max_price_eur=99_000))  # 100 000 €


async def test_crawl_uses_the_city_court_and_stops_on_a_short_page(monkeypatch):
    adapter = bcpea.BcpeaAdapter()
    urls: list[str] = []

    async def fake_fetch(url, **_):
        urls.append(url)
        return FetchResult(url=url, status=200, text=LIST_HTML, tier=FetchTier.HTTP)

    monkeypatch.setattr(adapter, "fetch", fake_fetch)
    filters = Filters(city="Варна", property_types=["house", "plot"], max_pages=3)
    items = [i async for i in adapter.crawl(None, filters)]
    assert [i.external_id for i in items] == ["93589", "93584"]
    # One page per category: four cards is fewer than a full page of 100.
    assert all("court=3" in u and "perpage=100&p=1" in u for u in urls)
    assert [u.split("type=")[1].split("&")[0] for u in urls] == ["10", "28", "29", "30", "15"]
    assert [i async for i in adapter.crawl(None, Filters(city="Neverland"))] == []


@pytest.fixture
async def session(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'auction.db'}")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    async with async_sessionmaker(engine, expire_on_commit=False)() as s:
        yield s
    await engine.dispose()


async def test_auction_prices_are_not_market_comparables(session):
    source = Source(slug="homes", name="Homes", kind="real_estate", base_url="https://h", config={})
    session.add(source)
    await session.flush()

    def flat(n, ppm, **attrs):
        return Listing(
            source_id=source.id,
            external_id=str(n),
            url=f"https://h/{n}",
            title="Flat",
            kind="real_estate",
            city="Варна",
            property_type="apartment",
            area_m2=100,
            price_eur=ppm * 100,
            price_per_m2_eur=ppm,
            attrs=attrs,
        )

    market = [flat(i, 2000) for i in range(6)]
    auctions = [flat(10 + i, 500, auction=True) for i in range(10)]
    session.add_all(market + auctions)
    await session.flush()
    # Ten cheap auction lots would drag the median to 500 €/m² if they counted.
    deal = await score_listing_deal(session, auctions[0])
    assert deal["median"] == 2000 and deal["sample"] == 6 and deal["is_deal"]
    assert (await score_listing_deal(session, market[0]))["median"] == 2000


async def test_alert_says_it_is_an_auction(session):
    payload = {
        "kind": "listing",
        "title": "Къща",
        "url": "https://sales.bcpea.org/properties/1",
        "price_eur": 77040,
        "watch_name": "Варна",
        "auction": {
            "bidding_from": "2026-11-02",
            "bidding_to": "2026-12-02",
            "partial_share": "1/2",
        },
    }
    text, _ = await telegram.format_notification(
        session, Notification(event="new_listing", dedup_key="a", payload=payload)
    )
    assert "⚖️ Court auction, starting price  ·  bids 02.11-02.12  ·  only a 1/2 share" in text
