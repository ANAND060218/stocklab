from __future__ import annotations

import json
import random
from datetime import date, time

import pytest
from sqlalchemy import (
    Column,
    Integer,
    MetaData,
    String,
    Table,
    create_engine,
    select,
    type_coerce,
)
from sqlalchemy import (
    Enum as SqlEnum,
)

from algoverse_unified_engine import AlgoverseEngine
from backend.app.backtest.financial import (
    calculate_published_charges as calculate_legacy_published_charges,
)
from backend.app.costs.charges import (
    ChargeConfigurationError,
    calculate_published_charges,
    calculate_round_trip,
    validate_charge_profile,
)
from backend.app.execution.slippage import (
    SlippageModel,
    apply_slippage,
    slippage_cost,
)
from backend.app.execution.upstox_charge_calculator import (
    calculate_execution_charges,
)
from backend.app.market.calendar import (
    DataUnavailableError,
    ExchangeCalendar,
)
from backend.app.models.enums import (
    ExitReason,
    ExitReasonEnum,
    is_actual_quote_provenance,
    to_db_exit_reason,
)
from backend.app.risk.charge_calculator import ChargeCalculator


def test_new_exit_reasons_read_from_existing_sqlite_enum_columns():
    metadata = MetaData()
    legacy_table = Table(
        "sl_paper_trades",
        metadata,
        Column("id", Integer, primary_key=True),
        Column("exit_reason", String(16)),
    )
    engine = create_engine("sqlite://")
    try:
        metadata.create_all(engine)
        with engine.begin() as connection:
            connection.execute(
                legacy_table.insert().values(exit_reason="EMERGENCY_UNWIND")
            )
            reason = connection.execute(
                select(
                    type_coerce(
                        legacy_table.c.exit_reason,
                        SqlEnum(ExitReasonEnum),
                    )
                )
            ).scalar_one()
    finally:
        engine.dispose()

    assert reason is ExitReasonEnum.EMERGENCY_UNWIND


def test_D46_only_actual_quote_provenance_is_accepted():
    assert is_actual_quote_provenance("ACTUAL_UPSTOX_QUOTE")
    assert is_actual_quote_provenance("ACTUAL_BID_ASK")
    assert is_actual_quote_provenance("ACTUAL_LTP_ESTIMATE")
    for rejected in (
        "CONFIGURED_MODEL",
        "THEORETICAL",
        "HISTORICAL_OHLC_ESTIMATE",
        "UNAVAILABLE",
        "ACTUAL_UNRECOGNIZED",
        None,
    ):
        assert not is_actual_quote_provenance(rejected)


def test_exit_reason_enum_has_total_db_mapping_and_display_labels():
    for reason in ExitReason:
        mapped = to_db_exit_reason(reason)
        assert isinstance(mapped, ExitReasonEnum)
        assert mapped.value == reason.value
        assert reason.display_label()


def test_D11_slippage_applies_to_both_fills():
    model = SlippageModel(mode="fixed_points", value=0.05, min_tick=0.05)

    buy_fill = apply_slippage("BUY", 100.0, model=model)
    sell_fill = apply_slippage("SELL", 100.0, model=model)

    assert buy_fill == 100.05
    assert sell_fill == 99.95
    # Two units lose ₹0.05 on entry and ₹0.05 on exit: 2 * (0.05 + 0.05).
    assert slippage_cost(
        entry_fill=100.05,
        exit_fill=99.95,
        market_entry=100.0,
        market_exit=100.0,
        quantity=2,
    ) == pytest.approx(0.2)


def test_legacy_numeric_slippage_normalizes_to_fixed_points():
    engine = AlgoverseEngine({"cases": [], "slippage": 0.05})

    assert engine.slippage_model.mode == "fixed_points"
    assert engine.slippage_model.value == 0.05


