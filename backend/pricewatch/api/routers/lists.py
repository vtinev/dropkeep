"""Shopping lists: named lists of promotions, offers, products, listings or typed-in lines."""

from __future__ import annotations

from datetime import date
from typing import Annotated, Any, Literal

import sqlalchemy as sa
from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field, field_validator
from sqlalchemy.orm import selectinload

from pricewatch.api.deps import Auth, Session
from pricewatch.core.currency import format_money
from pricewatch.core.models import (
    Listing,
    Offer,
    Product,
    Promotion,
    ShoppingList,
    ShoppingListItem,
    Source,
    utcnow,
)
from pricewatch.promos import service
from pricewatch.promos.chains import chain_name

router = APIRouter(prefix="/shopping-lists", tags=["shopping lists"], dependencies=[Auth])

Kind = Literal["promotion", "offer", "product", "listing", "custom"]
MAX_LISTS = 100
MAX_ITEMS = 500


class ListCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)


class ListUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    position: int | None = None


class ItemCreate(BaseModel):
    kind: Kind = "custom"
    ref_id: int | None = None
    # Used for custom lines, and as a fallback when the referenced row is gone.
    title: str | None = Field(default=None, min_length=1, max_length=512)
    store: str | None = Field(default=None, max_length=128)
    price_eur: float | None = Field(default=None, ge=0)
    unit: str | None = Field(default=None, max_length=64)
    quantity: int = Field(default=1, ge=1, le=999)
    note: str | None = Field(default=None, max_length=512)
    # Custom lines only: a live search result that is not stored yet.
    url: str | None = Field(default=None, max_length=1024)
    image_url: str | None = Field(default=None, max_length=1024)

    @field_validator("url", "image_url")
    @classmethod
    def _http_only(cls, value: str | None) -> str | None:
        # Rendered as links and images; refuse javascript:, data: and the like.
        if value and not value.lower().startswith(("http://", "https://")):
            raise ValueError("must be an http(s) URL")
        return value or None


class ItemUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=512)
    quantity: int | None = Field(default=None, ge=1, le=999)
    checked: bool | None = None
    note: str | None = Field(default=None, max_length=512)
    price_eur: float | None = Field(default=None, ge=0)
    position: int | None = None


# --------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------
async def _get_list(session, list_id: int) -> ShoppingList:
    row = (
        await session.execute(
            sa.select(ShoppingList)
            .where(ShoppingList.id == list_id)
            .options(selectinload(ShoppingList.items))
        )
    ).scalar_one_or_none()
    if row is None:
        raise HTTPException(404, "Shopping list not found")
    return row


async def _snapshot(session, kind: str, ref_id: int) -> dict[str, Any] | None:
    """Copy the referenced row's display fields; None when it does not exist."""
    if kind == "promotion":
        promo = await session.get(Promotion, ref_id)
        if promo is None:
            return None
        return {
            "title": promo.title,
            "store": chain_name(promo.chain),
            "chain": promo.chain,
            "url": promo.url,
            "image_url": promo.image_url,
            "price_eur": promo.price_eur,
            "old_price_eur": promo.old_price_eur,
            "unit": promo.unit,
            "valid_to": promo.valid_to,
        }
    if kind == "offer":
        row = (
            await session.execute(
                sa.select(Offer, Source.name)
                .join(Source, Source.id == Offer.source_id)
                .where(Offer.id == ref_id)
            )
        ).first()
        if row is None:
            return None
        offer, source_name = row
        return {
            "title": offer.title,
            "store": source_name,
            "url": offer.url,
            "image_url": offer.image_url,
            "price_eur": offer.current_price_eur,
        }
    if kind == "listing":
        row = (
            await session.execute(
                sa.select(Listing, Source.name)
                .join(Source, Source.id == Listing.source_id)
                .where(Listing.id == ref_id)
            )
        ).first()
        if row is None:
            return None
        listing, source_name = row
        images = listing.images or []
        return {
            "title": listing.title,
            "store": source_name,
            "url": listing.url,
            "image_url": images[0] if images and isinstance(images[0], str) else None,
            "price_eur": listing.price_eur,
        }
    if kind == "product":
        product = await session.get(Product, ref_id)
        if product is None:
            return None
        best = (
            await session.execute(
                sa.select(Offer, Source.name)
                .join(Source, Source.id == Offer.source_id)
                .where(
                    Offer.product_id == ref_id,
                    Offer.is_active.is_(True),
                    Offer.current_price_eur.is_not(None),
                )
                .order_by(Offer.current_price_eur)
                .limit(1)
            )
        ).first()
        return {
            "title": product.title,
            "store": best[1] if best else None,
            "url": best[0].url if best else None,
            "image_url": product.image_url or (best[0].image_url if best else None),
            "price_eur": best[0].current_price_eur if best else None,
        }
    return None


