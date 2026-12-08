"""Settings a source declares it needs: schema, storage, pack placeholders and the API."""

from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from dropkeep.adapters.base import get_adapter, load_adapters
from dropkeep.core import source_settings
from dropkeep.core.models import Base, Setting
from dropkeep.core.schemas import Filters
from dropkeep.packs.adapter import PackAdapter
from dropkeep.packs.schema import SourceDefinition


def definition(**overrides) -> SourceDefinition:
    data = {
        "id": "keyed_shop",
        "name": "Keyed shop",
        "country": "BG",
        "base_url": "https://api.shop.example",
        "settings": [
            {"id": "api_key", "label": "API key", "type": "secret", "required": True},
            {
                "id": "region",
                "label": "Region",
                "type": "choice",
                "options": ["eu", "us"],
                "default": "eu",
            },
        ],
        "adapter": {
            "type": "json",
            "search": {
                "url": "https://api.shop.example/{settings.region}/search?q={query}",
                "headers": {"Authorization": "Bearer {settings.api_key}"},
            },
            "items": "/items",
            "fields": {"title": "/name", "url": "/link", "price": "/price"},
        },
    }
    data.update(overrides)
    return SourceDefinition.model_validate(data)


@pytest.fixture(autouse=True)
def fresh_values(monkeypatch):
    monkeypatch.setattr(source_settings, "_values", {})


@pytest.fixture
async def session(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'source-settings.db'}")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    async with async_sessionmaker(engine, expire_on_commit=False)() as s:
        yield s
    await engine.dispose()


# -- schema --------------------------------------------------------------------


def test_rules_may_only_use_declared_settings():
    with pytest.raises(ValidationError, match="Undeclared settings used in the rules: token"):
        definition(
            settings=[],
            adapter={
                "type": "json",
                "search": {"url": "https://api.shop.example/s?q={query}&t={settings.token}"},
                "fields": {"title": "/n", "url": "/u"},
            },
        )


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"headers": {"Host": "evil.example"}}, "The Host header cannot be set"),
        ({"headers": {"X Bad": "1"}}, "Invalid header name"),
        ({"url": "https://api.shop.example/s?q={query!r}"}, "format specs"),
        ({"url": "https://api.shop.example/s?q={other}"}, "placeholders"),
    ],
)
def test_unsafe_rules_are_rejected(change, message):
    adapter = definition().adapter.model_dump()
    adapter["search"].update(change)
    with pytest.raises(ValidationError, match=message):
        definition(adapter=adapter)


def test_secrets_cannot_ship_a_default_and_builtins_declare_their_own():
    with pytest.raises(ValidationError, match="cannot ship a default"):
        definition(settings=[{"id": "api_key", "label": "Key", "type": "secret", "default": "x"}])
    with pytest.raises(ValidationError, match="Built-in adapters declare their own settings"):
        definition(adapter={"type": "builtin", "name": "ebay"})


# -- pack adapter --------------------------------------------------------------


async def test_pack_requests_carry_setting_values(monkeypatch):
    calls = []

    async def fake_fetch(url, hosts, rps, record=None, headers=None):
        calls.append((url, headers))
        return '{"items": [{"name": "Kettle", "link": "https://api.shop.example/p/1", "price": 9}]}'

    monkeypatch.setattr("dropkeep.packs.adapter.fetch_public", fake_fetch)
    adapter = PackAdapter("pack_keyed", definition())
    assert adapter.missing_settings() == ["API key"]
    source_settings._values["pack_keyed"] = {"api_key": "s3cret&x", "region": "us"}
    assert adapter.missing_settings() == []
    items = [item async for item in adapter.search("tea pot", Filters(limit=5, max_pages=1))]
    assert [item.title for item in items] == ["Kettle"]
    url, headers = calls[0]
    assert url == "https://api.shop.example/us/search?q=tea+pot"
    assert headers == {"Authorization": "Bearer s3cret&x"}


async def test_test_values_override_and_empty_headers_are_dropped(monkeypatch):
    seen = {}

    async def fake_fetch(url, hosts, rps, record=None, headers=None):
        seen.update(headers or {})
        return '{"items": []}'

    monkeypatch.setattr("dropkeep.packs.adapter.fetch_public", fake_fetch)
    optional = definition(
        settings=[{"id": "api_key", "label": "API key", "type": "secret"}],
        adapter={
            "type": "json",
            "search": {
                "url": "https://api.shop.example/search?q={query}",
                "headers": {"X-Key": "{settings.api_key}"},
            },
            "items": "/items",
            "fields": {"title": "/name", "url": "/link"},
        },
    )
    _ = [i async for i in PackAdapter("p", optional).search("x", Filters(limit=1, max_pages=1))]
    assert "X-Key" not in seen
    adapter = PackAdapter("p", optional, {"api_key": "typed"})
    _ = [i async for i in adapter.search("x", Filters(limit=1, max_pages=1))]
    assert seen["X-Key"] == "typed"


