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
    TIME_EXIT = "TIME_EXIT"
    MANUAL = "MANUAL"
    RISK_LIMIT = "RISK_LIMIT"
    LIQUIDATION = "LIQUIDATION"
