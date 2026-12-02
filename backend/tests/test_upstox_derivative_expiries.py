import asyncio
from datetime import date
from unittest.mock import AsyncMock

import pytest
import pandas as pd

from backend.app.market_data.upstox_derivatives import (
    HistoricalMarketDataError,
    INDEX_SYMBOLS,
    UNDERLYING_KEYS,
    UpstoxDerivativesData,
)
from backend.app.market_data.upstox_options import UNDERLYING_KEYS as OPTION_UNDERLYING_KEYS


def _provider_with_contracts(contracts_by_expiry):
    provider = object.__new__(UpstoxDerivativesData)

    async def expiries():
        return sorted({expiry for _, expiry in contracts_by_expiry})

    async def contract_list(kind, expiry):
        return contracts_by_expiry.get((kind, expiry), [])

    provider._expiries = expiries
    provider._contract_list = contract_list
    provider.underlying_key = "NSE_INDEX|Nifty 50"
    return provider


def test_expiry_choices_reflect_provider_contract_types():
    contracts = {
        ("option", date(2026, 11, 5)): _expiry_contracts(date(2026, 11, 5), True),
        ("option", date(2026, 11, 12)): _expiry_contracts(date(2026, 11, 12), True),
        ("option", date(2026, 11, 26)): _expiry_contracts(date(2026, 11, 26), False),
        ("option", date(2026, 12, 31)): _expiry_contracts(date(2026, 12, 31), False),
    }
    provider = _provider_with_contracts(contracts)

    choices = asyncio.run(
        provider.available_expiry_choices(date(2026, 11, 1), "Option")
    )

    assert choices == [
        "NEAREST_EXPIRY",
        "EXACT_EXPIRY",
        "Current Week",
        "Next Week",
        "Monthly",
        "Next Month",
    ]


def test_monthly_only_underlying_does_not_offer_weekly_expiries():
    contracts = {
        ("option", date(2026, 11, 26)): _expiry_contracts(date(2026, 11, 26), False),
    }
    provider = _provider_with_contracts(contracts)

    choices = asyncio.run(
        provider.available_expiry_choices(date(2026, 11, 1), "Option")
    )

    assert choices == ["NEAREST_EXPIRY", "EXACT_EXPIRY", "Monthly"]


def test_weekly_selection_does_not_silently_use_monthly_contract():
    expiry = date(2026, 11, 26)
    provider = _provider_with_contracts({
        ("option", expiry): [{"weekly": False}],
    })

    with pytest.raises(HistoricalMarketDataError, match="no eligible current weekly"):
        asyncio.run(
            provider._select_weekly_expiry([expiry], date(2026, 11, 1))
        )


def _option_contract(expiry, key, option_type, strike, weekly):
    return {
        "expiry": expiry.isoformat(),
        "instrument_key": key,
        "underlying_key": "NSE_INDEX|Nifty 50",
        "instrument_type": option_type,
        "strike_price": strike,
        "lot_size": 65,
        "weekly": weekly,
        "trading_symbol": f"NIFTY {strike:g} {option_type} {expiry:%d %b %y}",
    }


def _expiry_contracts(expiry, weekly):
    return [
        _option_contract(expiry, f"NIFTY-{expiry:%Y%m%d}-CE-24000", "CE", 24000, weekly),
        _option_contract(expiry, f"NIFTY-{expiry:%Y%m%d}-PE-24000", "PE", 24000, weekly),
    ]


def _provider_with_option_snapshot(expiries, contracts_by_expiry):
    provider = _provider_with_contracts({
        ("option", expiry): contracts
        for expiry, contracts in contracts_by_expiry.items()
    })
    provider.symbol = "NIFTY 50"
    provider.underlying_key = "NSE_INDEX|Nifty 50"
    provider._contract_expiries = {}
    provider._contract_specs = {}
    provider._prices = {}
    provider.allow_synthetic_option_pricing = False
    provider._underlying_candles = None
    provider._synthetic_price_lookups = set()
    provider._no_option_candle_history = set()

    async def option_expiries():
        return expiries

    async def contracts(kind, expiry):
        return contracts_by_expiry.get(expiry, [])

    async def price_at(instrument_key, timestamp):
        return 100.0

    provider._expiries = option_expiries
    provider._contract_list = contracts
    provider._price_at = price_at
    provider._contract_sources = {}
    return provider


