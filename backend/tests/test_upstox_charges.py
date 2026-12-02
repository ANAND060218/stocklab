import asyncio
import json

import httpx
import pytest

from backend.app.backtest.financial import (
    calculate_charges,
    calculate_margin_requirement,
)
from backend.app.market_data.upstox_charges import (
    UpstoxChargesClient,
    UpstoxChargesError,
)
from backend.app.market_data.upstox_derivatives import UpstoxDerivativesData


def _client(handler):
    return UpstoxChargesClient(
        "test-token",
        httpx.AsyncClient(
            transport=httpx.MockTransport(handler),
            base_url="https://api.upstox.com",
            headers={
                "Authorization": "Bearer test-token",
                "Accept": "application/json",
                "Content-Type": "application/json",
            },
        ),
    )


def test_brokerage_response_is_parsed_without_exposing_credentials():
    async def verify():
        def handler(request):
            assert request.url.path == "/v2/charges/brokerage"
            assert request.headers["authorization"] == "Bearer test-token"
            return httpx.Response(200, json={
                "status": "success",
                "data": {
                    "charges": {
                        "total": 12.5,
                        "brokerage": 2.0,
                        "taxes": {"gst": 1.0, "stt": 3.0, "stamp_duty": 0.5},
                        "other_charges": {
                            "transaction": 5.0,
                            "clearing": 0.0,
                            "ipft": 0.5,
                            "sebi_turnover": 0.5,
                        },
                    }
                },
            })

        client = _client(handler)
        try:
            result = await client.get_brokerage(
                "NSE_EQ|INE000000000", 10, "D", "BUY", 100.0
            )
        finally:
            await client.close()
        assert result["charges"]["total"] == 12.5
        assert result["provenance"]["historical"] is False
        assert "test-token" not in repr(result)

    asyncio.run(verify())


def test_margin_supports_multi_leg_basket_and_rejects_more_than_twenty():
    async def verify():
        def handler(request):
            body = json.loads(request.content)
            assert len(body["instruments"]) == 2
            return httpx.Response(200, json={
                "status": "success",
                "data": {
                    "required_margin": 1000,
                    "final_margin": 800,
                    "margins": [{"total_margin": 1000}, {"total_margin": 0}],
                },
            })

        instruments = [
            {
                "instrument_key": "NSE_FO|TEST",
                "quantity": 50,
                "lot_size": 50,
                "product": "D",
                "transaction_type": "BUY",
            },
            {
                "instrument_key": "NSE_FO|TEST2",
                "quantity": 50,
                "lot_size": 50,
                "product": "D",
                "transaction_type": "SELL",
            },
        ]
        client = _client(handler)
        try:
            result = await client.calculate_margin(instruments)
        finally:
            await client.close()
        assert result["required_margin"] == 1000
        assert result["final_margin"] == 800

        client = _client(lambda request: httpx.Response(200, json={}))
        try:
            with pytest.raises(UpstoxChargesError, match="at most 20"):
                await client.calculate_margin(instruments * 11)
        finally:
            await client.close()

    asyncio.run(verify())


def test_historical_derivative_basket_quote_is_marked_current_and_keeps_provenance(monkeypatch):
    class FakeChargesClient:
        def __init__(self, access_token):
            assert access_token == "test-token"

        async def calculate_margin(self, instruments):
            assert len(instruments) == 2
            assert {item["transaction_type"] for item in instruments} == {"BUY", "SELL"}
            assert all(item["product"] == "I" for item in instruments)
            return {
                "required_margin": 50000.0,
                "final_margin": 45000.0,
                "margins": [{"total_margin": 50000.0}],
                "provenance": {
                    "source": "upstox_api",
                    "retrieved_at": "2026-11-14T07:00:00+00:00",
                    "historical": False,
                },
            }

        async def close(self):
            return None

    monkeypatch.setattr(
        "backend.app.market_data.upstox_charges.UpstoxChargesClient",
        FakeChargesClient,
    )
    provider = object.__new__(UpstoxDerivativesData)
    provider.access_token = "test-token"
    quote = asyncio.run(provider.quote_current_basket_margin([
        {
            "instrument_key": "NSE_FO|BUY",
            "qty": 65,
            "lot_size": 65,
            "lots": 1,
            "action": "Buy",
            "entry_market_price": 100,
        },
        {
            "instrument_key": "NSE_FO|SELL",
            "qty": 65,
            "lot_size": 65,
            "lots": 1,
            "action": "Sell",
            "entry_market_price": 120,
        },
    ], product="I"))

    assert quote["required_margin"] == 50000.0
    assert quote["status"] == "current_provider_quote"
    assert quote["historical"] is False
    assert "not the margin requirement as of the historical trade date" in quote["note"]


