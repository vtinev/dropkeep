"""Price analytics and market trends."""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Query

from pricewatch.analytics import queries
from pricewatch.api.deps import Auth, Session

router = APIRouter(prefix="/analytics", tags=["analytics"], dependencies=[Auth])


@router.get("/overview")
async def overview(session: Session) -> dict[str, Any]:
    return await queries.overview(session)


@router.get("/real-estate/trend")
async def real_estate_trend(
    session: Session,
    city: str | None = None,
    district: str | None = None,
    property_type: str | None = None,
    rooms: int | None = None,
    range: str = "1y",
    granularity: str = "month",
) -> dict[str, Any]:
    return await queries.real_estate_trend(
        session,
        city=city,
        district=district,
        property_type=property_type,
        rooms=rooms,
        range_key=range,
        granularity=granularity,
    )


@router.get("/real-estate/districts")
async def districts(session: Session, city: str | None = None) -> list[dict[str, Any]]:
    return await queries.district_summary(session, city)


@router.get("/deals")
async def deals(
    session: Session,
    hours: int = Query(24, ge=1, le=24 * 90),
    limit: int = Query(10, ge=1, le=100),
    scope: Literal["all", "interests"] = "all",
    min_discount: float = Query(15, ge=0, le=95),
) -> list[dict[str, Any]]:
    """`scope=interests` keeps deals that match a watch or a shopping list."""
    return await queries.best_deals(
        session, hours=hours, limit=limit, scope=scope, min_discount=min_discount
    )
