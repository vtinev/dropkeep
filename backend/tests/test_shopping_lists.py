from datetime import timedelta

import pytest
from fastapi import HTTPException
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from pricewatch.api.routers import lists as api
from pricewatch.core.models import Base, Offer, Product, Promotion, ShoppingListItem, Source
from pricewatch.promos import service


@pytest.fixture
async def session(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'lists.db'}")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    async with async_sessionmaker(engine, expire_on_commit=False)() as s:
        yield s
    await engine.dispose()


async def _seed(session):
    chain = Source(
        slug="promo_lidl", name="Lidl offers", kind="chain", base_url="https://lidl.bg", config={}
    )
    shop = Source(
        slug="shop", name="Shop BG", kind="retailer", base_url="https://shop.bg", config={}
    )
    session.add_all([chain, shop])
    await session.flush()
    today = service.today()
    promo = Promotion(
        source_id=chain.id,
        chain="lidl",
        external_id="1",
        title="Кафе Lavazza 1 кг",
        price_eur=12.99,
        old_price_eur=17.99,
        unit="1 кг",
        valid_to=today + timedelta(days=3),
        image_url="/brochure-images/1/a.jpg",
    )
    product = Product(title="Bosch drill")
    session.add_all([promo, product])
    await session.flush()
    offer = Offer(
        source_id=shop.id,
        product_id=product.id,
        external_id="o1",
        url="https://shop.bg/drill",
        title="Bosch drill GSR",
        current_price_eur=89.0,
    )
    session.add(offer)
    await session.commit()
    return promo, product, offer


async def test_add_snapshot_merge_and_totals(session):
    promo, product, offer = await _seed(session)
    weekly = await api.create_list(session, api.ListCreate(name=" Weekly "))
    assert weekly["name"] == "Weekly" and weekly["items"] == []

    added = await api.add_item(
        session, weekly["id"], api.ItemCreate(kind="promotion", ref_id=promo.id)
    )
    assert added["merged"] is False
    item = added["item"]
    assert (item["title"], item["store"], item["chain"], item["price_eur"]) == (
        "Кафе Lavazza 1 кг",
        "Lidl",
        "lidl",
        12.99,
    )
    assert item["available"] is True and item["image_url"] == "/brochure-images/1/a.jpg"

    again = await api.add_item(
        session, weekly["id"], api.ItemCreate(kind="promotion", ref_id=promo.id, quantity=2)
    )
    assert again["merged"] is True and again["item"]["quantity"] == 3

    prod = (
        await api.add_item(session, weekly["id"], api.ItemCreate(kind="product", ref_id=product.id))
    )["item"]
    assert (prod["store"], prod["price_eur"], prod["url"]) == (
        "Shop BG",
        89.0,
        "https://shop.bg/drill",
    )
    off = (
        await api.add_item(session, weekly["id"], api.ItemCreate(kind="offer", ref_id=offer.id))
    )["item"]
    assert off["current_price_eur"] == 89.0 and off["available"] is True
    custom = (
        await api.add_item(session, weekly["id"], api.ItemCreate(title="Хляб", price_eur=1.2))
    )["item"]
    assert custom["kind"] == "custom" and custom["ref_id"] is None

    detail = await api.get_list(session, weekly["id"])
    assert [i["title"] for i in detail["items"]] == [
        "Кафе Lavazza 1 кг",
        "Bosch drill",
        "Bosch drill GSR",
        "Хляб",
    ]
    assert detail["total_eur"] == round(12.99 * 3 + 89 + 89 + 1.2, 2)

    await api.update_item(session, weekly["id"], prod["id"], api.ItemUpdate(checked=True))
    summary = (await api.list_lists(session))[0]
    assert summary["open_count"] == 3 and summary["item_count"] == 4

    cleared = await api.clear_checked(session, weekly["id"])
    assert len(cleared["items"]) == 3
    assert await session.get(ShoppingListItem, prod["id"]) is None
    assert [i["id"] for i in cleared["items"]] == [item["id"], off["id"], custom["id"]]

    index = await api.item_index(session)
    assert {(r["kind"], r["ref_id"]) for r in index} == {
        ("promotion", promo.id),
        ("offer", offer.id),
    }

    text = (await api.list_as_text(session, weekly["id"]))["text"]
    assert (
        "Lidl:" in text and "3 × Кафе Lavazza 1 кг (1 кг) - 38.97\xa0€" in text and "Total:" in text
    )


