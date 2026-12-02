"""Authenticated Upstox brokerage, basket-margin, trade-charge, and funds APIs."""

from __future__ import annotations

from datetime import datetime, timezone
import re
from typing import Any

import httpx


UPSTOX_API_BASE_URL = "https://api.upstox.com"
MAX_MARGIN_INSTRUMENTS = 20


class UpstoxChargesError(RuntimeError):
    """Raised when an Upstox charges or funds request cannot be used safely."""

    def __init__(self, message: str, *, status_code: int | None = None):
        super().__init__(message)
        self.status_code = status_code


def _retrieved_at() -> str:
    return datetime.now(timezone.utc).isoformat()


def _provenance(
    endpoint: str,
    request_params: dict[str, Any],
    *,
    status_code: int,
    historical: bool = False,
) -> dict[str, Any]:
    return {
        "source": "upstox_api",
        "endpoint": endpoint,
        "retrieved_at": _retrieved_at(),
        "request_params": request_params,
        "response_status": status_code,
        "historical": historical,
    }


class UpstoxChargesClient:
    """Small injectable client for current Upstox charges and margin APIs."""

    def __init__(
        self,
        access_token: str,
        client: httpx.AsyncClient | None = None,
    ):
        if not access_token:
            raise UpstoxChargesError(
                "UPSTOX_ACCESS_TOKEN is not configured.",
                status_code=401,
            )
        self._client = client or httpx.AsyncClient(
            base_url=UPSTOX_API_BASE_URL,
            timeout=30.0,
            headers={
                "Authorization": f"Bearer {access_token}",
                "Accept": "application/json",
                "Content-Type": "application/json",
            },
        )
        self._owns_client = client is None

    async def close(self) -> None:
        if self._owns_client:
            await self._client.aclose()

    async def _request(
        self,
        method: str,
        endpoint: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        request_params = params if params is not None else (json_body or {})
        try:
            response = await self._client.request(
                method,
                endpoint,
                params=params,
                json=json_body,
                headers=headers,
            )
        except httpx.TimeoutException as exc:
            raise UpstoxChargesError(
                "Upstox charges request timed out.",
            ) from exc
        except httpx.HTTPError as exc:
            raise UpstoxChargesError(
                "Could not connect to the Upstox charges API.",
            ) from exc
        try:
            payload = response.json()
        except ValueError as exc:
            raise UpstoxChargesError(
                f"Upstox returned a non-JSON response (HTTP {response.status_code}).",
                status_code=response.status_code,
            ) from exc
        provenance = _provenance(
            endpoint,
            request_params,
            status_code=response.status_code,
        )
        if response.status_code in {401, 403}:
            raise UpstoxChargesError(
                "Upstox authorization failed or the access token expired.",
                status_code=response.status_code,
            )
        if response.status_code == 429:
            raise UpstoxChargesError(
                "Upstox rate limit reached; retry after the provider limit resets.",
                status_code=response.status_code,
            )
        if response.status_code >= 400 or payload.get("status") != "success":
            detail = payload.get("errors") or payload.get("message") or payload.get("error")
            raise UpstoxChargesError(
                f"Upstox request failed (HTTP {response.status_code}): "
                f"{detail or 'unknown provider error'}",
                status_code=response.status_code,
            )
        return payload.get("data") or {}, provenance

    async def get_brokerage(
        self,
        instrument_token: str,
        quantity: int,
        product: str,
        transaction_type: str,
        price: float,
    ) -> dict[str, Any]:
        if not instrument_token or "|" not in instrument_token:
            raise UpstoxChargesError("instrument_token has an invalid format.")
        if int(quantity) <= 0:
            raise UpstoxChargesError("quantity must be greater than zero.")
        if product not in {"I", "D", "CO", "MTF"}:
            raise UpstoxChargesError("product must be I, D, CO, or MTF.")
        if transaction_type not in {"BUY", "SELL"}:
            raise UpstoxChargesError("transaction_type must be BUY or SELL.")
        if float(price) <= 0:
            raise UpstoxChargesError("price must be greater than zero.")
        params = {
            "instrument_token": instrument_token,
            "quantity": int(quantity),
            "product": product,
            "transaction_type": transaction_type,
            "price": float(price),
        }
        data, provenance = await self._request("GET", "/v2/charges/brokerage", params=params)
        charges = data.get("charges")
        if not isinstance(charges, dict) or "total" not in charges:
            raise UpstoxChargesError("Upstox brokerage response has no charges.total.")
        return {
            "charges": charges,
            "provenance": provenance,
            "historical_status": "current_provider_quote",
        }

    async def calculate_margin(self, instruments: list[dict[str, Any]]) -> dict[str, Any]:
        if not instruments:
            raise UpstoxChargesError("At least one margin instrument is required.")
        if len(instruments) > MAX_MARGIN_INSTRUMENTS:
            raise UpstoxChargesError(
                f"Upstox margin supports at most {MAX_MARGIN_INSTRUMENTS} instruments per request."
            )
        payload_instruments = []
        for index, instrument in enumerate(instruments):
            key = str(instrument.get("instrument_key") or "")
            quantity = int(instrument.get("quantity") or 0)
            lot_size = instrument.get("lot_size")
            if not key or "|" not in key:
                raise UpstoxChargesError(f"instrument[{index}] has an invalid instrument_key.")
            if quantity <= 0:
                raise UpstoxChargesError(f"instrument[{index}] quantity must be greater than zero.")
            if lot_size is not None and (int(lot_size) <= 0 or quantity % int(lot_size)):
                raise UpstoxChargesError(
                    f"instrument[{index}] quantity must be a multiple of its lot size."
                )
            product = str(instrument.get("product") or "")
            transaction_type = str(instrument.get("transaction_type") or "")
            if product not in {"I", "D", "CO", "MTF"}:
                raise UpstoxChargesError(f"instrument[{index}] has an invalid product.")
            if transaction_type not in {"BUY", "SELL"}:
                raise UpstoxChargesError(f"instrument[{index}] has an invalid transaction_type.")
            item = {
                "instrument_key": key,
                "quantity": quantity,
                "transaction_type": transaction_type,
                "product": product,
            }
            if instrument.get("price") is not None:
                item["price"] = float(instrument["price"])
            payload_instruments.append(item)
        request_body = {"instruments": payload_instruments}
        data, provenance = await self._request(
            "POST",
            "/v2/charges/margin",
            json_body=request_body,
        )
        if "required_margin" not in data or "final_margin" not in data:
            raise UpstoxChargesError("Upstox margin response is missing required totals.")
        return {
            "required_margin": float(data["required_margin"]),
            "final_margin": float(data["final_margin"]),
            "margins": data.get("margins") or [],
            "provenance": provenance,
            "historical_status": "current_provider_quote",
        }

    async def get_trade_charges(
        self,
        *,
        from_date: str | None,
        to_date: str | None,
        segment: str,
        financial_year: str,
    ) -> dict[str, Any]:
        if segment not in {"EQ", "FO", "COM", "CD"}:
            raise UpstoxChargesError("segment must be EQ, FO, COM, or CD.")
        if not re.fullmatch(r"\d{4}", financial_year):
            raise UpstoxChargesError("financial_year must contain four digits.")
        params = {
            "from_date": from_date,
            "to_date": to_date,
            "segment": segment,
            "financial_year": financial_year,
        }
        params = {key: value for key, value in params.items() if value is not None}
        data, provenance = await self._request(
            "GET",
            "/v2/trade/profit-loss/charges",
            params=params,
        )
        return {
            "charges_breakdown": data.get("charges_breakdown") or {},
            "provenance": {
                **provenance,
                "historical": True,
            },
        }

    async def get_funds_and_margin(
        self,
        *,
        gateway_url: str | None = None,
    ) -> dict[str, Any]:
        if gateway_url:
            gateway = gateway_url.rstrip("/")
            if not gateway.endswith("/upstox") and "/upstox/" not in gateway:
                gateway = f"{gateway}/upstox"
            try:
                response = await self._client.get(f"{gateway}/funds")
                payload = response.json()
            except httpx.TimeoutException as exc:
                raise UpstoxChargesError(
                    "Upstox gateway funds request timed out.",
                ) from exc
            except (httpx.HTTPError, ValueError) as exc:
                raise UpstoxChargesError(
                    "Could not connect to the Upstox funds gateway.",
                ) from exc
            if response.status_code in {401, 403}:
                raise UpstoxChargesError(
                    "Upstox gateway authorization failed or its token expired.",
                    status_code=response.status_code,
                )
            if response.status_code >= 400 or payload.get("status") != "success":
                detail = payload.get("detail") or payload.get("message") or payload.get("error")
                raise UpstoxChargesError(
                    f"Upstox gateway funds request failed (HTTP {response.status_code}): "
                    f"{detail or 'unknown provider error'}",
                    status_code=response.status_code,
                )
            return {
                "funds": payload.get("data") or {},
                "provenance": _provenance(
                    f"{gateway}/funds",
                    {},
                    status_code=response.status_code,
                ),
                "historical_status": "current_account_snapshot",
                "access_path": "static_ip_gateway",
            }
        data, provenance = await self._request(
            "GET",
            "/v3/user/get-funds-and-margin",
            headers={"Api-Version": "3.0"},
        )
        return {
            "funds": data,
            "provenance": provenance,
            "historical_status": "current_account_snapshot",
        }
