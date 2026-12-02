"""Predefined Algoverse strategies using the existing backtest configuration schema."""

from __future__ import annotations

from copy import deepcopy
from typing import Any


def _condition(
    lhs: str,
    operator: str,
    *,
    rhs_type: str = "value",
    rhs_value: Any = None,
    rhs_indicator: str | None = None,
    join: str = "AND",
    rhs_upper_value: float | None = None,
    lookback: int | None = None,
) -> dict[str, Any]:
    condition: dict[str, Any] = {
        "lhs": lhs,
        "op": operator,
        "rhs_type": rhs_type,
        "join": join,
    }
    if rhs_type == "indicator":
        condition["rhs_indicator"] = rhs_indicator
    else:
        condition["rhs_value"] = rhs_value
    if rhs_upper_value is not None:
        condition["rhs_upper_value"] = rhs_upper_value
    if lookback is not None:
        condition["lookback"] = lookback
    return condition


def _profile_conditions(profile: str) -> list[dict[str, Any]]:
    if profile == "bullish":
        conditions = [
            _condition("EMA 9", "Crosses Above", rhs_type="indicator", rhs_indicator="EMA 21"),
            _condition("RSI (14)", ">", rhs_value=50),
            _condition(
                "Current Candle Close",
                ">",
                rhs_type="indicator",
                rhs_indicator="Supertrend (10, 3)",
            ),
        ]
    elif profile == "bearish":
        conditions = [
            _condition("EMA 9", "Crosses Below", rhs_type="indicator", rhs_indicator="EMA 21"),
            _condition("RSI (14)", "<", rhs_value=50),
            _condition(
                "Current Candle Close",
                "<",
                rhs_type="indicator",
                rhs_indicator="Supertrend (10, 3)",
            ),
        ]
    elif profile == "neutral":
        conditions = [
            _condition("ADX (14)", "<", rhs_value=25),
            _condition("RSI (14)", "BETWEEN", rhs_value=40, rhs_upper_value=60),
        ]
    elif profile == "high_volatility":
        conditions = [
            _condition("ATR (14)", "RISING", rhs_value=None, lookback=3),
        ]
    else:
        conditions = []

    conditions.append(_condition("Time", ">=", rhs_value="09:30"))
    for index, condition in enumerate(conditions, start=1):
        condition["id"] = f"entry_{index}"
    return conditions


def _case(
    name: str,
    profile: str,
    legs: list[dict[str, Any]],
) -> dict[str, Any]:
    exit_conditions = []
    if profile in {"bullish", "bearish"}:
        operator = "Crosses Below" if profile == "bullish" else "Crosses Above"
        exit_conditions.append(
            _condition(
                "Current Candle Close",
                operator,
                rhs_type="indicator",
                rhs_indicator="Supertrend (10, 3)",
                join="OR",
            )
        )
    exit_conditions.append(_condition("Time", ">=", rhs_value="15:15"))
    for index, condition in enumerate(exit_conditions, start=1):
        condition["id"] = f"exit_{index}"
    return {
        "case_id": 1,
        "name": name,
        "entry_when": _profile_conditions(profile),
        "exit_when": exit_conditions,
        "legs": deepcopy(legs),
    }


def _leg(
    leg_id: int,
    action: str,
    option_type: str,
    strike_selection: str,
    *,
    lots: int = 1,
    expiry: str = "NEAREST_EXPIRY",
) -> dict[str, Any]:
    return {
        "leg_id": leg_id,
        "segment": "Option",
        "action": action,
        "option_type": option_type,
        "strike_selection": strike_selection,
        "expiry": expiry,
        "lots": lots,
        "stop_loss_pct": 25.0,
        "take_profit_pct": 50.0,
    }


def _template(
    template_id: str,
    name: str,
    *,
    category: str,
    outlook: str,
    volatility: str,
    risk: str,
    risk_description: str,
    purpose: str,
    ideal_conditions: str,
    when_to_use: str,
    when_to_avoid: str,
    profile: str,
    legs: list[dict[str, Any]],
    strike_relationship: str,
    expiry_relationship: str = (
        "All legs use the nearest valid listed expiry, whether weekly or monthly."
    ),
    risk_warning: str | None = None,
    alternate_configuration: str | None = None,
) -> dict[str, Any]:
    return {
        "schema_version": 2,
        "id": template_id,
        "name": name,
        "folder": f"Predefined / {category.title()}",
        "description": purpose,
        "instrument": "NIFTY 50",
        "strategy_type": "intraday",
        "timeframe": "5m",
        "capital": 100000.0,
        "pricing_mode": "historical",
        "transaction_costs": {"exchange": "NSE"},
        "trading_window": {"start_time": "09:30", "end_time": "14:30"},
        "risk_management": {
            "max_transactions_per_day": 1,
            "transaction_sl_pct": 25.0,
            "transaction_tp_pct": 50.0,
        },
        "features": {
            "trailing_stop_loss": False,
            "re_entry": False,
            "re_execute": False,
            "move_sl_to_cost": False,
        },
        "cases": [_case(name, profile, legs)],
        "strategy_metadata": {
            "version": 1,
            "category": category,
            "market_outlook": outlook,
            "volatility_outlook": volatility,
            "risk_profile": risk,
            "maximum_theoretical_risk": risk_description,
            "purpose": purpose,
            "ideal_market_conditions": ideal_conditions,
            "when_to_use": when_to_use,
            "when_to_avoid": when_to_avoid,
            "entry_profile": profile,
            "leg_count": len(legs),
            "strike_relationship": strike_relationship,
            "expiry_relationship": expiry_relationship,
            "risk_acknowledgement_required": risk_warning is not None,
            "risk_warning": risk_warning,
            "alternate_configuration": alternate_configuration,
        },
    }