def test_nearest_expiry_selects_nearest_weekly_contract():
    weekly = date(2026, 10, 27)
    monthly = date(2026, 11, 24)
    contracts = {
        weekly: [_option_contract(weekly, "NSE_FO|1|27-10-2026", "CE", 23100, True)],
        monthly: [_option_contract(monthly, "NSE_FO|2|24-11-2026", "CE", 23100, False)],
    }
    provider = _provider_with_option_snapshot([weekly, monthly], contracts)

    expiry, _, _ = asyncio.run(
        provider._select_option_expiry("NEAREST_EXPIRY", date(2026, 10, 21))
    )

    assert expiry == weekly


def test_nearest_expiry_selects_nearer_monthly_before_later_weekly():
    monthly = date(2026, 10, 27)
    weekly = date(2026, 11, 3)
    contracts = {
        monthly: [_option_contract(monthly, "NSE_FO|1|27-10-2026", "CE", 23100, False)],
        weekly: [_option_contract(weekly, "NSE_FO|2|03-11-2026", "CE", 23100, True)],
    }
    provider = _provider_with_option_snapshot([monthly, weekly], contracts)

    expiry, _, _ = asyncio.run(
        provider._select_option_expiry("NEAREST_EXPIRY", date(2026, 10, 21))
    )

    assert expiry == monthly


def test_nearest_expiry_excludes_dates_before_historical_entry():
    expired = date(2026, 10, 20)
    nearest = date(2026, 10, 27)
    contracts = {
        expired: [_option_contract(expired, "NSE_FO|1|20-10-2026", "CE", 23100, True)],
        nearest: [_option_contract(nearest, "NSE_FO|2|27-10-2026", "CE", 23100, False)],
    }
    provider = _provider_with_option_snapshot([expired, nearest], contracts)

    expiry, _, _ = asyncio.run(
        provider._select_option_expiry("NEAREST_EXPIRY", date(2026, 10, 21))
    )

    assert expiry == nearest


def test_nearest_expiry_uses_provider_holiday_adjusted_date_without_inference():
    adjusted = date(2026, 10, 28)
    contracts = {
        adjusted: [_option_contract(adjusted, "NSE_FO|1|28-10-2026", "CE", 23100, True)],
    }
    provider = _provider_with_option_snapshot([adjusted], contracts)

    expiry, _, reason = asyncio.run(
        provider._select_option_expiry("NEAREST_EXPIRY", date(2026, 10, 21))
    )

    assert expiry == adjusted
    assert "provider-listed" in reason


def test_explicit_weekly_and_legacy_monthly_choices_remain_distinct():
    monthly = date(2026, 10, 27)
    weekly = date(2026, 11, 3)
    contracts = {
        monthly: [_option_contract(monthly, "NSE_FO|1|27-10-2026", "CE", 23100, False)],
        weekly: [_option_contract(weekly, "NSE_FO|2|03-11-2026", "CE", 23100, True)],
    }
    provider = _provider_with_option_snapshot([monthly, weekly], contracts)

    weekly_expiry, _, _ = asyncio.run(
        provider._select_option_expiry("Current Week", date(2026, 10, 21))
    )
    monthly_expiry, _, _ = asyncio.run(
        provider._select_option_expiry("Monthly", date(2026, 10, 21))
    )

    assert weekly_expiry == weekly
    assert monthly_expiry == monthly


def test_missing_weekly_classification_is_blocking():
    expiry = date(2026, 10, 27)
    contracts = {
        expiry: [_option_contract(expiry, "NSE_FO|1|27-10-2026", "CE", 23100, None)],
    }
    provider = _provider_with_option_snapshot([expiry], contracts)
    del contracts[expiry][0]["weekly"]

    with pytest.raises(HistoricalMarketDataError, match="weekly metadata"):
        asyncio.run(
            provider._select_option_expiry("CURRENT_WEEK", date(2026, 10, 21))
        )


def test_conflicting_contracts_for_same_strike_are_blocking():
    expiry = date(2026, 10, 27)
    contracts = [
        _option_contract(expiry, "NSE_FO|1|27-10-2026", "CE", 23100, False),
        _option_contract(expiry, "NSE_FO|2|27-10-2026", "CE", 23100, False),
    ]
    provider = _provider_with_option_snapshot([expiry], {expiry: contracts})
    legs = [{
        "segment": "Option",
        "action": "Buy",
        "option_type": "CE",
        "expiry": "NEAREST_EXPIRY",
        "strike_selection": "ATM",
    }]

    with pytest.raises(HistoricalMarketDataError, match="ambiguous"):
        asyncio.run(provider.resolve_option_contracts(legs, pd.Timestamp("2026-10-21 09:20", tz="Asia/Kolkata"), 23100))


