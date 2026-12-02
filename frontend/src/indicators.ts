export type IndicatorType =
  | 'EMA' | 'SMA' | 'WMA' | 'HMA' | 'DEMA' | 'TEMA' | 'VWMA'
  | 'RSI' | 'MACD' | 'STOCH_RSI' | 'STOCH' | 'CCI' | 'WILLIAMS_R'
  | 'ROC' | 'MOMENTUM' | 'TSI' | 'ULTIMATE' | 'AWESOME' | 'TRIX' | 'FISHER'
  | 'ADX' | 'AROON' | 'ATR' | 'BOLLINGER'
  | 'SUPERTREND' | 'ICHIMOKU' | 'PSAR' | 'CHANDELIER' | 'KAMA' | 'VWAP'
  | 'ANCHORED_VWAP' | 'OBV' | 'MFI' | 'CMF' | 'ADL' | 'VOLUME_ROC'
  | 'VOLUME_SMA' | 'VOLUME_EMA' | 'RVOL' | 'VOLUME_PROFILE'
  | 'CVD' | 'BID_ASK_IMBALANCE'
  | 'PIVOT_POINTS' | 'CPR' | 'PREVIOUS_LEVELS' | 'OPENING_RANGE' | 'FIBONACCI'
  | 'SWING_STRUCTURE' | 'FAIR_VALUE_GAP' | 'STRUCTURE_EVENTS' | 'ORDER_BLOCKS' | 'SUPPLY_DEMAND'

export type PriceSource = 'OPEN' | 'HIGH' | 'LOW' | 'CLOSE' | 'HL2' | 'HLC3' | 'OHLC4'

export interface IndicatorSetting {
  id: string
  type: IndicatorType
  enabled: boolean
  color: string
  price_source?: PriceSource
  period?: number
  multiplier?: number
  oversold?: number
  overbought?: number
  fast?: number
  slow?: number
  signal?: number
  tenkan?: number
  kijun?: number
  senkou?: number
  displacement?: number
  step?: number
  max_step?: number
  rsi_period?: number
  stoch_period?: number
  k_smooth?: number
  d_smooth?: number
  long?: number
  short?: number
  medium?: number
  k_smoothing?: 'SMA' | 'EMA'
  d_smoothing?: 'SMA' | 'EMA'
  band_multiplier?: number
  reset?: 'SESSION' | 'DAILY' | 'WEEKLY' | 'MONTHLY' | 'NEVER'
  anchor_timestamp?: string
  bin_size?: number
  value_area_pct?: number
  profile_mode?: 'SESSION' | 'DAILY' | 'WEEKLY' | 'MONTHLY' | 'FIXED_RANGE' | 'VISIBLE_RANGE'
  range_start?: string
  range_end?: string
  method?: 'TRADITIONAL' | 'FIBONACCI' | 'CAMARILLA' | 'WOODIE' | 'DEMARK'
  previous_period?: 'DAY' | 'WEEK' | 'MONTH'
  minutes?: number
  left_bars?: number
  right_bars?: number
  threshold_type?: 'PERCENT' | 'ABSOLUTE' | 'ATR'
  threshold?: number
  atr_period?: number
  mode?: 'SWING' | 'FRACTAL'
  tolerance_type?: 'ABSOLUTE' | 'PERCENT' | 'TICKS'
  tolerance?: number
  tick_size?: number
  min_separation?: number
  lookback?: number
  displacement_atr?: number
  base_bars?: number
  session_timezone?: string
  session_start?: string
}

export const INDICATOR_SETTINGS_KEY = 'stocklab.indicator-settings.v1'

export const DEFAULT_INDICATORS: IndicatorSetting[] = [
  { id: 'ema-9', type: 'EMA', period: 9, price_source: 'CLOSE', enabled: true, color: '#06b6d4' },
  { id: 'ema-21', type: 'EMA', period: 21, price_source: 'CLOSE', enabled: true, color: '#f97316' },
  { id: 'rsi-14', type: 'RSI', period: 14, oversold: 30, overbought: 70, price_source: 'CLOSE', enabled: true, color: '#a78bfa' },
  { id: 'supertrend-10-3', type: 'SUPERTREND', period: 10, multiplier: 3, price_source: 'CLOSE', enabled: true, color: '#10b981' },
  { id: 'vwap', type: 'VWAP', price_source: 'HLC3', band_multiplier: 1, reset: 'SESSION', enabled: true, color: '#eab308' },
]