def test_D23_calendar_adjusts_holiday_expiry_and_uses_special_session(tmp_path):
    payload = {
        "schema_version": 1,
        "exchange": "NSE",
        "year": 2026,
        "source": "deterministic unit-test fixture",
        "needs_verification": False,
        "weekend_days": [5, 6],
        "holidays": [{
            "date": "2026-01-06",
            "source": "deterministic unit-test fixture",
            "needs_verification": False,
        }],
        "special_sessions": [{
            "date": "2026-01-07",
            "open": "10:00",
            "close": "13:00",
            "source": "deterministic unit-test fixture",
            "needs_verification": False,
        }],
    }
    (tmp_path / "nse_holidays_2026.json").write_text(
        json.dumps(payload),
        encoding="utf-8",
    )
    calendar = ExchangeCalendar(data_dir=tmp_path, strict=True)

    assert not calendar.is_trading_day(date(2026, 1, 6), "NSE")
    assert calendar.previous_trading_day(date(2026, 1, 6), "NSE") == date(2026, 1, 5)
    assert calendar.next_trading_day(date(2026, 1, 5), "NSE") == date(2026, 1, 7)
    assert calendar.session_hours(date(2026, 1, 7), "NSE") == (
        time(10, 0),
        time(13, 0),
    )


def test_unverified_calendar_and_missing_contract_facts_fail_closed_in_strict_mode():
    calendar = ExchangeCalendar(strict=True)

    with pytest.raises(DataUnavailableError, match="needs verification"):
        calendar.is_trading_day(date(2026, 1, 5), "NSE")
    with pytest.raises(DataUnavailableError, match="lot size"):
        calendar.lot_size("NIFTY", date(2026, 1, 5))
    with pytest.raises(DataUnavailableError, match="strike step"):
        calendar.strike_step("NIFTY", date(2026, 1, 5))
    with pytest.raises(DataUnavailableError, match="expiry"):
        calendar.expiries("NIFTY", date(2026, 1, 1), date(2026, 1, 31))
    with pytest.raises(DataUnavailableError, match="needs verification"):
        calendar.validate_reference_data(strict=True)


def test_unverified_charge_profile_is_explicit_and_strict_validation_rejects_it():
    assert validate_charge_profile(strict=False)["status"] == "UNVERIFIED"
    with pytest.raises(ChargeConfigurationError, match="verification"):
        validate_charge_profile(strict=True)
    with pytest.raises(ChargeConfigurationError, match="verification"):
        calculate_published_charges(
            1_000,
            side="BUY",
            trade_date=date(2026, 4, 15),
            segment="Option",
            strategy_type="intraday",
            exchange="NSE",
            strict_reference_data=True,
        )


def test_D12_financial_shim_requires_explicit_unconfigured_opt_in():
    inputs = {
        "turnover": 1_000,
        "side": "BUY",
        "trade_date": date(2026, 4, 15),
        "segment": "Option",
        "strategy_type": "intraday",
        "exchange": None,
    }

    with pytest.raises(ChargeConfigurationError, match="exchange"):
        calculate_legacy_published_charges(**inputs)

    allowed = calculate_legacy_published_charges(
        **inputs,
        allow_unconfigured=True,
    )
    assert allowed["total"] is None
    assert allowed["cost_basis"] == "UNCONFIGURED"


def test_monthly_expiry_iteration_advances_when_first_expiry_precedes_range(tmp_path):
    (tmp_path / "expiry_rules.json").write_text(json.dumps({
        "schema_version": 1,
        "needs_verification": False,
        "records": [{
            "underlying": "TEST",
            "exchange": "NSE",
            "effective_from": "2026-01-01",
            "effective_to": None,
            "weekly_weekday": 1,
            "monthly_rule": {"kind": "last_weekday", "weekday": 0},
            "needs_verification": False,
        }],
    }), encoding="utf-8")
    (tmp_path / "nse_holidays_2026.json").write_text(json.dumps({
        "schema_version": 1,
        "exchange": "NSE",
        "year": 2026,
        "needs_verification": False,
        "weekend_days": [5, 6],
        "holidays": [],
        "special_sessions": [],
    }), encoding="utf-8")

    calendar = ExchangeCalendar(data_dir=tmp_path, strict=True)

    assert calendar.expiries(
        "TEST",
        date(2026, 1, 27),
        date(2026, 2, 10),
    ) == [
        date(2026, 1, 27),
        date(2026, 2, 3),
        date(2026, 2, 10),
    ]


