from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from pydantic import ValidationError

from pricewatch.adapters._bg_realestate import canonical_property_type, utility_availability
from pricewatch.adapters.alo import AloBgAdapter
from pricewatch.adapters.facebook import (
    FacebookMarketplaceAdapter,
    FacebookRealEstateAdapter,
    parse_marketplace_html,
)
from pricewatch.adapters.homes import HomesBgAdapter
from pricewatch.adapters.imot import ImotBgAdapter
from pricewatch.adapters.imotinet import ImotiNetAdapter
from pricewatch.adapters.pazaruvaj import PazaruvajAdapter, _item_from_box
from pricewatch.adapters.retailers import (
    ArdesAdapter,
    JarComputersAdapter,
    PlesioAdapter,
    TechnomarketAdapter,
)
from pricewatch.core.currency import to_eur
from pricewatch.core.models import Listing, Offer, PricePoint, Watch
from pricewatch.core.schemas import Filters
from pricewatch.core.text import product_identity, search_relevance
from pricewatch.llm.extraction import parse_query_regex
from pricewatch.scraping.fetcher import looks_blocked
from pricewatch.scraping.pipeline import HEARTBEAT, ChangeEvent, _should_record
from pricewatch.watches.engine import (
    listing_matches_criteria,
    watch_matches_offer_event,
    watch_matches_search_offer,
)


def test_fixed_bgn_conversion_does_not_need_live_fx_rates() -> None:
    assert to_eur(195.583, "BGN") == Decimal("100.00")
    assert to_eur(42, "EUR") == Decimal("42.00")


def test_filters_reject_inverted_ranges() -> None:
    with pytest.raises(ValidationError):
        Filters(min_price_eur=200, max_price_eur=100)
    with pytest.raises(ValidationError):
        Filters(min_rooms=4, max_rooms=2)


def test_shared_retailer_parser_prefers_eur_and_stable_skus() -> None:
    fixture = (Path(__file__).parents[1] / "pricewatch/adapters/fixtures/retailer_search.html").read_text()
    items = TechnomarketAdapter().parse_search(fixture, "https://www.technomarket.bg/search")
    assert len(items) == 2
    assert items[0].external_id == "12345"
    assert items[0].price == 899.99 and items[0].currency == "EUR"
    assert items[1].price == 199.0 and items[1].currency == "EUR"


@pytest.mark.parametrize(
    ("adapter_cls", "min_items"),
    [(ArdesAdapter, 20), (JarComputersAdapter, 20), (PlesioAdapter, 2), (TechnomarketAdapter, 5)],
)
def test_retailer_search_fixtures_parse_real_pages(adapter_cls, min_items: int) -> None:
    adapter = adapter_cls()
    fixture = (Path(__file__).parents[1] / f"pricewatch/adapters/fixtures/{adapter.spec.slug}_search.html").read_text()
    items = adapter.parse_search(fixture, adapter.spec.base_url)
    assert len(items) >= min_items
    assert len({item.external_id for item in items}) == len(items)
    for item in items:
        assert item.title and item.url.startswith(adapter.spec.base_url)
        assert item.price and item.price > 0 and item.currency == "EUR"


def test_recaptcha_script_include_is_not_a_block_challenge() -> None:
    page = '<html><head><script src="https://www.google.com/recaptcha/api.js"></script></head><body><div class="product">x</div></body></html>'
    assert not looks_blocked(200, page)
    assert looks_blocked(200, "<html><body><h1>Are you a robot?</h1></body></html>")
    assert looks_blocked(403, "")