export const INDICATOR_PRESETS: IndicatorSetting[] = [
  ...[5, 9, 12, 20, 21, 26, 50, 100, 200].map((period) => ({
    id: `ema-${period}`, type: 'EMA' as const, period, enabled: true, color: '#06b6d4',
  })),
  ...[5, 10, 20, 50, 100, 200].map((period) => ({
    id: `sma-${period}`, type: 'SMA' as const, period, enabled: true, color: '#facc15',
  })),
  { id: 'wma-20', type: 'WMA', period: 20, enabled: true, color: '#38bdf8' },
  { id: 'hma-20', type: 'HMA', period: 20, enabled: true, color: '#22d3ee' },
  { id: 'dema-20', type: 'DEMA', period: 20, enabled: true, color: '#818cf8' },
  { id: 'tema-20', type: 'TEMA', period: 20, enabled: true, color: '#c084fc' },
  { id: 'vwma-20', type: 'VWMA', period: 20, enabled: true, color: '#34d399' },
  { id: 'rsi-14', type: 'RSI', period: 14, oversold: 30, overbought: 70, enabled: true, color: '#a78bfa' },
  { id: 'macd-12-26-9', type: 'MACD', fast: 12, slow: 26, signal: 9, enabled: true, color: '#60a5fa' },
  { id: 'stoch-rsi-14-14-3-3', type: 'STOCH_RSI', rsi_period: 14, stoch_period: 14, k_smooth: 3, d_smooth: 3, k_smoothing: 'SMA', d_smoothing: 'SMA', oversold: 20, overbought: 80, enabled: true, color: '#c084fc' },
  { id: 'stoch-14-3-3', type: 'STOCH', period: 14, k_smooth: 3, d_smooth: 3, k_smoothing: 'SMA', d_smoothing: 'SMA', oversold: 20, overbought: 80, enabled: true, color: '#f472b6' },
  { id: 'cci-20', type: 'CCI', period: 20, price_source: 'HLC3', oversold: -100, overbought: 100, enabled: true, color: '#fb923c' },
  { id: 'williams-r-14', type: 'WILLIAMS_R', period: 14, oversold: -80, overbought: -20, enabled: true, color: '#2dd4bf' },
  { id: 'roc-12', type: 'ROC', period: 12, enabled: true, color: '#60a5fa' },
  { id: 'momentum-10', type: 'MOMENTUM', period: 10, enabled: true, color: '#34d399' },
  { id: 'tsi-25-13-7', type: 'TSI', long: 25, short: 13, signal: 7, enabled: true, color: '#a78bfa' },
  { id: 'ultimate-7-14-28', type: 'ULTIMATE', short: 7, medium: 14, long: 28, oversold: 30, overbought: 70, enabled: true, color: '#facc15' },
  { id: 'awesome-5-34', type: 'AWESOME', fast: 5, slow: 34, price_source: 'HL2', enabled: true, color: '#38bdf8' },
  { id: 'trix-15-9', type: 'TRIX', period: 15, signal: 9, enabled: true, color: '#e879f9' },
  { id: 'fisher-9', type: 'FISHER', period: 9, price_source: 'HL2', enabled: true, color: '#f97316' },
  { id: 'adx-14', type: 'ADX', period: 14, enabled: true, color: '#fb923c' },
  { id: 'aroon-25', type: 'AROON', period: 25, enabled: true, color: '#f97316' },
  { id: 'atr-14', type: 'ATR', period: 14, enabled: true, color: '#94a3b8' },
  { id: 'supertrend-10-3', type: 'SUPERTREND', period: 10, multiplier: 3, enabled: true, color: '#10b981' },
  { id: 'ichimoku-9-26-52', type: 'ICHIMOKU', tenkan: 9, kijun: 26, senkou: 52, displacement: 26, enabled: true, color: '#2dd4bf' },
  { id: 'psar-002-02', type: 'PSAR', step: 0.02, max_step: 0.2, enabled: true, color: '#f472b6' },
  { id: 'chandelier-22-3', type: 'CHANDELIER', period: 22, multiplier: 3, enabled: true, color: '#ef4444' },
  { id: 'kama-10-2-30', type: 'KAMA', period: 10, fast: 2, slow: 30, enabled: true, color: '#e879f9' },
  { id: 'bollinger-20-2', type: 'BOLLINGER', period: 20, multiplier: 2, enabled: true, color: '#a3e635' },
  { id: 'vwap', type: 'VWAP', price_source: 'HLC3', band_multiplier: 1, reset: 'SESSION', enabled: true, color: '#eab308' },
  { id: 'anchored-vwap', type: 'ANCHORED_VWAP', price_source: 'HLC3', anchor_timestamp: '', enabled: true, color: '#f59e0b' },
  { id: 'obv', type: 'OBV', enabled: true, color: '#38bdf8' },
  { id: 'mfi-14', type: 'MFI', period: 14, price_source: 'HLC3', oversold: 20, overbought: 80, enabled: true, color: '#a78bfa' },
  { id: 'cmf-20', type: 'CMF', period: 20, enabled: true, color: '#10b981' },
  { id: 'adl', type: 'ADL', enabled: true, color: '#14b8a6' },
  { id: 'volume-roc-14', type: 'VOLUME_ROC', period: 14, enabled: true, color: '#f97316' },
  { id: 'volume-sma-20', type: 'VOLUME_SMA', period: 20, enabled: true, color: '#60a5fa' },
  { id: 'volume-ema-20', type: 'VOLUME_EMA', period: 20, enabled: true, color: '#c084fc' },
  { id: 'rvol-20', type: 'RVOL', period: 20, enabled: true, color: '#eab308' },
  { id: 'volume-profile-session', type: 'VOLUME_PROFILE', bin_size: 0.05, value_area_pct: 70, profile_mode: 'SESSION', enabled: true, color: '#facc15' },
  { id: 'cvd', type: 'CVD', enabled: true, color: '#22c55e' },
  { id: 'bid-ask-imbalance', type: 'BID_ASK_IMBALANCE', enabled: true, color: '#fb7185' },
  { id: 'pivot-traditional', type: 'PIVOT_POINTS', method: 'TRADITIONAL', session_timezone: 'Asia/Kolkata', enabled: true, color: '#facc15' },
  { id: 'pivot-fibonacci', type: 'PIVOT_POINTS', method: 'FIBONACCI', session_timezone: 'Asia/Kolkata', enabled: true, color: '#fbbf24' },
  { id: 'pivot-camarilla', type: 'PIVOT_POINTS', method: 'CAMARILLA', session_timezone: 'Asia/Kolkata', enabled: true, color: '#fb923c' },
  { id: 'pivot-woodie', type: 'PIVOT_POINTS', method: 'WOODIE', session_timezone: 'Asia/Kolkata', enabled: true, color: '#f97316' },
  { id: 'pivot-demark', type: 'PIVOT_POINTS', method: 'DEMARK', session_timezone: 'Asia/Kolkata', enabled: true, color: '#e879f9' },
  { id: 'cpr', type: 'CPR', session_timezone: 'Asia/Kolkata', enabled: true, color: '#c084fc' },
  { id: 'previous-day', type: 'PREVIOUS_LEVELS', previous_period: 'DAY', session_timezone: 'Asia/Kolkata', enabled: true, color: '#38bdf8' },
  { id: 'previous-week', type: 'PREVIOUS_LEVELS', previous_period: 'WEEK', session_timezone: 'Asia/Kolkata', enabled: true, color: '#60a5fa' },
  { id: 'previous-month', type: 'PREVIOUS_LEVELS', previous_period: 'MONTH', session_timezone: 'Asia/Kolkata', enabled: true, color: '#818cf8' },
  { id: 'opening-range-5', type: 'OPENING_RANGE', minutes: 5, session_timezone: 'Asia/Kolkata', session_start: '09:15', enabled: true, color: '#34d399' },
  { id: 'opening-range-15', type: 'OPENING_RANGE', minutes: 15, session_timezone: 'Asia/Kolkata', session_start: '09:15', enabled: true, color: '#10b981' },
  { id: 'fibonacci-swings', type: 'FIBONACCI', left_bars: 3, right_bars: 3, enabled: true, color: '#a78bfa' },
  { id: 'swing-structure', type: 'SWING_STRUCTURE', mode: 'SWING', left_bars: 3, right_bars: 3, threshold_type: 'PERCENT', threshold: 1, atr_period: 14, enabled: true, color: '#f472b6' },
  { id: 'fair-value-gap', type: 'FAIR_VALUE_GAP', enabled: true, color: '#22c55e' },
  { id: 'structure-events', type: 'STRUCTURE_EVENTS', left_bars: 3, right_bars: 3, tolerance_type: 'TICKS', tolerance: 2, tick_size: 0.05, min_separation: 3, enabled: true, color: '#f97316' },
  { id: 'order-blocks', type: 'ORDER_BLOCKS', left_bars: 3, right_bars: 3, lookback: 20, atr_period: 14, displacement_atr: 1.5, min_separation: 3, enabled: true, color: '#ef4444' },
  { id: 'supply-demand', type: 'SUPPLY_DEMAND', base_bars: 3, atr_period: 14, displacement_atr: 1.5, enabled: true, color: '#38bdf8' },
]

