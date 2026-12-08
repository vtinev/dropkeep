"""Tests for the Dropkeep MCP server against a fake API (no network).

Run from the repo root:
    cd mcp && uv run --no-project --with "mcp>=1.9,<2" --with httpx --with pytest python -P -m pytest -p no:cacheprovider --rootdir=. .
"""

from __future__ import annotations

import asyncio
import importlib.util
import json
import os
from pathlib import Path

import httpx
import pytest

os.environ.setdefault("DROPKEEP_API_TOKEN", "test-token")
_spec = importlib.util.spec_from_file_location("dropkeep_mcp", Path(__file__).with_name("dropkeep_mcp.py"))
pw = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(pw)

PROMO = {
    "id": 1, "chain": "burlex", "chain_name": "Burlex", "title": "SOMAT таблетки",
    "brand": "SOMAT", "url": "https://burlex.bg", "image_url": "/brochure-images/139/abc.jpg",
    "price_eur": 9.99, "old_price_eur": 14.5, "discount_pct": 31.1, "unit": "50 бр.",
    "category": "household", "loyalty": None, "valid_from": "2026-10-23",
    "valid_to": "2026-10-29", "first_seen_at": "2026-10-23T05:00:00", "insight": None,
}
CHEAP = {**PROMO, "id": 2, "title": "Кафе", "price_eur": 2.5, "image_url": "https://cdn.example/x.jpg"}


class FakeApi:
    def __init__(self, routes):
        self.routes = routes
        self.calls: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(request)
        key = (request.method, request.url.path.removeprefix("/api/v1"))
        if key not in self.routes:
            return httpx.Response(404, json={"detail": "Not Found"})
        status, body = self.routes[key]
        return httpx.Response(status) if body is None else httpx.Response(status, json=body)

    def last(self, method: str, path: str) -> httpx.Request:
        return [r for r in self.calls if r.method == method and r.url.path.endswith(path)][-1]


@pytest.fixture
def api(monkeypatch):
    def install(routes):
        fake = FakeApi(routes)

        def client(timeout=30.0):
            return httpx.AsyncClient(
                base_url="http://pw/api/v1", transport=httpx.MockTransport(fake),
                headers={"Authorization": "Bearer test-token"},
            )

        monkeypatch.setattr(pw, "_client", client)
        return fake

    return install


def run(coro):
    return asyncio.run(coro)


def test_tools_registered_with_annotations():
    tools = {t.name: t for t in run(pw.mcp.list_tools())}
    for name in ("search_promotions", "promotion_facets", "list_brochures", "preview_promotion_watch",
                 "create_promotion_watch", "update_watch", "mute_watch", "delete_watch", "test_watch"):
        assert name in tools
    assert tools["search_promotions"].annotations.readOnlyHint is True
    assert tools["preview_promotion_watch"].annotations.readOnlyHint is True
    assert tools["delete_watch"].annotations.destructiveHint is True
    assert tools["create_promotion_watch"].annotations.readOnlyHint is False


def test_search_promotions_params_and_relative_images(api, monkeypatch):
    fake = api({("GET", "/promotions"): (200, {"total": 2, "items": [PROMO, CHEAP]})})
    out = json.loads(run(pw.search_promotions(q="кафе", chains=["lidl", "burlex"], limit=5)))
    params = fake.last("GET", "/promotions").url.params
    assert params["q"] == "кафе" and params["chains"] == "lidl,burlex" and params["limit"] == "5"
    assert out["total"] == 2
    # Relative brochure image without a public URL is dropped; absolute kept.
    assert "image_url" not in out["items"][0]
    assert out["items"][1]["image_url"] == "https://cdn.example/x.jpg"

    monkeypatch.setattr(pw, "PUBLIC_URL", "https://pw.example")
    out = json.loads(run(pw.search_promotions(q="кафе")))
    assert out["items"][0]["image_url"] == "https://pw.example/brochure-images/139/abc.jpg"


def test_search_promotions_max_price_overfetches_and_filters(api):
    fake = api({("GET", "/promotions"): (200, {"total": 2, "items": [PROMO, CHEAP]})})
    out = json.loads(run(pw.search_promotions(max_price_eur=5, limit=10)))
    assert fake.last("GET", "/promotions").url.params["limit"] == "40"
    assert [i["id"] for i in out["items"]] == [2]


