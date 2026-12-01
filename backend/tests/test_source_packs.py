"""Portable definitions must survive installation, editing, and a second database."""

import json
from copy import deepcopy

import pytest
import sqlalchemy as sa
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from pricewatch.adapters import base
from pricewatch.config import settings
from pricewatch.core import bootstrap, currency
from pricewatch.core.enums import Condition
from pricewatch.core.models import Base, InstalledPack, ScrapeRun, Source
from pricewatch.packs import service
from pricewatch.packs.adapter import PackAdapter, parse_pack_condition, public_addresses
from pricewatch.packs.schema import SourceDefinition, SourcePack, read_pack


@pytest.fixture
async def session(tmp_path, monkeypatch):
    monkeypatch.setattr(base, "_INSTALLED", None)
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'packs.db'}")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    async with async_sessionmaker(engine, expire_on_commit=False)() as session:
        yield session
    await engine.dispose()


@pytest.fixture
def document():
    return {
        "schema_version": 1,
        "id": "community.de",
        "name": "German stores",
        "version": "1.0.0",
        "sources": [
            {
                "id": "example_de",
                "name": "Example DE",
                "country": "DE",
                "currency": "EUR",
                "timezone": "Europe/Berlin",
                "base_url": "https://shop.example",
                "decimal_separator": ",",
                "adapter": {
                    "type": "html",
                    "search": {"url": "https://shop.example/search?q={query}"},
                    "item": "article",
                    "fields": {
                        "title": {"selector": "h2"},
                        "url": {"selector": "a", "attr": "href"},
                        "price": {"selector": ".price"},
                    },
                },
            }
        ],
    }


async def test_round_trip_conflicts_and_stable_rows(session, document):
    pack = SourcePack.model_validate(document)
    assert (await service.preview(session, pack))[0]["state"] == "added"
    assert await session.scalar(sa.select(sa.func.count()).select_from(Source)) == 0
    assert (await service.install(session, pack))["changed"]
    await session.commit()
    source = await session.scalar(sa.select(Source))
    source_id = source.id
    assert not source.enabled
    source.enabled = True
    source.schedule_minutes = 45
    await session.commit()
    assert not (await service.install(session, pack))["changed"]

    changed = deepcopy(document)
    changed["sources"][0]["name"] = "Edited store"
    updated = SourcePack.model_validate(changed)
    assert (await service.preview(session, updated))[0]["state"] == "conflict"
    await service.install(session, updated)
    assert source.name == "Example DE"
    await service.install(session, updated, replace=True)
    await session.commit()
    assert (source.id, source.name, source.enabled, source.schedule_minutes) == (
        source_id,
        "Edited store",
        True,
        45,
    )
    installed = await session.get(InstalledPack, pack.id)
    assert installed.previous is not None
    exported = read_pack(json.dumps(installed.document))
    assert exported.sources[0].name == "Edited store"
    await service.refresh_runtime(session)
    assert base.get_adapter(source.slug).spec.country == "DE"
    # Copy to an independent installation with different local numeric identities.
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    async with async_sessionmaker(engine)() as second:
        await service.install(second, exported)
        copy = await second.scalar(sa.select(Source))
        assert copy.slug == source.slug
        assert (await second.get(InstalledPack, pack.id)).document == installed.document
    await engine.dispose()


async def test_fresh_install_does_not_seed_bulgaria(session):
    from pricewatch.tasks.runner import sync_sources

    await sync_sources(session)
    assert await session.scalar(sa.select(sa.func.count()).select_from(Source)) == 0
    assert base.all_adapters() == {}


async def test_adopts_existing_sources_without_enabling_or_rekeying(session):
    source = Source(
        slug="amazon_de",
        name="Amazon.de",
        kind="retailer",
        country="DE",
        base_url="https://www.amazon.de",
        enabled=False,
        schedule_minutes=77,
        config={},
    )
    session.add(source)
    await session.commit()
    source_id = source.id
    await service.adopt_existing_sources(session)
    assert source.id == source_id and not source.enabled and source.schedule_minutes == 77
    assert source.config["pack_id"] == "pricewatch.international"