def test_iron_condor_legs_share_nearest_expiry_and_snapshot():
    expiry = date(2026, 10, 27)
    contracts = [
        _option_contract(expiry, f"NSE_FO|{index}|27-10-2026", option_type, strike, False)
        for index, (option_type, strike) in enumerate(
            [
                ("CE", 23000), ("CE", 23050), ("CE", 23100), ("CE", 23150), ("CE", 23200),
                ("PE", 23000), ("PE", 23050), ("PE", 23100), ("PE", 23150), ("PE", 23200),
            ],
            start=1,
        )
    ]
    provider = _provider_with_option_snapshot([expiry], {expiry: contracts})
    legs = [
        {"segment": "Option", "action": "Buy", "option_type": "CE", "expiry": "NEAREST_EXPIRY", "strike_selection": "OTM 2"},
        {"segment": "Option", "action": "Sell", "option_type": "CE", "expiry": "NEAREST_EXPIRY", "strike_selection": "ATM"},
        {"segment": "Option", "action": "Sell", "option_type": "PE", "expiry": "NEAREST_EXPIRY", "strike_selection": "ATM"},
        {"segment": "Option", "action": "Buy", "option_type": "PE", "expiry": "NEAREST_EXPIRY", "strike_selection": "OTM 2"},
    ]

    resolved = asyncio.run(
        provider.resolve_option_contracts(legs, pd.Timestamp("2026-10-21 09:20", tz="Asia/Kolkata"), 23100)
    )

    assert [contract["strike"] for contract in resolved] == [23200, 23100, 23100, 23000]
    assert {contract["expiry"] for contract in resolved} == {"2026-10-27"}
    assert len({contract["metadata_snapshot_hash"] for contract in resolved}) == 1
    assert all(contract["resolver_version"] for contract in resolved)

    repeated = asyncio.run(
        provider.resolve_option_contracts(legs, pd.Timestamp("2026-10-21 09:20", tz="Asia/Kolkata"), 23100)
    )
    assert [contract["instrument_key"] for contract in repeated] == [
        contract["instrument_key"] for contract in resolved
    ]
    assert repeated[0]["metadata_snapshot_hash"] == resolved[0]["metadata_snapshot_hash"]


@pytest.mark.parametrize(
    ("selector", "option_type", "expected_strike"),
    [
        (
            {"kind": "DISTANCE_POINTS", "distance_points": 100, "moneyness": "OTM"},
            "CE",
            23200,
        ),
        (
            {"kind": "PERCENT_UNDERLYING", "percent": 0.5, "moneyness": "OTM"},
            "CE",
            23200,
        ),
        (
            {"kind": "DISTANCE_POINTS", "distance_points": 100, "moneyness": "OTM"},
            "PE",
            23000,
        ),
    ],
)
def test_distance_and_percentage_selectors_use_nearest_listed_strike(
    selector, option_type, expected_strike
):
    expiry = date(2026, 10, 27)
    contracts = [
        _option_contract(
            expiry,
            f"NSE_FO|{index}|27-10-2026",
            option_type,
            strike,
            True,
        )
        for index, strike in enumerate(
            (22900, 23000, 23050, 23100, 23150, 23200, 23300),
            start=1,
        )
    ]
    provider = _provider_with_option_snapshot([expiry], {expiry: contracts})
    leg = {
        "segment": "Option",
        "action": "Buy",
        "option_type": option_type,
        "expiry": "NEAREST_EXPIRY",
        "strike_selector": selector,
    }

    resolved = asyncio.run(
        provider.resolve_option_contracts(
            [leg],
            pd.Timestamp("2026-10-21 09:20", tz="Asia/Kolkata"),
            23100,
        )
    )

    assert resolved[0]["strike"] == expected_strike
    assert resolved[0]["entry_price"] == 100
    assert resolved[0]["strike_selector"] == selector


