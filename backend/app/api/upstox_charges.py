"""Read-only Upstox charge and margin endpoints for current account estimates."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from backend.app.core.config import settings
from backend.app.market_data.upstox_charges import (
    UpstoxChargesClient,
    UpstoxChargesError,
)


router = APIRouter()


class BrokerageRequest(BaseModel):
    instrument_token: str
    quantity: int = Field(gt=0)
    product: str
    transaction_type: str
    price: float = Field(gt=0)


class MarginInstrument(BaseModel):
    instrument_key: str
    quantity: int = Field(gt=0)
    product: str
    transaction_type: str
    price: float | None = Field(default=None, gt=0)
    lot_size: int | None = Field(default=None, gt=0)


class MarginRequest(BaseModel):
    instruments: list[MarginInstrument] = Field(min_length=1, max_length=20)


def _provider_error(error: UpstoxChargesError) -> HTTPException:
    status = error.status_code
    if status in {401, 403}:
        http_status = 401
    elif status == 429:
        http_status = 429
    elif status is not None and 400 <= status < 500:
        http_status = 422
    else:
        http_status = 503
    return HTTPException(status_code=http_status, detail=str(error))


@router.post("/brokerage")
async def calculate_brokerage(request: BrokerageRequest) -> dict[str, Any]:
    client = UpstoxChargesClient(settings.UPSTOX_ACCESS_TOKEN)
    try:
        return await client.get_brokerage(**request.model_dump())
    except UpstoxChargesError as error:
        raise _provider_error(error) from error
    finally:
        await client.close()


@router.post("/margin")
async def calculate_margin(request: MarginRequest) -> dict[str, Any]:
    client = UpstoxChargesClient(settings.UPSTOX_ACCESS_TOKEN)
    try:
        return await client.calculate_margin(
            [item.model_dump(exclude_none=True) for item in request.instruments]
        )
    except UpstoxChargesError as error:
        raise _provider_error(error) from error
    finally:
        await client.close()


@router.get("/trade-charges")
async def get_trade_charges(
    segment: str,
    financial_year: str,
    from_date: str | None = None,
    to_date: str | None = None,
) -> dict[str, Any]:
    client = UpstoxChargesClient(settings.UPSTOX_ACCESS_TOKEN)
    try:
        return await client.get_trade_charges(
            from_date=from_date,
            to_date=to_date,
            segment=segment,
            financial_year=financial_year,
        )
    except UpstoxChargesError as error:
        raise _provider_error(error) from error
    finally:
        await client.close()


@router.get("/funds-and-margin")
async def get_funds_and_margin() -> dict[str, Any]:
    client = UpstoxChargesClient(settings.UPSTOX_ACCESS_TOKEN)
    try:
        return await client.get_funds_and_margin(
            gateway_url=settings.UPSTOX_GATEWAY_URL,
        )
    except UpstoxChargesError as error:
        raise _provider_error(error) from error
    finally:
        await client.close()