def test_parses_html_and_json_in_different_currencies(document):
    source = SourcePack.model_validate(document).sources[0]
    adapter = PackAdapter("test", source)
    rows = adapter.parse(
        '<article><h2>Kaffeemaschine</h2><a href="/item/123">Buy</a><span class="price">1.299,95 €</span></article>',
        source.base_url,
    )
    assert (rows[0].price, rows[0].currency, rows[0].url) == (
        1299.95,
        "EUR",
        "https://shop.example/item/123",
    )
    data = document["sources"][0]
    data.update(currency="GBP", country="GB", decimal_separator=".")
    data["adapter"] = {
        "type": "json",
        "search": {"url": "https://shop.example/api?q={query}"},
        "items": "/products",
        "fields": {"title": "/name", "url": "/url", "price": "/offers/0/price"},
    }
    adapter = PackAdapter("test", SourcePack.model_validate(document).sources[0])
    rows = adapter.parse(
        json.dumps(
            {
                "products": [
                    {"name": "Coffee machine", "url": "/item/12", "offers": [{"price": 1029.99}]}
                ]
            }
        ),
        source.base_url,
    )
    assert (rows[0].price, rows[0].currency) == (1029.99, "GBP")


@pytest.mark.parametrize(
    "mutation",
    [
        lambda d: d.update(schema_version=2),
        lambda d: d["sources"].append(d["sources"][0]),
        lambda d: d["sources"][0].update(base_url="file:///etc/passwd"),
        lambda d: d["sources"][0].update(base_url="https://user:password@shop.example"),
        lambda d: d["sources"][0].update(headers={"Authorization": "secret"}),
        lambda d: d["sources"][0]["adapter"]["search"].update(url="https://{query}/"),
        lambda d: d["sources"][0]["adapter"]["search"].update(
            url="https://shop.example/?q={query.__class__}"
        ),
        lambda d: d["sources"][0]["adapter"]["search"].update(
            url="https://shop.example/?token=secret"
        ),
    ],
)
def test_invalid_files_are_rejected(document, mutation):
    mutation(document)
    with pytest.raises((ValidationError, ValueError)):
        read_pack(json.dumps(document))


async def test_private_destinations_are_rejected():
    for host in ("127.0.0.1", "169.254.169.254", "::1"):
        with pytest.raises(ValueError, match="public internet"):
            await public_addresses(host, 80)


def test_unknown_currency_is_not_eur(monkeypatch):
    monkeypatch.setattr(currency, "get_rates", lambda: {"EUR": 1})
    assert currency.to_eur(100, "XYZ") is None


