"""Installation preferences are independent of each merchant's market."""

import asyncio
from zoneinfo import ZoneInfo

import sqlalchemy as sa
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field, field_validator

from pricewatch.api.deps import Auth, Session
from pricewatch.config import settings
from pricewatch.core import currency
from pricewatch.core.models import Source
from pricewatch.notify.telegram import get_setting, set_setting, sync_display_currency

router = APIRouter(prefix="/regional", tags=["settings"], dependencies=[Auth])


class Preferences(BaseModel):
    locale: str = Field(default="en-GB", pattern=r"^[a-z]{2,3}(-[A-Za-z0-9]{2,8})*$")
    timezone: str = "UTC"
    currency: str = Field(default="EUR", pattern=r"^[A-Z]{3}$")

    @field_validator("timezone")
    @classmethod
    def valid_zone(cls, value):
        try:
            ZoneInfo(value)
        except (ValueError, KeyError) as exc:
            raise ValueError("Unknown IANA timezone") from exc
        return value


@router.get("")
async def preferences(session: Session):
    base = currency.BASE_CURRENCY
    code = await get_setting(session, "display_currency", base)
    rates = await asyncio.to_thread(currency.get_rates)
    rate = 1 if code == base else rates.get(code)
    configured = await get_setting(session, "locale") is not None
    return {
        # Saved preferences mark the first getting-started step as done.
        "configured": configured,
        # An installation that already has preferences or stores never sees
        # the first-run wizard, whether or not it was set up through it.
        "setup_complete": bool(await get_setting(session, "setup_complete"))
        or configured
        or (await session.scalar(sa.select(sa.func.count()).select_from(Source))) > 0,
        "currencies": sorted({base, *rates}),
        "locale": await get_setting(session, "locale", settings.locale),
        "timezone": await get_setting(session, "timezone", settings.timezone),
        "currency": code,
        "rate": float(rate) if rate is not None else None,
        "rate_note": (
            f"Prices from stores that charge in another currency are converted to {code} "
            "with the latest European Central Bank reference rate."
        ),
    }


@router.put("")
async def update(session: Session, payload: Preferences):
    if (
        payload.currency != currency.BASE_CURRENCY
        and payload.currency not in await asyncio.to_thread(currency.get_rates)
    ):
        raise HTTPException(422, "No exchange rate available for this currency")
    for key, value in {
        "locale": payload.locale,
        "timezone": payload.timezone,
        "display_currency": payload.currency,
    }.items():
        await set_setting(session, key, value)
    await session.commit()
    settings.locale, settings.timezone = payload.locale, payload.timezone
    await sync_display_currency(session)
    from pricewatch.tasks.scheduler import (
        reschedule_runtime_jobs,
        scheduler,
        sync_watch_jobs_if_running,
    )

    if scheduler.running:
        reschedule_runtime_jobs()
    # Promotion alerts fire at times in the notification timezone.
    await sync_watch_jobs_if_running()
    return await preferences(session)


@router.post("/setup-complete")
async def finish_setup(session: Session):
    """Record that the first-run wizard was finished or skipped."""
    await set_setting(session, "setup_complete", True)
    await session.commit()
    return await preferences(session)