export const INDICATOR_TYPES: { type: IndicatorType; label: string; overlay: boolean; category: string }[] = [
  { type: 'EMA', label: 'Exponential Moving Average', overlay: true, category: 'Moving Averages' },
  { type: 'SMA', label: 'Simple Moving Average', overlay: true, category: 'Moving Averages' },
  { type: 'WMA', label: 'Weighted Moving Average', overlay: true, category: 'Moving Averages' },
  { type: 'HMA', label: 'Hull Moving Average', overlay: true, category: 'Moving Averages' },
  { type: 'DEMA', label: 'Double EMA', overlay: true, category: 'Moving Averages' },
  { type: 'TEMA', label: 'Triple EMA', overlay: true, category: 'Moving Averages' },
  { type: 'VWMA', label: 'Volume Weighted Moving Average', overlay: true, category: 'Moving Averages' },
  { type: 'RSI', label: 'Relative Strength Index', overlay: false, category: 'Momentum' },
  { type: 'MACD', label: 'MACD', overlay: false, category: 'Momentum' },
  { type: 'STOCH_RSI', label: 'Stochastic RSI', overlay: false, category: 'Momentum' },
  { type: 'STOCH', label: 'Stochastic Oscillator', overlay: false, category: 'Momentum' },
  { type: 'CCI', label: 'Commodity Channel Index', overlay: false, category: 'Momentum' },
  { type: 'WILLIAMS_R', label: 'Williams %R', overlay: false, category: 'Momentum' },
  { type: 'ROC', label: 'Rate of Change', overlay: false, category: 'Momentum' },
  { type: 'MOMENTUM', label: 'Momentum', overlay: false, category: 'Momentum' },
  { type: 'TSI', label: 'True Strength Index', overlay: false, category: 'Momentum' },
  { type: 'ULTIMATE', label: 'Ultimate Oscillator', overlay: false, category: 'Momentum' },
  { type: 'AWESOME', label: 'Awesome Oscillator', overlay: false, category: 'Momentum' },
  { type: 'TRIX', label: 'TRIX', overlay: false, category: 'Momentum' },
  { type: 'FISHER', label: 'Fisher Transform', overlay: false, category: 'Momentum' },
  { type: 'ADX', label: 'Directional Movement / ADX', overlay: false, category: 'Momentum' },
  { type: 'AROON', label: 'Aroon', overlay: false, category: 'Momentum' },
  { type: 'ATR', label: 'Average True Range', overlay: false, category: 'Volatility' },
  { type: 'BOLLINGER', label: 'Bollinger Bands', overlay: true, category: 'Volatility' },
  { type: 'SUPERTREND', label: 'Supertrend', overlay: true, category: 'Trend' },
  { type: 'ICHIMOKU', label: 'Ichimoku Cloud', overlay: true, category: 'Trend' },
  { type: 'PSAR', label: 'Parabolic SAR', overlay: true, category: 'Trend' },
  { type: 'CHANDELIER', label: 'Chandelier Exit', overlay: true, category: 'Trend' },
  { type: 'KAMA', label: 'Kaufman Adaptive Moving Average', overlay: true, category: 'Trend' },
  { type: 'VWAP', label: 'Volume Weighted Average Price', overlay: true, category: 'Volume' },
  { type: 'ANCHORED_VWAP', label: 'Anchored VWAP', overlay: true, category: 'Volume' },
  { type: 'OBV', label: 'On Balance Volume', overlay: false, category: 'Volume' },
  { type: 'MFI', label: 'Money Flow Index', overlay: false, category: 'Volume' },
  { type: 'CMF', label: 'Chaikin Money Flow', overlay: false, category: 'Volume' },
  { type: 'ADL', label: 'Accumulation/Distribution Line', overlay: false, category: 'Volume' },
  { type: 'VOLUME_ROC', label: 'Volume Rate of Change', overlay: false, category: 'Volume' },
  { type: 'VOLUME_SMA', label: 'Volume SMA', overlay: false, category: 'Volume' },
  { type: 'VOLUME_EMA', label: 'Volume EMA', overlay: false, category: 'Volume' },
  { type: 'RVOL', label: 'Relative Volume', overlay: false, category: 'Volume' },
  { type: 'VOLUME_PROFILE', label: 'Volume Profile (OHLCV approximation)', overlay: true, category: 'Volume' },
  { type: 'CVD', label: 'Cumulative Volume Delta (trade data required)', overlay: false, category: 'Order Flow' },
  { type: 'BID_ASK_IMBALANCE', label: 'Bid-Ask Imbalance (depth data required)', overlay: false, category: 'Order Flow' },
  { type: 'PIVOT_POINTS', label: 'Pivot Points (Traditional / Fibonacci / Camarilla / Woodie / DeMark)', overlay: true, category: 'Price Action' },
  { type: 'CPR', label: 'Central Pivot Range (CPR)', overlay: true, category: 'Price Action' },
  { type: 'PREVIOUS_LEVELS', label: 'Previous Day / Week / Month High-Low', overlay: true, category: 'Price Action' },
  { type: 'OPENING_RANGE', label: 'Opening Range (5 / 15 minute)', overlay: true, category: 'Price Action' },
  { type: 'FIBONACCI', label: 'Swing Fibonacci Retracement / Extension', overlay: true, category: 'Price Action' },
  { type: 'SWING_STRUCTURE', label: 'Confirmed Swings / Fractals / ZigZag', overlay: true, category: 'Price Action' },
  { type: 'FAIR_VALUE_GAP', label: 'Fair Value Gaps (FVG)', overlay: true, category: 'Price Action' },
  { type: 'STRUCTURE_EVENTS', label: 'BOS / CHoCH / Sweeps / Equal High-Low', overlay: true, category: 'Price Action' },
  { type: 'ORDER_BLOCKS', label: 'Rule-based Order Blocks', overlay: true, category: 'Price Action' },
  { type: 'SUPPLY_DEMAND', label: 'Rule-based Supply / Demand Zones', overlay: true, category: 'Price Action' },
]

