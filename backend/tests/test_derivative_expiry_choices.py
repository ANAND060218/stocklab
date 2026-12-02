import asyncio
from datetime import date
from unittest.mock import AsyncMock

import pytest

from backend.app.market_data.upstox_derivatives import (
    HistoricalMarketDataError,
    UNDERLYING_KEYS as DERIVATIVE_UNDERLYING_KEYS,
    UpstoxDerivativesData,
)
from backend.app.market_data.upstox_options import (
    UNDERLYING_KEYS as OPTION_UNDERLYING_KEYS,
)


def _provider_with_contracts():
    provider = object.__new__(UpstoxDerivativesData)
    expiries = [
        date(2026, 10, 29),
        date(2026, 11, 23),
        date(2026, 12, 29),
    ]
    contracts_by_expiry = {
        expiry: _contracts(expiry, weekly)
        for expiry, weekly in (
            (date(2026, 10, 29), True),
            (date(2026, 11, 23), False),
            (date(2026, 12, 29), False),
        )
    }
    provider._expiries = AsyncMock(return_value=expiries)
    provider._contract_list = AsyncMock(
        side_effect=lambda _kind, expiry: contracts_by_expiry[expiry]
    )
    provider.underlying_key = "NSE_INDEX|Nifty 50"
    return provider, expiries, contracts_by_expiry


def _contracts(expiry, weekly):
    return [{
        "expiry": expiry.isoformat(),
        "instrument_key": f"NSE_FO|{expiry:%Y%m%d}|{option_type}",
        "underlying_key": "NSE_INDEX|Nifty 50",
        "instrument_type": option_type,
        "strike_price": strike,
        "lot_size": 65,
        "weekly": weekly,
    } for option_type, strike in (("CE", 23000), ("PE", 23000))]


def test_available_expiry_choices_are_based_on_listed_contract_metadata():
    provider, _, _ = _provider_with_contracts()

    choices = asyncio.run(
        provider.available_expiry_choices(date(2026, 10, 28), "Option")
    )

    assert choices == [
        "NEAREST_EXPIRY",
        "EXACT_EXPIRY",
        "Current Week",
        "Monthly",
        "Next Month",
    ]


def test_next_month_selects_second_provider_marked_monthly_contract():
    provider, expiries, contracts_by_expiry = _provider_with_contracts()
    provider._contract_list = AsyncMock(
        side_effect=lambda _kind, expiry: contracts_by_expiry[expiry]
    )

    expiry, contracts = asyncio.run(
        provider._select_monthly_expiry(
            expiries,
            date(2026, 10, 28),
            next_month=True,
        )
    )

    assert expiry == date(2026, 12, 29)
    assert all(contract["weekly"] is False for contract in contracts)


def test_missing_weekly_expiry_is_not_silently_substituted():
    provider, expiries, contracts_by_expiry = _provider_with_contracts()
    provider._contract_list = AsyncMock(
        side_effect=lambda _kind, expiry: (
            contracts_by_expiry[expiry]
            if expiry == date(2026, 10, 29)
            else [{"weekly": False}]
        )
    )

    with pytest.raises(HistoricalMarketDataError, match="current weekly"):
        asyncio.run(
            provider._select_weekly_expiry(
                expiries[1:],
                date(2026, 10, 28),
            )
        )


def test_sensex_is_registered_for_option_and_historical_derivative_data():
    assert DERIVATIVE_UNDERLYING_KEYS["SENSEX"] == "BSE_INDEX|SENSEX"
    assert OPTION_UNDERLYING_KEYS["SENSEX"] == "BSE_INDEX|SENSEX"

