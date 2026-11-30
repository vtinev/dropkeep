"""Installation preferences are independent of each merchant's market."""

import asyncio
from zoneinfo import ZoneInfo

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field, field_validator

from pricewatch.api.deps import Auth, Session
from pricewatch.config import settings
from pricewatch.core import currency
from pricewatch.notify.telegram import get_setting, set_setting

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
    code = await get_setting(session, "display_currency", "EUR")
    rate = 1 if code == "EUR" else (await asyncio.to_thread(currency.get_rates)).get(code)
    return {
        # Saved preferences mark the first getting-started step as done.
        "configured": await get_setting(session, "locale") is not None,
        "locale": await get_setting(session, "locale", settings.locale),
        "timezone": await get_setting(session, "timezone", settings.timezone),
        "currency": code,
        "rate": float(rate) if rate is not None else None,
        "rate_note": "EUR comparison prices; display conversion uses the latest available cached rate."
        if code != "EUR"
        else "Prices compared in EUR.",
    }


@router.put("")
async def update(session: Session, payload: Preferences):
    if payload.currency != "EUR" and payload.currency not in await asyncio.to_thread(
        currency.get_rates
    ):
        raise HTTPException(422, "No exchange rate available for this display currency")
    for key, value in {
        "locale": payload.locale,
        "timezone": payload.timezone,
        "display_currency": payload.currency,
    }.items():
        await set_setting(session, key, value)
    await session.commit()
    settings.locale, settings.timezone = payload.locale, payload.timezone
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