def test_imotinet_parses_real_search_page() -> None:
    fixture = (Path(__file__).parents[1] / "pricewatch/adapters/fixtures/imotinet_search.html").read_text()
    items = ImotiNetAdapter().parse_search(fixture)
    assert len(items) >= 20
    assert len({item.external_id for item in items}) == len(items)
    for item in items:
        assert item.url.startswith("https://www.imoti.net/bg/obiava/") and "?" not in item.url
        assert item.url.endswith("/" + item.external_id)
        assert item.price and item.price > 0 and item.currency == "EUR"
        assert item.city == "Варна" and item.district
        assert item.area_m2 and item.area_m2 > 0
        assert item.property_type
    first = items[0]
    assert first.external_id == "6297302"
    assert first.price == 92_900 and first.area_m2 == 40 and first.rooms == 2
    assert first.district == "Владиславово" and first.property_type == "apartment"
    assert (first.floor, first.total_floors) == (11, 16)
    assert first.image_url and first.image_url.startswith("https://www.imoti.net/web/files/")
    assert any(item.property_type == "office" for item in items)


def test_imotinet_parses_real_listing_page() -> None:
    fixture = (Path(__file__).parents[1] / "pricewatch/adapters/fixtures/imotinet_item.html").read_text()
    url = "https://www.imoti.net/bg/obiava/prodava/varna/vladislavovo/dvustaen/6297302"
    item = ImotiNetAdapter().parse_item(fixture, url)
    assert item is not None
    assert item.external_id == "6297302" and item.url == url
    assert item.price == 92_900 and item.currency == "EUR"
    assert item.city == "Варна" and item.district == "Владиславово"
    assert item.area_m2 == 40 and item.rooms == 2 and item.property_type == "apartment"
    assert (item.floor, item.total_floors, item.year_built) == (11, 16, 1980)
    assert item.images and item.description and len(item.description) > 300


def test_imotinet_url_builder_maps_city_type_and_page() -> None:
    adapter = ImotiNetAdapter()
    assert adapter.city_slug("София") == "sofia"
    assert adapter.city_slug("Велико Търново") == "tarnovo"
    assert adapter.city_slug("гр. Стара Загора") == "stara-zagora"
    with pytest.raises(ValueError):
        adapter.city_slug("Несебър")
    assert adapter.list_url("varna", None) == "https://www.imoti.net/bg/obiavi/r/prodava/varna/"
    house = Filters(city="Пловдив", property_type="house")
    assert (
        adapter.list_url(adapter.city_slug(house.city), adapter.segment_for(house), 3)
        == "https://www.imoti.net/bg/obiavi/r/prodava/plovdiv/kashta/?page=3"
    )
    assert adapter.segment_for(Filters(property_type="парцел")) == "parcel"
    # "apartment" has no single path slug; an exact room count does.
    assert adapter.segment_for(Filters(property_type="apartment")) is None
    assert adapter.segment_for(Filters(property_type="apartment", min_rooms=2, max_rooms=2)) == "dvustaen"
    assert adapter._segments_for_crawl(Filters()) == (None, "kashta", "parcel")
    # Price ranges / multi-type searches go through the site's POST form.
    assert adapter.form_data("varna", "kashta", Filters(), None) is None
    form = adapter.form_data("varna", None, Filters(min_price_eur=50_000, max_price_eur=90_000), "apartment")
    assert form is not None
    assert ("world_area_id", "13") in form and ("price-range-to", "90000") in form
    assert [v for k, v in form if k == "property_type_id[]"] == ["5", "6", "9", "27", "10"]


def test_price_history_records_only_changes_or_daily_heartbeat() -> None:
    now = datetime.now(UTC)
    point = PricePoint(
        offer_id=1,
        observed_at=now,
        price=195.583,
        currency="BGN",
        price_eur=100.0,
        in_stock=True,
    )

    assert not _should_record(point, 100.0, True, now + timedelta(hours=23))
    assert _should_record(point, 90.0, True, now + timedelta(minutes=1))
    assert _should_record(point, 100.0, False, now + timedelta(minutes=1))
    assert _should_record(point, 100.0, True, now + HEARTBEAT)
    assert _should_record(None, 100.0, True, now)


def test_shipping_changes_are_price_history_changes() -> None:
    now = datetime.now(UTC)
    point = PricePoint(
        offer_id=1,
        observed_at=now,
        price=100,
        currency="EUR",
        price_eur=100,
        shipping_eur=5,
        in_stock=True,
    )
    assert not _should_record(point, 100, True, now + timedelta(minutes=1), 5)
    assert _should_record(point, 100, True, now + timedelta(minutes=1), 10)