function suffix(indicator: IndicatorSetting): string {
  return indicator.price_source && indicator.price_source !== 'CLOSE'
    ? ` [${indicator.price_source}]`
    : ''
}

export function indicatorSeriesNames(indicator: IndicatorSetting): string[] {
  const sourceSuffix = suffix(indicator)
  const period = indicator.period ?? 14
  switch (indicator.type) {
    case 'EMA':
    case 'SMA':
    case 'WMA':
    case 'HMA':
    case 'DEMA':
    case 'TEMA':
    case 'VWMA':
      return [`${indicator.type} ${period}${sourceSuffix}`]
    case 'RSI':
    case 'ATR':
      return [`${indicator.type} (${period})${sourceSuffix}`]
    case 'CCI':
      return [`CCI (${period})${sourceSuffix}`]
    case 'WILLIAMS_R':
      return [`Williams %R (${period})${sourceSuffix}`]
    case 'ROC':
      return [`ROC (${period})${sourceSuffix}`]
    case 'MOMENTUM':
      return [`Momentum (${period})${sourceSuffix}`]
    case 'STOCH_RSI': {
      const base = `Stochastic RSI (${indicator.rsi_period ?? 14}, ${indicator.stoch_period ?? 14}, ${indicator.k_smooth ?? 3}, ${indicator.d_smooth ?? 3}, ${(indicator.k_smoothing ?? 'SMA')}/${(indicator.d_smoothing ?? 'SMA')})${sourceSuffix}`
      return ['RSI', 'Raw %K', '%K', '%D'].map((part) => `${base} ${part}`)
    }
    case 'STOCH': {
      const base = `Stochastic (${period}, ${indicator.k_smooth ?? 3}, ${indicator.d_smooth ?? 3}, ${(indicator.k_smoothing ?? 'SMA')}/${(indicator.d_smoothing ?? 'SMA')})${sourceSuffix}`
      return ['Raw %K', '%K', '%D'].map((part) => `${base} ${part}`)
    }
    case 'TSI': {
      const base = `(${indicator.long ?? 25}, ${indicator.short ?? 13}, ${indicator.signal ?? 7})${sourceSuffix}`
      return [`TSI ${base}`, `TSI Signal ${base}`]
    }
    case 'ULTIMATE': {
      const base = `(${indicator.short ?? 7}, ${indicator.medium ?? 14}, ${indicator.long ?? 28})${sourceSuffix}`
      return [`Ultimate Oscillator ${base}`, `Ultimate BP/TR (${indicator.short ?? 7})${sourceSuffix}`, `Ultimate BP/TR (${indicator.medium ?? 14})${sourceSuffix}`, `Ultimate BP/TR (${indicator.long ?? 28})${sourceSuffix}`]
    }
    case 'AWESOME':
      return [`Awesome Oscillator (${indicator.fast ?? 5}, ${indicator.slow ?? 34})${sourceSuffix}`]
    case 'TRIX': {
      const base = `(${period}, ${indicator.signal ?? 9})${sourceSuffix}`
      return [`TRIX ${base}`, `TRIX Signal ${base}`]
    }
    case 'FISHER': {
      const base = `(${period})${sourceSuffix}`
      return [`Fisher ${base}`, `Fisher Signal ${base}`, `Fisher Normalized ${base}`]
    }
    case 'ADX':
      return [`ADX Plus DI (${period})${sourceSuffix}`, `ADX Minus DI (${period})${sourceSuffix}`, `ADX ADX (${period})${sourceSuffix}`]
    case 'AROON':
      return [`AROON Up (${period})${sourceSuffix}`, `AROON Down (${period})${sourceSuffix}`, `AROON Oscillator (${period})${sourceSuffix}`]
    case 'SUPERTREND':
      return [`Supertrend (${period}, ${indicator.multiplier ?? 3})${sourceSuffix}`]
    case 'ICHIMOKU': {
      const base = `Ichimoku (${indicator.tenkan ?? 9}, ${indicator.kijun ?? 26}, ${indicator.senkou ?? 52})${sourceSuffix}`
      return ['Tenkan', 'Kijun', 'Senkou A', 'Senkou B', 'Chikou'].map((part) => `${base} ${part}`)
    }
    case 'PSAR':
      return [`Parabolic SAR (${indicator.step ?? 0.02}, ${indicator.max_step ?? 0.2})${sourceSuffix}`]
    case 'CHANDELIER': {
      const base = `Chandelier (${period}, ${indicator.multiplier ?? 3})${sourceSuffix}`
      return [`${base} Long`, `${base} Short`]
    }
    case 'KAMA':
      return [`KAMA (${period})${sourceSuffix}`]
    case 'MACD': {
      const base = `(${indicator.fast ?? 12}, ${indicator.slow ?? 26}, ${indicator.signal ?? 9})${sourceSuffix}`
      return [`MACD Line ${base}`, `MACD Signal ${base}`, `MACD Histogram ${base}`]
    }
    case 'BOLLINGER': {
      const base = `(${period}, ${indicator.multiplier ?? 2})${sourceSuffix}`
      return [`Bollinger Upper ${base}`, `Bollinger Middle ${base}`, `Bollinger Lower ${base}`]
    }
    case 'VWAP':
      return [
        `VWAP${sourceSuffix}`,
        `VWAP Upper Band (${indicator.band_multiplier ?? 1})${sourceSuffix}`,
        `VWAP Lower Band (${indicator.band_multiplier ?? 1})${sourceSuffix}`,
      ]
    case 'ANCHORED_VWAP':
      return [`Anchored VWAP (${indicator.anchor_timestamp || 'anchor not set'})${sourceSuffix}`]
    case 'OBV':
      return ['OBV']
    case 'MFI':
      return [`MFI (${period})`]
    case 'CMF':
      return [`CMF (${period})`]
    case 'ADL':
      return ['Accumulation/Distribution']
    case 'VOLUME_ROC':
      return [`Volume ROC (${period})`]
    case 'VOLUME_SMA':
      return [`Volume SMA (${period})`]
    case 'VOLUME_EMA':
      return [`Volume EMA (${period})`]
    case 'RVOL':
      return [`Relative Volume (${period})`]
    case 'VOLUME_PROFILE': {
      const profileMode = indicator.profile_mode ?? 'SESSION'
      let base = `(${profileMode}, ${indicator.bin_size ?? 0.05}, ${indicator.value_area_pct ?? 70}%)`
      if (profileMode === 'FIXED_RANGE') {
        base = `(${profileMode}, ${indicator.bin_size ?? 0.05}, ${indicator.value_area_pct ?? 70}%, ${indicator.range_start ?? ''}, ${indicator.range_end ?? ''})`
      }
      return [`Volume Profile POC ${base}`, `Volume Profile VAH ${base}`, `Volume Profile VAL ${base}`]
    }
    case 'CVD':
      return ['Cumulative Volume Delta']
    case 'BID_ASK_IMBALANCE':
      return ['Bid-Ask Bid Volume', 'Bid-Ask Ask Volume', 'Bid-Ask Imbalance', 'Bid-Ask Ratio']
    case 'PIVOT_POINTS': {
      const method = indicator.method ?? 'TRADITIONAL'
      const levels: Record<NonNullable<IndicatorSetting['method']>, string[]> = {
        TRADITIONAL: ['PP', 'R1', 'S1', 'R2', 'S2', 'R3', 'S3'],
        FIBONACCI: ['PP', 'R1', 'S1', 'R2', 'S2', 'R3', 'S3'],
        CAMARILLA: ['PP', 'R1', 'S1', 'R2', 'S2', 'R3', 'S3', 'R4', 'S4'],
        WOODIE: ['PP', 'R1', 'S1', 'R2', 'S2', 'R3', 'S3'],
        DEMARK: ['PP', 'R1', 'S1'],
      }
      const title = method.charAt(0) + method.slice(1).toLowerCase()
      return levels[method].map((level) => `Pivot ${title} ${level}`)
    }
    case 'CPR':
      return ['CPR Pivot', 'CPR BC', 'CPR TC', 'CPR Top', 'CPR Bottom']
    case 'PREVIOUS_LEVELS': {
      const periodName = ({ DAY: 'Day', WEEK: 'Week', MONTH: 'Month' } as const)[indicator.previous_period ?? 'DAY']
      return [`Previous ${periodName} High`, `Previous ${periodName} Low`]
    }
    case 'OPENING_RANGE':
      return [`Opening Range ${indicator.minutes ?? 5}m High`, `Opening Range ${indicator.minutes ?? 5}m Low`]
    case 'FIBONACCI':
      return [
        ...[0.236, 0.382, 0.5, 0.618, 0.786].map((ratio) => `Fibonacci Retracement ${ratio}`),
        ...[1.272, 1.414, 1.618, 2, 2.618].map((ratio) => `Fibonacci Extension ${ratio}`),
      ]
    case 'SWING_STRUCTURE':
      return ['Swing High Confirmed', 'Swing Low Confirmed', 'Fractal High Confirmed', 'Fractal Low Confirmed', 'ZigZag Confirmed']
        .map((name) => `Swing Structure ${name}`)
    case 'FAIR_VALUE_GAP':
      return ['Bullish', 'Bearish'].flatMap((side) =>
        ['Top', 'Bottom', 'Created', 'Mitigated', 'Fill %', 'Invalidated'].map((part) => `${side} FVG ${part}`))
    case 'STRUCTURE_EVENTS':
      return [
        'Bullish BOS', 'Bearish BOS', 'Bullish CHoCH', 'Bearish CHoCH',
        'Liquidity Sweep Above High', 'Liquidity Sweep Below Low',
        'Equal High Detected', 'Equal Low Detected', 'Equal High Level', 'Equal Low Level',
      ]
    case 'ORDER_BLOCKS':
      return ['Bullish', 'Bearish'].flatMap((side) =>
        ['Top', 'Bottom', 'Created', 'Retested', 'Mitigated', 'Invalidated'].map((part) => `Order Block ${side} ${part}`))
    case 'SUPPLY_DEMAND':
      return ['Demand', 'Supply'].flatMap((side) =>
        ['Top', 'Bottom', 'Created', 'Retested', 'Mitigated', 'Invalidated'].map((part) => `Supply/Demand ${side} ${part}`))
  }
}

