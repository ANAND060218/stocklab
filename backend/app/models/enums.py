"""
StockLab Database Enums
"""

import enum


class ExchangeEnum(str, enum.Enum):
    NSE = "NSE"
    BSE = "BSE"
    MCX = "MCX"


class InstrumentTypeEnum(str, enum.Enum):
    EQUITY = "equity"
    INDEX = "index"
    FUTURES = "futures"
    OPTIONS = "options"


class TimeframeEnum(str, enum.Enum):
    TF_1M = "1m"
    TF_5M = "5m"
    TF_15M = "15m"
    TF_1H = "1h"
    TF_4H = "4h"
    TF_1D = "1d"


class DataSourceEnum(str, enum.Enum):
    YFINANCE = "yfinance"
    GROWW = "groww"
    NSE_LIVE = "nse_live"


class OrderSideEnum(str, enum.Enum):
    BUY = "BUY"
    SELL = "SELL"


class OrderTypeEnum(str, enum.Enum):
    MARKET = "MARKET"
    LIMIT = "LIMIT"
    SL_MARKET = "SL_MARKET"
    SL_LIMIT = "SL_LIMIT"


class OrderStatusEnum(str, enum.Enum):
    CREATED = "CREATED"
    VALIDATED = "VALIDATED"
    SUBMITTING = "SUBMITTING"
    SUBMISSION_UNKNOWN = "SUBMISSION_UNKNOWN"
    ACKNOWLEDGED = "ACKNOWLEDGED"
    SUBMITTED = "SUBMITTED"
    OPEN = "OPEN"
    PARTIALLY_FILLED = "PARTIALLY_FILLED"
    FILLED = "FILLED"
    CANCEL_PENDING = "CANCEL_PENDING"
    CANCELLED = "CANCELLED"
    REJECTED = "REJECTED"
    EXPIRED = "EXPIRED"
    # Legacy / compatibility aliases
    PENDING = "PENDING"
    TRIGGERED = "TRIGGERED"


class PricingProvenanceEnum(str, enum.Enum):
    ACTUAL_UPSTOX_QUOTE = "ACTUAL_UPSTOX_QUOTE"
    ACTUAL_BID_ASK = "ACTUAL_BID_ASK"
    ACTUAL_LTP_ESTIMATE = "ACTUAL_LTP_ESTIMATE"
    HISTORICAL_OHLC_ESTIMATE = "HISTORICAL_OHLC_ESTIMATE"
    UNAVAILABLE = "UNAVAILABLE"


class MultiLegExecutionPolicyEnum(str, enum.Enum):
    EMERGENCY_UNWIND = "EMERGENCY_UNWIND"
    ALLOW_PARTIAL = "ALLOW_PARTIAL"
    WAIT_OR_CANCEL = "WAIT_OR_CANCEL"


class PositionStatusEnum(str, enum.Enum):
    OPEN = "OPEN"
    CLOSED = "CLOSED"
    LIQUIDATED = "LIQUIDATED"


class StrategyStatusEnum(str, enum.Enum):
    STOPPED = "STOPPED"
    RUNNING = "RUNNING"
    PAUSED = "PAUSED"
    ERROR = "ERROR"


class SignalTypeEnum(str, enum.Enum):
    LONG_ENTRY = "LONG_ENTRY"
    LONG_EXIT = "LONG_EXIT"
    SHORT_ENTRY = "SHORT_ENTRY"
    SHORT_EXIT = "SHORT_EXIT"


class ExitReasonEnum(str, enum.Enum):
    SIGNAL = "SIGNAL"
    STOP_LOSS = "STOP_LOSS"
    TAKE_PROFIT = "TAKE_PROFIT"
    TRAILING_SL = "TRAILING_SL"
    MOVE_TO_COST = "MOVE_TO_COST"
    LEG_STOP_LOSS = "LEG_STOP_LOSS"
    LEG_TAKE_PROFIT = "LEG_TAKE_PROFIT"
    DAILY_LOSS = "DAILY_LOSS"
    DAILY_PROFIT = "DAILY_PROFIT"
    TIME_EXIT = "TIME_EXIT"
    MAX_HOLDING = "MAX_HOLDING"
    EXPIRY_SETTLEMENT = "EXPIRY_SETTLEMENT"
    MANUAL = "MANUAL"
    RISK_LIMIT = "RISK_LIMIT"
    EMERGENCY_UNWIND = "EMERGENCY_UNWIND"
    BACKTEST_END = "BACKTEST_END"
    LIQUIDATION = "LIQUIDATION"


class ExitReason(str, enum.Enum):
    SIGNAL = "SIGNAL"
    STOP_LOSS = "STOP_LOSS"
    TAKE_PROFIT = "TAKE_PROFIT"
    TRAILING_SL = "TRAILING_SL"
    MOVE_TO_COST = "MOVE_TO_COST"
    LEG_STOP_LOSS = "LEG_STOP_LOSS"
    LEG_TAKE_PROFIT = "LEG_TAKE_PROFIT"
    DAILY_LOSS = "DAILY_LOSS"
    DAILY_PROFIT = "DAILY_PROFIT"
    TIME_EXIT = "TIME_EXIT"
    MAX_HOLDING = "MAX_HOLDING"
    EXPIRY_SETTLEMENT = "EXPIRY_SETTLEMENT"
    MANUAL = "MANUAL"
    RISK_LIMIT = "RISK_LIMIT"
    EMERGENCY_UNWIND = "EMERGENCY_UNWIND"
    BACKTEST_END = "BACKTEST_END"
    LIQUIDATION = "LIQUIDATION"

    def display_label(self) -> str:
        return _EXIT_REASON_LABELS[self]


_EXIT_REASON_LABELS = {
    ExitReason.SIGNAL: "Strategy signal",
    ExitReason.STOP_LOSS: "Stop loss",
    ExitReason.TAKE_PROFIT: "Take profit",
    ExitReason.TRAILING_SL: "Trailing stop loss",
    ExitReason.MOVE_TO_COST: "Moved to cost",
    ExitReason.LEG_STOP_LOSS: "Leg stop loss",
    ExitReason.LEG_TAKE_PROFIT: "Leg take profit",
    ExitReason.DAILY_LOSS: "Daily loss limit",
    ExitReason.DAILY_PROFIT: "Daily profit limit",
    ExitReason.TIME_EXIT: "Time exit",
    ExitReason.MAX_HOLDING: "Maximum holding period",
    ExitReason.EXPIRY_SETTLEMENT: "Expiry settlement",
    ExitReason.MANUAL: "Manual exit",
    ExitReason.RISK_LIMIT: "Risk limit",
    ExitReason.EMERGENCY_UNWIND: "Emergency unwind",
    ExitReason.BACKTEST_END: "Backtest end",
    ExitReason.LIQUIDATION: "Liquidation",
}


def to_db_exit_reason(reason: ExitReason) -> ExitReasonEnum:
    """Map every engine exit reason to its persisted enum without text matching."""
    if not isinstance(reason, ExitReason):
        raise TypeError("reason must be an ExitReason.")
    return ExitReasonEnum(reason.value)


def is_actual_quote_provenance(value: str | enum.Enum | None) -> bool:
    """Return whether provenance identifies an actual quote rather than a model."""
    normalized = value.value if isinstance(value, enum.Enum) else value
    if not isinstance(normalized, str):
        return False
    return normalized in {
        "ACTUAL_UPSTOX_QUOTE",
        "ACTUAL_BID_ASK",
        "ACTUAL_LTP_ESTIMATE",
    }
