import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

from backend.app.api.trading import _is_dashboard_position, list_positions


def _position(**overrides):
    values = {
        "parent_position_id": None,
        "leg_id": None,
        "option_type": None,
        "strike": None,
        "instrument_key": None,
        "entry_price": 100.0,
        "quantity": 10.0,
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def test_dashboard_hides_algoverse_option_basket_parent_positions():
    config = {
        "source": "algoverse",
        "mode": "paper",
        "strategy_config": {
            "cases": [{"legs": [{"segment": "Option", "option_type": "CE"}]}],
        },
    }

    assert not _is_dashboard_position(_position(entry_price=21.89), config)
    assert not _is_dashboard_position(_position(entry_price=-21.89), config)


def test_dashboard_hides_option_legs_and_nonpositive_entries():
    assert not _is_dashboard_position(
        _position(leg_id="1", parent_position_id="PAPER-GRP-1"),
        None,
    )
    assert not _is_dashboard_position(_position(entry_price=-21.89), None)


def test_dashboard_keeps_valid_single_instrument_positions():
    assert _is_dashboard_position(_position(), None)


def test_positions_endpoint_omits_algoverse_option_basket_parent():
    async def verify():
        position = _position(entry_price=-21.89)
        instrument = SimpleNamespace(symbol="NIFTY 50")
        strategy = SimpleNamespace(config_json={
            "source": "algoverse",
            "mode": "paper",
            "strategy_config": {
                "cases": [{"legs": [{"segment": "Option", "option_type": "CE"}]}],
            },
        })
        result = SimpleNamespace(all=lambda: [(position, instrument, strategy)])
        db = SimpleNamespace(execute=AsyncMock(return_value=result))

        assert await list_positions(db) == []
        db.execute.assert_awaited_once()

    asyncio.run(verify())
