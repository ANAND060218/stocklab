from datetime import datetime
from zoneinfo import ZoneInfo

from backend.app.market_data.upstox_options import build_option_chain_response


def _side(oi, previous_oi, ltp, close, iv=20.0, delta=0.25):
    return {
        "instrument_key": "NSE_FO|contract",
        "market_data": {
            "oi": oi,
            "prev_oi": previous_oi,
            "ltp": ltp,
            "close_price": close,
            "volume": 500,
        },
        "option_greeks": {
            "delta": delta,
            "gamma": 0.01,
            "theta": -2.0,
            "vega": 1.5,
            "iv": iv,
        },
    }


def _row(strike, call_oi, put_oi, spot=101.0, call_ltp=5.0, put_ltp=6.0):
    return {
        "strike_price": strike,
        "underlying_spot_price": spot,
        "call_options": _side(call_oi, call_oi - 20, call_ltp, call_ltp - 0.5),
        "put_options": _side(put_oi, put_oi + 10, put_ltp, put_ltp - 0.5, 22.0, -0.25),
    }


def test_chain_calculates_oi_metrics_max_pain_and_atm_straddle():
    retrieved_at = datetime(2025, 2, 1, 12, 0, tzinfo=ZoneInfo("Asia/Kolkata"))
    response = build_option_chain_response(
        "NIFTY",
        [
            _row(90, 10, 100),
            _row(100, 100, 100),
            _row(110, 100, 10),
        ],
        "2025-02-13",
        previous_spot_close=100.0,
        retrieved_at=retrieved_at,
    )

    assert response["atm_strike"] == 100
    assert response["pcr"] == 1.0
    assert response["max_pain"] == 100
    assert response["total_call_oi_change"] == 60
    assert response["total_put_oi_change"] == -30
    assert response["atm_straddle_premium"] == 11.0
    assert response["atm_straddle_change"] == 1.0
    assert response["atm_iv"] == 21.0
    assert response["atm_iv_skew_put_minus_call"] == 2.0
    assert response["strikes"][1]["strike_pcr"] == 1.0
    assert response["strikes"][1]["call_oi_interpretation"] == "long_buildup"
    assert response["strikes"][1]["put_oi_interpretation"] == "short_covering"
    assert response["data_provenance"]["provider"] == "Upstox"
    assert response["data_provenance"]["is_approximation"] is False


def test_missing_previous_oi_and_previous_spot_do_not_create_change_or_labels():
    row = _row(100, 100, 120)
    row["call_options"]["market_data"]["prev_oi"] = None
    response = build_option_chain_response("NIFTY", [row], "2025-02-13")

    assert response["total_call_oi_change"] is None
    assert response["strikes"][0]["call_oi_change"] is None
    assert response["strikes"][0]["call_oi_interpretation"] is None
    assert response["oi_interpretation_status"] == "unavailable_previous_underlying_close"
    assert response["iv_rank"]["status"] == "unsupported"
    assert response["iv_percentile"]["status"] == "unsupported"