def test_price_drop_event_percentage() -> None:
    event = ChangeEvent(kind="price_change", old_price_eur=100.0, new_price_eur=85.0)
    assert event.drop_pct == 15.0
    assert event.is_drop


def test_search_relevance_enforces_gpu_model_capacity_and_product_type() -> None:
    query = "Nvidia RTX 3090 24GB"
    assert product_identity(query) == {"rtx3090", "24gb"}
    assert search_relevance(query, "ASUS GeForce RTX 3090 OC 24GB") > 0.8
    assert search_relevance(query, "Palit RTX3090 GamingPro 24 GB") > 0.7
    assert search_relevance(query, "NVIDIA RTX 4090 24GB") == 0
    assert search_relevance(query, "RTX 3090 12GB") == 0
    assert search_relevance(query, "Waterblock for RTX 3090 24GB") == 0
    assert search_relevance(query, "Gaming computer Ryzen 9, RTX 3090 24GB, 64GB RAM") == 0


def test_search_relevance_tolerates_unstated_capacity_and_missing_family_prefix() -> None:
    """Real titles the RTX 3090 watch used to miss."""
    query = "Nvidia RTX 3090 24GB"
    assert search_relevance(query, "GeForce RTX 3090 Trinity") >= 0.62
    assert search_relevance(query, "MSI GeForce RTX 3090 SUPRIM X 24G") >= 0.62
    assert search_relevance(query, "RTX 3090 Palit Gaming Pro - ГАРАНЦИЯ, AI ready") >= 0.62
    assert search_relevance(query, "Nvidia 3090 GPU 24GB VRAM, EVGA hybrid cooling") >= 0.62
    # Still strict where it matters.
    assert search_relevance(query, "RTX 3090 Ti Zotac AMP Extreme") == 0
    assert search_relevance(query, "Nvidia 4090 24GB") == 0
    assert search_relevance(query, "RTX 3090 12GB") == 0
    assert search_relevance("iPhone 15 Pro 256GB", "iPhone 15 Pro 128GB") == 0
    assert search_relevance("iPhone 15 Pro 256GB", "iPhone 15 Pro black") >= 0.62


def test_property_adapters_honor_non_sofia_city_and_structured_filters() -> None:
    assert canonical_property_type("2-стаен") == "apartment"
    assert canonical_property_type("гарсониера") == "studio"
    assert canonical_property_type("магазин") == "shop"
    filters = Filters(
        city="Пловдив",
        min_price_eur=50_000,
        max_price_eur=180_000,
        min_area_m2=60,
        max_area_m2=120,
        min_rooms=2,
        max_rooms=2,
    )
    imot = ImotBgAdapter()
    assert imot._city_slug(filters.city) == "plovdiv"
    assert "grad-plovdiv/dvustaen" in imot._list_url(
        imot._city_slug(filters.city), imot._segment_for(filters), 1
    )

    homes = HomesBgAdapter()
    url = homes._api_url("ApartmentSell", homes._location_id(filters.city), 2, filters, 0)
    assert "locationId=2" in url
    assert "priceFrom=50000" in url
    assert "priceTo=180000" in url
    assert "areaFrom=60" in url
    assert "areaTo=120" in url

    broad = Filters(city="Варна", limit=100)
    assert imot._segments_for_crawl(broad) == (
        None,
        "kashta",
        "vila",
        "partsel",
        "ofis",
        "magazin",
        "sklad",
        "garazh-parkomyasto",
        "hotel",
    )
    assert homes._type_ids_for_crawl(broad) == (
        "ApartmentSell",
        "HouseSell",
        "LandParcel",
        "LandAgro",
    )
    assert imot._segments_for_crawl(Filters(city="Варна", property_type="house")) == ("kashta",)
    assert homes._type_ids_for_crawl(Filters(city="Варна", property_type="house")) == ("HouseSell",)