# -- storage -------------------------------------------------------------------


def test_validation_explains_bad_values():
    fields = definition().settings
    with pytest.raises(ValueError, match="Unknown settings: nope"):
        source_settings.validate(fields, {"nope": "1"})
    with pytest.raises(ValueError, match="Region must be one of: eu, us"):
        source_settings.validate(fields, {"region": "asia"})
    assert source_settings.validate(fields, {"api_key": "  k  ", "region": None}) == {
        "api_key": "k",
        "region": "",
    }


def test_env_values_stay_a_fallback(monkeypatch):
    from dropkeep.config import settings

    load_adapters()
    ebay = get_adapter("ebay")
    monkeypatch.setattr(settings, "ebay_client_id", "from-env")
    assert ebay.setting("client_id") == "from-env"
    source_settings._values["ebay"] = {"client_id": "from-source"}
    assert ebay.setting("client_id") == "from-source"


async def test_values_saved_globally_move_onto_their_source(session):
    session.add(Setting(key="facebook_cookie", value={"value": "c_user=1; xs=2"}))
    await session.commit()
    await source_settings.adopt_global_settings(session)
    await session.commit()
    assert await session.get(Setting, "facebook_cookie") is None
    assert source_settings._values["facebook"]["cookie"] == "c_user=1; xs=2"
    source_settings._values.clear()
    await source_settings.load(session)
    assert source_settings._values["facebook"]["cookie"] == "c_user=1; xs=2"


# -- API -----------------------------------------------------------------------


async def test_both_facebook_sources_share_one_write_only_cookie(session, monkeypatch):
    from dropkeep.api.routers import sources
    from dropkeep.config import settings
    from dropkeep.core.models import Source

    monkeypatch.setattr(settings, "facebook_cookie", "")
    load_adapters()
    rows = [
        Source(
            slug=slug, name=slug, kind="marketplace", base_url="https://www.facebook.com", config={}
        )
        for slug in ("facebook_marketplace", "facebook_real_estate")
    ]
    session.add_all(rows)
    await session.commit()

    before = await sources.read_source_settings(session, rows[0].id)
    assert before["needs_setup"] == ["Facebook cookie"]
    assert before["shared_with"] == ["Facebook Marketplace Property"]
    cookie = next(f for f in before["fields"] if f["id"] == "cookie")
    assert cookie["set"] is False and "value" not in cookie

    saved = await sources.update_source_settings(
        session, rows[0].id, sources.SourceSettingsUpdate(values={"cookie": "c_user=1; xs=2"})
    )
    assert saved["needs_setup"] == []
    assert "xs=2" not in str(saved)
    other = await sources.read_source_settings(session, rows[1].id)
    assert next(f for f in other["fields"] if f["id"] == "cookie")["set"] is True

    with pytest.raises(HTTPException) as caught:
        await sources.update_source_settings(
            session, rows[0].id, sources.SourceSettingsUpdate(values={"password": "x"})
        )
    assert caught.value.status_code == 422


async def test_unconfigured_sources_explain_instead_of_running(monkeypatch):
    from dropkeep.config import settings
    from dropkeep.tasks import runner

    monkeypatch.setattr(settings, "facebook_cookie", "")
    load_adapters()
    items, error = await runner._collect(
        get_adapter("facebook_marketplace"), "bike", Filters(), use_search=True
    )
    assert items == []
    assert error.startswith("Needs setup: add Facebook cookie")


async def test_agents_add_one_source_with_its_values(session, monkeypatch):
    from dropkeep.api.routers import packs, sources
    from dropkeep.core.models import InstalledPack

    load_adapters()
    monkeypatch.setattr(packs, "refresh", lambda s: _noop())
    out = await packs.save_local_source(
        session,
        packs.LocalSourceRequest(source=definition(), values={"api_key": "k1", "region": "us"}),
    )
    assert out["needs_setup"] == [] and out["enabled"] is True
    assert source_settings._values[out["slug"]] == {"api_key": "k1", "region": "us"}
    pack = await session.get(InstalledPack, "local.stores")
    assert "k1" not in str(pack.document)

    renamed = definition(name="Keyed shop 2")
    again = await packs.save_local_source(session, packs.LocalSourceRequest(source=renamed))
    assert again["slug"] == out["slug"]
    await session.refresh(pack)
    assert [s["name"] for s in pack.document["sources"]] == ["Keyed shop 2"]

    state = sources._settings_out(
        SimpleNamespace(id=out["source_id"], slug=out["slug"]), PackAdapter(out["slug"], renamed)
    )
    assert next(f for f in state["fields"] if f["id"] == "api_key") == {
        **renamed.settings[0].model_dump(),
        "set": True,
    }


async def _noop():
    return None