export function indicatorConditionNames(indicator: IndicatorSetting): string[] {
  const names = indicatorSeriesNames(indicator)
  const baseNames = indicator.type === 'ICHIMOKU'
    ? names.filter((name) => !name.endsWith(' Chikou'))
    : names
  const derived = baseNames.flatMap((name) => [
    `${name} Slope`,
    `${name} Change %`,
    `${name} Rising`,
    `${name} Falling`,
  ])
  if (['SUPERTREND', 'PSAR', 'CHANDELIER'].includes(indicator.type)) {
    derived.push(`${names[0].replace(/ (Long|Short)$/, '')} Bullish`, `${names[0].replace(/ (Long|Short)$/, '')} Bearish`)
    derived.push(`${names[0].replace(/ (Long|Short)$/, '')} Direction`)
  }
  if (indicator.type === 'ADX') {
    derived.push(`ADX Direction (${indicator.period ?? 14})${suffix(indicator)}`)
  }
  if (indicator.type === 'ICHIMOKU') {
    const base = `Ichimoku (${indicator.tenkan ?? 9}, ${indicator.kijun ?? 26}, ${indicator.senkou ?? 52})${suffix(indicator)}`
    derived.push(`${base} Direction`)
  }
  return [...new Set([...names, ...derived])]
}

