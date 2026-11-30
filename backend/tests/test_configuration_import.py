"""Pins configuration-import paths not covered by the reliability tests."""

import pytest
import sqlalchemy as sa
from fastapi import HTTPException

from pricewatch.api.routers.transfer import Configuration, import_configuration
from pricewatch.core.models import Offer, Product, Watch
from tests.test_reliability import database  # noqa: F401 - shared fixture


def _product_watch(offers, **product):
    return {
        "version": 1,
        "watches": [
            {
                "watch": {"type": "product", "name": "Laptop"},
                "source_slugs": ["test"],
                "product": {"title": "ThinkPad T14", "offers": offers, **product},
            }
        ],
    }


def _offer(external_id):
    return {
        "source_slug": "test",
        "external_id": external_id,
        "url": f"https://example.com/{external_id}",
        "title": "ThinkPad T14",
    }


async def _existing_offer(session, source, external_id, product=None):
    if product is None:
        product = Product(title="ThinkPad T14", normalized_title="thinkpad t14")
        session.add(product)
        await session.flush()
    session.add(
        Offer(
            source_id=source.id,
            product_id=product.id,
            external_id=external_id,
            url=f"https://example.com/{external_id}",
            title="ThinkPad T14",
        )
    )
    await session.commit()
    return product


async def test_import_links_watch_to_the_product_of_an_existing_offer(database):  # noqa: F811
    session, source, _ = database
    product = await _existing_offer(session, source, "t14")
    result = await import_configuration(
        session, Configuration.model_validate(_product_watch([_offer("t14")]))
    )
    assert result == {"created": 1, "skipped": 0}
    watch = await session.scalar(sa.select(Watch))
    assert watch.product_id == product.id
    assert await session.scalar(sa.select(sa.func.count(Product.id))) == 1


async def test_import_refuses_offers_spanning_several_products(database):  # noqa: F811
    session, source, _ = database
    await _existing_offer(session, source, "a")
    await _existing_offer(session, source, "b")
    data = _product_watch([_offer("a"), _offer("b")])
    with pytest.raises(HTTPException) as caught:
        await import_configuration(session, Configuration.model_validate(data))
    assert caught.value.status_code == 409
    assert (
        caught.value.detail
        == "Imported product spans multiple existing products; review its offers first"
    )


async def test_import_matches_a_product_by_portable_identity(database):  # noqa: F811
    session, _, _ = database
    product = Product(
        title="ThinkPad T14",
        normalized_title="thinkpad t14",
        attrs={"portable_identities": ["abc"]},
    )
    session.add(product)
    await session.commit()
    await import_configuration(
        session, Configuration.model_validate(_product_watch([], identity="abc"))
    )
    assert (await session.scalar(sa.select(Watch))).product_id == product.id


@pytest.mark.parametrize(
    ("watch", "message"),
    [
        (
            {"watch": {"type": "search", "query": "x"}, "product": {"title": "T"}},
            "Only product watches may include a portable product",
        ),
        (
            {"watch": {"type": "product", "name": "Laptop"}},
            "Product watches require a portable product",
        ),
    ],
)
async def test_import_validation_messages(database, watch, message):  # noqa: F811
    session, _, _ = database
    with pytest.raises(HTTPException) as caught:
        await import_configuration(
            session, Configuration.model_validate({"version": 1, "watches": [watch]})
        )
    assert (caught.value.status_code, caught.value.detail) == (422, message)
    assert await session.scalar(sa.select(sa.func.count(Watch.id))) == 0