PREDEFINED_ALGOVERSE_TEMPLATES = [
    _template(
        "long_call", "Long Call", category="directional", outlook="Bullish",
        volatility="Benefits from rising volatility", risk="Limited risk",
        risk_description="Limited to the premium paid.",
        purpose="Buy a call to participate in a bullish move.",
        ideal_conditions="Strong bullish breakout with positive momentum.",
        when_to_use="When bullish trend confirmation is present.",
        when_to_avoid="Sideways markets or when implied volatility makes premiums expensive.",
        profile="bullish", legs=[_leg(1, "Buy", "CE", "ATM")],
        strike_relationship="ATM call; ITM 1 can be selected in the leg editor.",
    ),
    _template(
        "long_put", "Long Put", category="directional", outlook="Bearish",
        volatility="Benefits from rising volatility", risk="Limited risk",
        risk_description="Limited to the premium paid.",
        purpose="Buy a put to participate in a bearish move.",
        ideal_conditions="Bearish breakdown with negative momentum.",
        when_to_use="When bearish trend confirmation is present.",
        when_to_avoid="Sideways markets or when implied volatility makes premiums expensive.",
        profile="bearish", legs=[_leg(1, "Buy", "PE", "ATM")],
        strike_relationship="ATM put; ITM 1 can be selected in the leg editor.",
    ),
    _template(
        "short_call", "Short Call (Naked)", category="income", outlook="Bearish to neutral",
        volatility="Benefits from falling volatility", risk="Undefined risk",
        risk_description="Unlimited theoretical loss if the underlying rises without bound.",
        purpose="Sell a call to collect premium in a neutral-to-bearish setup.",
        ideal_conditions="Price below resistance without a confirmed bullish breakout.",
        when_to_use="Only with explicit risk controls and sufficient margin.",
        when_to_avoid="Bullish breakouts or when unlimited upside risk is unacceptable.",
        profile="neutral", legs=[_leg(1, "Sell", "CE", "OTM 2")],
        strike_relationship="OTM call; delta selection is deferred to the strike-selection phase.",
        risk_warning="Naked short calls have unlimited theoretical loss and require margin. Continue only if you understand and accept this risk.",
    ),
    _template(
        "short_put", "Short Put (Naked)", category="income", outlook="Bullish to neutral",
        volatility="Benefits from falling volatility", risk="Substantial downside risk",
        risk_description="Substantial loss if the underlying falls; maximum loss is strike less premium, times quantity.",
        purpose="Sell a put to collect premium in a neutral-to-bullish setup.",
        ideal_conditions="Price above support with no confirmed bearish breakdown.",
        when_to_use="Only with explicit risk controls and sufficient margin.",
        when_to_avoid="Bearish breakdowns or when substantial downside risk is unacceptable.",
        profile="neutral", legs=[_leg(1, "Sell", "PE", "OTM 2")],
        strike_relationship="OTM put; delta selection is deferred to the strike-selection phase.",
        risk_warning="Naked short puts can incur substantial losses and require margin. Continue only if you understand and accept this risk.",
    ),
    _template(
        "long_straddle", "Long Straddle", category="volatility", outlook="Direction-neutral",
        volatility="Benefits from a large move and rising volatility", risk="Limited risk",
        risk_description="Limited to the combined premiums paid.",
        purpose="Buy an ATM call and put to benefit from a large move in either direction.",
        ideal_conditions="An anticipated volatility expansion with direction uncertain.",
        when_to_use="When a large move is expected and implied volatility is reasonably priced.",
        when_to_avoid="Quiet markets or when the combined premium is too expensive.",
        profile="high_volatility",
        legs=[_leg(1, "Buy", "CE", "ATM"), _leg(2, "Buy", "PE", "ATM")],
        strike_relationship="Both legs use the same ATM strike.",
    ),
    _template(
        "short_straddle", "Short Straddle", category="income", outlook="Neutral",
        volatility="Benefits from low realized volatility and falling volatility",
        risk="Undefined risk",
        risk_description="Unlimited theoretical loss on a large move in either direction.",
        purpose="Sell ATM call and put to collect premium in a range-bound market.",
        ideal_conditions="Low trend strength and price near a well-established range.",
        when_to_use="Only with defined risk controls, margin, and an exit plan.",
        when_to_avoid="Before major events or when breakout risk is elevated.",
        profile="neutral",
        legs=[_leg(1, "Sell", "CE", "ATM"), _leg(2, "Sell", "PE", "ATM")],
        strike_relationship="Both legs use the same ATM strike.",
        risk_warning="Short straddles have unlimited theoretical loss in either direction and require margin. Continue only if you understand and accept this risk.",
    ),
    _template(
        "long_strangle", "Long Strangle", category="volatility", outlook="Direction-neutral",
        volatility="Benefits from a large move and rising volatility", risk="Limited risk",
        risk_description="Limited to the combined premiums paid.",
        purpose="Buy OTM call and put to benefit from a large move with lower initial premium than a straddle.",
        ideal_conditions="Volatility expansion or an anticipated major move.",
        when_to_use="When direction is uncertain but a large move is expected.",
        when_to_avoid="Range-bound markets with rapid time decay.",
        profile="high_volatility",
        legs=[_leg(1, "Buy", "CE", "OTM 2"), _leg(2, "Buy", "PE", "OTM 2")],
        strike_relationship="Symmetric OTM call and put distances from ATM.",
    ),
    _template(
        "short_strangle", "Short Strangle", category="income", outlook="Neutral",
        volatility="Benefits from low realized volatility and falling volatility",
        risk="Undefined risk",
        risk_description="Unlimited theoretical loss on the call side and substantial downside risk on the put side.",
        purpose="Sell OTM call and put to collect premium in a range-bound market.",
        ideal_conditions="Low ADX, price contained in a range, and no imminent breakout.",
        when_to_use="Only with explicit risk controls; defined-risk wings are safer.",
        when_to_avoid="Trending markets or before major events.",
        profile="neutral",
        legs=[_leg(1, "Sell", "CE", "OTM 2"), _leg(2, "Sell", "PE", "OTM 2")],
        strike_relationship="Symmetric OTM short strikes; protective wings are not included.",
        risk_warning="Short strangles carry substantial/unlimited tail risk and require margin. Continue only if you understand and accept this risk.",
    ),
    _template(
        "bull_call_spread", "Bull Call Spread", category="spread", outlook="Moderately bullish",
        volatility="Lower vega exposure than a long call", risk="Defined risk",
        risk_description="Limited to the net debit paid.",
        purpose="Buy a lower-strike call and sell a higher-strike call to reduce cost.",
        ideal_conditions="Moderately bullish trend with a defined upside target.",
        when_to_use="When bullish but willing to cap maximum profit.",
        when_to_avoid="When an unlimited upside payoff is needed.",
        profile="bullish",
        legs=[_leg(1, "Buy", "CE", "ATM"), _leg(2, "Sell", "CE", "OTM 2")],
        strike_relationship="Long call at ATM; short call 2 available strike intervals higher.",
    ),
    _template(
        "bear_put_spread", "Bear Put Spread", category="spread", outlook="Moderately bearish",
        volatility="Lower vega exposure than a long put", risk="Defined risk",
        risk_description="Limited to the net debit paid.",
        purpose="Buy a higher-strike put and sell a lower-strike put to reduce cost.",
        ideal_conditions="Moderately bearish trend with a defined downside target.",
        when_to_use="When bearish but willing to cap maximum profit.",
        when_to_avoid="When an uncapped downside payoff is needed.",
        profile="bearish",
        legs=[_leg(1, "Buy", "PE", "ATM"), _leg(2, "Sell", "PE", "OTM 2")],
        strike_relationship="Long put at ATM; short put 2 available strike intervals lower.",
    ),
    _template(
        "bull_put_spread", "Bull Put Spread", category="spread", outlook="Moderately bullish to neutral",
        volatility="Credit strategy; benefits from decay", risk="Defined risk",
        risk_description="Limited to strike width less net credit received.",
        purpose="Sell a higher-strike put and buy a lower-strike put for a defined-risk credit.",
        ideal_conditions="Price above support with a bullish or neutral trend.",
        when_to_use="When downside support is expected to hold.",
        when_to_avoid="A confirmed support breakdown.",
        profile="neutral",
        legs=[_leg(1, "Sell", "PE", "OTM 2"), _leg(2, "Buy", "PE", "OTM 4")],
        strike_relationship="Long protective put is 2 intervals below the short put.",
    ),
    _template(
        "bear_call_spread", "Bear Call Spread", category="spread", outlook="Moderately bearish to neutral",
        volatility="Credit strategy; benefits from decay", risk="Defined risk",
        risk_description="Limited to strike width less net credit received.",
        purpose="Sell a lower-strike call and buy a higher-strike call for a defined-risk credit.",
        ideal_conditions="Price below resistance with a bearish or neutral trend.",
        when_to_use="When resistance is expected to hold.",
        when_to_avoid="A confirmed bullish breakout.",
        profile="neutral",
        legs=[_leg(1, "Sell", "CE", "OTM 2"), _leg(2, "Buy", "CE", "OTM 4")],
        strike_relationship="Long protective call is 2 intervals above the short call.",
    ),
    _template(
        "iron_condor", "Iron Condor", category="neutral", outlook="Neutral",
        volatility="Benefits from range-bound, lower-volatility conditions",
        risk="Defined risk",
        risk_description="Maximum loss is the wider wing width less net credit, times quantity.",
        purpose="Combine an OTM put credit spread and an OTM call credit spread.",
        ideal_conditions="Low trend strength and price contained within support/resistance.",
        when_to_use="When expecting the underlying to remain within the short strikes.",
        when_to_avoid="Strong trends or expected volatility expansion.",
        profile="neutral",
        legs=[
            _leg(1, "Buy", "PE", "OTM 4"), _leg(2, "Sell", "PE", "OTM 2"),
            _leg(3, "Sell", "CE", "OTM 2"), _leg(4, "Buy", "CE", "OTM 4"),
        ],
        strike_relationship="Protective wings are 2 intervals beyond the short strikes.",
    ),
    _template(
        "iron_butterfly", "Iron Butterfly", category="neutral", outlook="Neutral",
        volatility="Benefits from range-bound, lower-volatility conditions",
        risk="Defined risk",
        risk_description="Maximum loss is wing width less net credit, times quantity.",
        purpose="Sell ATM call and put and buy OTM wings to define risk.",
        ideal_conditions="Price near a range midpoint with low expected realized volatility.",
        when_to_use="When expecting price to remain near the ATM body.",
        when_to_avoid="Strong directional trends or expected breakout.",
        profile="neutral",
        legs=[
            _leg(1, "Buy", "PE", "OTM 2"), _leg(2, "Sell", "PE", "ATM"),
            _leg(3, "Sell", "CE", "ATM"), _leg(4, "Buy", "CE", "OTM 2"),
        ],
        strike_relationship="Short call and put share ATM strike; protective wings are 2 intervals away.",
    ),
    _template(
        "call_butterfly", "Call Butterfly", category="spread", outlook="Neutral to moderately bullish",
        volatility="Benefits from low volatility and expiry near the body",
        risk="Defined risk",
        risk_description="Maximum loss is the net debit paid.",
        purpose="Use a 1:-2:1 call ratio across symmetric strikes.",
        ideal_conditions="Expecting expiry price near the middle strike.",
        when_to_use="When a target price zone is expected.",
        when_to_avoid="When a large move away from the body is expected.",
        profile="neutral",
        legs=[
            _leg(1, "Buy", "CE", "ITM 2"),
            _leg(2, "Sell", "CE", "ATM", lots=2),
            _leg(3, "Buy", "CE", "OTM 2"),
        ],
        strike_relationship="1:-2:1 call ratio with symmetric wings 2 intervals around ATM.",
    ),
    _template(
        "put_butterfly", "Put Butterfly", category="spread", outlook="Neutral to moderately bearish",
        volatility="Benefits from low volatility and expiry near the body",
        risk="Defined risk",
        risk_description="Maximum loss is the net debit paid.",
        purpose="Use a 1:-2:1 put ratio across symmetric strikes.",
        ideal_conditions="Expecting expiry price near the middle strike.",
        when_to_use="When a target price zone is expected.",
        when_to_avoid="When a large move away from the body is expected.",
        profile="neutral",
        legs=[
            _leg(1, "Buy", "PE", "ITM 2"),
            _leg(2, "Sell", "PE", "ATM", lots=2),
            _leg(3, "Buy", "PE", "OTM 2"),
        ],
        strike_relationship="1:-2:1 put ratio with symmetric wings 2 intervals around ATM.",
    ),
    _template(
        "calendar_spread", "Calendar Spread", category="calendar", outlook="Neutral or moderately directional",
        volatility="Benefits from favorable term structure and near-expiry decay",
        risk="Limited, but not fixed to debit intraday",
        risk_description="Usually limited to the net debit at expiry of the near leg; interim risk depends on volatility and pricing.",
        purpose="Sell a near-expiry option and buy the same option type at a farther expiry.",
        ideal_conditions="Favorable volatility term structure and faster near-expiry decay.",
        when_to_use="When near-term decay is expected to exceed far-term decay.",
        when_to_avoid="Large immediate moves or unfavorable volatility changes.",
        profile="neutral",
        legs=[
            _leg(1, "Sell", "CE", "ATM", expiry="Current Week"),
            _leg(2, "Buy", "CE", "ATM", expiry="Next Week"),
        ],
        strike_relationship="Same ATM strike and option type.",
        expiry_relationship="Short current-week expiry; long next-week expiry, resolved from available contracts.",
        alternate_configuration="Change both legs to PE for a put calendar; do not combine call and put legs in a single calendar.",
    ),
    _template(
        "diagonal_spread", "Diagonal Spread", category="calendar", outlook="Directional",
        volatility="Benefits from favorable volatility and time decay",
        risk="Risk depends on premiums and expiry relationship",
        risk_description="No fixed payoff summary is available until actual contract premiums are selected.",
        purpose="Sell a near-expiry option and buy a farther-expiry option at a different strike.",
        ideal_conditions="Directional trend with favorable time-decay and volatility conditions.",
        when_to_use="When expecting a gradual move and actively managing the short expiry.",
        when_to_avoid="Large adverse moves or inability to manage expiry risk.",
        profile="bullish",
        legs=[
            _leg(1, "Sell", "CE", "OTM 2", expiry="Current Week"),
            _leg(2, "Buy", "CE", "ATM", expiry="Next Week"),
        ],
        strike_relationship="Short call OTM; long call ATM.",
        expiry_relationship="Short current week; long next week.",
        alternate_configuration="For a bearish put diagonal, change both legs to PE and use bearish entry conditions.",
    ),
    _template(
        "ratio_spread", "Ratio Spread (Call)", category="advanced", outlook="Directional",
        volatility="Structure-dependent", risk="Substantial or undefined tail risk",
        risk_description="Short excess options can create substantial or unlimited tail risk.",
        purpose="Buy one ATM call and sell two higher-strike calls.",
        ideal_conditions="Directional view with a carefully assessed payoff and tail risk.",
        when_to_use="Only after reviewing the complete payoff and risk profile.",
        when_to_avoid="When the unhedged tail risk is unacceptable.",
        profile="bullish",
        legs=[_leg(1, "Buy", "CE", "ATM"), _leg(2, "Sell", "CE", "OTM 2", lots=2)],
        strike_relationship="One ATM long call against two OTM short calls.",
        risk_warning="The extra short option can create substantial/unlimited tail risk. Risk controls do not guarantee maximum loss.",
        alternate_configuration="Put ratio: change both legs to PE and use the desired directional profile.",
    ),
    _template(
        "jade_lizard", "Jade Lizard", category="advanced", outlook="Neutral to bullish",
        volatility="Credit strategy; benefits from decay",
        risk="Downside risk; upside risk defined by call wing",
        risk_description="Downside put risk remains substantial; the call spread caps upside risk.",
        purpose="Sell an OTM put and a call credit spread.",
        ideal_conditions="Neutral-to-bullish outlook with sufficient total credit.",
        when_to_use="Only after verifying credit covers the call-spread width if aiming to remove upside risk.",
        when_to_avoid="Downside breakdowns or inadequate credit.",
        profile="neutral",
        legs=[
            _leg(1, "Sell", "PE", "OTM 2"),
            _leg(2, "Sell", "CE", "OTM 2"),
            _leg(3, "Buy", "CE", "OTM 4"),
        ],
        strike_relationship="Short OTM put plus call credit spread with a 2-interval call wing.",
        risk_warning="The short put retains substantial downside risk. A user stop-loss does not cap theoretical loss.",
    ),
    _template(
        "broken_wing_butterfly", "Broken Wing Butterfly (Call)", category="advanced",
        outlook="Directional or neutral", volatility="Structure-dependent",
        risk="Asymmetric risk",
        risk_description="Depends on wing widths and premiums; the wider unbalanced side can have greater loss.",
        purpose="Use a 1:-2:1 call butterfly with unequal wing widths.",
        ideal_conditions="Expected movement toward the body with an intentional asymmetric risk profile.",
        when_to_use="Only after reviewing both payoff wings and breakeven points.",
        when_to_avoid="When the chosen wider wing's potential loss is not acceptable.",
        profile="neutral",
        legs=[
            _leg(1, "Buy", "CE", "ITM 2"),
            _leg(2, "Sell", "CE", "ATM", lots=2),
            _leg(3, "Buy", "CE", "OTM 3"),
        ],
        strike_relationship="1:-2:1 call structure; lower wing is 2 intervals and upper wing 3 intervals.",
        risk_warning="The asymmetric wing can produce materially different losses on each side; review payoff before use.",
        alternate_configuration="For the put version, change all option types to PE and reverse the wing orientation.",
    ),
]