export function indicatorChartSeriesNames(indicator: IndicatorSetting): string[] {
  const names = indicatorSeriesNames(indicator)
  if (indicator.type === 'STOCH_RSI') return names.filter((name) => name.endsWith(' %K') || name.endsWith(' %D'))
  if (indicator.type === 'STOCH') return names.filter((name) => name.endsWith(' %K') || name.endsWith(' %D'))
  if (indicator.type === 'ULTIMATE') return names.slice(0, 1)
  if (indicator.type === 'FISHER') return names.filter((name) => !name.includes('Normalized'))
  if (indicator.type === 'BID_ASK_IMBALANCE') return names.slice(0, 3)
  if (indicator.type === 'PIVOT_POINTS') return names
  if (indicator.type === 'CPR') return names
  if (indicator.type === 'FAIR_VALUE_GAP') return names.filter((name) => name.endsWith(' Top') || name.endsWith(' Bottom'))
  if (indicator.type === 'STRUCTURE_EVENTS') return names.filter((name) => name.endsWith(' Level'))
  if (indicator.type === 'ORDER_BLOCKS' || indicator.type === 'SUPPLY_DEMAND') {
    return names.filter((name) => name.endsWith(' Top') || name.endsWith(' Bottom'))
  }
  if (indicator.type === 'SWING_STRUCTURE') return names.filter((name) => name.endsWith(' Confirmed'))
  if (indicator.type === 'FIBONACCI') return names.filter((name) => name.includes('Retracement') || name.includes('Extension'))
  return names
}