def test_plot_utilities_are_detected_and_used_by_watch_criteria() -> None:
    assert utility_availability("Парцел с ток и вода", None) == {
        "water": True,
        "electricity": True,
    }
    assert utility_availability("Парцел без ток и вода", None) == {
        "water": False,
        "electricity": False,
    }
    listing = Listing(
        source_id=1,
        external_id="plot-1",
        url="https://example.com/plot-1",
        title="УПИ с ток и вода на границата",
        property_type="plot",
        status="active",
        attrs={},
    )
    assert listing_matches_criteria(
        listing,
        {"property_type": "plot", "has_water": True, "has_electricity": True},
    )
    listing.description = "Парцел без ток"
    assert not listing_matches_criteria(listing, {"has_electricity": True})


def test_watch_exclusions_and_product_source_scope() -> None:
    listing = Listing(
        source_id=1,
        external_id="listing-1",
        url="https://example.com/listing-1",
        title="ThinkPad T14",
        seller="Noisy Store",
        status="active",
        attrs={},
    )
    assert not listing_matches_criteria(listing, {"exclude_sellers": ["noisy"]})

    offer = Offer(
        source_id=7,
        external_id="offer-1",
        product_id=10,
        url="https://example.com/offer-1",
        title="ThinkPad T14 parts only",
        seller="Good Store",
        condition="new",
    )
    search_watch = Watch(
        type="search",
        name="ThinkPad",
        query="ThinkPad T14",
        criteria={"exclude_words": ["parts only"]},
    )
    assert not watch_matches_search_offer(search_watch, offer)

    product_watch = Watch(
        type="product",
        name="Product",
        product_id=10,
        source_ids=[8],
        notify_on="any_drop",
        criteria={},
    )
    event = ChangeEvent(kind="price_change", old_price_eur=100, new_price_eur=80)
    assert not watch_matches_offer_event(product_watch, event, offer)


def test_search_watch_price_filter_uses_landed_price() -> None:
    watch = Watch(
        type="search",
        name="Laptop",
        query="ThinkPad T14",
        criteria={"max_price_eur": 105},
    )
    offer = Offer(
        source_id=1,
        external_id="offer-landed",
        url="https://example.com/offer",
        title="ThinkPad T14",
        condition="new",
        current_price_eur=100,
        shipping_eur=10,
    )
    assert not watch_matches_search_offer(watch, offer)


def test_adapter_url_matching_rejects_parent_suffix_hosts() -> None:
    adapter = TechnomarketAdapter()
    assert adapter.handles_url("https://www.technomarket.bg/product/example")
    assert not adapter.handles_url("http://bg/internal")


def test_bulgarian_upper_price_bound_is_not_a_minimum() -> None:
    query, filters = parse_query_regex("двустаен апартамент до 180000 евро")
    assert query == "двустаен апартамент"
    assert filters.max_price_eur == 180_000
    assert filters.min_price_eur is None


def test_pazaruvaj_product_box_uses_comparison_url_and_displayed_eur() -> None:
    from selectolax.parser import HTMLParser

    markup = """
    <div id="product-list"><div id="dl-si-609024588"
      data-dl-si='{"item":{"item_id":609024588,"item_name":"Palit RTX 3090 24GB",
      "item_brand":"Palit","item_category":"Информатика","item_category3":"Видео карти",
      "item_price_min":5423.32}}'></div>
      <div class="product-box" data-akpid="p609024588">
        <div class="image-link-container"><img src="https://img.example/gpu.jpg"></div>
        <a class="ak-info hidden-xs" href="https://www.pazaruvaj.com/video-karti-c3142/palit/rtx-3090-p609024588/">Подробно</a>
        <div class="name"><h2>Palit GeForce RTX 3090 24GB</h2></div>
        <div class="description">GDDR6X video card</div>
        <div class="top-right"><a class="price">2 772,90 €</a><a class="offer-num">shop.bg</a></div>
      </div></div>"""
    tree = HTMLParser(markup)
    item = _item_from_box(tree, tree.css_first(".product-box"))
    assert item is not None
    assert item.external_id == "609024588"
    assert item.url.endswith("rtx-3090-p609024588")
    assert item.price == 2772.90
    assert item.currency == "EUR"
    assert item.brand == "Palit"
    assert item.category == "Видео карти"
    assert item.seller == "shop.bg"
    assert PazaruvajAdapter()._search_url("RTX 3090 24GB").endswith("st=RTX+3090+24GB")
    assert PazaruvajAdapter()._queries("Nvidia RTX 3090 24GB") == [
        "Nvidia RTX 3090 24GB",
        "RTX 3090",
    ]


