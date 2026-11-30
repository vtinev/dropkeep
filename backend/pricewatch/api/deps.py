"""Shared API dependencies and query helpers: auth, pagination, filters."""

from __future__ import annotations

import secrets
from typing import Annotated

import sqlalchemy as sa
from fastapi import Depends, Header, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from pricewatch.config import settings
from pricewatch.core.db import get_session
from pricewatch.core.text import normalize

Session = Annotated[AsyncSession, Depends(get_session)]


async def require_token(
    authorization: Annotated[str | None, Header()] = None,
) -> None:
    """Authenticate API requests without leaking credentials into URLs or logs."""
    supplied = None
    if authorization and authorization.lower().startswith("bearer "):
        supplied = authorization[7:].strip()
    if not supplied or not secrets.compare_digest(supplied, settings.api_token):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or missing API token",
            headers={"WWW-Authenticate": "Bearer"},
        )


Auth = Depends(require_token)


class Page:
    def __init__(
        self,
        limit: Annotated[int, Query(ge=1, le=200)] = 50,
        offset: Annotated[int, Query(ge=0)] = 0,
    ):
        self.limit = limit
        self.offset = offset


Paging = Annotated[Page, Depends(Page)]


def csv_list(raw: str | None) -> list[str]:
    """A comma-separated query parameter: "a, b,,c" -> ["a", "b", "c"]."""
    return [part.strip() for part in (raw or "").split(",") if part.strip()]


def title_words(
    column: sa.ColumnElement[str], q: str | None, *, any_word: bool = False
) -> sa.ColumnElement[bool] | None:
    """Rows whose normalized title holds every (or any) one of the first four words of `q`."""
    words = normalize(q or "").split()[:4]
    if not words:
        return None
    return (sa.or_ if any_word else sa.and_)(*[column.contains(w) for w in words])