async def test_expired_and_purged_promotions_are_unavailable(session):
    promo, _, _ = await _seed(session)
    lst = await api.create_list(session, api.ListCreate(name="L"))
    await api.add_item(session, lst["id"], api.ItemCreate(kind="promotion", ref_id=promo.id))
    promo.valid_to = service.today() - timedelta(days=1)
    await session.commit()
    assert (await api.get_list(session, lst["id"]))["items"][0]["available"] is False
    # The snapshot survives the promotion being purged.
    await session.delete(promo)
    await session.commit()
    item = (await api.get_list(session, lst["id"]))["items"][0]
    assert item["available"] is False and item["title"] == "Кафе Lavazza 1 кг"


async def test_validation_and_not_found(session):
    lst = await api.create_list(session, api.ListCreate(name="L"))
    with pytest.raises(HTTPException) as exc:
        await api.add_item(session, lst["id"], api.ItemCreate(kind="promotion"))
    assert exc.value.status_code == 422
    with pytest.raises(HTTPException) as exc:
        await api.add_item(session, lst["id"], api.ItemCreate(kind="custom"))
    assert exc.value.status_code == 422
    with pytest.raises(HTTPException) as exc:
        await api.add_item(session, lst["id"], api.ItemCreate(kind="offer", ref_id=999))
    assert exc.value.status_code == 404
    with pytest.raises(HTTPException) as exc:
        await api.get_list(session, 999)
    assert exc.value.status_code == 404
    other = await api.create_list(session, api.ListCreate(name="Other"))
    item = (await api.add_item(session, lst["id"], api.ItemCreate(title="Мляко")))["item"]
    with pytest.raises(HTTPException) as exc:
        await api.update_item(session, other["id"], item["id"], api.ItemUpdate(quantity=2))
    assert exc.value.status_code == 404


async def test_rename_uncheck_delete(session):
    lst = await api.create_list(session, api.ListCreate(name="L"))
    item = (await api.add_item(session, lst["id"], api.ItemCreate(title="Мляко")))["item"]
    await api.update_item(
        session, lst["id"], item["id"], api.ItemUpdate(checked=True, quantity=4, note="2%")
    )
    renamed = await api.update_list(session, lst["id"], api.ListUpdate(name="Saturday"))
    assert renamed["name"] == "Saturday" and renamed["items"][0]["quantity"] == 4
    assert (await api.uncheck_all(session, lst["id"]))["items"][0]["checked"] is False
    await api.delete_item(session, lst["id"], item["id"])
    assert (await api.get_list(session, lst["id"]))["items"] == []
    await api.delete_list(session, lst["id"])
    assert await api.list_lists(session) == []


async def test_product_detail_does_not_lazy_load_offers(tmp_path):
    """Regression: GET /products/{id} returned 500 (MissingGreenlet) for every product."""
    from pricewatch.api.routers.catalog import get_product

    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'detail.db'}")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as s:
        _, product, _ = await _seed(s)
        product_id = product.id
    async with factory() as s:  # a fresh session, as in a real request
        detail = await get_product(s, product_id)
    assert detail.title == "Bosch drill" and detail.best_price_eur == 89.0
    assert [o.title for o in detail.offers] == ["Bosch drill GSR"]
    await engine.dispose()


async def test_unstored_search_result_is_saved_by_link(session):
    lst = await api.create_list(session, api.ListCreate(name="L"))
    body = dict(
        kind="custom",
        title="ThinkPad T14",
        store="Fixture shop",
        price_eur=1000.0,
        url="https://shop.example/t14",
        image_url="https://shop.example/t14.jpg",
    )
    first = await api.add_item(session, lst["id"], api.ItemCreate(**body))
    assert first["merged"] is False and first["item"]["url"] == "https://shop.example/t14"
    again = await api.add_item(session, lst["id"], api.ItemCreate(**body))
    assert again["merged"] is True and again["item"]["quantity"] == 2
    index = await api.item_index(session)
    assert index == [
        {
            "kind": "custom",
            "ref_id": None,
            "url": "https://shop.example/t14",
            "list_id": lst["id"],
            "item_id": first["item"]["id"],
        }
    ]
    # Plain typed-in lines never merge and are not indexed.
    await api.add_item(session, lst["id"], api.ItemCreate(title="Хляб"))
    await api.add_item(session, lst["id"], api.ItemCreate(title="Хляб"))
    assert len((await api.get_list(session, lst["id"]))["items"]) == 3
    assert len(await api.item_index(session)) == 1


def test_links_must_be_http():
    from pydantic import ValidationError

    for bad in ("javascript:alert(1)", "data:text/html,x", "/relative"):
        with pytest.raises(ValidationError):
            api.ItemCreate(title="x", url=bad)
    assert api.ItemCreate(title="x", url="HTTPS://ok.example").url == "HTTPS://ok.example"