@pytest.mark.parametrize(
    ("selector", "expected_strike"),
    [
        ({"kind": "PREMIUM_NEAREST", "target_premium": 30}, 23150),
        (
            {
                "kind": "PREMIUM_RANGE",
                "minimum_premium": 20,
                "maximum_premium": 40,
            },
            23150,
        ),
    ],
)
def test_premium_selectors_use_actual_candidate_contract_candles(
    selector, expected_strike
):
    expiry = date(2026, 10, 27)
    strikes = (23000, 23050, 23100, 23150, 23200)
    contracts = [
        _option_contract(
            expiry,
            f"NSE_FO|{index}|27-10-2026",
            "CE",
            strike,
            True,
        )
        for index, strike in enumerate(strikes, start=1)
    ]
    premiums = {
        contract["instrument_key"]: price
        for contract, price in zip(contracts, (50, 45, 38, 27, 19))
    }
    provider = _provider_with_option_snapshot([expiry], {expiry: contracts})

    async def actual_price_at(instrument_key, timestamp):
        return premiums[instrument_key]

    provider._price_at = actual_price_at
    resolved = asyncio.run(
        provider.resolve_option_contracts(
            [{
                "segment": "Option",
                "action": "Buy",
                "option_type": "CE",
                "expiry": "NEAREST_EXPIRY",
                "strike_selector": selector,
            }],
            pd.Timestamp("2026-10-21 09:20", tz="Asia/Kolkata"),
            23100,
        )
    )

    assert resolved[0]["strike"] == expected_strike
    assert resolved[0]["entry_price"] == 27
    assert resolved[0]["strike_selection"].startswith(selector["kind"])


def test_premium_selector_fails_when_any_candidate_price_is_unavailable():
    expiry = date(2026, 10, 27)
    contracts = [
        _option_contract(expiry, f"NSE_FO|{index}|27-10-2026", "CE", strike, True)
        for index, strike in enumerate((23100, 23150, 23200), start=1)
    ]
    provider = _provider_with_option_snapshot([expiry], {expiry: contracts})

    async def unavailable_candidate(instrument_key, timestamp):
        if instrument_key == contracts[-1]["instrument_key"]:
            raise HistoricalMarketDataError("No matching stored candle archive.")
        return 30.0

    provider._price_at = unavailable_candidate
    with pytest.raises(
        HistoricalMarketDataError,
        match="requires actual historical premiums for every candidate",
    ):
        asyncio.run(
            provider.resolve_option_contracts(
                [{
                    "segment": "Option",
                    "action": "Buy",
                    "option_type": "CE",
                    "expiry": "NEAREST_EXPIRY",
                    "strike_selector": {
                        "kind": "PREMIUM_NEAREST",
                        "target_premium": 30,
                    },
                }],
                pd.Timestamp("2026-10-21 09:20", tz="Asia/Kolkata"),
                23100,
            )
        )


def test_delta_selector_fails_without_historical_greeks():
    expiry = date(2026, 10, 27)
    contracts = [_option_contract(expiry, "NSE_FO|1|27-10-2026", "CE", 23100, True)]
    provider = _provider_with_option_snapshot([expiry], {expiry: contracts})
    with pytest.raises(HistoricalMarketDataError, match="real historical option Greeks"):
        asyncio.run(
            provider.resolve_option_contracts(
                [{
                    "segment": "Option",
                    "action": "Buy",
                    "option_type": "CE",
                    "expiry": "NEAREST_EXPIRY",
                    "strike_selector": {"kind": "DELTA_TARGET", "target_delta": 0.3},
                }],
                pd.Timestamp("2026-10-21 09:20", tz="Asia/Kolkata"),
                23100,
            )
        )


def test_missing_iron_condor_leg_blocks_resolution_without_mixing_expiries():
    expiry = date(2026, 10, 27)
    contracts = [
        _option_contract(expiry, f"NSE_FO|{index}|27-10-2026", option_type, strike, False)
        for index, (option_type, strike) in enumerate(
            [("CE", 23100), ("PE", 23100), ("PE", 23000)],
            start=1,
        )
    ]
    provider = _provider_with_option_snapshot([expiry], {expiry: contracts})
    legs = [
        {"segment": "Option", "action": "Buy", "option_type": "CE", "expiry": "NEAREST_EXPIRY", "strike_selection": "OTM 2"},
        {"segment": "Option", "action": "Sell", "option_type": "CE", "expiry": "NEAREST_EXPIRY", "strike_selection": "ATM"},
        {"segment": "Option", "action": "Sell", "option_type": "PE", "expiry": "NEAREST_EXPIRY", "strike_selection": "ATM"},
        {"segment": "Option", "action": "Buy", "option_type": "PE", "expiry": "NEAREST_EXPIRY", "strike_selection": "OTM 2"},
    ]

    with pytest.raises(HistoricalMarketDataError, match="not have enough strikes"):
        asyncio.run(
            provider.resolve_option_contracts(legs, pd.Timestamp("2026-10-21 09:20", tz="Asia/Kolkata"), 23100)
        )