def test_alo_property_card_extracts_price_area_and_city() -> None:
    from selectolax.parser import HTMLParser

    tree = HTMLParser(
        """<div class="listtop-item" id="adrows_42"><a href="/flat-42"><h3 class="listtop-item-title">Двустаен апартамент</h3></a><div class="listtop-item-address">Чайка, Варна</div><div class="listtop-image"><img class="listtop-image-img" src="/x.jpg"></div><div class="ads-params-row"><div class="ads-param-title">Цена:</div><span class="ads-params-single">120 000 €</span></div><div class="ads-params-row"><div class="ads-param-title">Квадратура:</div><span class="ads-params-single">65 кв.м</span></div></div>"""
    )
    item = AloBgAdapter()._item(tree.css_first(".listtop-item"))
    assert item is not None and item.external_id == "42"
    assert item.price == 120000 and item.area_m2 == 65 and item.city == "Варна"


def test_facebook_marketplace_parses_products_and_property_from_relay_json() -> None:
    import json

    payload = {
        "require": [{
            "marketplace_listing_title": "Двустаен апартамент 65 кв.м",
            "id": "opaque-relay-id",
            "story_url": "https://www.facebook.com/marketplace/item/123456/?ref=search",
            "listing_price": {"formatted_amount": "120 000 €", "currency": "EUR"},
            "primary_listing_photo": {"image": {"uri": "https://img.example/home.jpg"}},
            "location": {"reverse_geocode": {"detailed_name": "София, Лозенец"}},
            "redacted_description": {"text": "Обзаведен двустаен апартамент"},
            "marketplace_listing_seller": {"name": "Seller"},
        }]
    }
    html = f'<script type="application/json">{json.dumps(payload, ensure_ascii=False)}</script>'

    product = parse_marketplace_html(html)[0]
    assert product.external_id == "123456"
    assert product.condition.value == "used"
    assert product.price == 120_000 and product.currency == "EUR"

    prop = parse_marketplace_html(html, real_estate=True)[0]
    assert prop.city == "София" and prop.district == "Лозенец"
    assert prop.area_m2 == 65 and prop.rooms == 2
    assert prop.property_type == "apartment"


def test_facebook_product_and_property_urls_use_separate_categories() -> None:
    filters = Filters(city="Пловдив", min_price_eur=50_000, max_price_eur=200_000)
    product_url = FacebookMarketplaceAdapter()._search_url("iphone", filters)
    property_url = FacebookRealEstateAdapter()._search_url("апартамент", filters)

    assert "/marketplace/plovdiv/?" in product_url
    assert "/marketplace/plovdiv/search/?" in property_url  # propertyforsale ignores the city
    assert "minPrice=50000" in property_url and "maxPrice=200000" in property_url
    assert FacebookMarketplaceAdapter.spec.opt_in
    assert FacebookRealEstateAdapter.spec.opt_in


def test_pages_are_decoded_in_their_own_charset() -> None:
    from pricewatch.scraping.fetcher import decode_body

    imot = '<html><head><meta http-equiv="Content-Type" content="text/html; charset=windows-1251"></head>Двустаен'
    assert decode_body(imot.encode("cp1251"), {"Content-Type": "text/html"}).endswith("Двустаен")
    assert decode_body("Къща".encode("cp1251"), {"content-type": "text/html; charset=windows-1251"}) == "Къща"
    assert decode_body("Къща".encode(), {}) == "Къща"  # UTF-8 when nothing is declared
    assert decode_body(b"x", {"Content-Type": "text/html; charset=nonsense"}) == "x"
