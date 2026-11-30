"""Only the one-time pairing exchange is available before authentication."""

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from pricewatch.core.bootstrap import consume_pairing_code

router = APIRouter(prefix="/setup", tags=["setup"])


class PairingRequest(BaseModel):
    code: str = Field(min_length=20, max_length=200)


@router.post("/pair")
async def pair(payload: PairingRequest):
    try:
        return {"token": consume_pairing_code(payload.code)}
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
