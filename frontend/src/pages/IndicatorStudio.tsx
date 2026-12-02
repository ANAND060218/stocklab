import { useState } from 'react'
import { Activity, Plus, RotateCcw, Save, Trash2 } from 'lucide-react'
import {
  DEFAULT_INDICATORS,
  INDICATOR_PRESETS,
  INDICATOR_TYPES,
  IndicatorSetting,
  IndicatorType,
  PriceSource,
  indicatorDisplayName,
  loadIndicatorSettings,
  saveIndicatorSettings,
} from '../indicators'

const COLORS = ['#06b6d4', '#f97316', '#10b981', '#eab308', '#a78bfa', '#f43f5e', '#38bdf8', '#f8fafc']

const INDICATOR_CATEGORIES = Array.from(new Set(INDICATOR_TYPES.map((item) => item.category)))
const PRICE_SOURCES: PriceSource[] = ['OPEN', 'HIGH', 'LOW', 'CLOSE', 'HL2', 'HLC3', 'OHLC4']

function createIndicator(type: IndicatorType, index: number, preset?: IndicatorSetting): IndicatorSetting {
  const id = `${type.toLowerCase()}-${Date.now()}-${index}`
  const base: IndicatorSetting = {
    ...INDICATOR_PRESETS.find((item) => item.type === type),
    ...preset,
    id,
    type,
    enabled: true,
    color: preset?.color ?? COLORS[index % COLORS.length],
  }
  if (['EMA', 'SMA', 'WMA', 'HMA', 'DEMA', 'TEMA', 'VWMA', 'RSI', 'ATR', 'ADX', 'AROON', 'SUPERTREND', 'BOLLINGER', 'CHANDELIER', 'KAMA', 'CCI', 'WILLIAMS_R', 'ROC', 'MOMENTUM', 'TRIX', 'FISHER', 'STOCH', 'MFI', 'CMF', 'VOLUME_ROC', 'VOLUME_SMA', 'VOLUME_EMA', 'RVOL'].includes(type)) {
    base.period ??= ['EMA', 'SMA', 'CCI'].includes(type) ? 20
      : type === 'ROC' ? 12
        : type === 'MOMENTUM' ? 10
          : type === 'MFI' ? 14
          : ['CMF', 'VOLUME_SMA', 'VOLUME_EMA', 'RVOL'].includes(type) ? 20
            : type === 'VOLUME_ROC' ? 14
          : type === 'TRIX' ? 15
            : 14
  }
  if (type === 'SUPERTREND') base.multiplier ??= 3
  if (type === 'RSI') {
    base.oversold ??= 30
    base.overbought ??= 70
  }
  if (type === 'BOLLINGER') {
    base.period = base.period ?? 20
    base.multiplier ??= 2
  }
  if (type === 'MACD') {
    base.fast ??= 12
    base.slow ??= 26
    base.signal ??= 9
  }
  if (type === 'STOCH_RSI') {
    base.rsi_period ??= 14
    base.stoch_period ??= 14
    base.k_smooth ??= 3
    base.d_smooth ??= 3
    base.k_smoothing ??= 'SMA'
    base.d_smoothing ??= 'SMA'
    base.oversold ??= 20
    base.overbought ??= 80
  }
  if (type === 'STOCH') {
    base.k_smooth ??= 3
    base.d_smooth ??= 3
    base.k_smoothing ??= 'SMA'
    base.d_smoothing ??= 'SMA'
    base.oversold ??= 20
    base.overbought ??= 80
  }
  if (type === 'CCI') {
    base.period ??= 20
    base.price_source ??= 'HLC3'
    base.oversold ??= -100
    base.overbought ??= 100
  }
  if (type === 'ROC') base.period ??= 12
  if (type === 'MOMENTUM') base.period ??= 10
  if (type === 'WILLIAMS_R') {
    base.oversold ??= -80
    base.overbought ??= -20
  }
  if (type === 'TSI') {
    base.long ??= 25
    base.short ??= 13
    base.signal ??= 7
  }
  if (type === 'ULTIMATE') {
    base.short ??= 7
    base.medium ??= 14
    base.long ??= 28
    base.oversold ??= 30
    base.overbought ??= 70
  }
  if (type === 'AWESOME') {
    base.fast ??= 5
    base.slow ??= 34
    base.price_source ??= 'HL2'
  }
  if (type === 'TRIX') {
    base.period ??= 15
    base.signal ??= 9
  }
  if (type === 'FISHER') base.price_source ??= 'HL2'
  if (type === 'MFI') {
    base.price_source ??= 'HLC3'
    base.oversold ??= 20
    base.overbought ??= 80
  }
  if (type === 'VWAP') {
    base.band_multiplier ??= 1
    base.reset ??= 'SESSION'
  }
  if (type === 'ANCHORED_VWAP') {
    base.price_source ??= 'HLC3'
    base.anchor_timestamp ??= ''
  }
  if (type === 'VOLUME_PROFILE') {
    base.bin_size ??= 0.05
    base.value_area_pct ??= 70
    base.profile_mode ??= 'SESSION'
    base.range_start ??= ''
    base.range_end ??= ''
  }
  if (type === 'ICHIMOKU') {
    base.tenkan ??= 9
    base.kijun ??= 26
    base.senkou ??= 52
    base.displacement ??= 26
  }
  if (type === 'PSAR') {
    base.step ??= 0.02
    base.max_step ??= 0.2
  }
  if (type === 'CHANDELIER') base.multiplier ??= 3
  if (type === 'KAMA') {
    base.fast ??= 2
    base.slow ??= 30
  }
  if (type === 'PIVOT_POINTS') {
    base.method ??= 'TRADITIONAL'
    base.session_timezone ??= 'Asia/Kolkata'
  }
  if (type === 'CPR' || type === 'PREVIOUS_LEVELS') base.session_timezone ??= 'Asia/Kolkata'
  if (type === 'PREVIOUS_LEVELS') base.previous_period ??= 'DAY'
  if (type === 'OPENING_RANGE') {
    base.minutes ??= 5
    base.session_timezone ??= 'Asia/Kolkata'
    base.session_start ??= '09:15'
  }
  if (type === 'FIBONACCI') {
    base.left_bars ??= 3
    base.right_bars ??= 3
  }
  if (type === 'SWING_STRUCTURE') {
    base.mode ??= 'SWING'
    base.left_bars ??= 3
    base.right_bars ??= 3
    base.threshold_type ??= 'PERCENT'
    base.threshold ??= 1
    base.atr_period ??= 14
  }
  if (type === 'STRUCTURE_EVENTS') {
    base.left_bars ??= 3
    base.right_bars ??= 3
    base.tolerance_type ??= 'TICKS'
    base.tolerance ??= 2
    base.tick_size ??= 0.05
    base.min_separation ??= 3
  }
  if (type === 'ORDER_BLOCKS') {
    base.left_bars ??= 3
    base.right_bars ??= 3
    base.lookback ??= 20
    base.atr_period ??= 14
    base.displacement_atr ??= 1.5
    base.min_separation ??= 3
  }
  if (type === 'SUPPLY_DEMAND') {
    base.base_bars ??= 3
    base.atr_period ??= 14
    base.displacement_atr ??= 1.5
  }
  base.price_source ??= type === 'VWAP' ? 'HLC3' : 'CLOSE'
  return base
}