async def _live(session, items: list[ShoppingListItem]) -> dict[tuple[str, int], dict[str, Any]]:
    """Current price and availability of referenced promotions and offers."""
    out: dict[tuple[str, int], dict[str, Any]] = {}
    today = service.today()
    promo_ids = [i.ref_id for i in items if i.kind == "promotion" and i.ref_id]
    if promo_ids:
        for promo in (
            await session.execute(sa.select(Promotion).where(Promotion.id.in_(promo_ids)))
        ).scalars():
            ended = not promo.is_active or (promo.valid_to is not None and promo.valid_to < today)
            out[("promotion", promo.id)] = {
                "current_price_eur": promo.price_eur,
                "available": not ended,
            }
    offer_ids = [i.ref_id for i in items if i.kind == "offer" and i.ref_id]
    if offer_ids:
        for offer in (
            await session.execute(sa.select(Offer).where(Offer.id.in_(offer_ids)))
        ).scalars():
            out[("offer", offer.id)] = {
                "current_price_eur": offer.current_price_eur,
                "available": offer.is_active and offer.in_stock,
            }
    return out


def _item_out(
    item: ShoppingListItem, live: dict[tuple[str, int], dict[str, Any]], today: date
) -> dict[str, Any]:
    state = live.get((item.kind, item.ref_id or 0))
    if item.kind == "promotion" and item.ref_id and state is None:
        available: bool | None = False  # the promotion row was purged
    elif state is not None:
        available = state["available"]
    else:
        available = None if item.valid_to is None else item.valid_to >= today
    price = item.price_eur
    return {
        "id": item.id,
        "list_id": item.list_id,
        "kind": item.kind,
        "ref_id": item.ref_id,
        "title": item.title,
        "store": item.store,
        "chain": item.chain,
        "url": item.url,
        "image_url": item.image_url,
        "price_eur": price,
        "old_price_eur": item.old_price_eur,
        "current_price_eur": state["current_price_eur"] if state else None,
        "unit": item.unit,
        "valid_to": item.valid_to,
        "available": available,
        "quantity": item.quantity,
        "checked": item.checked,
        "note": item.note,
        "position": item.position,
        "line_total_eur": round(price * item.quantity, 2) if price is not None else None,
        "created_at": item.created_at,
    }


def _summary(row: ShoppingList) -> dict[str, Any]:
    items = row.items
    open_items = [i for i in items if not i.checked]
    priced = [i.price_eur * i.quantity for i in open_items if i.price_eur is not None]
    return {
        "id": row.id,
        "name": row.name,
        "position": row.position,
        "item_count": len(items),
        "open_count": len(open_items),
        "total_eur": round(sum(priced), 2),
        "unpriced_count": sum(1 for i in open_items if i.price_eur is None),
        "updated_at": row.updated_at,
    }


async def _detail(session, row: ShoppingList) -> dict[str, Any]:
    live = await _live(session, row.items)
    today = service.today()
    return {**_summary(row), "items": [_item_out(i, live, today) for i in row.items]}


def _touch(row: ShoppingList) -> None:
    row.updated_at = utcnow()