def test_expired_contract_margin_rejection_is_reported_as_unavailable(monkeypatch):
    class FakeChargesClient:
        def __init__(self, access_token):
            pass

        async def calculate_margin(self, instruments):
            raise UpstoxChargesError("Expired contract is unavailable.")

        async def close(self):
            return None

    monkeypatch.setattr(
        "backend.app.market_data.upstox_charges.UpstoxChargesClient",
        FakeChargesClient,
    )
    provider = object.__new__(UpstoxDerivativesData)
    provider.access_token = "test-token"
    quote = asyncio.run(provider.quote_current_basket_margin([
        {
            "instrument_key": "NSE_FO|EXPIRED",
            "qty": 65,
            "lot_size": 65,
            "action": "Sell",
            "entry_market_price": 100,
        },
    ]))

    assert quote["status"] == "unavailable"
    assert quote["reason"] == "Expired contract is unavailable."


def test_expiry_qualified_historical_keys_skip_current_margin_endpoint(monkeypatch):
    class UnexpectedChargesClient:
        def __init__(self, access_token):
            pytest.fail("Expired historical keys must not be sent to current margin API.")

    monkeypatch.setattr(
        "backend.app.market_data.upstox_charges.UpstoxChargesClient",
        UnexpectedChargesClient,
    )
    provider = object.__new__(UpstoxDerivativesData)
    provider.access_token = "test-token"
    quote = asyncio.run(provider.quote_current_basket_margin([
        {
            "instrument_key": "NSE_FO|47153|19-10-2026",
            "qty": 65,
            "lot_size": 65,
            "action": "Buy",
            "entry_market_price": 100,
        },
    ]))

    assert quote["status"] == "unavailable"
    assert "does not accept the expiry-qualified key" in quote["reason"]


def test_margin_lot_size_and_invalid_instrument_are_rejected_before_provider_call():
    async def verify():
        client = _client(lambda request: pytest.fail("provider must not be called"))
        try:
            with pytest.raises(UpstoxChargesError, match="multiple"):
                await client.calculate_margin([{
                    "instrument_key": "NSE_FO|TEST",
                    "quantity": 51,
                    "lot_size": 50,
                    "product": "D",
                    "transaction_type": "BUY",
                }])
            with pytest.raises(UpstoxChargesError, match="invalid instrument_key"):
                await client.calculate_margin([{
                    "instrument_key": "invalid",
                    "quantity": 50,
                    "product": "D",
                    "transaction_type": "BUY",
                }])
        finally:
            await client.close()

    asyncio.run(verify())


def test_provider_auth_rate_limit_timeout_and_missing_token_are_explicit():
    async def verify():
        with pytest.raises(UpstoxChargesError, match="not configured"):
            UpstoxChargesClient("")

        for response, expected in [
            (httpx.Response(401, json={"status": "error"}), "authorization"),
            (httpx.Response(429, json={"status": "error"}), "rate limit"),
        ]:
            client = _client(lambda request, response=response: response)
            try:
                with pytest.raises(UpstoxChargesError, match=expected):
                    await client.get_funds_and_margin()
            finally:
                await client.close()

        def timeout(request):
            raise httpx.ReadTimeout("timeout")

        client = _client(timeout)
        try:
            with pytest.raises(UpstoxChargesError, match="timed out"):
                await client.get_funds_and_margin()
        finally:
            await client.close()

    asyncio.run(verify())


def test_funds_and_trade_charges_keep_current_and_realized_provenance_distinct():
    async def verify():
        def handler(request):
            if request.url.path == "/v3/user/get-funds-and-margin":
                assert request.headers["api-version"] == "3.0"
                return httpx.Response(200, json={
                    "status": "success",
                    "data": {"available_to_trade": {"total": 5000}},
                })
            return httpx.Response(200, json={
                "status": "success",
                "data": {"charges_breakdown": {"total": 25}},
            })

        client = _client(handler)
        try:
            funds = await client.get_funds_and_margin()
            charges = await client.get_trade_charges(
                from_date="01-04-2026",
                to_date="31-03-2027",
                segment="FO",
                financial_year="2026",
            )
        finally:
            await client.close()
        assert funds["historical_status"] == "current_account_snapshot"
        assert charges["provenance"]["historical"] is True

    asyncio.run(verify())


def test_provider_values_are_used_once_and_current_values_cannot_be_historical():
    current = {
        "charges": {
            "total": 12.5,
            "brokerage": 2,
            "taxes": {"gst": 1, "stt": 3, "stamp_duty": 0.5},
            "other_charges": {
                "transaction": 5,
                "clearing": 0,
                "ipft": 0.5,
                "sebi_turnover": 0.5,
            },
        }
    }
    assert calculate_charges(
        100000,
        side="BUY",
        config={"brokerage_rate": 99},
        provider_charges=current,
    )["total"] == 12.5
    with pytest.raises(ValueError, match="historical"):
        calculate_charges(100, side="BUY", provider_charges={**current, "historical": True})

    margin = calculate_margin_requirement(
        [],
        provider_margin={"required_margin": 1000, "final_margin": 900, "margins": []},
    )
    assert margin["required"] == 1000
    assert margin["source"] == "upstox_api"
    with pytest.raises(ValueError, match="historical"):
        calculate_margin_requirement(
            [],
            provider_margin={
                "required_margin": 1000,
                "final_margin": 900,
                "historical": True,
            },
        )