export default function IndicatorStudio() {
  const [settings, setSettings] = useState<IndicatorSetting[]>(loadIndicatorSettings)
  const [selectedIndicator, setSelectedIndicator] = useState('default:ema-9')
  const [saved, setSaved] = useState(false)
  const hasInvalidSettings = settings.some((item) => {
    const usesPeriod = ['EMA', 'SMA', 'WMA', 'HMA', 'DEMA', 'TEMA', 'VWMA', 'RSI', 'ATR', 'ADX', 'AROON', 'SUPERTREND', 'BOLLINGER', 'CHANDELIER', 'KAMA', 'CCI', 'WILLIAMS_R', 'ROC', 'MOMENTUM', 'TRIX', 'FISHER', 'STOCH', 'MFI', 'CMF', 'VOLUME_ROC', 'VOLUME_SMA', 'VOLUME_EMA', 'RVOL'].includes(item.type)
    const invalidPeriod = usesPeriod && (
      !Number.isInteger(item.period) ||
      (item.period ?? 0) < (item.type === 'HMA' || item.type === 'AROON' ? 2 : 1) ||
      (item.period ?? 0) > 500
    )
    const invalidVolumeSettings = (
      item.type === 'VWAP' && (
        !Number.isFinite(item.band_multiplier) || (item.band_multiplier ?? -1) < 0 || (item.band_multiplier ?? 11) > 10
      )
    ) || (
      item.type === 'VOLUME_PROFILE' && (
        !Number.isFinite(item.bin_size) || (item.bin_size ?? 0) < 0.01 || (item.bin_size ?? 10001) > 10000 ||
        !Number.isFinite(item.value_area_pct) || (item.value_area_pct ?? 0) < 1 || (item.value_area_pct ?? 101) > 100 ||
        (item.profile_mode === 'FIXED_RANGE' && (
          !item.range_start || !item.range_end ||
          !Number.isFinite(new Date(item.range_start).getTime()) ||
          !Number.isFinite(new Date(item.range_end).getTime()) ||
          new Date(item.range_start).getTime() >= new Date(item.range_end).getTime()
        ))
      )
    )
    const usesMultiplier = ['SUPERTREND', 'BOLLINGER', 'CHANDELIER'].includes(item.type)
    const invalidMultiplier = usesMultiplier && (
      !Number.isFinite(item.multiplier) || (item.multiplier ?? 0) < 0.1 || (item.multiplier ?? 0) > 20
    )
    return invalidPeriod || invalidMultiplier || invalidVolumeSettings ||
    (item.type === 'MFI' && (
      (item.oversold ?? 20) < 0 ||
      (item.overbought ?? 80) > 100 ||
      (item.oversold ?? 20) >= (item.overbought ?? 80)
    )) ||
    (item.type === 'MACD' && (
      !Number.isInteger(item.fast) ||
      !Number.isInteger(item.slow) ||
      !Number.isInteger(item.signal) ||
      (item.fast ?? 0) < 1 ||
      (item.fast ?? 0) >= (item.slow ?? 0) ||
      (item.slow ?? 0) > 500 ||
      (item.signal ?? 0) < 1 ||
      (item.signal ?? 0) > 500
    )) ||
    (item.type === 'RSI' && (
      (item.oversold ?? 30) < 0 ||
      (item.overbought ?? 70) > 100 ||
      (item.oversold ?? 30) >= (item.overbought ?? 70)
    )) ||
    (['STOCH_RSI', 'STOCH'].includes(item.type) && (
      !Number.isInteger(item.k_smooth) || (item.k_smooth ?? 0) < 1 || (item.k_smooth ?? 0) > 100 ||
      !Number.isInteger(item.d_smooth) || (item.d_smooth ?? 0) < 1 || (item.d_smooth ?? 0) > 100 ||
      (item.oversold ?? 20) < 0 || (item.overbought ?? 80) > 100 ||
      (item.oversold ?? 20) >= (item.overbought ?? 80) ||
      !['SMA', 'EMA'].includes(item.k_smoothing ?? 'SMA') ||
      !['SMA', 'EMA'].includes(item.d_smoothing ?? 'SMA') ||
      (item.type === 'STOCH_RSI' && (
        !Number.isInteger(item.rsi_period) || (item.rsi_period ?? 0) < 2 || (item.rsi_period ?? 0) > 500 ||
        !Number.isInteger(item.stoch_period) || (item.stoch_period ?? 0) < 2 || (item.stoch_period ?? 0) > 500
      ))
    )) ||
    (item.type === 'CCI' && (
      (item.oversold ?? -100) >= (item.overbought ?? 100) ||
      (item.oversold ?? -100) < -500 || (item.overbought ?? 100) > 500
    )) ||
    (item.type === 'WILLIAMS_R' && (
      (item.oversold ?? -80) >= (item.overbought ?? -20) ||
      (item.oversold ?? -80) < -100 || (item.overbought ?? -20) > 0
    )) ||
    (item.type === 'TSI' && (
      !Number.isInteger(item.long) || !Number.isInteger(item.short) || !Number.isInteger(item.signal) ||
      (item.long ?? 0) < 1 || (item.long ?? 0) > 500 ||
      (item.short ?? 0) < 1 || (item.short ?? 0) >= (item.long ?? 0) ||
      (item.signal ?? 0) < 1 || (item.signal ?? 0) > 500
    )) ||
    (item.type === 'ULTIMATE' && (
      !Number.isInteger(item.short) || !Number.isInteger(item.medium) || !Number.isInteger(item.long) ||
      (item.short ?? 0) < 1 || (item.short ?? 0) >= (item.medium ?? 0) ||
      (item.medium ?? 0) >= (item.long ?? 0) || (item.long ?? 0) > 500 ||
      (item.oversold ?? 30) < 0 || (item.overbought ?? 70) > 100 ||
      (item.oversold ?? 30) >= (item.overbought ?? 70)
    )) ||
    (item.type === 'AWESOME' && (
      !Number.isInteger(item.fast) || !Number.isInteger(item.slow) ||
      (item.fast ?? 0) < 1 || (item.fast ?? 0) >= (item.slow ?? 0) ||
      (item.slow ?? 0) > 500
    )) ||
    (item.type === 'TRIX' && (
      !Number.isInteger(item.signal) || (item.signal ?? 0) < 1 || (item.signal ?? 0) > 500
    )) ||
    (item.type === 'ICHIMOKU' && (
      !Number.isInteger(item.tenkan) || (item.tenkan ?? 0) < 1 ||
      !Number.isInteger(item.kijun) || (item.kijun ?? 0) < 1 ||
      !Number.isInteger(item.senkou) || (item.senkou ?? 0) < 1 ||
      !Number.isInteger(item.displacement) || (item.displacement ?? -1) < 0
    )) ||
    (item.type === 'PSAR' && (
      (item.step ?? 0) < 0.001 || (item.step ?? 0) > 1 ||
      (item.max_step ?? 0) < 0.001 || (item.max_step ?? 0) > 1 ||
      (item.step ?? 0.02) > (item.max_step ?? 0.2)
    )) ||
    (item.type === 'KAMA' && (
      !Number.isInteger(item.fast) || (item.fast ?? 0) < 1 || (item.fast ?? 0) > 100 ||
      !Number.isInteger(item.slow) || (item.slow ?? 0) < 2 || (item.slow ?? 0) > 500 ||
      (item.fast ?? 2) >= (item.slow ?? 30)
    )) ||
    (['FIBONACCI', 'SWING_STRUCTURE', 'STRUCTURE_EVENTS', 'ORDER_BLOCKS'].includes(item.type) && (
      !Number.isInteger(item.left_bars) || (item.left_bars ?? 0) < 1 || (item.left_bars ?? 0) > 100 ||
      !Number.isInteger(item.right_bars) || (item.right_bars ?? 0) < 1 || (item.right_bars ?? 0) > 100
    )) ||
    (item.type === 'PIVOT_POINTS' && (
      !['TRADITIONAL', 'FIBONACCI', 'CAMARILLA', 'WOODIE', 'DEMARK'].includes(item.method ?? 'TRADITIONAL')
    )) ||
    (item.type === 'PREVIOUS_LEVELS' && (
      !['DAY', 'WEEK', 'MONTH'].includes(item.previous_period ?? 'DAY')
    )) ||
    (item.type === 'OPENING_RANGE' && (
      !Number.isInteger(item.minutes) || (item.minutes ?? 0) < 1 || (item.minutes ?? 241) > 240 ||
      !/^(?:[01]\d|2[0-3]):[0-5]\d$/.test(item.session_start ?? '')
    )) ||
    (item.type === 'SWING_STRUCTURE' && (
      !Number.isFinite(item.threshold) || (item.threshold ?? 0) <= 0 ||
      !Number.isInteger(item.atr_period) || (item.atr_period ?? 0) < 1 || (item.atr_period ?? 501) > 500 ||
      !['SWING', 'FRACTAL'].includes(item.mode ?? 'SWING') ||
      !['PERCENT', 'ABSOLUTE', 'ATR'].includes(item.threshold_type ?? 'PERCENT')
    )) ||
    (item.type === 'STRUCTURE_EVENTS' && (
      !Number.isFinite(item.tolerance) || (item.tolerance ?? -1) < 0 ||
      !Number.isInteger(item.min_separation) || (item.min_separation ?? 0) < 1 ||
      (item.tolerance_type === 'PERCENT' && (item.tolerance ?? 101) > 100) ||
      !Number.isFinite(item.tick_size) || (item.tick_size ?? 0) <= 0 ||
      !['ABSOLUTE', 'PERCENT', 'TICKS'].includes(item.tolerance_type ?? 'TICKS')
    )) ||
    (item.type === 'ORDER_BLOCKS' && (
      !Number.isInteger(item.lookback) || (item.lookback ?? 0) < 1 || (item.lookback ?? 501) > 500 ||
      !Number.isInteger(item.atr_period) || (item.atr_period ?? 0) < 1 || (item.atr_period ?? 501) > 500 ||
      !Number.isInteger(item.min_separation) || (item.min_separation ?? 0) < 1 ||
      !Number.isFinite(item.displacement_atr) || (item.displacement_atr ?? 0) < 0.1 || (item.displacement_atr ?? 21) > 20
    )) ||
    (item.type === 'SUPPLY_DEMAND' && (
      !Number.isInteger(item.base_bars) || (item.base_bars ?? 0) < 1 || (item.base_bars ?? 51) > 50 ||
      !Number.isInteger(item.atr_period) || (item.atr_period ?? 0) < 1 || (item.atr_period ?? 501) > 500 ||
      !Number.isFinite(item.displacement_atr) || (item.displacement_atr ?? 0) < 0.1 || (item.displacement_atr ?? 21) > 20
    ))
  })

  const update = (id: string, patch: Partial<IndicatorSetting>) => {
    setSettings((current) => current.map((item) => item.id === id ? { ...item, ...patch } : item))
    setSaved(false)
  }

  const save = () => {
    if (hasInvalidSettings) return
    saveIndicatorSettings(settings)
    setSaved(true)
  }

  const reset = () => {
    const defaults = DEFAULT_INDICATORS.map((indicator) => ({ ...indicator }))
    setSettings(defaults)
    saveIndicatorSettings(defaults)
    setSaved(true)
  }

  const add = () => {
    const presetId = selectedIndicator.startsWith('default:')
      ? selectedIndicator.slice('default:'.length)
      : undefined
    const preset = presetId
      ? INDICATOR_PRESETS.find((indicator) => indicator.id === presetId)
      : undefined
    const type = preset?.type ?? selectedIndicator as IndicatorType
    setSettings((current) => [...current, createIndicator(type, current.length, preset)])
    setSaved(false)
  }

  const numericInput = (
    item: IndicatorSetting,
    field: 'period' | 'multiplier' | 'oversold' | 'overbought' | 'fast' | 'slow' | 'signal' | 'tenkan' | 'kijun' | 'senkou' | 'displacement' | 'step' | 'max_step' | 'rsi_period' | 'stoch_period' | 'k_smooth' | 'd_smooth' | 'long' | 'short' | 'medium' | 'band_multiplier' | 'bin_size' | 'value_area_pct' | 'minutes' | 'left_bars' | 'right_bars' | 'threshold' | 'atr_period' | 'tolerance' | 'tick_size' | 'min_separation' | 'lookback' | 'displacement_atr' | 'base_bars',
    label: string,
    min: number,
    max: number,
    step = 1,
  ) => (
    <label className="text-[11px] text-slate-400">
      {label}
      <input
        type="number"
        min={min}
        max={max}
        step={step}
        value={item[field] ?? ''}
        onChange={(event) => update(item.id, { [field]: Number(event.target.value) })}
        className="mt-1 w-full rounded-md border border-slate-700 bg-slate-950 px-2 py-1.5 text-sm text-white outline-none focus:border-indigo-500"
      />
    </label>
  )

  return (
    <div className="mx-auto max-w-6xl space-y-6">
      <header className="rounded-2xl border border-slate-800 bg-gradient-to-r from-slate-900 via-indigo-950/40 to-slate-900 p-6">
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div className="flex gap-3">
            <div className="flex h-11 w-11 items-center justify-center rounded-xl bg-indigo-500/15 text-indigo-300">
              <Activity size={22} />
            </div>
            <div>
              <h1 className="text-xl font-bold text-white">Indicator Studio</h1>
              <p className="mt-1 max-w-2xl text-sm text-slate-400">
                Configure standard indicators once and use the same settings on the Market Terminal
                and in Algoverse backtest conditions and chart overlays.
              </p>
            </div>
          </div>
          <div className="flex gap-2">
            <button onClick={reset} className="flex items-center gap-2 rounded-lg border border-slate-700 px-3 py-2 text-xs font-semibold text-slate-300 hover:bg-slate-800">
              <RotateCcw size={14} /> Reset defaults
            </button>
            <button onClick={save} disabled={hasInvalidSettings} className="flex items-center gap-2 rounded-lg bg-indigo-600 px-4 py-2 text-xs font-semibold text-white hover:bg-indigo-500 disabled:cursor-not-allowed disabled:opacity-50">
              <Save size={14} /> {saved ? 'Saved' : 'Save indicators'}
            </button>
          </div>
        </div>
      </header>

      <section className="rounded-2xl border border-slate-800 bg-slate-900 p-5">
        <div className="mb-4 flex flex-wrap items-end justify-between gap-3">
          <div>
            <h2 className="text-sm font-bold text-white">My indicator set</h2>
            <p className="mt-1 text-xs text-slate-500">Settings are saved in this browser and shared by Market Terminal and Algoverse.</p>
          </div>
          <div className="flex flex-wrap gap-2">
            <select
              value={selectedIndicator}
              onChange={(event) => setSelectedIndicator(event.target.value)}
              className="min-w-60 rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-white"
              aria-label="Choose an indicator or standard preset"
            >
              <optgroup label="Standard presets">
                {INDICATOR_PRESETS.map((indicator) => (
                  <option key={`default:${indicator.id}`} value={`default:${indicator.id}`}>
                    {indicatorDisplayName(indicator)} · Standard
                  </option>
                ))}
              </optgroup>
              {INDICATOR_CATEGORIES.map((category) => (
                <optgroup key={category} label={category}>
                  {INDICATOR_TYPES.filter((item) => item.category === category).map((item) => (
                    <option key={item.type} value={item.type}>{item.label}</option>
                  ))}
                </optgroup>
              ))}
            </select>
            <button onClick={add} className="flex items-center gap-1 rounded-lg border border-indigo-500/40 bg-indigo-500/10 px-3 py-2 text-xs font-semibold text-indigo-200 hover:bg-indigo-500/20">
              <Plus size={14} /> Add to my indicators
            </button>
          </div>
          <p className="mt-2 text-xs text-slate-500">
            Choose a default preset or browse by category, then add it here. Edit its parameters inline below.
          </p>
        </div>

        {settings.length === 0 ? (
          <div className="rounded-xl border border-dashed border-slate-700 p-8 text-center text-sm text-slate-500">
            No indicators configured. Add a standard indicator to get started.
          </div>
        ) : (
          <div className="space-y-3">
            {settings.map((item) => (
              <div key={item.id} className="grid grid-cols-1 items-end gap-3 rounded-xl border border-slate-800 bg-slate-950/60 p-4 md:grid-cols-[minmax(190px,1.3fr)_repeat(5,minmax(90px,0.65fr))_auto]">
                <div className="flex items-center gap-3">
                  <input
                    type="checkbox"
                    checked={item.enabled}
                    onChange={(event) => update(item.id, { enabled: event.target.checked })}
                    className="h-4 w-4 accent-indigo-500"
                    aria-label={`Enable ${indicatorDisplayName(item)}`}
                  />
                  <div>
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="text-sm font-semibold text-white">{indicatorDisplayName(item)}</span>
                      <span className={`rounded px-1.5 py-0.5 text-[9px] font-bold uppercase tracking-wide ${
                        DEFAULT_INDICATORS.some((defaultItem) => defaultItem.id === item.id)
                          ? 'bg-slate-700/70 text-slate-300'
                          : 'bg-indigo-500/10 text-indigo-300'
                      }`}>
                        {DEFAULT_INDICATORS.some((defaultItem) => defaultItem.id === item.id) ? 'Default' : 'Custom'}
                      </span>
                    </div>
                    <div className="mt-0.5 text-[10px] uppercase tracking-wide text-slate-500">
                      {INDICATOR_TYPES.find((option) => option.type === item.type)?.overlay ? 'Price chart overlay' : 'Oscillator / value'}
                    </div>
                  </div>
                </div>

                {['EMA', 'SMA', 'WMA', 'HMA', 'DEMA', 'TEMA', 'VWMA', 'RSI', 'ATR', 'ADX', 'AROON', 'SUPERTREND', 'BOLLINGER', 'CHANDELIER', 'KAMA', 'CCI', 'WILLIAMS_R', 'ROC', 'MOMENTUM', 'TRIX', 'FISHER', 'STOCH'].includes(item.type) && numericInput(item, 'period', 'Period', item.type === 'HMA' || item.type === 'AROON' ? 2 : 1, 500)}
                {item.type === 'RSI' && numericInput(item, 'oversold', 'Oversold', 0, 100)}
                {item.type === 'RSI' && numericInput(item, 'overbought', 'Overbought', 0, 100)}
                {item.type === 'MFI' && numericInput(item, 'oversold', 'Oversold', 0, 100)}
                {item.type === 'MFI' && numericInput(item, 'overbought', 'Overbought', 0, 100)}
                {['STOCH_RSI', 'STOCH'].includes(item.type) && numericInput(item, 'k_smooth', '%K smoothing', 1, 100)}
                {['STOCH_RSI', 'STOCH'].includes(item.type) && numericInput(item, 'd_smooth', '%D smoothing', 1, 100)}
                {item.type === 'STOCH_RSI' && numericInput(item, 'rsi_period', 'RSI length', 2, 500)}
                {item.type === 'STOCH_RSI' && numericInput(item, 'stoch_period', 'Stochastic length', 2, 500)}
                {['STOCH_RSI', 'STOCH'].includes(item.type) && numericInput(item, 'oversold', 'Oversold', 0, 100)}
                {['STOCH_RSI', 'STOCH'].includes(item.type) && numericInput(item, 'overbought', 'Overbought', 0, 100)}
                {['STOCH_RSI', 'STOCH'].includes(item.type) && (
                  <label className="text-[11px] text-slate-400">
                    %K smoothing method
                    <select
                      value={item.k_smoothing ?? 'SMA'}
                      onChange={(event) => update(item.id, { k_smoothing: event.target.value as 'SMA' | 'EMA' })}
                      className="mt-1 w-full rounded-md border border-slate-700 bg-slate-950 px-2 py-2 text-xs text-white"
                    >
                      <option value="SMA">SMA</option>
                      <option value="EMA">EMA</option>
                    </select>
                  </label>
                )}
                {['STOCH_RSI', 'STOCH'].includes(item.type) && (
                  <label className="text-[11px] text-slate-400">
                    %D smoothing method
                    <select
                      value={item.d_smoothing ?? 'SMA'}
                      onChange={(event) => update(item.id, { d_smoothing: event.target.value as 'SMA' | 'EMA' })}
                      className="mt-1 w-full rounded-md border border-slate-700 bg-slate-950 px-2 py-2 text-xs text-white"
                    >
                      <option value="SMA">SMA</option>
                      <option value="EMA">EMA</option>
                    </select>
                  </label>
                )}
                {item.type === 'CCI' && numericInput(item, 'oversold', 'Lower level', -500, 500)}
                {item.type === 'CCI' && numericInput(item, 'overbought', 'Upper level', -500, 500)}
                {item.type === 'WILLIAMS_R' && numericInput(item, 'oversold', 'Oversold', -100, 0)}
                {item.type === 'WILLIAMS_R' && numericInput(item, 'overbought', 'Overbought', -100, 0)}
                {['SUPERTREND', 'BOLLINGER', 'CHANDELIER'].includes(item.type) && numericInput(item, 'multiplier', 'Multiplier', 0.1, 20, 0.1)}
                {item.type === 'MACD' && numericInput(item, 'fast', 'Fast', 1, Math.max(1, (item.slow ?? 26) - 1))}
                {item.type === 'MACD' && numericInput(item, 'slow', 'Slow', Math.min(500, (item.fast ?? 12) + 1), 500)}
                {item.type === 'MACD' && numericInput(item, 'signal', 'Signal', 1, 500)}
                {item.type === 'TSI' && numericInput(item, 'long', 'Long smoothing', 2, 500)}
                {item.type === 'TSI' && numericInput(item, 'short', 'Short smoothing', 1, Math.max(1, (item.long ?? 25) - 1))}
                {item.type === 'TSI' && numericInput(item, 'signal', 'Signal', 1, 500)}
                {item.type === 'ULTIMATE' && numericInput(item, 'short', 'Short period', 1, 500)}
                {item.type === 'ULTIMATE' && numericInput(item, 'medium', 'Medium period', Math.min(500, (item.short ?? 7) + 1), 500)}
                {item.type === 'ULTIMATE' && numericInput(item, 'long', 'Long period', Math.min(500, (item.medium ?? 14) + 1), 500)}
                {item.type === 'ULTIMATE' && numericInput(item, 'oversold', 'Oversold', 0, 100)}
                {item.type === 'ULTIMATE' && numericInput(item, 'overbought', 'Overbought', 0, 100)}
                {item.type === 'AWESOME' && numericInput(item, 'fast', 'Fast SMA', 1, Math.max(1, (item.slow ?? 34) - 1))}
                {item.type === 'AWESOME' && numericInput(item, 'slow', 'Slow SMA', Math.min(500, (item.fast ?? 5) + 1), 500)}
                {item.type === 'TRIX' && numericInput(item, 'signal', 'Signal', 1, 500)}
                {item.type === 'KAMA' && numericInput(item, 'fast', 'Fast', 1, Math.max(1, (item.slow ?? 30) - 1))}
                {item.type === 'KAMA' && numericInput(item, 'slow', 'Slow', Math.min(500, (item.fast ?? 2) + 1), 500)}
                {item.type === 'ICHIMOKU' && numericInput(item, 'tenkan', 'Tenkan', 1, 500)}
                {item.type === 'ICHIMOKU' && numericInput(item, 'kijun', 'Kijun', 1, 500)}
                {item.type === 'ICHIMOKU' && numericInput(item, 'senkou', 'Senkou B', 1, 500)}
                {item.type === 'ICHIMOKU' && numericInput(item, 'displacement', 'Displacement', 0, 500)}
                {item.type === 'PSAR' && numericInput(item, 'step', 'AF step', 0.001, 1, 0.001)}
                {item.type === 'PSAR' && numericInput(item, 'max_step', 'AF maximum', 0.001, 1, 0.001)}
                {item.type === 'VWAP' && numericInput(item, 'band_multiplier', 'Std-dev bands', 0, 10, 0.1)}
                {item.type === 'VOLUME_PROFILE' && numericInput(item, 'bin_size', 'Price bin size', 0.01, 10000, 0.01)}
                {item.type === 'VOLUME_PROFILE' && numericInput(item, 'value_area_pct', 'Value area %', 1, 100)}

                {item.type === 'VWAP' && (
                  <label className="text-[11px] text-slate-400">
                    Reset period
                    <select
                      value={item.reset ?? 'SESSION'}
                      onChange={(event) => update(item.id, { reset: event.target.value as IndicatorSetting['reset'] })}
                      className="mt-1 w-full rounded-md border border-slate-700 bg-slate-950 px-2 py-2 text-xs text-white"
                    >
                      {['SESSION', 'DAILY', 'WEEKLY', 'MONTHLY', 'NEVER'].map((value) => <option key={value}>{value}</option>)}
                    </select>
                  </label>
                )}
                {item.type === 'ANCHORED_VWAP' && (
                  <label className="text-[11px] text-slate-400">
                    Anchor time
                    <input
                      type="datetime-local"
                      value={item.anchor_timestamp ?? ''}
                      onChange={(event) => update(item.id, { anchor_timestamp: event.target.value })}
                      className="mt-1 w-full rounded-md border border-slate-700 bg-slate-950 px-2 py-1.5 text-xs text-white"
                    />
                  </label>
                )}
                {item.type === 'VOLUME_PROFILE' && (
                  <>
                    <label className="text-[11px] text-slate-400">
                      Profile period
                      <select
                        value={item.profile_mode ?? 'SESSION'}
                        onChange={(event) => update(item.id, { profile_mode: event.target.value as IndicatorSetting['profile_mode'] })}
                        className="mt-1 w-full rounded-md border border-slate-700 bg-slate-950 px-2 py-2 text-xs text-white"
                      >
                        {['SESSION', 'DAILY', 'WEEKLY', 'MONTHLY', 'FIXED_RANGE', 'VISIBLE_RANGE'].map((value) => <option key={value}>{value}</option>)}
                      </select>
                    </label>
                    {item.profile_mode === 'FIXED_RANGE' && (
                      <>
                        <label className="text-[11px] text-slate-400">
                          Range start
                          <input type="datetime-local" value={item.range_start ?? ''} onChange={(event) => update(item.id, { range_start: event.target.value })} className="mt-1 w-full rounded-md border border-slate-700 bg-slate-950 px-2 py-1.5 text-xs text-white" />
                        </label>
                        <label className="text-[11px] text-slate-400">
                          Range end
                          <input type="datetime-local" value={item.range_end ?? ''} onChange={(event) => update(item.id, { range_end: event.target.value })} className="mt-1 w-full rounded-md border border-slate-700 bg-slate-950 px-2 py-1.5 text-xs text-white" />
                        </label>
                      </>
                    )}
                  </>
                )}
                {item.type === 'PIVOT_POINTS' && (
                  <label className="text-[11px] text-slate-400">
                    Pivot method
                    <select
                      value={item.method ?? 'TRADITIONAL'}
                      onChange={(event) => update(item.id, { method: event.target.value as IndicatorSetting['method'] })}
                      className="mt-1 w-full rounded-md border border-slate-700 bg-slate-950 px-2 py-2 text-xs text-white"
                    >
                      {['TRADITIONAL', 'FIBONACCI', 'CAMARILLA', 'WOODIE', 'DEMARK'].map((value) => <option key={value}>{value}</option>)}
                    </select>
                  </label>
                )}
                {item.type === 'PREVIOUS_LEVELS' && (
                  <label className="text-[11px] text-slate-400">
                    Previous period
                    <select
                      value={item.previous_period ?? 'DAY'}
                      onChange={(event) => update(item.id, { previous_period: event.target.value as IndicatorSetting['previous_period'] })}
                      className="mt-1 w-full rounded-md border border-slate-700 bg-slate-950 px-2 py-2 text-xs text-white"
                    >
                      {['DAY', 'WEEK', 'MONTH'].map((value) => <option key={value}>{value}</option>)}
                    </select>
                  </label>
                )}
                {item.type === 'OPENING_RANGE' && (
                  <>
                    {numericInput(item, 'minutes', 'Range minutes', 1, 240)}
                    <label className="text-[11px] text-slate-400">
                      Session start
                      <input
                        type="time"
                        value={item.session_start ?? '09:15'}
                        onChange={(event) => update(item.id, { session_start: event.target.value })}
                        className="mt-1 w-full rounded-md border border-slate-700 bg-slate-950 px-2 py-1.5 text-xs text-white"
                      />
                    </label>
                  </>
                )}
                {['FIBONACCI', 'SWING_STRUCTURE', 'STRUCTURE_EVENTS', 'ORDER_BLOCKS'].includes(item.type) && (
                  <>
                    {numericInput(item, 'left_bars', 'Left confirmation bars', 1, 100)}
                    {numericInput(item, 'right_bars', 'Right confirmation bars', 1, 100)}
                  </>
                )}
                {item.type === 'SWING_STRUCTURE' && (
                  <>
                    <label className="text-[11px] text-slate-400">
                      Swing mode
                      <select
                        value={item.mode ?? 'SWING'}
                        onChange={(event) => update(item.id, { mode: event.target.value as IndicatorSetting['mode'] })}
                        className="mt-1 w-full rounded-md border border-slate-700 bg-slate-950 px-2 py-2 text-xs text-white"
                      >
                        <option value="SWING">Swing pivots</option>
                        <option value="FRACTAL">Five-bar fractals</option>
                      </select>
                    </label>
                    <label className="text-[11px] text-slate-400">
                      ZigZag threshold
                      <select
                        value={item.threshold_type ?? 'PERCENT'}
                        onChange={(event) => update(item.id, { threshold_type: event.target.value as IndicatorSetting['threshold_type'] })}
                        className="mt-1 w-full rounded-md border border-slate-700 bg-slate-950 px-2 py-2 text-xs text-white"
                      >
                        {['PERCENT', 'ABSOLUTE', 'ATR'].map((value) => <option key={value}>{value}</option>)}
                      </select>
                    </label>
                    {numericInput(item, 'threshold', 'Reversal threshold', 0.0001, 100000, 0.1)}
                    {numericInput(item, 'atr_period', 'ATR length', 1, 500)}
                  </>
                )}
                {item.type === 'STRUCTURE_EVENTS' && (
                  <>
                    <label className="text-[11px] text-slate-400">
                      Equal-level tolerance
                      <select
                        value={item.tolerance_type ?? 'TICKS'}
                        onChange={(event) => update(item.id, { tolerance_type: event.target.value as IndicatorSetting['tolerance_type'] })}
                        className="mt-1 w-full rounded-md border border-slate-700 bg-slate-950 px-2 py-2 text-xs text-white"
                      >
                        {['TICKS', 'ABSOLUTE', 'PERCENT'].map((value) => <option key={value}>{value}</option>)}
                      </select>
                    </label>
                    {numericInput(item, 'tolerance', 'Tolerance', 0, 100000, 0.01)}
                    {numericInput(item, 'tick_size', 'Instrument tick size', 0.0001, 1000, 0.01)}
                    {numericInput(item, 'min_separation', 'Minimum swing separation', 1, 500)}
                  </>
                )}
                {item.type === 'ORDER_BLOCKS' && (
                  <>
                    {numericInput(item, 'lookback', 'Opposite-candle lookback', 1, 500)}
                    {numericInput(item, 'atr_period', 'ATR length', 1, 500)}
                    {numericInput(item, 'displacement_atr', 'Displacement (ATR)', 0.1, 20, 0.1)}
                  </>
                )}
                {item.type === 'SUPPLY_DEMAND' && (
                  <>
                    {numericInput(item, 'base_bars', 'Base candles', 1, 50)}
                    {numericInput(item, 'atr_period', 'ATR length', 1, 500)}
                    {numericInput(item, 'displacement_atr', 'Displacement (ATR)', 0.1, 20, 0.1)}
                  </>
                )}
                {['PIVOT_POINTS', 'CPR', 'PREVIOUS_LEVELS', 'OPENING_RANGE'].includes(item.type) && (
                  <label className="text-[11px] text-slate-400">
                    Session timezone
                    <input
                      type="text"
                      value={item.session_timezone ?? 'Asia/Kolkata'}
                      onChange={(event) => update(item.id, { session_timezone: event.target.value })}
                      className="mt-1 w-full rounded-md border border-slate-700 bg-slate-950 px-2 py-1.5 text-xs text-white"
                    />
                  </label>
                )}

                <label className="text-[11px] text-slate-400">
                  Price source
                  <select
                    value={item.price_source ?? 'CLOSE'}
                    onChange={(event) => update(item.id, { price_source: event.target.value as PriceSource })}
                    className="mt-1 w-full rounded-md border border-slate-700 bg-slate-950 px-2 py-2 text-xs text-white"
                  >
                    {PRICE_SOURCES.map((source) => <option key={source} value={source}>{source}</option>)}
                  </select>
                </label>

                <label className="text-[11px] text-slate-400">
                  Line color
                  <input
                    type="color"
                    value={item.color}
                    onChange={(event) => update(item.id, { color: event.target.value })}
                    className="mt-1 h-8 w-full cursor-pointer rounded-md border border-slate-700 bg-slate-950 p-1"
                  />
                </label>
                <button
                  onClick={() => setSettings((current) => current.filter((entry) => entry.id !== item.id))}
                  className="flex h-8 items-center justify-center rounded-md border border-slate-800 px-3 text-slate-500 hover:border-rose-500/40 hover:text-rose-400"
                  title={`Remove ${indicatorDisplayName(item)}`}
                >
                  <Trash2 size={14} />
                </button>
              </div>
            ))}
          </div>
        )}
        {hasInvalidSettings && (
          <p className="mt-3 text-xs text-rose-400">Check indicator parameters: MACD requires Fast &lt; Slow (1–500) and Signal 1–500; RSI requires 0 ≤ Oversold &lt; Overbought ≤ 100.</p>
        )}
        {settings.some((item) => item.type === 'CVD' || item.type === 'BID_ASK_IMBALANCE') && (
          <p role="status" className="mt-3 rounded-lg border border-amber-500/30 bg-amber-500/5 p-3 text-xs text-amber-200">
            Order-flow outputs are unavailable from the connected OHLCV feed. CVD needs trade aggressor data; bid/ask imbalance needs synchronized quote sizes or level-2 depth. No synthetic values are generated.
          </p>
        )}
        {settings.some((item) => item.type === 'VOLUME_PROFILE' && item.profile_mode === 'VISIBLE_RANGE') && (
          <p role="status" className="mt-3 rounded-lg border border-sky-500/30 bg-sky-500/5 p-3 text-xs text-sky-200">
            Visible-range profiling is currently unavailable because the chart viewport is not passed to the calculation API. Use session, daily, weekly, monthly, or an explicit fixed range instead.
          </p>
        )}
        {settings.some((item) => item.type === 'ORDER_BLOCKS' || item.type === 'SUPPLY_DEMAND') && (
          <p role="status" className="mt-3 rounded-lg border border-violet-500/30 bg-violet-500/5 p-3 text-xs text-violet-200">
            Order blocks and supply/demand zones use the configured displacement and swing rules. These are explicit price-action interpretations, not universally standardized patterns.
          </p>
        )}
      </section>

      <section className="grid gap-4 md:grid-cols-2">
        <div className="rounded-xl border border-slate-800 bg-slate-900 p-4">
          <h3 className="text-xs font-bold uppercase tracking-wide text-slate-300">Available indicators</h3>
          <p className="mt-2 text-xs leading-relaxed text-slate-400">
            Trend, momentum, price-action, OHLCV volume, volume-profile and order-flow indicators are selectable.
            Volume profiles are estimates from candle ranges; true CVD and depth imbalance require
            connected trade or order-book data.
          </p>
        </div>
        <div className="rounded-xl border border-amber-500/20 bg-amber-500/5 p-4">
          <h3 className="text-xs font-bold uppercase tracking-wide text-amber-200">Backtest note</h3>
          <p className="mt-2 text-xs leading-relaxed text-amber-100/70">
            An indicator period in a strategy condition must exist in the saved set. Indicators are
            calculated from the selected underlying candles; parameterized indicators do not make
            unavailable historical option prices available.
          </p>
        </div>
      </section>
    </div>
  )
}