# --------------------------------------------------------------------------
# lists
# --------------------------------------------------------------------------
@router.get("")
async def list_lists(session: Session) -> list[dict[str, Any]]:
    rows = (
        await session.execute(
            sa.select(ShoppingList)
            .options(selectinload(ShoppingList.items))
            .order_by(ShoppingList.position, ShoppingList.id)
        )
    ).scalars()
    return [_summary(r) for r in rows]


@router.post("", status_code=201)
async def create_list(session: Session, payload: ListCreate) -> dict[str, Any]:
    count = (
        await session.execute(sa.select(sa.func.count()).select_from(ShoppingList))
    ).scalar_one()
    if count >= MAX_LISTS:
        raise HTTPException(409, f"At most {MAX_LISTS} shopping lists")
    row = ShoppingList(name=payload.name.strip(), position=count)
    session.add(row)
    await session.commit()
    return await _detail(session, await _get_list(session, row.id))


@router.get("/index")
async def item_index(session: Session) -> list[dict[str, Any]]:
    """Which referenced things are on which list, for "already added" marks."""
    rows = await session.execute(
        sa.select(
            ShoppingListItem.kind,
            ShoppingListItem.ref_id,
            ShoppingListItem.url,
            ShoppingListItem.list_id,
            ShoppingListItem.id,
        ).where(
            sa.or_(
                ShoppingListItem.ref_id.is_not(None),
                sa.and_(ShoppingListItem.kind == "custom", ShoppingListItem.url.is_not(None)),
            )
        )
    )
    # Custom lines are matched by link (live search results have no id yet).
    return [
        {"kind": k, "ref_id": r, "url": u if r is None else None, "list_id": lst, "item_id": i}
        for k, r, u, lst, i in rows
    ]


@router.get("/{list_id}")
async def get_list(session: Session, list_id: int) -> dict[str, Any]:
    return await _detail(session, await _get_list(session, list_id))


@router.patch("/{list_id}")
async def update_list(session: Session, list_id: int, payload: ListUpdate) -> dict[str, Any]:
    row = await _get_list(session, list_id)
    if payload.name is not None:
        row.name = payload.name.strip()
    if payload.position is not None:
        row.position = payload.position
    _touch(row)
    await session.commit()
    return await _detail(session, row)


@router.delete("/{list_id}", status_code=204)
async def delete_list(session: Session, list_id: int) -> None:
    row = await _get_list(session, list_id)
    await session.delete(row)
    await session.commit()


@router.post("/{list_id}/clear-checked")
async def clear_checked(session: Session, list_id: int) -> dict[str, Any]:
    row = await _get_list(session, list_id)
    row.items = [item for item in row.items if not item.checked]
    _touch(row)
    await session.commit()
    return await _detail(session, await _get_list(session, list_id))


@router.post("/{list_id}/uncheck-all")
async def uncheck_all(session: Session, list_id: int) -> dict[str, Any]:
    row = await _get_list(session, list_id)
    for item in row.items:
        item.checked = False
    _touch(row)
    await session.commit()
    return await _detail(session, row)


