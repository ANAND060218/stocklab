import asyncio
import json

import pytest

from backend.app.market_data.metadata_snapshots import (
    MarketDataSnapshotError,
    load_market_data_snapshot,
    save_market_data_snapshot,
)
from backend.app.market_data.upstox_derivatives import (
    HistoricalMarketDataError,
    UpstoxDerivativesData,
)
from datetime import date


class NoNetworkClient:
    async def get(self, *_args, **_kwargs):
        raise AssertionError("snapshot replay must not request live metadata")


def _snapshot_payload():
    return {
        "snapshot_schema_version": UpstoxDerivativesData.snapshot_schema_version,
        "resolver_version": UpstoxDerivativesData.resolver_version,
        "strategy_schema_version": 1,
        "provider": "upstox",
        "symbol": "NIFTY 50",
        "underlying_key": "NSE_INDEX|Nifty 50",
        "expiries": ["2026-10-27"],
        "contracts": {
            "option|2026-10-27": [{
                "instrument_key": "NSE_FO|51354|27-10-2026",
                "underlying_key": "NSE_INDEX|Nifty 50",
                "instrument_type": "CE",
                "strike_price": 23050,
                "lot_size": 65,
                "expiry": "2026-10-27",
                "weekly": True,
            }]
        },
        "contract_sources": {
            "option|2026-10-27": "Upstox /expired-instruments/option/contract"
        },
        "instrument_master": [],
    }


def test_snapshot_is_content_addressed_and_rejects_modified_content(tmp_path):
    payload = _snapshot_payload()

    snapshot_hash = save_market_data_snapshot(payload, tmp_path)

    assert load_market_data_snapshot(snapshot_hash, tmp_path) == payload
    assert save_market_data_snapshot(payload, tmp_path) == snapshot_hash

    path = tmp_path / f"{snapshot_hash}.json"
    document = json.loads(path.read_text(encoding="utf-8"))
    document["payload"]["symbol"] = "BANKNIFTY"
    path.write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(MarketDataSnapshotError, match="failed content verification"):
        load_market_data_snapshot(snapshot_hash, tmp_path)


def test_snapshot_replay_uses_only_stored_expiries_and_contracts():
    payload = _snapshot_payload()
    provider = UpstoxDerivativesData(
        "test-token",
        "NIFTY 50",
        "2026-10-15",
        "2026-11-13",
        "5m",
        client=NoNetworkClient(),
        metadata_snapshot=payload,
        strategy_schema_version=1,
    )

    async def replay():
        expiries = await provider._expiries()
        selected, contracts, reason = await provider._select_option_expiry(
            "NEAREST_EXPIRY",
            date(2026, 10, 21),
            expiries,
        )
        return selected, contracts, reason

    try:
        selected, contracts, reason = asyncio.run(replay())
        assert selected == date(2026, 10, 27)
        assert contracts[0]["instrument_key"] == "NSE_FO|51354|27-10-2026"
        assert "nearest provider-listed expiry" in reason
        assert provider.metadata_snapshot_payload() == payload
    finally:
        asyncio.run(provider.close())


def test_repeated_snapshot_replay_selects_identical_option_contracts():
    payload = _snapshot_payload()

    async def resolve_once():
        provider = UpstoxDerivativesData(
            "test-token",
            "NIFTY 50",
            "2026-10-15",
            "2026-11-13",
            "5m",
            client=NoNetworkClient(),
            metadata_snapshot=payload,
            strategy_schema_version=1,
        )
        try:
            expiry, contracts, reason = await provider._select_option_expiry(
                "NEAREST_EXPIRY",
                date(2026, 10, 21),
                await provider._expiries(),
            )
            return expiry, contracts, reason
        finally:
            await provider.close()

    first = asyncio.run(resolve_once())
    second = asyncio.run(resolve_once())

    assert first == second


def test_snapshot_replay_blocks_missing_contract_metadata():
    payload = _snapshot_payload()
    payload["contracts"] = {}
    provider = UpstoxDerivativesData(
        "test-token",
        "NIFTY 50",
        "2026-10-15",
        "2026-11-13",
        "5m",
        client=NoNetworkClient(),
        metadata_snapshot=payload,
    )

    try:
        with pytest.raises(HistoricalMarketDataError, match="no option contracts"):
            asyncio.run(provider._contract_list("option", date(2026, 10, 27)))
    finally:
        asyncio.run(provider.close())


def test_snapshot_replay_rejects_different_resolver_version():
    payload = _snapshot_payload()
    payload["resolver_version"] = "old-version"

    with pytest.raises(HistoricalMarketDataError, match="different resolver version"):
        UpstoxDerivativesData(
            "test-token",
            "NIFTY 50",
            "2026-10-15",
            "2026-11-13",
            "5m",
            client=NoNetworkClient(),
            metadata_snapshot=payload,
        )