@pytest.mark.parametrize(
    ("segment", "strategy_type", "side", "expected_total"),
    [
        # ₹10,000 turnover: ₹10 brokerage + ₹0.307 exchange + ₹0.00001 IPFT.
        # GST = 18% * (10 + 0.307 + 0.00001); add ₹0.30 stamp and ₹0.01 SEBI.
        ("Equity", "intraday", "BUY", 12.47),
        # Delivery BUY: ₹20 brokerage + ₹10 STT + ₹0.307 exchange;
        # GST = 18% * (20 + 0.307 + 0.00001); add ₹1.50 stamp + ₹0.01 SEBI.
        ("Equity", "delivery", "BUY", 35.47),
        # Option SELL: ₹20 brokerage + ₹15 STT + ₹3.553 exchange;
        # GST = 18% * (20 + 3.553 + 0.00001); add ₹0.01 SEBI.
        ("Option", "intraday", "SELL", 42.80),
        # Futures SELL: ₹5 brokerage + ₹5 STT + ₹0.183 exchange;
        # GST = 18% * (5 + 0.183 + 0.00001); add ₹0.01 SEBI.
        ("Futures", "intraday", "SELL", 11.13),
    ],
)
def test_profile_gst_base_hand_calculation(
    segment,
    strategy_type,
    side,
    expected_total,
):
    result = calculate_published_charges(
        10_000,
        side=side,
        trade_date=date(2026, 4, 15),
        segment=segment,
        strategy_type=strategy_type,
        exchange="NSE",
    )

    assert result["total"] == expected_total


def test_unknown_charge_configuration_is_loud_unless_explicitly_allowed():
    inputs = {
        "turnover": 1000,
        "side": "SELL",
        "trade_date": date(2026, 4, 15),
        "segment": "Equity",
        "strategy_type": "delivery",
        "exchange": "BSE",
    }
    with pytest.raises(ChargeConfigurationError, match="exchange_transaction"):
        calculate_published_charges(**inputs)

    allowed = calculate_published_charges(**inputs, allow_unconfigured=True)
    assert allowed["total"] is None
    assert allowed["cost_basis"] == "UNCONFIGURED"
    assert allowed["warnings"]


def test_round_trip_charges_use_each_fill_and_each_leg_date():
    legs = [{
        "entry_date": date(2026, 3, 31),
        "exit_date": date(2026, 4, 1),
        "segment": "Option",
        "strategy_type": "intraday",
        "exchange": "NSE",
        "action": "BUY",
        "quantity": 2,
        "entry_fill": {"fill_price": 100.0},
        "exit_fill": {"fill_price": 110.0},
    }]
    result = calculate_round_trip(legs)

    assert result["legs"][0]["entry"]["stt"] == 0
    assert result["legs"][0]["exit"]["stt"] == 0.33
    assert result["total"] == pytest.approx(
        result["legs"][0]["entry"]["total"]
        + result["legs"][0]["exit"]["total"]
    )


def test_D48_charge_adapters_agree_for_fifty_deterministic_fills():
    rng = random.Random(20261114)
    segments = (
        ("Equity", "intraday", "equity", "INTRADAY"),
        ("Equity", "delivery", "equity", "DELIVERY"),
        ("Option", "intraday", "options", "OPTIONS"),
        ("Futures", "intraday", "futures", "FUTURES"),
    )
    trade_date = date(2026, 4, 15)

    for index in range(50):
        segment, strategy_type, instrument_type, product = segments[index % 4]
        quantity = rng.randint(1, 100)
        price = round(rng.uniform(1, 500), 2)
        side = rng.choice(("BUY", "SELL"))
        turnover = quantity * price
        financial_total = calculate_published_charges(
            turnover,
            side=side,
            trade_date=trade_date,
            segment=segment,
            strategy_type=strategy_type,
            exchange="NSE",
            include_demat_charge=False,
        )["total"]
        upstox_total = calculate_execution_charges(
            side=side,
            quantity=quantity,
            price=price,
            product=product,
            instrument_type=instrument_type,
            exchange="NSE",
            timestamp=trade_date,
        ).total_charges
        risk_total = ChargeCalculator.calculate_exit_charges(
            side=side,
            quantity=quantity,
            price=price,
            product=product,
            instrument_type=instrument_type,
            exchange="NSE",
            timestamp=trade_date,
        ).total_charges

        assert upstox_total == financial_total, f"upstox fill {index}"
        assert risk_total == financial_total, f"risk fill {index}"
        assert risk_total >= 0


def test_D101_charge_adapters_reject_missing_or_invalid_dates():
    with pytest.raises(ValueError, match="timestamp"):
        calculate_execution_charges(
            side="BUY",
            quantity=1,
            price=100,
            instrument_type="options",
        )
    with pytest.raises(ValueError, match="date"):
        ChargeCalculator.calculate_entry_charges(
            side="BUY",
            quantity=1,
            price=100,
            timestamp="not-a-date",
        )