# --------------------------------------------------------------------------
# items
# --------------------------------------------------------------------------
@router.post("/{list_id}/items", status_code=201)
async def add_item(session: Session, list_id: int, payload: ItemCreate) -> dict[str, Any]:
    """Add a line. Adding something already on the list raises its quantity instead."""
    row = await _get_list(session, list_id)
    if payload.kind != "custom" and payload.ref_id is None:
        raise HTTPException(422, f"ref_id is required for kind '{payload.kind}'")
    if payload.kind != "custom":
        existing = next(
            (i for i in row.items if i.kind == payload.kind and i.ref_id == payload.ref_id), None
        )
    elif payload.url:
        existing = next((i for i in row.items if i.kind == "custom" and i.url == payload.url), None)
    else:
        existing = None
    if existing is not None:
        existing.quantity = min(999, existing.quantity + payload.quantity)
        existing.checked = False
        _touch(row)
        await session.commit()
        live = await _live(session, [existing])
        return {"item": _item_out(existing, live, service.today()), "merged": True}
    if len(row.items) >= MAX_ITEMS:
        raise HTTPException(409, f"A list holds at most {MAX_ITEMS} items")

    values: dict[str, Any] = {}
    if payload.kind != "custom":
        snap = await _snapshot(session, payload.kind, payload.ref_id)  # type: ignore[arg-type]
        if snap is None and not payload.title:
            raise HTTPException(404, f"No {payload.kind} with id {payload.ref_id}")
        values = snap or {}
    elif not payload.title:
        raise HTTPException(422, "title is required for a custom item")
    # Explicit fields win for custom lines; for references they only fill gaps.
    if payload.kind == "custom":
        values.update(url=payload.url, image_url=payload.image_url)
    for key in ("title", "store", "price_eur", "unit"):
        given = getattr(payload, key)
        if given is not None and (payload.kind == "custom" or values.get(key) is None):
            values[key] = given.strip() if isinstance(given, str) else given

    item = ShoppingListItem(
        list_id=row.id,
        kind=payload.kind,
        ref_id=payload.ref_id if payload.kind != "custom" else None,
        quantity=payload.quantity,
        note=payload.note,
        position=max((i.position for i in row.items), default=-1) + 1,
        **values,
    )
    row.items.append(item)
    _touch(row)
    await session.commit()
    live = await _live(session, [item])
    return {"item": _item_out(item, live, service.today()), "merged": False}


async def _get_item(session, list_id: int, item_id: int) -> ShoppingListItem:
    item = await session.get(ShoppingListItem, item_id)
    if item is None or item.list_id != list_id:
        raise HTTPException(404, "Item not found")
    return item


@router.patch("/{list_id}/items/{item_id}")
async def update_item(
    session: Session, list_id: int, item_id: int, payload: ItemUpdate
) -> dict[str, Any]:
    item = await _get_item(session, list_id, item_id)
    for key, value in payload.model_dump(exclude_unset=True).items():
        if key == "title" and value is None:
            continue
        setattr(item, key, value.strip() if isinstance(value, str) else value)
    parent = await session.get(ShoppingList, list_id)
    if parent is not None:
        _touch(parent)
    await session.commit()
    live = await _live(session, [item])
    return _item_out(item, live, service.today())


@router.delete("/{list_id}/items/{item_id}", status_code=204)
async def delete_item(session: Session, list_id: int, item_id: int) -> None:
    item = await _get_item(session, list_id, item_id)
    # Through the parent, so its loaded collection does not keep a deleted row.
    parent = await _get_list(session, list_id)
    parent.items.remove(item)
    _touch(parent)
    await session.commit()


@router.get("/{list_id}/text", response_model=None)
async def list_as_text(
    session: Session, list_id: int, include_checked: Annotated[bool, Query()] = False
) -> dict[str, str]:
    """The list as plain text grouped by store, for sharing or printing."""
    row = await _get_list(session, list_id)
    groups: dict[str, list[ShoppingListItem]] = {}
    for item in row.items:
        if item.checked and not include_checked:
            continue
        groups.setdefault(item.store or "Other", []).append(item)
    lines = [row.name, ""]
    total = 0.0
    for store, items in sorted(groups.items(), key=lambda kv: (kv[0] == "Other", kv[0].lower())):
        lines.append(f"{store}:")
        for i in items:
            qty = f"{i.quantity} × " if i.quantity > 1 else ""
            unit = f" ({i.unit})" if i.unit else ""
            price = ""
            if i.price_eur is not None:
                total += i.price_eur * i.quantity
                price = f" - {format_money(i.price_eur * i.quantity)}"
            mark = "[x] " if i.checked else "[ ] "
            lines.append(f"  {mark}{qty}{i.title}{unit}{price}")
        lines.append("")
    if total:
        lines.append(f"Total: {format_money(total)}")
    return {"text": "\n".join(lines).rstrip() + "\n"}
