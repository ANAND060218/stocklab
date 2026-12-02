from types import SimpleNamespace

from backend.app.api.strategies import (
    _paper_configuration_edit_blocker,
    _paper_margin_instruments,
    _validate_pine_parameters,
)


def _position(
    *,
    order_id=1,
    instrument_key="NSE_FO|CONTRACT1",
    leg_id="1",
    quantity=65,
    option_type="CE",
    side="BUY",
):
    return SimpleNamespace(
        entry_order_id=order_id,
        instrument_key=instrument_key,
        leg_id=leg_id,
        quantity=quantity,
        option_type=option_type,
        side=side,
    )


def _order(order_id=1, instrument_key="NSE_FO|CONTRACT1", leg_id="1", lot_size=65):
    return SimpleNamespace(
        id=order_id,
        instrument_key=instrument_key,
        leg_id=leg_id,
        lot_size=lot_size,
    )


def test_paper_margin_assembles_each_open_leg_with_side_and_product():
    positions = [
        _position(),
        _position(
            order_id=2,
            instrument_key="NSE_FO|CONTRACT2",
            leg_id="2",
            option_type="PE",
            side="SELL",
        ),
    ]
    orders = [
        _order(),
        _order(order_id=2, instrument_key="NSE_FO|CONTRACT2", leg_id="2"),
    ]

    instruments, reason = _paper_margin_instruments(positions, orders, "I")

    assert reason is None
    assert instruments == [
        {
            "instrument_key": "NSE_FO|CONTRACT1",
            "quantity": 65,
            "product": "I",
            "transaction_type": "BUY",
            "lot_size": 65,
        },
        {
            "instrument_key": "NSE_FO|CONTRACT2",
            "quantity": 65,
            "product": "I",
            "transaction_type": "SELL",
            "lot_size": 65,
        },
    ]


def test_paper_margin_refuses_historical_or_incomplete_option_contracts():
    instruments, reason = _paper_margin_instruments(
        [_position(instrument_key="NSE_FO|CONTRACT1|2026-11-20")],
        [_order(instrument_key="NSE_FO|CONTRACT1|2026-11-20")],
        "I",
    )

    assert instruments == []
    assert "verified Upstox contract" in reason


def test_paper_margin_refuses_position_order_contract_mismatch():
    instruments, reason = _paper_margin_instruments(
        [_position(instrument_key="NSE_FO|POSITION")],
        [_order(instrument_key="NSE_FO|ORDER")],
        "I",
    )

    assert instruments == []
    assert "mismatched position and order contracts" in reason


def test_paper_margin_refuses_fractional_or_non_lot_option_quantities():
    instruments, reason = _paper_margin_instruments(
        [_position(quantity=65.5)],
        [_order()],
        "I",
    )

    assert instruments == []
    assert "invalid quantity" in reason

    instruments, reason = _paper_margin_instruments(
        [_position(quantity=30)],
        [_order()],
        "I",
    )

    assert instruments == []
    assert "contract or lot-size" in reason


def test_paper_configuration_edit_requires_paused_flat_paper_strategy():
    strategy = SimpleNamespace(status="paused")
    instance = SimpleNamespace(status="paused", current_position="FLAT")

    assert _paper_configuration_edit_blocker(
        {"mode": "paper"},
        strategy,
        instance,
        False,
    ) is None
    assert "Pause" in _paper_configuration_edit_blocker(
        {"mode": "paper"},
        SimpleNamespace(status="running"),
        instance,
        False,
    )
    assert "Pause" in _paper_configuration_edit_blocker(
        {"mode": "paper"},
        strategy,
        SimpleNamespace(status="running", current_position="FLAT"),
        False,
    )
    assert "Close all open" in _paper_configuration_edit_blocker(
        {"mode": "paper"},
        strategy,
        instance,
        True,
    )
    assert "Only paper" in _paper_configuration_edit_blocker(
        {"mode": "live"},
        strategy,
        instance,
        False,
    )


def test_pine_parameter_validation_rejects_runtime_breaking_values():
    assert _validate_pine_parameters({
        "ema_fast": 9,
        "ema_slow": 21,
        "slippage_pct": 0.1,
        "use_vwap": True,
        "days_of_week": [0, 2],
    }) is None
    assert "Unsupported Pine parameters" in _validate_pine_parameters({
        "not_a_backtester_parameter": 1,
    })
    assert "greater than zero" in _validate_pine_parameters({"ema_fast": 0})
    assert "days_of_week" in _validate_pine_parameters({"days_of_week": [0, 0]})