export function indicatorEventMarkerNames(indicator: IndicatorSetting): string[] {
  const names = indicatorSeriesNames(indicator)
  if (indicator.type === 'SWING_STRUCTURE') return names.filter((name) => name.endsWith(' Confirmed'))
  return names.filter((name) =>
    /\b(Created|Mitigated|Invalidated|Retested|BOS|CHoCH|Sweep|Detected)\b/.test(name))
}

export function alignIndicatorPointsToCandles(
  points: { time: number; value: number }[],
  candleTimes: number[],
  indicator: IndicatorSetting,
  name: string,
): { time: number; value: number }[] {
  const isLeadingCloud = indicator.type === 'ICHIMOKU'
    && (name.endsWith(' Senkou A') || name.endsWith(' Senkou B'))
  if (!isLeadingCloud || !indicator.displacement) return points
  const indexByTime = new Map(candleTimes.map((time, index) => [time, index]))
  return points.flatMap((point) => {
    const index = indexByTime.get(point.time)
    const targetTime = index === undefined ? undefined : candleTimes[index + indicator.displacement!]
    return targetTime === undefined ? [] : [{ time: targetTime, value: point.value }]
  })
}

export function indicatorDisplayName(indicator: IndicatorSetting): string {
  const sourceSuffix = suffix(indicator)
  if (indicator.type === 'STOCH_RSI') {
    return `Stochastic RSI (${indicator.rsi_period ?? 14}, ${indicator.stoch_period ?? 14}, ${indicator.k_smooth ?? 3}, ${indicator.d_smooth ?? 3}, ${(indicator.k_smoothing ?? 'SMA')}/${(indicator.d_smoothing ?? 'SMA')})${sourceSuffix}`
  }
  if (indicator.type === 'STOCH') {
    return `Stochastic (${indicator.period ?? 14}, ${indicator.k_smooth ?? 3}, ${indicator.d_smooth ?? 3}, ${(indicator.k_smoothing ?? 'SMA')}/${(indicator.d_smoothing ?? 'SMA')})${sourceSuffix}`
  }
  return indicatorSeriesNames(indicator)[0]
}