LEGACY_API_TEMPLATES = [
    {
        "id": "flagship_pine_ema_supertrend",
        "name": "⭐ Flagship Pine Script: EMA 9/21 + Supertrend + RSI + VWAP (CE/PE)",
        "folder": "Pine Script 1:1 Port",
        "description": "Exact 1-to-1 Algoverse reproduction of Pine Script Flagship: Case 1 buys ATM CE on EMA 9/21 cross + Supertrend Bullish + RSI > 50 + Close > VWAP. Case 2 buys ATM PE on EMA 9/21 cross down + Supertrend Bearish + RSI < 50 + Close < VWAP. With Trailing SL & Move to Cost.",
        "instrument": "NIFTY 50",
        "strategy_type": "intraday",
        "timeframe": "5m",
        "days": 30,
        "from_date": "2026-10-01",
        "to_date": "2026-11-05",
        "capital": 100000.0,
        "features": {
            "trailing_stop_loss": True,
            "trail_when_pct": 10.0,
            "trail_by_pct": 5.0,
            "re_entry": True,
            "max_re_entries": 2,
            "re_entry_trigger": "on_sl",
            "re_execute": False,
            "move_sl_to_cost": True,
            "move_to_cost_trigger_pct": 15.0
        },
        "trading_window": {
            "start_time": "09:30",
            "end_time": "15:00"
        },
        "risk_management": {
            "max_transactions_per_day": 3,
            "transaction_sl_pct": 20.0,
            "transaction_tp_pct": 50.0,
            "daily_max_profit": 25000,
            "daily_max_loss": -15000
        },
        "cases": [
            {
                "case_id": 1,
                "name": "Case 1: Bullish CE Entry (EMA 9/21 Cross + Supertrend + RSI + VWAP)",
                "entry_when": [
                    {"lhs": "EMA 9", "op": "Crosses Above", "rhs_type": "indicator", "rhs_indicator": "EMA 21", "join": "AND"},
                    {"lhs": "Current Candle Close", "op": ">", "rhs_type": "indicator", "rhs_indicator": "Supertrend (10, 3)", "join": "AND"},
                    {"lhs": "RSI (14)", "op": ">", "rhs_type": "value", "rhs_value": 50, "join": "AND"},
                    {"lhs": "Current Candle Close", "op": ">", "rhs_type": "indicator", "rhs_indicator": "VWAP", "join": "AND"},
                    {"lhs": "Time", "op": ">=", "rhs_type": "value", "rhs_value": "09:30"}
                ],
                "exit_when": [
                    {"lhs": "Current Candle Close", "op": "Crosses Below", "rhs_type": "indicator", "rhs_indicator": "Supertrend (10, 3)", "join": "OR"},
                    {"lhs": "Time", "op": ">=", "rhs_type": "value", "rhs_value": "15:00"}
                ],
                "legs": [
                    {
                        "leg_id": 1,
                        "segment": "Option",
                        "action": "Buy",
                        "option_type": "CE",
                        "strike_selection": "ATM",
                        "expiry": "NEAREST_EXPIRY",
                        "lots": 1,
                        "stop_loss_pct": 20.0,
                        "take_profit_pct": 50.0
                    }
                ]
            },
            {
                "case_id": 2,
                "name": "Case 2: Bearish PE Entry (EMA 9/21 Cross + Supertrend + RSI + VWAP)",
                "entry_when": [
                    {"lhs": "EMA 9", "op": "Crosses Below", "rhs_type": "indicator", "rhs_indicator": "EMA 21", "join": "AND"},
                    {"lhs": "Current Candle Close", "op": "<", "rhs_type": "indicator", "rhs_indicator": "Supertrend (10, 3)", "join": "AND"},
                    {"lhs": "RSI (14)", "op": "<", "rhs_type": "value", "rhs_value": 50, "join": "AND"},
                    {"lhs": "Current Candle Close", "op": "<", "rhs_type": "indicator", "rhs_indicator": "VWAP", "join": "AND"},
                    {"lhs": "Time", "op": ">=", "rhs_type": "value", "rhs_value": "09:30"}
                ],
                "exit_when": [
                    {"lhs": "Current Candle Close", "op": "Crosses Above", "rhs_type": "indicator", "rhs_indicator": "Supertrend (10, 3)", "join": "OR"},
                    {"lhs": "Time", "op": ">=", "rhs_type": "value", "rhs_value": "15:00"}
                ],
                "legs": [
                    {
                        "leg_id": 1,
                        "segment": "Option",
                        "action": "Buy",
                        "option_type": "PE",
                        "strike_selection": "ATM",
                        "expiry": "NEAREST_EXPIRY",
                        "lots": 1,
                        "stop_loss_pct": 20.0,
                        "take_profit_pct": 50.0
                    }
                ]
            }
        ]
    },
    {
        "id": "iron_condor",
        "name": "Iron Condor (4-Leg Delta Neutral, Nearest Expiry)",
        "folder": "Options Delta-Neutral",
        "description": "Sells ATM Call and Put options and buys OTM wings for defined-risk steady premium decay.",
        "instrument": "NIFTY 50",
        "timeframe": "5m",
        "days": 30,
        "from_date": "2026-10-01",
        "to_date": "2026-11-05",
        "capital": 150000.0,
        "features": {
            "trailing_stop_loss": True,
            "re_entry": True,
            "re_execute": False,
            "move_sl_to_cost": True
        },
        "trading_window": {
            "start_time": "09:20",
            "end_time": "15:14"
        },
        "risk_management": {
            "max_transactions_per_day": 1,
            "transaction_sl_pct": 25.0,
            "transaction_tp_pct": 50.0
        },
        "cases": [
            {
                "case_id": 1,
                "name": "Market Open Condor Entry",
                "entry_when": [
                    {"indicator": "Time", "operator": ">=", "value": "09:20"}
                ],
                "exit_when": [
                    {"indicator": "Time", "operator": ">=", "value": "15:14"}
                ],
                "legs": [
                    {"leg_id": 1, "action": "Buy", "segment": "Option", "expiry": "NEAREST_EXPIRY", "strike_selection": "OTM 2", "option_type": "CE", "lots": 1},
                    {"leg_id": 2, "action": "Sell", "segment": "Option", "expiry": "NEAREST_EXPIRY", "strike_selection": "ATM", "option_type": "CE", "lots": 1},
                    {"leg_id": 3, "action": "Sell", "segment": "Option", "expiry": "NEAREST_EXPIRY", "strike_selection": "ATM", "option_type": "PE", "lots": 1},
                    {"leg_id": 4, "action": "Buy", "segment": "Option", "expiry": "NEAREST_EXPIRY", "strike_selection": "OTM 2", "option_type": "PE", "lots": 1}
                ]
            }
        ]
    },
    {
        "id": "short_straddle",
        "name": "Short Straddle with 25% SL & Move to Cost",
        "folder": "Options Theta Decay",
        "description": "Sells both ATM Call and ATM Put at 09:20 with 25% stop-loss per leg and move-to-cost protection.",
        "instrument": "NIFTY 50",
        "timeframe": "5m",
        "days": 30,
        "from_date": "2026-10-01",
        "to_date": "2026-11-05",
        "capital": 100000.0,
        "features": {
            "trailing_stop_loss": True,
            "re_entry": False,
            "re_execute": False,
            "move_sl_to_cost": True
        },
        "trading_window": {
            "start_time": "09:20",
            "end_time": "15:14"
        },
        "risk_management": {
            "max_transactions_per_day": 1,
            "transaction_sl_pct": 25.0,
            "transaction_tp_pct": 60.0
        },
        "cases": [
            {
                "case_id": 1,
                "name": "Straddle 09:20 Entry",
                "entry_when": [
                    {"indicator": "Time", "operator": ">=", "value": "09:20"}
                ],
                "exit_when": [
                    {"indicator": "Time", "operator": ">=", "value": "15:14"}
                ],
                "legs": [
                    {"leg_id": 1, "action": "Sell", "segment": "Option", "expiry": "NEAREST_EXPIRY", "strike_selection": "ATM", "option_type": "CE", "lots": 1},
                    {"leg_id": 2, "action": "Sell", "segment": "Option", "expiry": "NEAREST_EXPIRY", "strike_selection": "ATM", "option_type": "PE", "lots": 1}
                ]
            }
        ]
    },
    {
        "id": "orb_15m_options",
        "name": "15-Minute Opening Range Breakout (ORB Options)",
        "folder": "Intraday Momentum",
        "description": "Buys ATM Call on high breakout of first 15-minute candle or buys ATM Put on low breakdown.",
        "instrument": "NIFTY 50",
        "timeframe": "5m",
        "days": 30,
        "from_date": "2026-10-01",
        "to_date": "2026-11-05",
        "capital": 100000.0,
        "features": {
            "trailing_stop_loss": True,
            "re_entry": True,
            "re_execute": False,
            "move_sl_to_cost": True
        },
        "trading_window": {
            "start_time": "09:30",
            "end_time": "15:14"
        },
        "risk_management": {
            "max_transactions_per_day": 2,
            "transaction_sl_pct": 20.0,
            "transaction_tp_pct": 50.0
        },
        "cases": [
            {
                "case_id": 1,
                "name": "ORB Long Breakout",
                "entry_when": [
                    {"indicator": "Time", "operator": ">=", "value": "09:30"},
                    {"indicator": "RSI", "operator": ">", "value": 52}
                ],
                "exit_when": [
                    {"indicator": "Time", "operator": ">=", "value": "15:14"}
                ],
                "legs": [
                    {"leg_id": 1, "action": "Buy", "segment": "Option", "expiry": "NEAREST_EXPIRY", "strike_selection": "ATM", "option_type": "CE", "lots": 1}
                ]
            }
        ]
    },
    {
        "id": "dual_case_crossover",
        "name": "Multi-Case Trend Follower (EMA 9/20 + Supertrend)",
        "folder": "Options Multi-Case Momentum",
        "description": "Case 1 buys ATM Call when Close crosses above EMA 20 and Supertrend is Bullish. Case 2 buys ATM Put when Close crosses below EMA 20 and Supertrend is Bearish.",
        "instrument": "NIFTY 50",
        "strategy_type": "intraday",
        "timeframe": "5m",
        "days": 30,
        "from_date": "2026-10-01",
        "to_date": "2026-11-05",
        "capital": 100000.0,
        "features": {
            "trailing_stop_loss": True,
            "re_entry": True,
            "re_execute": False,
            "move_sl_to_cost": True
        },
        "trading_window": {
            "start_time": "09:20",
            "end_time": "15:14"
        },
        "risk_management": {
            "max_transactions_per_day": 2,
            "transaction_sl_pct": 20.0,
            "transaction_tp_pct": 50.0
        },
        "cases": [
            {
                "case_id": 1,
                "name": "Case 1: Bullish Breakout (Buy CE)",
                "entry_when": [
                    {"lhs": "Current Candle Close", "op": "Crosses Above", "rhs_type": "indicator", "rhs_indicator": "EMA 20", "join": "AND"},
                    {"lhs": "RSI (14)", "op": ">", "rhs_type": "value", "rhs_value": 50, "join": "AND"},
                    {"lhs": "Time", "op": ">=", "rhs_type": "value", "rhs_value": "09:20"}
                ],
                "exit_when": [
                    {"lhs": "Current Candle Close", "op": "Crosses Below", "rhs_type": "indicator", "rhs_indicator": "EMA 9", "join": "OR"},
                    {"lhs": "Time", "op": ">=", "rhs_type": "value", "rhs_value": "15:14"}
                ],
                "legs": [
                    {"leg_id": 1, "action": "Buy", "segment": "Option", "expiry": "NEAREST_EXPIRY", "strike_selection": "ATM", "option_type": "CE", "lots": 1, "stop_loss_pct": 20.0, "take_profit_pct": 50.0}
                ]
            },
            {
                "case_id": 2,
                "name": "Case 2: Bearish Breakdown (Buy PE)",
                "entry_when": [
                    {"lhs": "Current Candle Close", "op": "Crosses Below", "rhs_type": "indicator", "rhs_indicator": "EMA 20", "join": "AND"},
                    {"lhs": "RSI (14)", "op": "<", "rhs_type": "value", "rhs_value": 50, "join": "AND"},
                    {"lhs": "Time", "op": ">=", "rhs_type": "value", "rhs_value": "09:20"}
                ],
                "exit_when": [
                    {"lhs": "Current Candle Close", "op": "Crosses Above", "rhs_type": "indicator", "rhs_indicator": "EMA 9", "join": "OR"},
                    {"lhs": "Time", "op": ">=", "rhs_type": "value", "rhs_value": "15:14"}
                ],
                "legs": [
                    {"leg_id": 1, "action": "Buy", "segment": "Option", "expiry": "NEAREST_EXPIRY", "strike_selection": "ATM", "option_type": "PE", "lots": 1, "stop_loss_pct": 20.0, "take_profit_pct": 50.0}
                ]
            }
        ]
    }
]

def get_predefined_algoverse_templates() -> list[dict[str, Any]]:
    """Return isolated template objects so callers cannot mutate the registry."""
    return deepcopy(PREDEFINED_ALGOVERSE_TEMPLATES)


def get_all_algoverse_templates() -> list[dict[str, Any]]:
    """Return registry and legacy API templates from one template source."""
    predefined = get_predefined_algoverse_templates()
    legacy = deepcopy(LEGACY_API_TEMPLATES)
    for template in legacy:
        template.setdefault("schema_version", 2)
        template.setdefault("instrument", "NIFTY 50")
        template.setdefault("strategy_type", "intraday")
        template.setdefault("timeframe", "5m")
        template.setdefault("capital", 100000.0)
        template.setdefault("pricing_mode", "historical")
        template.setdefault("transaction_costs", {"exchange": "NSE"})
    return legacy + predefined