def test_search_stored_includes_promotions(api):
    fake = api({
        ("GET", "/search/stored"): (200, []),
        ("GET", "/promotions"): (200, {"total": 135, "items": [CHEAP]}),
    })
    out = json.loads(run(pw.search_stored(q="кафе")))
    assert out["promotions"]["total"] == 135
    assert out["promotions"]["items"][0]["title"] == "Кафе"
    assert "search_promotions" in out["promotions"]["more"]
    # kind narrows to offers/listings only: no promotions call.
    fake.calls.clear()
    out = json.loads(run(pw.search_stored(q="кафе", kind="offer")))
    assert "promotions" not in out
    assert all(not r.url.path.endswith("/promotions") for r in fake.calls)


def test_list_sources_trimmed_unless_details(api):
    source = {"id": 3, "slug": "lidl", "name": "Lidl", "kind": "retailer", "enabled": True,
              "country": "BG", "last_status": "ok", "rate_limit_rps": 0.2, "schedule_minutes": 180}
    api({("GET", "/sources"): (200, [source])})
    short = json.loads(run(pw.list_sources()))
    assert short == [{"id": 3, "slug": "lidl", "name": "Lidl", "kind": "retailer", "country": "BG",
                      "enabled": True, "last_status": "ok"}]
    assert json.loads(run(pw.list_sources(details=True)))[0]["schedule_minutes"] == 180


def test_create_promotion_watch_body(api):
    fake = api({("POST", "/watches"): (201, {"id": 7, "type": "promotion"})})
    run(pw.create_promotion_watch(keywords=["кафе"], chains=["lidl"], min_discount=20,
                                  schedule="weekly", times=["09:00"], days=[0, 3]))
    body = json.loads(fake.last("POST", "/watches").content)
    assert body["type"] == "promotion"
    assert body["criteria"]["keywords"] == ["кафе"]
    assert body["criteria"]["chains"] == ["lidl"]
    assert body["criteria"]["schedule"] == {"mode": "weekly", "times": ["09:00"], "days": [0, 3]}
    assert body["check_interval_minutes"] == 360
    assert "name" not in body


def test_preview_promotion_watch(api):
    fake = api({("POST", "/promotion-watches/preview"): (200, {"total": 4, "items": [PROMO]})})
    out = json.loads(run(pw.preview_promotion_watch(keywords=["somat"])))
    assert out["total"] == 4
    assert json.loads(fake.last("POST", "/promotion-watches/preview").content)["keywords"] == ["somat"]


def test_update_watch_merges_criteria(api):
    fake = api({
        ("GET", "/watches/5"): (200, {"id": 5, "criteria": {"keywords": ["a"], "chains": ["lidl"]}}),
        ("PATCH", "/watches/5"): (200, {"id": 5}),
    })
    run(pw.update_watch(5, criteria={"keywords": ["b"]}, enabled=False))
    body = json.loads(fake.last("PATCH", "/watches/5").content)
    assert body == {"enabled": False, "criteria": {"keywords": ["b"], "chains": ["lidl"]}}
    with pytest.raises(pw.DropkeepError):
        run(pw.update_watch(5))


def test_mute_and_delete(api):
    fake = api({
        ("POST", "/watches/5/mute"): (200, {"muted_until": None}),
        ("DELETE", "/watches/5"): (204, None),
    })
    run(pw.mute_watch(5, hours=0))
    assert fake.last("POST", "/watches/5/mute").url.params["hours"] == "0"
    assert run(pw.delete_watch(5)) == "Deleted watch 5"


def test_api_errors_surface_detail(api):
    api({})
    with pytest.raises(pw.DropkeepError, match="404: Not Found"):
        run(pw.get_product(99))


def test_list_brochures_drops_cover(api):
    api({("GET", "/brochures"): (200, [{"id": 139, "chain": "burlex", "cover_url": "x", "pdf_url": "p.pdf"}])})
    out = json.loads(run(pw.list_brochures(chains=["burlex"])))
    assert out == [{"id": 139, "chain": "burlex", "pdf_url": "p.pdf"}]