export function loadIndicatorSettings(): IndicatorSetting[] {
  try {
    const stored = localStorage.getItem(INDICATOR_SETTINGS_KEY)
    if (!stored) return DEFAULT_INDICATORS.map((indicator) => ({ ...indicator }))
    const parsed: unknown = JSON.parse(stored)
    if (!Array.isArray(parsed)) return DEFAULT_INDICATORS.map((indicator) => ({ ...indicator }))
    return (parsed as IndicatorSetting[]).map((indicator) => {
      const standardPreset = INDICATOR_PRESETS.find((preset) => preset.type === indicator.type)
      return {
        ...standardPreset,
        ...indicator,
        price_source: indicator.price_source
          ?? standardPreset?.price_source
          ?? (indicator.type === 'VWAP' || indicator.type === 'ANCHORED_VWAP' ? 'HLC3' : 'CLOSE'),
        band_multiplier: indicator.band_multiplier ?? standardPreset?.band_multiplier,
        reset: indicator.reset ?? standardPreset?.reset,
        anchor_timestamp: indicator.anchor_timestamp ?? standardPreset?.anchor_timestamp,
        profile_mode: indicator.profile_mode ?? standardPreset?.profile_mode,
        bin_size: indicator.bin_size ?? standardPreset?.bin_size,
        value_area_pct: indicator.value_area_pct ?? standardPreset?.value_area_pct,
        range_start: indicator.range_start ?? standardPreset?.range_start,
        range_end: indicator.range_end ?? standardPreset?.range_end,
      }
    })
  } catch {
    return DEFAULT_INDICATORS.map((indicator) => ({ ...indicator }))
  }
}

export function saveIndicatorSettings(settings: IndicatorSetting[]): void {
  localStorage.setItem(INDICATOR_SETTINGS_KEY, JSON.stringify(settings))
  window.dispatchEvent(new CustomEvent('stocklab-indicators-changed'))
}

export function subscribeIndicatorSettings(onChange: () => void): () => void {
  window.addEventListener('stocklab-indicators-changed', onChange)
  window.addEventListener('storage', onChange)
  return () => {
    window.removeEventListener('stocklab-indicators-changed', onChange)
    window.removeEventListener('storage', onChange)
  }
}