def test_first_run_pairing_survives_restart_and_is_one_time(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    monkeypatch.setattr(settings, "api_token", "change-me")
    code = bootstrap.ensure_credentials()
    token = settings.api_token
    assert code and token != "change-me"
    assert bootstrap.consume_pairing_code(code) == token
    with pytest.raises(ValueError):
        bootstrap.consume_pairing_code(code)
    settings.api_token = "change-me"
    assert bootstrap.ensure_credentials() is None
    assert settings.api_token == token
    assert (tmp_path / "api-token").stat().st_mode & 0o777 == 0o600


def test_first_start_message_shows_address_and_code_but_not_token(monkeypatch):
    from pricewatch.api import app as app_module

    monkeypatch.setattr(settings, "api_token", "private-token-value")
    monkeypatch.setattr(settings, "public_url", "")
    monkeypatch.setattr(app_module, "BASE_PATH", "/tracker")
    monkeypatch.setenv("PW_BIND", "0.0.0.0")
    monkeypatch.setenv("PW_HOST_PORT", "18010")

    message = app_module.first_start_message("pair-me")

    assert "http://127.0.0.1:18010/tracker" in message
    assert "Pairing code:  pair-me" in message
    assert "private-token-value" not in message
    monkeypatch.setattr(settings, "public_url", "https://example.com/tracker")
    assert "https://example.com/tracker" in app_module.first_start_message("pair-me")


async def test_regional_preferences_report_whether_they_were_saved(session, monkeypatch):
    from pricewatch.api.routers import regional

    # Saving writes the live settings object; restore it for later tests.
    monkeypatch.setattr(settings, "locale", settings.locale)
    monkeypatch.setattr(settings, "timezone", settings.timezone)

    assert (await regional.preferences(session))["configured"] is False
    await regional.update(session, regional.Preferences(locale="de-DE", timezone="UTC"))
    assert (await regional.preferences(session))["configured"] is True


def test_bundled_store_country_matches_its_adapter():
    from pricewatch.packs import service

    adapters = base.load_adapters()
    for pack in service.bundled_packs():
        for source in pack.sources:
            if source.adapter.type == "builtin":
                assert adapters[source.adapter.name].spec.country == source.country, source.name


def test_accept_language_follows_display_locale():
    from pricewatch.scraping.fetcher import accept_languages

    # Existing Bulgarian installations keep exactly the headers they sent before.
    assert accept_languages("bg-BG") == [
        "bg-BG,bg;q=0.9,en-US;q=0.8,en;q=0.7",
        "en-US,en;q=0.9,bg;q=0.8",
    ]
    assert accept_languages("de-DE")[0] == "de-DE,de;q=0.9,en-US;q=0.8,en;q=0.7"
    assert accept_languages("en-GB") == ["en-GB,en;q=0.9", "en-US,en;q=0.9"]


async def test_fresh_install_has_no_stores_and_neutral_preferences(session):
    from pricewatch.api.routers import regional

    assert (await session.scalars(sa.select(Source))).all() == []
    preferences = await regional.preferences(session)
    assert (preferences["locale"], preferences["timezone"], preferences["currency"]) == (
        "en-GB",
        "UTC",
        "EUR",
    )


def _two_store_pack(document):
    second = deepcopy(document["sources"][0])
    second.update(id="second_de", name="Second DE")
    return SourcePack.model_validate({**document, "sources": [document["sources"][0], second]})


async def _install(session, pack):
    await service.install(session, pack)
    await session.commit()
    return {
        row.config["definition_id"]: row for row in (await session.scalars(sa.select(Source))).all()
    }


def test_export_selection_keeps_only_named_stores(document):
    pack = _two_store_pack(document)
    assert [source.id for source in pack.only_sources(["second_de"]).sources] == ["second_de"]
    with pytest.raises(LookupError):
        pack.only_sources(["missing"])
    with pytest.raises(ValueError):
        pack.only_sources([])


async def test_exported_selection_imports_into_another_installation(session, document):
    from pricewatch.api.routers import packs as packs_router

    await _install(session, _two_store_pack(document))
    exported = await packs_router.export(session, "community.de", source=["second_de"])
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    async with async_sessionmaker(engine)() as second:
        await service.install(second, read_pack(json.dumps(exported)))
        document_there = (await second.get(InstalledPack, "community.de")).document
        assert document_there == exported
        assert [s["id"] for s in document_there["sources"]] == ["second_de"]
    await engine.dispose()


async def test_removing_a_store_deletes_it_only_without_history(session, document):
    rows = await _install(session, _two_store_pack(document))
    session.add(ScrapeRun(source_id=rows["example_de"].id, trigger="manual"))
    await session.commit()

    kept = await service.remove_source(session, "community.de", "example_de")
    await session.commit()
    assert (kept["removed"], kept["disabled"]) == (False, True)
    row = await session.get(Source, rows["example_de"].id)
    assert row is not None and not row.enabled
    installed = await session.get(InstalledPack, "community.de")
    assert [s["id"] for s in installed.document["sources"]] == ["second_de"]
    assert installed.previous is not None

    with pytest.raises(ValueError, match="Remove the pack instead"):
        await service.remove_source(session, "community.de", "second_de")


async def test_removing_a_store_without_history_deletes_its_row(session, document):
    rows = await _install(session, _two_store_pack(document))
    removed = await service.remove_source(session, "community.de", "second_de")
    await session.commit()
    assert removed["removed"] is True
    assert await session.get(Source, rows["second_de"].id) is None


async def test_reinstalling_a_removed_pack_reuses_stores_with_history(session, document):
    pack = _two_store_pack(document)
    rows = await _install(session, pack)
    kept_id = rows["example_de"].id
    session.add(ScrapeRun(source_id=kept_id, trigger="manual"))
    await session.commit()

    results = await service.remove_pack(session, "community.de")
    await session.commit()
    assert {r["id"]: r["removed"] for r in results} == {"example_de": False, "second_de": True}
    assert await session.get(InstalledPack, "community.de") is None

    again = await _install(session, pack)
    assert again["example_de"].id == kept_id


def test_pack_details_are_optional_and_validated(document):
    plain = SourcePack.model_validate(document).model_dump(mode="json")
    assert not {"maintainer", "homepage", "countries"} & plain.keys()
    detailed = SourcePack.model_validate(
        {**document, "maintainer": "Ana", "homepage": "https://example.org", "countries": ["DE"]}
    )
    assert detailed.model_dump(mode="json")["countries"] == ["DE"]
    with pytest.raises(ValidationError):
        SourcePack.model_validate({**document, "homepage": "http://example.org"})


@pytest.mark.parametrize(
    ("mutation", "expected"),
    [
        (lambda d: d["sources"][0].pop("country"), 'Store 1 ("Example DE"): "country" is missing.'),
        (
            lambda d: d["sources"][0].update(rate_limit_rps="fast"),
            'Store 1 ("Example DE"): "rate_limit_rps": Input should be a valid number',
        ),
        (
            lambda d: d["sources"][0].update(colour="red"),
            'Store 1 ("Example DE"): "colour" is not a known setting.',
        ),
    ],
)
def test_import_errors_name_the_store_and_field(document, mutation, expected):
    from pricewatch.packs.schema import describe_pack_error

    mutation(document)
    text = json.dumps(document)
    with pytest.raises(ValidationError) as caught:
        read_pack(text)
    problems = describe_pack_error(caught.value, text)
    assert problems[0].startswith(expected)


def test_import_errors_report_syntax_line():
    import yaml

    from pricewatch.packs.schema import describe_pack_error

    text = "sources: [\n  - a: b\n bad"
    with pytest.raises(yaml.YAMLError) as caught:
        read_pack(text)
    assert describe_pack_error(caught.value, text) == [
        "The file is not valid JSON or YAML (line 2)."
    ]


def test_preview_diagnostics_explain_an_empty_result(document):
    from tests.conftest import FIXTURES

    source = SourcePack.model_validate(document).sources[0]
    page = (FIXTURES / "olx_search.html").read_text()
    wrong = source.model_copy(
        update={"adapter": source.adapter.model_copy(update={"item": ".no-such-card"})}
    )
    adapter = PackAdapter("test", wrong)
    assert adapter.parse(page, source.base_url) == []
    assert adapter.diagnostics["cards_matched"] == 0

    adapter = PackAdapter("test", source)
    adapter.parse("<article><h2>Desk</h2><a href='/d'>Buy</a></article>", source.base_url)
    assert adapter.diagnostics["cards_matched"] == 1
    assert adapter.diagnostics["empty_fields"] == ["price"]


def test_parse_pack_condition_markers():
    assert (
        parse_pack_condition("https://pcflip.bg/product-category/used-hardware/gpu/")
        is Condition.USED
    )
    assert parse_pack_condition("Втора ръка") is Condition.USED
    assert parse_pack_condition("Употребяван") is Condition.USED
    assert parse_pack_condition("Refurbished Grade A") is Condition.REFURBISHED
    assert parse_pack_condition("Реновиран лаптоп") is Condition.REFURBISHED
    assert parse_pack_condition("Brand new") is Condition.NEW
    assert parse_pack_condition("Нов продукт") is Condition.NEW
    assert (
        parse_pack_condition("https://pcflip.bg/product-category/komponenti/gpu/")
        is Condition.UNKNOWN
    )
    assert parse_pack_condition("Unused open box") is Condition.UNKNOWN
    assert parse_pack_condition(None) is Condition.UNKNOWN


def test_pcflip_html_rules_parse_dual_currency_lazy_images_and_condition():
    source = SourceDefinition.model_validate(
        {
            "id": "pcflip",
            "name": "PCFlip",
            "country": "BG",
            "language": "bg",
            "currency": "EUR",
            "timezone": "Europe/Sofia",
            "kind": "marketplace",
            "listing_kind": None,
            "base_url": "https://pcflip.bg",
            "allowed_hosts": ["pcflip.bg", "www.pcflip.bg"],
            "decimal_separator": ",",
            "unavailable": ["изчерпан", "няма в наличност", "out of stock"],
            "adapter": {
                "type": "html",
                "search": {
                    "url": "https://pcflip.bg/page/{page}/?s={query}&post_type=product",
                    "max_pages": 3,
                    "page_start": 1,
                },
                "item": "section.product",
                "fields": {
                    "title": {"selector": "h3.product-name a"},
                    "url": {"selector": "h3.product-name a", "attr": "href"},
                    "price": {
                        "selector": (
                            ".price ins .woocommerce-Price-amount:not(.amount-bgn)"
                            " || .price > .woocommerce-Price-amount:not(.amount-bgn)"
                        )
                    },
                    "image": {"selector": ".thumbnail-wrapper img", "attr": "data-src||src"},
                    "availability": {"selector": ".out-of-stock || .stock || .loop-add-to-cart"},
                    "condition": {"selector": ".product-categories a", "attr": "href"},
                },
                "detail": {
                    "title": {"selector": "h1.product_title || h1.entry-title || h1"},
                    "price": {
                        "selector": (
                            ".summary .price ins .woocommerce-Price-amount:not(.amount-bgn)"
                            " || .summary .price > .woocommerce-Price-amount:not(.amount-bgn)"
                        )
                    },
                    "image": {
                        "selector": ".woocommerce-product-gallery__image img",
                        "attr": "data-src||src",
                    },
                    "availability": {"selector": ".summary .stock"},
                    "condition": {
                        "selector": "span.cat-links a || .breadcrumbs-container a",
                        "attr": "href",
                    },
                },
            },
        }
    )
    adapter = PackAdapter("pcflip", source)
    search_html = """
    <section class="product">
      <div class="thumbnail-wrapper">
        <img src="https://pcflip.bg/wp-content/themes/ecomall/images/prod_loading.gif"
             data-src="https://pcflip.bg/wp-content/uploads/rtx3090.webp">
      </div>
      <div class="product-categories">
        <a href="https://pcflip.bg/product-category/used-hardware/gpu/">Видео карта</a>
      </div>
      <h3 class="heading-title product-name">
        <a href="https://pcflip.bg/product/rtx-3090/">RTX 3090 24GB</a>
      </h3>
      <span class="price">
        <span class="woocommerce-Price-amount amount"><bdi>1400,00&nbsp;€</bdi></span>
        <span class="woocommerce-Price-amount amount woo-bg--currency amount-bgn"> / 2738,16&nbsp;лв.</span>
      </span>
      <div class="loop-add-to-cart">Добави в количката</div>
    </section>
    <section class="product">
      <div class="thumbnail-wrapper">
        <img data-src="https://pcflip.bg/wp-content/uploads/rtx5060.webp">
      </div>
      <div class="product-categories">
        <a href="https://pcflip.bg/product-category/komponenti/gpu/">Видео карти</a>
      </div>
      <h3 class="heading-title product-name">
        <a href="https://pcflip.bg/product/rtx-5060/">RTX 5060 8GB</a>
      </h3>
      <span class="price">
        <del><span class="woocommerce-Price-amount amount">700,00&nbsp;€</span></del>
        <ins><span class="woocommerce-Price-amount amount">650,27&nbsp;€</span></ins>
        <span class="woocommerce-Price-amount amount amount-bgn"> / 1271,82&nbsp;лв.</span>
      </span>
      <span class="out-of-stock">Изчерпан</span>
    </section>
    """
    items = adapter.parse(search_html, "https://pcflip.bg/page/1/?s=rtx&post_type=product")
    assert len(items) == 2
    assert not adapter.degraded
    assert adapter.diagnostics["empty_fields"] == []
    assert items[0].price == 1400.0
    assert items[0].currency == "EUR"
    assert items[0].condition is Condition.USED
    assert items[0].image_url == "https://pcflip.bg/wp-content/uploads/rtx3090.webp"
    assert items[0].in_stock is True
    assert items[1].price == 650.27
    assert items[1].currency == "EUR"
    assert items[1].condition is Condition.UNKNOWN
    assert items[1].in_stock is False

    detail_html = """
    <h1 class="product_title">RTX 3090 24GB</h1>
    <div class="summary">
      <p class="price">
        <span class="woocommerce-Price-amount amount">1400,00 €</span>
        <span class="woocommerce-Price-amount amount-bgn">/ 2738,16 лв.</span>
      </p>
      <div class="stock in-stock">В наличност</div>
    </div>
    <div class="woocommerce-product-gallery__image">
      <img data-src="https://pcflip.bg/wp-content/uploads/rtx3090.webp">
    </div>
    <span class="cat-links">
      <a href="https://pcflip.bg/product-category/used-hardware/gpu/">Видео карта</a>
    </span>
    """
    detail_items = adapter.parse(detail_html, "https://pcflip.bg/product/rtx-3090/", detail=True)
    assert len(detail_items) == 1
    assert detail_items[0].external_id == items[0].external_id
    assert detail_items[0].price == 1400.0
    assert detail_items[0].condition is Condition.USED
    assert adapter.diagnostics["empty_fields"] == []