LIST = {"id": 4, "name": "Weekly", "position": 0, "item_count": 1, "open_count": 1, "total_eur": 2.5,
        "unpriced_count": 0, "updated_at": "2026-10-26T08:00:00",
        "items": [{"id": 9, "list_id": 4, "kind": "promotion", "ref_id": 2, "title": "Кафе", "store": "Lidl",
                   "image_url": "/brochure-images/1/a.jpg", "price_eur": 2.5, "quantity": 1, "checked": False,
                   "position": 0, "created_at": "x"}]}
ADDED = {"item": LIST["items"][0], "merged": False}


def test_add_to_only_list_by_default(api):
    fake = api({
        ("GET", "/shopping-lists"): (200, [LIST]),
        ("POST", "/shopping-lists/4/items"): (201, ADDED),
    })
    out = json.loads(run(pw.add_to_shopping_list(kind="promotion", ref_id=2)))
    assert out["list"] == {"id": 4, "name": "Weekly", "created": False}
    assert json.loads(fake.last("POST", "/shopping-lists/4/items").content) == {"kind": "promotion", "ref_id": 2, "quantity": 1}
    assert "image_url" not in out["item"] and "position" not in out["item"]


def test_add_creates_named_list_and_matches_names_case_insensitively(api):
    fake = api({
        ("GET", "/shopping-lists"): (200, [LIST]),
        ("POST", "/shopping-lists"): (201, {**LIST, "id": 5, "name": "Party", "items": []}),
        ("POST", "/shopping-lists/5/items"): (201, ADDED),
        ("POST", "/shopping-lists/4/items"): (201, {**ADDED, "merged": True}),
    })
    out = json.loads(run(pw.add_to_shopping_list(title="Чипс", list_name="Party")))
    assert out["list"]["created"] is True
    assert json.loads(fake.last("POST", "/shopping-lists").content) == {"name": "Party"}
    out = json.loads(run(pw.add_to_shopping_list(kind="promotion", ref_id=2, list_name=" weekly ")))
    assert out["list"]["id"] == 4 and out["merged_with_existing"] is True


def test_list_choice_errors(api):
    api({("GET", "/shopping-lists"): (200, [LIST, {**LIST, "id": 5, "name": "Party"}])})
    with pytest.raises(pw.DropkeepError, match="Several shopping lists"):
        run(pw.add_to_shopping_list(title="x"))
    with pytest.raises(pw.DropkeepError, match="No shopping list named 'Nope'"):
        run(pw.get_shopping_list(list_name="Nope"))


def test_add_with_no_lists_creates_default(api):
    fake = api({
        ("GET", "/shopping-lists"): (200, []),
        ("POST", "/shopping-lists"): (201, {**LIST, "id": 7, "name": "Shopping list", "items": []}),
        ("POST", "/shopping-lists/7/items"): (201, ADDED),
    })
    out = json.loads(run(pw.add_to_shopping_list(title="Мляко", quantity=2000)))
    assert out["list"] == {"id": 7, "name": "Shopping list", "created": True}
    assert json.loads(fake.last("POST", "/shopping-lists/7/items").content)["quantity"] == 999


def test_get_list_text_and_item_edits(api):
    fake = api({
        ("GET", "/shopping-lists/4"): (200, LIST),
        ("GET", "/shopping-lists/4/text"): (200, {"text": "Weekly\n\nLidl:\n  [ ] Кафе - 2.50 €\n"}),
        ("PATCH", "/shopping-lists/4/items/9"): (200, {**LIST["items"][0], "checked": True}),
        ("DELETE", "/shopping-lists/4/items/9"): (204, None),
        ("DELETE", "/shopping-lists/4"): (204, None),
    })
    assert run(pw.get_shopping_list(list_id=4, as_text=True)).startswith("Weekly")
    detail = json.loads(run(pw.get_shopping_list(list_id=4)))
    assert detail["items"][0]["title"] == "Кафе" and "image_url" not in detail["items"][0]
    assert json.loads(run(pw.update_shopping_item(4, 9, checked=True)))["checked"] is True
    assert json.loads(fake.last("PATCH", "/shopping-lists/4/items/9").content) == {"checked": True}
    with pytest.raises(pw.DropkeepError):
        run(pw.update_shopping_item(4, 9))
    assert run(pw.remove_from_shopping_list(4, 9)) == "Removed item 9 from list 4"
    assert run(pw.delete_shopping_list(4)) == "Deleted shopping list 4"