def test_exact_expiry_requires_listed_nonexpired_provider_date():
    expiry = date(2026, 10, 27)
    contracts = {
        expiry: [_option_contract(expiry, "NSE_FO|1|27-10-2026", "CE", 23100, False)],
    }
    provider = _provider_with_option_snapshot([expiry], contracts)

    selected, _, _ = asyncio.run(
        provider._select_option_expiry(
            "EXACT_EXPIRY:2026-10-27",
            date(2026, 10, 21),
        )
    )

    assert selected == expiry


def test_exact_expiry_requires_yyyy_mm_dd_format():
    provider = _provider_with_option_snapshot([], {})
    with pytest.raises(HistoricalMarketDataError, match="valid YYYY-MM-DD"):
        asyncio.run(
            provider._select_option_expiry(
                "EXACT_EXPIRY:20261027",
                date(2026, 10, 21),
            )
        )


def test_unknown_expiry_selection_does_not_default_to_current_week():
    expiry = date(2026, 10, 27)
    contracts = {
        expiry: [_option_contract(expiry, "NSE_FO|1|27-10-2026", "CE", 23100, True)],
    }
    provider = _provider_with_option_snapshot([expiry], contracts)

    with pytest.raises(HistoricalMarketDataError, match="Unsupported expiry selection"):
        asyncio.run(
            provider._select_option_expiry("WEEKLYISH", date(2026, 10, 21))
        )


def test_common_bse_and_stock_derivative_underlyings_are_supported_consistently():
    assert UNDERLYING_KEYS["SENSEX"] == "BSE_INDEX|SENSEX"
    assert OPTION_UNDERLYING_KEYS["SENSEX"] == "BSE_INDEX|SENSEX"
    assert "SENSEX" in INDEX_SYMBOLS
    for symbol in ("BHARTIARTL", "LT", "AXISBANK", "ITC"):
        assert symbol in UNDERLYING_KEYS


def test_synthetic_option_pricing_is_backtest_only_and_uses_underlying_candles():
    index = pd.date_range(
        "2026-01-02 15:25",
        periods=25,
        freq="B",
        tz="Asia/Kolkata",
    )
    close = pd.Series(range(20000, 20025), index=index, dtype=float)
    underlying = pd.DataFrame(
        {
            "open": close - 1,
            "high": close + 2,
            "low": close - 2,
            "close": close,
        },
        index=index,
    )
    timestamp = index[-1]
    expiry = date(2026, 2, 26)
    provider = UpstoxDerivativesData(
        access_token="test-token",
        symbol="NIFTY 50",
        from_date=str(index[0].date()),
        to_date=str(index[-1].date()),
        timeframe="5m",
        underlying_candles=underlying,
        allow_synthetic_option_pricing=True,
    )
    provider._contract_expiries["NSE_FO|1|26-02-2026"] = expiry
    provider._contract_specs["NSE_FO|1|26-02-2026"] = {
        "option_type": "CE",
        "strike": 20020.0,
    }
    provider._price_at = AsyncMock(
        side_effect=HistoricalMarketDataError(
            "No Upstox candle exists for contract NSE_FO|1|26-02-2026."
        )
    )
    try:
        synthetic = asyncio.run(
            provider.price_at("NSE_FO|1|26-02-2026", timestamp)
        )
        assert synthetic > 0
        summary = provider.synthetic_option_pricing_summary()
        assert summary["used"] is True
        assert summary["synthetic_price_lookups"] == 1
    finally:
        asyncio.run(provider.close())

    strict_provider = UpstoxDerivativesData(
        access_token="test-token",
        symbol="NIFTY 50",
        from_date=str(index[0].date()),
        to_date=str(index[-1].date()),
        timeframe="5m",
        underlying_candles=underlying,
    )
    strict_provider._contract_expiries["NSE_FO|1|26-02-2026"] = expiry
    strict_provider._contract_specs["NSE_FO|1|26-02-2026"] = {
        "option_type": "CE",
        "strike": 20020.0,
    }
    strict_provider._price_at = AsyncMock(
        side_effect=HistoricalMarketDataError(
            "No Upstox candle exists for contract NSE_FO|1|26-02-2026."
        )
    )
    try:
        with pytest.raises(HistoricalMarketDataError, match="No Upstox candle exists"):
            asyncio.run(
                strict_provider.price_at("NSE_FO|1|26-02-2026", timestamp)
            )
    finally:
        asyncio.run(strict_provider.close())