def test_shopping_tool_annotations():
    tools = {t.name: t for t in run(pw.mcp.list_tools())}
    assert tools["get_shopping_list"].annotations.readOnlyHint is True
    assert tools["add_to_shopping_list"].annotations.readOnlyHint is False
    for name in ("remove_from_shopping_list", "clear_bought_items", "delete_shopping_list"):
        assert tools[name].annotations.destructiveHint is True


SOURCES = [
    {"id": 7, "slug": "pack_abc", "name": "Keyed shop", "kind": "retailer", "country": "BG",
     "enabled": True, "last_status": None, "config": {"pack_id": "local.stores", "definition_id": "keyed_shop"}},
    {"id": 8, "slug": "ebay", "name": "eBay", "kind": "marketplace", "country": "US",
     "enabled": True, "last_status": "ok", "config": {"pack_id": "dropkeep.international", "definition_id": "ebay"}},
]
DEFINITION = {"id": "keyed_shop", "name": "Keyed shop", "country": "BG", "base_url": "https://shop.example",
              "adapter": {"type": "json", "search": {"url": "https://shop.example/s?q={query}"},
                          "fields": {"title": "/n", "url": "/u"}}}
SETTINGS = {"source_id": 7, "group": "pack_abc", "shared_with": [], "needs_setup": [],
            "fields": [{"id": "api_key", "label": "API key", "type": "secret", "set": True}]}


def test_source_tools_registered_without_a_delete():
    tools = {t.name: t for t in run(pw.mcp.list_tools())}
    for name in ("get_source", "source_definition_schema", "test_source", "create_source", "update_source", "run_source"):
        assert name in tools
    assert tools["get_source"].annotations.readOnlyHint is True
    assert tools["test_source"].annotations.readOnlyHint is True
    assert tools["create_source"].annotations.readOnlyHint is False
    assert tools["update_source"].annotations.destructiveHint is False
    assert not any("delete" in name and "source" in name for name in tools)


def test_get_source_by_name_shows_rules_and_settings(api):
    api({
        ("GET", "/sources"): (200, SOURCES),
        ("GET", "/sources/7/settings"): (200, SETTINGS),
        ("GET", "/source-packs"): (200, [{"document": {"id": "local.stores", "sources": [DEFINITION]}}]),
    })
    out = json.loads(run(pw.get_source("keyed shop")))
    assert out["id"] == 7 and out["editable_rules"] is True
    assert out["definition"]["id"] == "keyed_shop"
    assert out["settings"][0] == {"id": "api_key", "label": "API key", "type": "secret", "set": True}


def test_create_source_posts_definition_and_values(api):
    fake = api({("POST", "/source-packs/local/sources"): (200, {"source_id": 9, "slug": "pack_x", "needs_setup": []})})
    out = json.loads(run(pw.create_source(DEFINITION, values={"api_key": "k"}, enabled=False)))
    body = json.loads(fake.last("POST", "/source-packs/local/sources").content)
    assert body == {"source": DEFINITION, "values": {"api_key": "k"}, "activate": False}
    assert out["source_id"] == 9


def test_update_source_sets_settings_and_switches(api):
    fake = api({
        ("GET", "/sources"): (200, SOURCES),
        ("PUT", "/sources/8/settings"): (200, {**SETTINGS, "needs_setup": []}),
        ("PATCH", "/sources/8"): (200, {**SOURCES[1], "enabled": False, "schedule_minutes": 240}),
    })
    out = json.loads(run(pw.update_source("ebay", enabled=False, schedule_minutes=240, settings={"client_secret": "s"})))
    assert json.loads(fake.last("PUT", "/sources/8/settings").content) == {"values": {"client_secret": "s"}}
    assert json.loads(fake.last("PATCH", "/sources/8").content) == {"enabled": False, "schedule_minutes": 240}
    assert out["enabled"] is False and out["settings"] == ["client_secret"]
    assert "s" not in out.get("needs_setup", [])


def test_update_source_refuses_rules_outside_my_stores_and_empty_calls(api):
    api({("GET", "/sources"): (200, SOURCES)})
    with pytest.raises(pw.DropkeepError, match="Only sources in My stores"):
        run(pw.update_source("ebay", definition={"id": "ebay"}))
    with pytest.raises(pw.DropkeepError, match="Nothing to change"):
        run(pw.update_source("7"))
    with pytest.raises(pw.DropkeepError, match="No source matches"):
        run(pw.update_source("nope", enabled=True))
