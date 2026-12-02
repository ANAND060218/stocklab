import { useState, useEffect, useRef } from 'react'
import { useLocation, useNavigate } from 'react-router-dom'
import { createChart, ColorType, IChartApi, ISeriesApi, UTCTimestamp, SeriesMarker, Time } from 'lightweight-charts'
import {
  Play,
  RotateCcw,
  Plus,
  Trash2,
  Code2,
  LayoutTemplate,
  ChevronLeft,
  ChevronRight,
  ChevronDown,
  ChevronUp,
  Sparkles,
  Layers,
  Calendar,
  Clock,
  Shield,
  Sliders,
  TrendingUp,
  TrendingDown,
  CheckCircle2,
  Copy,
  Download,
  Info,
  Search,
  BookmarkCheck,
  AlertTriangle,
} from 'lucide-react'
import {
  IndicatorSetting,
  alignIndicatorPointsToCandles,
  INDICATOR_TYPES,
  indicatorConditionNames,
  indicatorSeriesNames,
  subscribeIndicatorSettings,
} from '../indicators'
import IndicatorPanels, { IndicatorChartSeries } from './IndicatorPanels'
import IndicatorSettingsToolbar from './IndicatorSettingsToolbar'
import StrategyDeployButton from './StrategyDeployButton'
import ChartTimeScaleSync from './ChartTimeScaleSync'
import {
  getCachedJson,
  getDerivativeExpiryChoices,
  getStrategyDefinition,
  listSavedStrategies,
  saveStrategyDefinition,
  updateStrategyDefinition,
  validateStrategyDefinition,
} from '../services/api'
import useChartIndicators from '../hooks/useChartIndicators'
import useIndicatorSettings from '../hooks/useIndicatorSettings'
import {
  downloadStrategyReport,
  formatDateIST,
  resolveLegExitReason,
  resolveLegExitTime,
} from '../utils/strategyReport'
import { canonicalBuilderConfig, explainStrategy } from '../utils/strategyBuilder'

export interface ConditionDef {
  id: string
  lhs: string
  op: string
  rhs_type: 'indicator' | 'value'
  rhs_indicator?: string
  rhs_value?: any
  rhs_upper_value?: number
  lhs_offset?: number
  rhs_offset?: number
  lookback?: number
  join?: 'AND' | 'OR'
  children?: ConditionDef[]
  conditions?: ConditionDef[]
}

type TransactionCostProfile = {
  exchange?: 'NSE' | 'BSE'
  profile_name?: string
  source?: string
  effective_from?: string
  effective_to?: string
  brokerage_rate?: number
  exchange_transaction_rate?: number
  gst_rate?: number
  stt_rate?: number
  sebi_rate?: number
  stamp_duty_rate?: number
  ipft_rate?: number
  other_rate?: number
}

export interface LegDef {
  leg_id: number
  action: 'Buy' | 'Sell'
  segment: 'Option' | 'Futures' | 'Equity'
  expiry: string
  strike_selection: 'ATM' | 'OTM 1' | 'OTM 2' | 'OTM 3' | 'OTM 4' | 'OTM 5' | 'ITM 1' | 'ITM 2' | 'ITM 3' | 'ITM 4' | 'ITM 5'
  option_type: 'CE' | 'PE'
  lots: number
  sl_type?: 'pct' | 'pts'
  stop_loss_pct?: number
  stop_loss_pts?: number
  tp_type?: 'pct' | 'pts'
  take_profit_pct?: number
  take_profit_pts?: number
}

export interface CaseDef {
  case_id: number
  name: string
  priority?: number
  entry_when: ConditionDef[]
  exit_when: ConditionDef[]
  legs: LegDef[]
  stop_loss_pct?: number
  take_profit_pct?: number
  sl_type?: 'pct' | 'pts'
  stop_loss_pts?: number
  tp_type?: 'pct' | 'pts'
  take_profit_pts?: number
}

export interface StrategyMetadata {
  version?: number
  category?: string
  market_outlook?: string
  volatility_outlook?: string
  risk_profile?: string
  maximum_theoretical_risk?: string
  purpose?: string
  ideal_market_conditions?: string
  when_to_use?: string
  when_to_avoid?: string
  entry_profile?: string
  leg_count?: number
  strike_relationship?: string
  expiry_relationship?: string
  risk_acknowledgement_required?: boolean
  risk_acknowledged?: boolean
  risk_warning?: string | null
  alternate_configuration?: string | null
}

export interface StrategyConfig {
  schema_version?: number
  run_name: string
  folder: string
  instrument: string
  segment?: 'Equity' | 'Index' | 'Futures' | 'Option'
  strategy_type: 'intraday' | 'positional'
  timeframe: string
  pricing_mode: 'historical'
  from_date: string
  to_date: string
  days: number
  capital: number
  slippage: number
  transaction_costs?: TransactionCostProfile
  indicator_config?: IndicatorSetting[]
  features: {
    trailing_stop_loss: boolean
    trail_when_pct?: number
    trail_by_pct?: number
    re_entry: boolean
    max_re_entries?: number
    cooldown_candles?: number
    re_execute: boolean
    move_sl_to_cost: boolean
    move_to_cost_trigger_pct?: number
  }
  trading_window: {
    start_time: string
    end_time: string
    days_of_week?: number[]
  }
  risk_management: {
    max_transactions_per_day: number
    transaction_sl_pct: number
    transaction_tp_pct: number
    daily_max_profit?: number
    daily_max_loss?: number
  }
  execution_assumptions?: Record<string, unknown>
  position_sizing?: Record<string, unknown>
  reentry_policy?: Record<string, unknown>
  cases: CaseDef[]
  strategy_metadata?: StrategyMetadata
}

const INDICATOR_OPTIONS = [
  { label: 'Current Candle Close', value: 'Current Candle Close' },
  { label: 'Current Candle Open', value: 'Current Candle Open' },
  { label: 'Current Candle High', value: 'Current Candle High' },
  { label: 'Current Candle Low', value: 'Current Candle Low' },
  { label: 'Previous Candle Close', value: 'Previous Candle Close' },
  { label: 'Previous Candle High', value: 'Previous Candle High' },
  { label: 'Previous Candle Low', value: 'Previous Candle Low' },
  { label: 'Current Candle HL2', value: 'HL2' },
  { label: 'Current Candle HLC3', value: 'HLC3' },
  { label: 'Current Candle OHLC4', value: 'OHLC4' },
  { label: 'EMA 9 (Fast)', value: 'EMA 9' },
  { label: 'EMA 20 (Trend)', value: 'EMA 20' },
  { label: 'EMA 21 (Slow)', value: 'EMA 21' },
  { label: 'EMA 50 (Intermediate)', value: 'EMA 50' },
  { label: 'EMA 200 (Long Term)', value: 'EMA 200' },
  { label: 'SMA 20', value: 'SMA 20' },
  { label: 'SMA 50', value: 'SMA 50' },
  { label: 'RSI (14)', value: 'RSI (14)' },
  { label: 'Supertrend (10, 3)', value: 'Supertrend (10, 3)' },
  { label: 'MACD Line', value: 'MACD Line' },
  { label: 'MACD Signal', value: 'MACD Signal' },
  { label: 'Bollinger Upper', value: 'Bollinger Upper' },
  { label: 'Bollinger Lower', value: 'Bollinger Lower' },
  { label: 'VWAP', value: 'VWAP' },
  { label: 'ATR (14)', value: 'ATR (14)' },
  { label: 'Time (HH:MM)', value: 'Time' },
  { label: 'Day of Week', value: 'Day of Week' },
]

const OPERATOR_OPTIONS = [
  { label: 'Crosses Above', value: 'Crosses Above' },
  { label: 'Crosses Below', value: 'Crosses Below' },
  { label: 'Is Greater Than (>)', value: '>' },
  { label: 'Is Less Than (<)', value: '<' },
  { label: 'Is Equal To (==)', value: '==' },
  { label: 'Is Not Equal To (!=)', value: '!=' },
  { label: 'Is Greater or Equal (>=)', value: '>=' },
  { label: 'Is Less or Equal (<=)', value: '<=' },
  { label: 'Is Between', value: 'BETWEEN' },
  { label: 'Is Outside Range', value: 'OUTSIDE' },
  { label: 'Is Rising', value: 'RISING' },
  { label: 'Is Falling', value: 'FALLING' },
  { label: 'Is Increasing', value: 'INCREASING' },
  { label: 'Is Decreasing', value: 'DECREASING' },
]

const INSTRUMENTS = [
  'NIFTY 50',
  'BANKNIFTY',
  'FINNIFTY',
  'MIDCPNIFTY',
  'SENSEX',
  'RELIANCE',
  'TCS',
  'INFY',
  'HDFCBANK',
  'ICICIBANK',
  'SBIN',
  'BHARTIARTL',
  'LT',
  'AXISBANK',
  'ITC',
]

const TIMEFRAMES = [
  { label: '1 Minute', value: '1m' },
  { label: '3 Minutes', value: '3m' },
  { label: '5 Minutes', value: '5m' },
  { label: '10 Minutes', value: '10m' },
  { label: '15 Minutes', value: '15m' },
  { label: '30 Minutes', value: '30m' },
  { label: '1 Hour', value: '1h' },
  { label: '1 Day', value: '1d' }
]

const TEMPLATE_CATEGORIES = [
  'all',
  'directional',
  'income',
  'volatility',
  'spread',
  'neutral',
  'calendar',
  'advanced',
]

const getDateRange = (days: number) => {
  const end = new Date()
  const start = new Date(end)
  start.setDate(end.getDate() - days)

  const formatDate = (date: Date) => {
    const year = date.getFullYear()
    const month = String(date.getMonth() + 1).padStart(2, '0')
    const day = String(date.getDate()).padStart(2, '0')
    return `${year}-${month}-${day}`
  }

  return {
    from_date: formatDate(start),
    to_date: formatDate(end),
  }
}

const DEFAULT_DATE_RANGE = getDateRange(30)
const WEEKDAYS = [
  { day: 0, label: 'Mon' },
  { day: 1, label: 'Tue' },
  { day: 2, label: 'Wed' },
  { day: 3, label: 'Thu' },
  { day: 4, label: 'Fri' },
  { day: 5, label: 'Sat' },
  { day: 6, label: 'Sun' },
]
const DEFAULT_DAYS_OF_WEEK = [0, 1, 2, 3, 4]
const exactExpiryDate = (expiry: string | undefined) =>
  /^EXACT_EXPIRY:(\d{4}-\d{2}-\d{2})$/.exec(expiry || '')?.[1] || ''
const expiryDropdownValue = (expiry: string | undefined) =>
  exactExpiryDate(expiry) || expiry === 'EXACT_EXPIRY'
    ? 'EXACT_EXPIRY'
    : expiry || 'Current Week'

const DEFAULT_CONFIG: StrategyConfig = {
  run_name: 'IronCondor-NearestExpiry-5M',
  folder: 'Options Delta-Neutral',
  instrument: 'NIFTY 50',
  strategy_type: 'intraday',
  timeframe: '5m',
  pricing_mode: 'historical',
  ...DEFAULT_DATE_RANGE,
  days: 30,
  capital: 150000,
  slippage: 0.05,
  transaction_costs: {},
  features: {
    trailing_stop_loss: true,
    trail_when_pct: 10.0,
    trail_by_pct: 5.0,
    re_entry: true,
    max_re_entries: 2,
    re_execute: false,
    move_sl_to_cost: true,
    move_to_cost_trigger_pct: 15.0
  },
  trading_window: {
    start_time: '09:20',
    end_time: '15:14',
    days_of_week: DEFAULT_DAYS_OF_WEEK,
  },
  risk_management: {
    max_transactions_per_day: 1,
    transaction_sl_pct: 25.0,
    transaction_tp_pct: 50.0,
    daily_max_profit: 20000,
    daily_max_loss: -10000
  },
  cases: [
    {
      case_id: 1,
      name: 'Case 1: Market Open Condor Entry',
      entry_when: [
        {
          id: 'c1',
          lhs: 'Time',
          op: '>=',
          rhs_type: 'value',
          rhs_value: '09:20',
          join: 'AND'
        }
      ],
      exit_when: [
        {
          id: 'x1',
          lhs: 'Time',
          op: '>=',
          rhs_type: 'value',
          rhs_value: '15:14'
        }
      ],
      legs: [
        { leg_id: 1, action: 'Buy', segment: 'Option', expiry: 'NEAREST_EXPIRY', strike_selection: 'OTM 2', option_type: 'CE', lots: 1, stop_loss_pct: 25, take_profit_pct: 50 },
        { leg_id: 2, action: 'Sell', segment: 'Option', expiry: 'NEAREST_EXPIRY', strike_selection: 'ATM', option_type: 'CE', lots: 1, stop_loss_pct: 25, take_profit_pct: 50 },
        { leg_id: 3, action: 'Sell', segment: 'Option', expiry: 'NEAREST_EXPIRY', strike_selection: 'ATM', option_type: 'PE', lots: 1, stop_loss_pct: 25, take_profit_pct: 50 },
        { leg_id: 4, action: 'Buy', segment: 'Option', expiry: 'NEAREST_EXPIRY', strike_selection: 'OTM 2', option_type: 'PE', lots: 1, stop_loss_pct: 25, take_profit_pct: 50 }
      ]
    }
  ]
}

export default function AlgoverseStudio() {
  const location = useLocation()
  const navigate = useNavigate()
  const [pendingAIDraft, setPendingAIDraft] = useState<Partial<StrategyConfig> | null>(null)
  const [activeTab, setActiveTab] = useState<'visual' | 'json'>('visual')
  const [config, setConfig] = useState<StrategyConfig>(DEFAULT_CONFIG)
  const [expiryChoices, setExpiryChoices] = useState<Record<'Option' | 'Futures', string[]>>({
    Option: [],
    Futures: [],
  })
  const [expiryChoicesLoaded, setExpiryChoicesLoaded] = useState(false)
  const [expiryChoicesLoading, setExpiryChoicesLoading] = useState(false)
  const [expiryChoicesError, setExpiryChoicesError] = useState<string | null>(null)
  const [jsonText, setJsonText] = useState<string>(JSON.stringify(DEFAULT_CONFIG, null, 2))
  const [activeCaseIdx, setActiveCaseIdx] = useState<number>(0)
  const [loading, setLoading] = useState<boolean>(false)
  const [templates, setTemplates] = useState<any[]>([])
  const [templateSearch, setTemplateSearch] = useState('')
  const [templateCategory, setTemplateCategory] = useState('all')
  const [templateError, setTemplateError] = useState<string | null>(null)
  const [templatesExpanded, setTemplatesExpanded] = useState(true)
  const [results, setResults] = useState<any | null>(null)
  const [backtestedConfig, setBacktestedConfig] = useState<StrategyConfig | null>(null)
  const [validationIssues, setValidationIssues] = useState<Array<{
    field_path: string
    error_code: string
    description: string
    blocks_execution: boolean
  }>>([])
  const [validationWarnings, setValidationWarnings] = useState<string[]>([])
  const [validating, setValidating] = useState(false)
  const [savedStrategyId, setSavedStrategyId] = useState<number | null>(null)
  const [savedStrategiesList, setSavedStrategiesList] = useState<any[]>([])
  const [loadingSavedList, setLoadingSavedList] = useState(false)
  const [selectedSavedId, setSelectedSavedId] = useState<string>('')
  const [saveName, setSaveName] = useState(DEFAULT_CONFIG.run_name)
  const [saveDescription, setSaveDescription] = useState('Editable Strategy Studio definition')
  const [saving, setSaving] = useState(false)
  const configRevisionRef = useRef(0)
  const { settings: indicatorSettings, updateSettings: updateIndicatorSettings } = useIndicatorSettings()
  const {
    result: chartIndicators,
    error: indicatorCalculationError,
  } = useChartIndicators(results?.candles, indicatorSettings, 0)
  const [activeAnalyticsTab, setActiveAnalyticsTab] = useState<'instruments' | 'trade_type' | 'day_of_week' | 'monthly_matrix'>('instruments')
  const [page, setPage] = useState<number>(1)
  const [pageSize, setPageSize] = useState<number>(10)
  const [markerFilter, setMarkerFilter] = useState<'latest20' | 'latest50' | 'all' | 'wins' | 'losses' | 'hidden'>('latest20')
  const chartContainerRef = useRef<HTMLDivElement>(null)
  const chartRef = useRef<IChartApi | null>(null)
  const candleSeriesRef = useRef<ISeriesApi<'Candlestick'> | null>(null)
  const indicatorSeriesRef = useRef<Map<string, ISeriesApi<'Line'>>>(new Map())
  const [timeScaleSync] = useState(() => new ChartTimeScaleSync())

  useEffect(() => {
    let active = true
    const loadExpiryChoices = async () => {
      if (!config.instrument || !config.from_date) {
        setExpiryChoices({ Option: [], Futures: [] })
        setExpiryChoicesLoaded(false)
        setExpiryChoicesError(null)
        return
      }
      const segments = Array.from(new Set(
        (config.cases || []).flatMap((strategyCase) =>
          (strategyCase.legs || [])
            .map((leg) => leg.segment)
            .filter((segment): segment is 'Option' | 'Futures' =>
              segment === 'Option' || segment === 'Futures',
            ),
        ),
      ))
      if (!segments.length) {
        setExpiryChoices({ Option: [], Futures: [] })
        setExpiryChoicesLoaded(true)
        setExpiryChoicesError(null)
        setExpiryChoicesLoading(false)
        return
      }
      setExpiryChoicesLoading(true)
      setExpiryChoicesLoaded(false)
      setExpiryChoicesError(null)
      const requestChoices = async (segment: 'Option' | 'Futures') => {
        try {
          const response = await getDerivativeExpiryChoices(
            config.instrument,
            config.from_date,
            segment,
          )
          return {
            segment,
            choices: Array.isArray(response.data?.choices) ? response.data.choices : [],
            error: null,
          }
        } catch (error) {
          return {
            segment,
            choices: [],
            error: error instanceof Error ? error.message : `Could not load ${segment} expiries.`,
          }
        }
      }
      const responses = await Promise.all(segments.map(requestChoices))
      if (!active) return
      const updatedChoices: Record<'Option' | 'Futures', string[]> = {
        Option: [],
        Futures: [],
      }
      responses.forEach(({ segment, choices }) => {
        updatedChoices[segment] = choices
      })
      setExpiryChoices(updatedChoices)
      setExpiryChoicesLoaded(true)
      setExpiryChoicesLoading(false)
      const errors = responses.filter((response) => response.error).map((response) => response.error)
      setExpiryChoicesError(errors.length ? errors.join(' ') : null)
    }
    void loadExpiryChoices()
    return () => {
      active = false
    }
  }, [config.instrument, config.from_date])

  useEffect(() => {
    const state = location.state as { aiDraft?: { config?: Partial<StrategyConfig> } } | null
    const draft = state?.aiDraft?.config
    if (!draft) return
    setPendingAIDraft(draft)
    navigate(location.pathname, { replace: true, state: null })
  }, [location.key, location.pathname, location.state, navigate])

  const loadAIDraft = () => {
    if (!pendingAIDraft) return
    const imported: StrategyConfig = {
      ...DEFAULT_CONFIG,
      ...pendingAIDraft,
      features: { ...DEFAULT_CONFIG.features, ...pendingAIDraft.features },
      trading_window: { ...DEFAULT_CONFIG.trading_window, ...pendingAIDraft.trading_window },
      risk_management: { ...DEFAULT_CONFIG.risk_management, ...pendingAIDraft.risk_management },
      cases: (pendingAIDraft.cases || DEFAULT_CONFIG.cases).map((strategyCase) => ({
        ...strategyCase,
        legs: (strategyCase.legs || []).map((leg) => ({
          ...leg,
          expiry: leg.expiry || 'NEAREST_EXPIRY',
        })),
      })),
    }
    setConfig(imported)
    if (Array.isArray(pendingAIDraft.indicator_config)) {
      updateIndicatorSettings(pendingAIDraft.indicator_config as IndicatorSetting[])
    }
    setJsonText(JSON.stringify(imported, null, 2))
    setActiveCaseIdx(0)
    setResults(null)
    setBacktestedConfig(null)
    configRevisionRef.current += 1
    setPendingAIDraft(null)
  }

  useEffect(() => subscribeIndicatorSettings(() => {
    configRevisionRef.current += 1
    setBacktestedConfig(null)
  }), [])

  const formatChartTime = (time: Time) => {
    const date = typeof time === 'number'
      ? new Date(time * 1000)
      : typeof time === 'string'
        ? new Date(time)
        : new Date(Date.UTC(time.year, time.month - 1, time.day))
    return date.toLocaleString('en-GB', {
      timeZone: 'Asia/Kolkata',
      day: '2-digit',
      month: 'short',
      hour: '2-digit',
      minute: '2-digit',
      hour12: false,
    })
  }

  const zoomChart = (days: number) => {
    if (!chartRef.current || !results?.candles || results.candles.length === 0) return
    if (days === 0) {
      chartRef.current.timeScale().fitContent()
      return
    }
    const lastTime = results.candles[results.candles.length - 1].time
    const fromTime = Math.max(results.candles[0].time, lastTime - days * 86400) as UTCTimestamp
    chartRef.current.timeScale().setVisibleRange({
      from: fromTime,
      to: lastTime as UTCTimestamp,
    })
  }

  // Create the chart only when new results arrive so changing marker filters
  // does not reset the user's zoom or scroll position.
  useEffect(() => {
    if (!results || !results.candles || !chartContainerRef.current) return

    // Clean up previous chart
    if (chartRef.current) {
      indicatorSeriesRef.current.clear()
      chartRef.current.remove()
      chartRef.current = null
    }

    const chart = createChart(chartContainerRef.current, {
      layout: { background: { type: ColorType.Solid, color: '#0f172a' }, textColor: '#94a3b8' },
      localization: {
        locale: 'en-IN',
        timeFormatter: (time: Time) => formatChartTime(time),
      },
      grid: { vertLines: { color: '#1e293b' }, horzLines: { color: '#1e293b' } },
      width: chartContainerRef.current.clientWidth,
      height: 420,
      crosshair: { mode: 0 },
      timeScale: {
        timeVisible: true,
        secondsVisible: false,
        borderColor: '#334155',
        tickMarkFormatter: (time: Time) => formatChartTime(time),
      },
      rightPriceScale: { borderColor: '#334155' },
    })
    chartRef.current = chart

    const candleSeries = chart.addCandlestickSeries({
      upColor: '#10b981',
      downColor: '#ef4444',
      borderUpColor: '#10b981',
      borderDownColor: '#ef4444',
      wickUpColor: '#10b981',
      wickDownColor: '#ef4444',
    })
    candleSeriesRef.current = candleSeries
    const unregisterSync = timeScaleSync.register(chart, candleSeries)

    const candleData = results.candles.map((c: any) => ({
      time: c.time as UTCTimestamp,
      open: c.open,
      high: c.high,
      low: c.low,
      close: c.close,
    }))
    candleSeries.setData(candleData)
    chart.timeScale().fitContent()
    if (candleData.length > 1) {
      const firstTime = candleData[0].time as number
      const lastTime = candleData[candleData.length - 1].time as number
      if (lastTime - firstTime > 120 * 86400) {
        chart.timeScale().setVisibleRange({
          from: Math.max(firstTime, lastTime - 90 * 86400) as UTCTimestamp,
          to: lastTime as UTCTimestamp,
        })
      }
    }

    // Resize handler
    const handleResize = () => {
      if (chartContainerRef.current && chartRef.current) {
        chartRef.current.applyOptions({ width: chartContainerRef.current.clientWidth })
      }
    }
    window.addEventListener('resize', handleResize)

    return () => {
      window.removeEventListener('resize', handleResize)
      unregisterSync()
      candleSeriesRef.current = null
      indicatorSeriesRef.current.clear()
      if (chartRef.current) {
        chartRef.current.remove()
        chartRef.current = null
      }
    }
  }, [results])

  useEffect(() => {
    const chart = chartRef.current
    for (const series of indicatorSeriesRef.current.values()) {
      chart?.removeSeries(series)
    }
    indicatorSeriesRef.current.clear()
    if (!chart || !results?.candles?.length) return

    const indicatorSeries = chartIndicators?.indicator_series || results.indicator_series || []
    const settings = chartIndicators?.indicator_config || indicatorSettings
    const overlayNames = new Set(
      settings
        .filter((setting: IndicatorSetting) =>
          setting.enabled && INDICATOR_TYPES.find((type) => type.type === setting.type)?.overlay
        )
        .flatMap(indicatorSeriesNames)
    )
    const candleTimes = results.candles.map((candle: { time: number }) => Number(candle.time))
    for (const indicator of indicatorSeries.filter(
      (item: IndicatorChartSeries) => overlayNames.has(item.name)
    )) {
      const setting = settings.find((item: IndicatorSetting) =>
        indicatorSeriesNames(item).includes(indicator.name)
      )
      const line = chart.addLineSeries({
        color: indicator.name.includes('POC')
          ? '#facc15'
          : indicator.name.includes('VAH')
            ? '#22c55e'
            : indicator.name.includes('VAL')
              ? '#ef4444'
              : indicator.name.includes('Upper Band')
                ? '#fbbf24'
                : indicator.name.includes('Lower Band')
                  ? '#f59e0b'
                  : indicator.color,
        lineWidth: 2,
        title: indicator.name,
        priceLineVisible: false,
      })
      const points = setting
        ? alignIndicatorPointsToCandles(indicator.points, candleTimes, setting, indicator.name)
        : indicator.points
      line.setData(points.map((point: { time: number; value: number }) => ({
        time: point.time as UTCTimestamp,
        value: point.value,
      })))
      indicatorSeriesRef.current.set(indicator.name, line)
    }
  }, [results, indicatorSettings, chartIndicators])

  // Update markers independently; avoid rebuilding the full chart on filter changes.
  useEffect(() => {
    if (!results?.candles || !candleSeriesRef.current) return
    const markers: SeriesMarker<UTCTimestamp>[] = []

    if (results.trades && results.trades.length > 0 && markerFilter !== 'hidden') {
      const candleTimes = results.candles.map((c: any) => c.time as number)

      const findNearestTime = (epoch: number): UTCTimestamp => {
        let low = 0
        let high = candleTimes.length - 1
        while (low <= high) {
          const middle = Math.floor((low + high) / 2)
          if (candleTimes[middle] === epoch) return candleTimes[middle] as UTCTimestamp
          if (candleTimes[middle] < epoch) low = middle + 1
          else high = middle - 1
        }
        if (high < 0) return candleTimes[0] as UTCTimestamp
        if (low >= candleTimes.length) return candleTimes[candleTimes.length - 1] as UTCTimestamp
        return (epoch - candleTimes[high] <= candleTimes[low] - epoch
          ? candleTimes[high]
          : candleTimes[low]) as UTCTimestamp
      }

      const toEpoch = (value: number | undefined, displayTime: string): number => {
        if (typeof value === 'number' && Number.isFinite(value)) return value
        const match = displayTime.match(/^(\d{1,2}) ([A-Za-z]{3}) (\d{4}) (\d{2}):(\d{2})$/)
        if (!match) return candleTimes[0]
        const month = new Date(`${match[2]} 1, 2000`).getMonth()
        return Math.floor(Date.UTC(
          Number(match[3]), month, Number(match[1]),
          Number(match[4]), Number(match[5])
        ) / 1000) - 19800
      }

      let filteredTrades = [...results.trades]
      if (markerFilter === 'latest20') {
        filteredTrades = filteredTrades.slice(-20)
      } else if (markerFilter === 'latest50') {
        filteredTrades = filteredTrades.slice(-50)
      } else if (markerFilter === 'wins') {
        filteredTrades = filteredTrades.filter((t: any) => t.profit > 0)
      } else if (markerFilter === 'losses') {
        filteredTrades = filteredTrades.filter((t: any) => t.profit < 0)
      }

      const entryMarkers = new Map<string, {
        time: UTCTimestamp
        position: 'belowBar' | 'aboveBar'
        color: string
        shape: 'arrowUp' | 'arrowDown'
        labels: Set<string>
      }>()
      const exitMarkers = new Map<number, { time: UTCTimestamp; profit: number; count: number }>()
      for (const tr of filteredTrades) {
        const entryTime = findNearestTime(toEpoch(tr.entry_timestamp, tr.entry_time))
        const legs = tr.legs?.length ? tr.legs : [{ action: 'Buy', segment: 'Futures' }]
        for (const leg of legs) {
          const action = String(leg.action || 'Buy').toUpperCase()
          const isBuy = action === 'BUY'
          const type = leg.option_type === 'CE' || leg.option_type === 'PE'
            ? leg.option_type
            : leg.segment === 'Equity' ? 'EQ' : 'FUT'
          const strike = leg.strike ? ` ${leg.strike}` : ''
          const position = isBuy ? 'belowBar' : 'aboveBar'
          const key = `${entryTime}-${position}`
          const existing = entryMarkers.get(key)
          if (existing) {
            existing.labels.add(`${action} ${type}${strike}`)
          } else {
            entryMarkers.set(key, {
              time: entryTime,
              position,
              color: isBuy ? '#10b981' : '#ef4444',
              shape: isBuy ? 'arrowUp' : 'arrowDown',
              labels: new Set([`${action} ${type}${strike}`]),
            })
          }
        }
        const exitTime = findNearestTime(toEpoch(tr.exit_timestamp, tr.exit_time))
        const exit = exitMarkers.get(exitTime)
        if (exit) {
          exit.profit += Number(tr.profit) || 0
          exit.count += 1
        } else {
          exitMarkers.set(exitTime, {
            time: exitTime,
            profit: Number(tr.profit) || 0,
            count: 1,
          })
        }
      }
      for (const marker of entryMarkers.values()) {
        const labels = [...marker.labels]
        const displayedLabels = labels.slice(0, 2).join(' · ')
        const remaining = labels.length - 2
        markers.push({
          time: marker.time,
          position: marker.position,
          color: marker.color,
          shape: marker.shape,
          text: `${displayedLabels}${remaining > 0 ? ` · +${remaining} legs` : ''}`,
        })
      }
      for (const marker of exitMarkers.values()) {
        markers.push({
          time: marker.time,
          position: 'aboveBar',
          color: marker.profit >= 0 ? '#10b981' : '#ef4444',
          shape: 'arrowDown',
          text: `EXIT ${marker.profit >= 0 ? '+' : ''}₹${marker.profit.toFixed(0)}${marker.count > 1 ? ` ×${marker.count}` : ''}`,
        })
      }
    }

    markers.sort((a, b) => (a.time as number) - (b.time as number))
    candleSeriesRef.current.setMarkers(markers)
  }, [results, markerFilter])

  // Fetch Templates
  useEffect(() => {
    const controller = new AbortController()
    getCachedJson<unknown>('/api/backtest/templates', {
      signal: controller.signal,
      ttlMs: 60_000,
    })
      .then((data) => {
        if (!Array.isArray(data)) throw new Error('The template service returned an invalid response.')
        setTemplates(data)
      })
      .catch((error: Error) => {
        if (error.name !== 'AbortError') setTemplateError(error.message)
      })
    return () => controller.abort()
  }, [])

  const fetchSavedStrategies = async () => {
    try {
      setLoadingSavedList(true)
      const res = await listSavedStrategies()
      setSavedStrategiesList(res.data || [])
    } catch {
      // ignore
    } finally {
      setLoadingSavedList(false)
    }
  }

  useEffect(() => {
    fetchSavedStrategies()
  }, [])

  const loadSavedStrategyById = async (id: number) => {
    if (!id) return
    try {
      const response = await getStrategyDefinition(id)
      const saved = response.data.strategy as Partial<StrategyConfig>
      const imported: StrategyConfig = {
        ...DEFAULT_CONFIG,
        ...saved,
        features: { ...DEFAULT_CONFIG.features, ...saved.features },
        trading_window: { ...DEFAULT_CONFIG.trading_window, ...saved.trading_window },
        risk_management: { ...DEFAULT_CONFIG.risk_management, ...saved.risk_management },
        cases: saved.cases || DEFAULT_CONFIG.cases,
      }
      updateConfig(imported)
      if (Array.isArray(saved.indicator_config)) {
        updateIndicatorSettings(saved.indicator_config as IndicatorSetting[])
      }
      setSaveName(response.data.name || imported.run_name)
      setSavedStrategyId(response.data.id)
      setSelectedSavedId(String(id))
      setValidationIssues([])
    } catch (error: any) {
      alert(error.message || 'Saved strategy could not be loaded.')
    }
  }

  // Two-way JSON Sync
  const handleJsonChange = (text: string) => {
    configRevisionRef.current += 1
    setJsonText(text)
    setResults(null)
    setBacktestedConfig(null)
    try {
      const parsed = JSON.parse(text)
      const parsedConfig = {
        ...DEFAULT_CONFIG,
        ...parsed,
        trading_window: { ...DEFAULT_CONFIG.trading_window, ...parsed.trading_window },
      }
      setConfig(parsedConfig)
      if (Array.isArray(parsed.indicator_config)) {
        updateIndicatorSettings(parsed.indicator_config as IndicatorSetting[])
      }
      if (activeCaseIdx >= (parsedConfig.cases?.length || 1)) {
        setActiveCaseIdx(0)
      }
    } catch {}
  }

  const updateConfig = (newCfg: StrategyConfig) => {
    configRevisionRef.current += 1
    setConfig(newCfg)
    setJsonText(JSON.stringify(newCfg, null, 2))
    setResults(null)
    setBacktestedConfig(null)
  }

  // Load Template
  const loadTemplate = (tmpl: any) => {
    const metadata = tmpl.strategy_metadata as StrategyMetadata | undefined
    if (
      metadata?.risk_acknowledgement_required &&
      !window.confirm(metadata.risk_warning || 'This strategy has substantial or undefined risk. Continue?')
    ) {
      return
    }
    const templateDays = typeof tmpl.days === 'number' && Number.isFinite(tmpl.days) && tmpl.days > 0
      ? tmpl.days
      : DEFAULT_CONFIG.days
    const templateCases = Array.isArray(tmpl.cases) ? tmpl.cases : []
    const normalizeCondition = (condition: any): ConditionDef => {
      const nested = condition?.children || condition?.conditions
      if (Array.isArray(nested)) {
        return {
          ...condition,
          children: nested.map(normalizeCondition),
          conditions: undefined,
          join: condition.join === 'OR' ? 'OR' : 'AND',
        }
      }
      const rhsType = condition?.rhs_type || (condition?.rhs_indicator ? 'indicator' : 'value')
      return {
        ...condition,
        id: condition?.id || `condition_${Date.now()}_${Math.random().toString(36).slice(2)}`,
        lhs: condition?.lhs || condition?.indicator || 'Current Candle Close',
        op: condition?.op || condition?.operator || '==',
        rhs_type: rhsType,
        rhs_value: condition?.rhs_value ?? condition?.value,
        rhs_indicator: condition?.rhs_indicator,
        join: condition?.join === 'OR' ? 'OR' : 'AND',
      }
    }
    const merged = {
      ...DEFAULT_CONFIG,
      ...tmpl,
      ...getDateRange(templateDays),
      days: templateDays,
      run_name: tmpl.run_name || tmpl.name || DEFAULT_CONFIG.run_name,
      features: { ...DEFAULT_CONFIG.features, ...tmpl.features },
      trading_window: { ...DEFAULT_CONFIG.trading_window, ...tmpl.trading_window },
      risk_management: { ...DEFAULT_CONFIG.risk_management, ...tmpl.risk_management },
      execution_assumptions: { ...DEFAULT_CONFIG.execution_assumptions, ...tmpl.execution_assumptions },
      position_sizing: { ...DEFAULT_CONFIG.position_sizing, ...tmpl.position_sizing },
      reentry_policy: { ...DEFAULT_CONFIG.reentry_policy, ...tmpl.reentry_policy },
      cases: templateCases.length > 0
        ? templateCases.map((strategyCase: any, caseIndex: number) => ({
          ...strategyCase,
          case_id: Number(strategyCase.case_id) || caseIndex + 1,
          name: strategyCase.name || `Case ${caseIndex + 1}`,
          entry_when: Array.isArray(strategyCase.entry_when) ? strategyCase.entry_when.map(normalizeCondition) : [],
          exit_when: Array.isArray(strategyCase.exit_when) ? strategyCase.exit_when.map(normalizeCondition) : [],
          legs: Array.isArray(strategyCase.legs)
            ? strategyCase.legs.map((leg: LegDef) => ({
              ...leg,
              expiry: leg.expiry || 'NEAREST_EXPIRY',
            }))
            : [],
        }))
        : DEFAULT_CONFIG.cases,
      strategy_metadata: metadata?.risk_acknowledgement_required
        ? { ...metadata, risk_acknowledged: true }
        : metadata,
    }
    updateConfig(merged)
    if (Array.isArray(tmpl.indicator_config)) {
      updateIndicatorSettings(tmpl.indicator_config as IndicatorSetting[])
    }
    setActiveCaseIdx(0)
  }

  const filteredTemplates = templates.filter((tmpl) => {
    const metadata = tmpl.strategy_metadata as StrategyMetadata | undefined
    const categoryMatches = templateCategory === 'all' || metadata?.category === templateCategory
    const searchableText = [
      tmpl.name,
      tmpl.description,
      metadata?.category,
      metadata?.market_outlook,
      metadata?.ideal_market_conditions,
    ].filter(Boolean).join(' ').toLowerCase()
    return categoryMatches && searchableText.includes(templateSearch.trim().toLowerCase())
  })

  // Date Quick Presets
  const setDurationPreset = (days: number) => {
    updateConfig({
      ...config,
      days,
      ...getDateRange(days),
    })
  }

  // Cases Management
  const defaultExpiryForNewLeg = (strategyCase?: CaseDef) => {
    const caseOptionLeg = strategyCase?.legs.find((leg) => leg.segment === 'Option')
    if (caseOptionLeg) return caseOptionLeg.expiry ?? 'Current Week'

    const strategyOptionLeg = config.cases
      .flatMap((item) => item.legs)
      .find((leg) => leg.segment === 'Option')
    return strategyOptionLeg
      ? strategyOptionLeg.expiry ?? 'Current Week'
      : 'NEAREST_EXPIRY'
  }

  const addCase = () => {
    const newCaseId = config.cases.length + 1
    const newCase: CaseDef = {
      case_id: newCaseId,
      name: `Case ${newCaseId}: Strategy Rule`,
      entry_when: [
        {
          id: `c_${Date.now()}`,
          lhs: 'Current Candle Close',
          op: 'Crosses Above',
          rhs_type: 'indicator',
          rhs_indicator: 'EMA 20',
          join: 'AND'
        }
      ],
      exit_when: [
        {
          id: `x_${Date.now()}`,
          lhs: 'Time',
          op: '>=',
          rhs_type: 'value',
          rhs_value: '15:14'
        }
      ],
      legs: [
        {
          leg_id: 1,
          action: 'Buy',
          segment: 'Option',
          expiry: defaultExpiryForNewLeg(),
          strike_selection: 'ATM',
          option_type: 'CE',
          lots: 1,
          stop_loss_pct: 20,
          take_profit_pct: 50
        }
      ]
    }
    const updatedCases = [...config.cases, newCase]
    updateConfig({ ...config, cases: updatedCases })
    setActiveCaseIdx(updatedCases.length - 1)
  }

  const removeCase = (index: number) => {
    if (config.cases.length <= 1) {
      alert('Strategy must have at least one case.')
      return
    }
    const updatedCases = config.cases.filter((_, idx) => idx !== index)
    updateConfig({ ...config, cases: updatedCases })
    setActiveCaseIdx(Math.max(0, index - 1))
  }

  const updateActiveCase = (updater: (c: CaseDef) => CaseDef) => {
    const updatedCases = [...config.cases]
    updatedCases[activeCaseIdx] = updater({ ...updatedCases[activeCaseIdx] })
    updateConfig({ ...config, cases: updatedCases })
  }

  // Conditions Management
  const addCondition = (type: 'entry_when' | 'exit_when') => {
    updateActiveCase((currCase) => {
      const list = currCase[type] || []
      const newCond: ConditionDef = {
        id: `cond_${Date.now()}`,
        lhs: 'Current Candle Close',
        op: 'Crosses Above',
        rhs_type: 'indicator',
        rhs_indicator: 'EMA 20',
        join: 'AND'
      }
      return {
        ...currCase,
        [type]: [...list, newCond]
      }
    })
  }

  const addConditionGroup = (type: 'entry_when' | 'exit_when') => {
    updateActiveCase((currCase) => ({
      ...currCase,
      [type]: [...currCase[type], {
        id: `group_${Date.now()}`,
        lhs: '',
        op: '==',
        rhs_type: 'value',
        join: 'AND',
        children: [{
          id: `cond_${Date.now()}_child`,
          lhs: 'Current Candle Close',
          op: 'Crosses Above',
          rhs_type: 'indicator',
          rhs_indicator: 'EMA 20',
          join: 'AND',
        }],
      }],
    }))
  }

  const updateConditionGroup = (
    type: 'entry_when' | 'exit_when',
    groupIdx: number,
    updater: (group: ConditionDef) => ConditionDef,
  ) => {
    updateActiveCase((currCase) => {
      const updated = [...currCase[type]]
      updated[groupIdx] = updater(updated[groupIdx])
      return { ...currCase, [type]: updated }
    })
  }

  const removeCondition = (type: 'entry_when' | 'exit_when', condIdx: number) => {
    updateActiveCase((currCase) => ({
      ...currCase,
      [type]: currCase[type].filter((_, idx) => idx !== condIdx)
    }))
  }

  const updateCondition = (type: 'entry_when' | 'exit_when', condIdx: number, field: keyof ConditionDef, val: any) => {
    updateActiveCase((currCase) => {
      const updatedList = [...currCase[type]]
      updatedList[condIdx] = { ...updatedList[condIdx], [field]: val }
      return {
        ...currCase,
        [type]: updatedList
      }
    })
  }

  // Legs Management
  const addLeg = () => {
    updateActiveCase((currCase) => {
      const curLegs = currCase.legs || []
      const newLeg: LegDef = {
        leg_id: curLegs.length + 1,
        action: 'Buy',
        segment: 'Option',
        expiry: defaultExpiryForNewLeg(currCase),
        strike_selection: 'ATM',
        option_type: 'CE',
        lots: 1,
        stop_loss_pct: 25,
        take_profit_pct: 50
      }
      return { ...currCase, legs: [...curLegs, newLeg] }
    })
  }

  const removeLeg = (legIdx: number) => {
    updateActiveCase((currCase) => ({
      ...currCase,
      legs: currCase.legs.filter((_, idx) => idx !== legIdx)
    }))
  }

  const updateLeg = (legIdx: number, field: keyof LegDef, val: any) => {
    updateActiveCase((currCase) => {
      const updatedLegs = [...currCase.legs]
      updatedLegs[legIdx] = { ...updatedLegs[legIdx], [field]: val }
      return { ...currCase, legs: updatedLegs }
    })
  }

  const currentCanonicalConfig = () => canonicalBuilderConfig(config, indicatorSettings)

  const validateCurrentStrategy = async (): Promise<boolean> => {
    setValidating(true)
    setValidationIssues([])
    setValidationWarnings([])
    try {
      const response = await validateStrategyDefinition(currentCanonicalConfig())
      const payload = response.data
      setValidationIssues(payload.issues || [])
      setValidationWarnings(payload.warnings || [])
      return Boolean(payload.execution_ready)
    } catch (error: any) {
      const issues = error.response?.data?.detail?.issues
      if (Array.isArray(issues)) setValidationIssues(issues)
      else setValidationIssues([{
        field_path: '$',
        error_code: 'VALIDATION_REQUEST_FAILED',
        description: error.message || 'The backend validator could not be reached.',
        blocks_execution: true,
      }])
      return false
    } finally {
      setValidating(false)
    }
  }

  const saveCurrentStrategy = async () => {
    if (!(await validateCurrentStrategy())) return
    setSaving(true)
    try {
      const response = savedStrategyId
        ? await updateStrategyDefinition(savedStrategyId, saveName, saveDescription, currentCanonicalConfig())
        : await saveStrategyDefinition(saveName, saveDescription, currentCanonicalConfig())
      setSavedStrategyId(response.data.id)
      setSelectedSavedId(String(response.data.id))
      fetchSavedStrategies()
      alert(`Strategy saved (ID ${response.data.id}).`)
    } catch (error: any) {
      const detail = error.response?.data?.detail
      alert(typeof detail === 'string' ? detail : error.message || 'Strategy could not be saved.')
    } finally {
      setSaving(false)
    }
  }

  const reloadSavedStrategy = async () => {
    if (!savedStrategyId) return
    try {
      const response = await getStrategyDefinition(savedStrategyId)
      const saved = response.data.strategy as Partial<StrategyConfig>
      const imported: StrategyConfig = {
        ...DEFAULT_CONFIG,
        ...saved,
        features: { ...DEFAULT_CONFIG.features, ...saved.features },
        trading_window: { ...DEFAULT_CONFIG.trading_window, ...saved.trading_window },
        risk_management: { ...DEFAULT_CONFIG.risk_management, ...saved.risk_management },
        cases: saved.cases || DEFAULT_CONFIG.cases,
      }
      updateConfig(imported)
      if (Array.isArray(saved.indicator_config)) updateIndicatorSettings(saved.indicator_config as IndicatorSetting[])
      setSaveName(response.data.name || imported.run_name)
      setValidationIssues([])
    } catch (error: any) {
      alert(error.message || 'Saved strategy could not be reloaded.')
    }
  }

  // Run Algoverse Backtest
  const runAlgoverseBacktest = async (replayFromArchives = false) => {
    const configRevision = configRevisionRef.current
    const backtestConfig = replayFromArchives && backtestedConfig
      ? backtestedConfig
      : currentCanonicalConfig()
    const requestConfig = replayFromArchives && results?.candle_archives
      ? {
          ...backtestConfig,
          market_data_snapshot_hash: results.market_data_snapshot_hash,
          candle_archives: results.candle_archives,
        }
      : backtestConfig
    setLoading(true)
    setResults(null)
    setBacktestedConfig(null)
    try {
      const res = await fetch('/api/backtest/run-algoverse', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(requestConfig)
      })
      if (!res.ok) {
        const err = await res.text()
        throw new Error(err || `HTTP ${res.status}`)
      }
      const data = await res.json()
      if (configRevisionRef.current !== configRevision) return
      setResults(data)
      setBacktestedConfig(backtestConfig)
      setPage(1)
    } catch (err: any) {
      alert(`Strategy backtest error: ${err.message}`)
    } finally {
      setLoading(false)
    }
  }

  const activeCase = config.cases[activeCaseIdx] || config.cases[0]
  const configuredIndicatorOptions = indicatorSettings
    .filter((indicator) => indicator.enabled)
    .flatMap((indicator) => indicatorConditionNames(indicator))
    .map((name) => ({ label: name, value: name }))
  const indicatorOptions = Array.from(
    new Map([...INDICATOR_OPTIONS, ...configuredIndicatorOptions].map((item) => [item.value, item])).values()
  )

  return (
    <div className="space-y-6">
      {pendingAIDraft && (
        <div className="fixed inset-0 z-[100] flex items-center justify-center bg-black/70 p-4">
          <div role="dialog" aria-modal="true" aria-labelledby="ai-draft-title" className="w-full max-w-lg rounded-2xl border border-slate-700 bg-slate-900 p-6 shadow-2xl">
            <h2 id="ai-draft-title" className="text-lg font-bold text-white">Load validated AI draft?</h2>
            <p className="mt-2 text-sm leading-6 text-slate-300">Loading this draft will replace the current unsaved Strategy Studio configuration. It will not save or deploy the strategy.</p>
            <div className="mt-5 flex justify-end gap-2">
              <button onClick={() => setPendingAIDraft(null)} className="rounded-lg border border-slate-700 px-4 py-2 text-sm text-slate-200 hover:bg-slate-800">Keep current strategy</button>
              <button onClick={loadAIDraft} className="rounded-lg bg-indigo-600 px-4 py-2 text-sm font-semibold text-white hover:bg-indigo-500">Load draft</button>
            </div>
          </div>
        </div>
      )}
      {/* Algoverse Top Banner & Mode Switcher */}
      <div className="bg-gradient-to-r from-slate-900 via-indigo-950/40 to-slate-900 border border-slate-800 p-5 rounded-2xl flex flex-wrap items-center justify-between gap-4">
        <div>
          <div className="flex items-center gap-2">
            <span className="px-2.5 py-0.5 rounded-full text-[11px] font-bold bg-indigo-500/20 text-indigo-300 border border-indigo-500/30">
              Upstox Algoverse Engine
            </span>
            <span className="text-xs text-slate-400">1:1 Multi-Case Options Strategy Architecture</span>
          </div>
          <h1 className="text-xl font-extrabold text-white mt-1 flex items-center gap-2">
            <Sparkles size={20} className="text-indigo-400" />
            Strategy Studio &amp; Multi-Leg Options Lab
          </h1>
        </div>

        <div className="flex items-center gap-3">
          <a
            href="/indicators"
            className="flex items-center gap-1.5 rounded-lg border border-slate-700 px-3 py-2 text-xs font-semibold text-slate-300 transition hover:border-indigo-500/50 hover:bg-slate-800 hover:text-white"
          >
            <Sliders size={14} /> Indicator Studio
          </a>
          {/* Visual vs JSON Switcher */}
          <div className="flex bg-slate-950 p-1 rounded-xl border border-slate-800">
            <button
              onClick={() => setActiveTab('visual')}
              className={`flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-semibold transition ${
                activeTab === 'visual' ? 'bg-indigo-600 text-white shadow' : 'text-slate-400 hover:text-white'
              }`}
            >
              <LayoutTemplate size={14} /> Visual Builder
            </button>
            <button
              onClick={() => setActiveTab('json')}
              className={`flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-semibold transition ${
                activeTab === 'json' ? 'bg-indigo-600 text-white shadow' : 'text-slate-400 hover:text-white'
              }`}
            >
              <Code2 size={14} /> JSON Editor
            </button>
          </div>

          <button
            onClick={() => runAlgoverseBacktest()}
            disabled={loading}
            className="flex items-center gap-2 px-6 py-2.5 bg-emerald-600 hover:bg-emerald-500 disabled:opacity-50 text-white rounded-xl text-sm font-bold shadow-lg shadow-emerald-600/30 transition transform hover:-translate-y-0.5"
          >
            {loading ? <RotateCcw size={16} className="animate-spin" /> : <Play size={16} />}
            {loading ? 'Simulating Strategy...' : 'Run Algoverse Backtest'}
          </button>
          <button
            onClick={validateCurrentStrategy}
            disabled={validating || loading}
            className="flex items-center gap-2 px-4 py-2.5 bg-slate-800 hover:bg-slate-700 disabled:opacity-50 text-slate-200 rounded-xl text-sm font-semibold border border-slate-700"
          >
            <CheckCircle2 size={16} /> {validating ? 'Validating...' : 'Validate'}
          </button>
          <button
            onClick={saveCurrentStrategy}
            disabled={saving || validating}
            className="flex items-center gap-2 px-4 py-2.5 bg-indigo-600 hover:bg-indigo-500 disabled:opacity-50 text-white rounded-xl text-sm font-semibold"
          >
            {saving ? <RotateCcw size={16} className="animate-spin" /> : <Download size={16} />}
            {savedStrategyId ? 'Update Saved' : 'Save Strategy'}
          </button>
          {savedStrategyId && (
            <button
              onClick={reloadSavedStrategy}
              disabled={saving}
              className="flex items-center gap-2 px-4 py-2.5 bg-slate-800 hover:bg-slate-700 disabled:opacity-50 text-slate-200 rounded-xl text-sm font-semibold border border-slate-700"
            >
              <RotateCcw size={16} /> Reload #{savedStrategyId}
            </button>
          )}
          <StrategyDeployButton
            source="algoverse"
            symbol={backtestedConfig?.instrument || config.instrument}
            timeframe={backtestedConfig?.timeframe || config.timeframe}
            capital={backtestedConfig?.capital || config.capital}
            strategyConfig={backtestedConfig || {}}
            backtestSummary={{
              net_pnl: results?.net_profit,
              total_trades: results?.total_trades,
              win_rate: results?.winning_probability,
              max_drawdown: results?.max_drawdown,
            }}
            disabled={!results || !backtestedConfig || loading}
            buttonLabel="Add to Strategies"
          />
          <p className="basis-full text-right text-[11px] text-amber-300">
            Algoverse currently deploys in paper mode; live multi-leg option execution is not enabled.
          </p>
        </div>
      </div>

      <section className="rounded-2xl border border-slate-800 bg-slate-900 p-4 space-y-3" aria-label="Strategy contract status">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h2 className="text-sm font-bold text-white">Canonical strategy explanation</h2>
            <p className="mt-1 text-xs leading-5 text-slate-300">{explainStrategy(config)}</p>
          </div>
          <div className="flex items-center gap-2">
            <input
              value={saveName}
              onChange={(event) => setSaveName(event.target.value)}
              aria-label="Saved strategy name"
              className="w-48 rounded-lg border border-slate-700 bg-slate-800 px-3 py-2 text-xs text-white"
            />
            <span className="rounded-full border border-indigo-500/30 bg-indigo-500/10 px-2.5 py-1 text-[11px] text-indigo-300">
              Schema v{config.schema_version || 2}
            </span>
          </div>
        </div>
        {validationWarnings.map((warning) => (
          <p key={warning} className="text-xs text-amber-300">{warning}</p>
        ))}
        {validationIssues.length > 0 && (
          <div className="space-y-1 rounded-xl border border-rose-500/30 bg-rose-950/20 p-3">
            {validationIssues.map((issue, index) => (
              <p key={`${issue.field_path}-${index}`} className="text-xs text-rose-200">
                <span className="font-semibold">{issue.field_path}</span>: {issue.description}
              </p>
            ))}
          </div>
        )}
      </section>

      {/* Saved Strategy Library */}
      <section className="p-5 bg-slate-900 border border-slate-800 rounded-2xl space-y-3" aria-label="Saved Strategy Library">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <div className="flex items-center gap-2">
              <span className="px-2 py-0.5 rounded text-[10px] font-bold bg-emerald-500/20 text-emerald-300 border border-emerald-500/30">
                Database Library
              </span>
              <h2 className="text-sm font-bold text-white flex items-center gap-2">
                <BookmarkCheck size={16} className="text-emerald-400" /> Saved Strategies ({savedStrategiesList.length})
              </h2>
            </div>
            <p className="text-xs text-slate-400 mt-1">
              Select any saved strategy draft or previous version (e.g. #16) to load directly into the editor and backtest.
            </p>
          </div>
          <div className="flex items-center gap-2">
            <select
              value={selectedSavedId}
              onChange={(e) => {
                setSelectedSavedId(e.target.value)
                if (e.target.value) loadSavedStrategyById(Number(e.target.value))
              }}
              className="w-80 px-3 py-2 bg-slate-800 border border-slate-700 text-white rounded-lg text-xs font-medium focus:border-indigo-500 focus:outline-none"
              aria-label="Select saved strategy"
            >
              <option value="">-- Select a saved strategy ({savedStrategiesList.length} in DB) --</option>
              {savedStrategiesList.map((s) => (
                <option key={s.id} value={s.id}>
                  #{s.id}: {s.name} ({s.timeframe || '5m'} {s.instrument || 'NIFTY 50'})
                </option>
              ))}
            </select>
            <button
              onClick={() => fetchSavedStrategies()}
              disabled={loadingSavedList}
              className="p-2 bg-slate-800 hover:bg-slate-700 text-slate-300 rounded-lg text-xs transition"
              title="Refresh saved strategies from database"
            >
              <RotateCcw size={14} className={loadingSavedList ? 'animate-spin' : ''} />
            </button>
          </div>
        </div>
      </section>

      {/* Predefined strategy library */}
      <section className="p-5 bg-slate-900 border border-slate-800 rounded-2xl space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <div className="flex items-center gap-3">
              <h2 className="text-sm font-bold text-white flex items-center gap-2">
                <Layers size={16} className="text-indigo-400" /> Predefined Strategies
              </h2>
              <span className="text-[11px] text-slate-500">
                {filteredTemplates.length} of {templates.length}
              </span>
            </div>
            <p className="text-xs text-slate-400 mt-1">
              Choose a template to populate editable entry conditions and option legs.
            </p>
          </div>
          <div className="flex flex-wrap gap-2">
            <label className="relative">
              <Search size={14} className="absolute left-3 top-2.5 text-slate-500" />
              <input
                type="search"
                value={templateSearch}
                onChange={(event) => setTemplateSearch(event.target.value)}
                placeholder="Search strategies"
                className="w-52 pl-8 pr-3 py-2 bg-slate-800 border border-slate-700 text-white rounded-lg text-xs"
              />
            </label>
            <select
              value={templateCategory}
              onChange={(event) => setTemplateCategory(event.target.value)}
              className="px-3 py-2 bg-slate-800 border border-slate-700 text-white rounded-lg text-xs"
              aria-label="Filter strategy category"
            >
              {TEMPLATE_CATEGORIES.map((category) => (
                <option key={category} value={category}>
                  {category === 'all' ? 'All categories' : category[0].toUpperCase() + category.slice(1)}
                </option>
              ))}
            </select>
            <button
              type="button"
              onClick={() => setTemplatesExpanded((expanded) => !expanded)}
              aria-expanded={templatesExpanded}
              aria-controls="predefined-strategy-list"
              className="inline-flex items-center gap-1.5 px-3 py-2 bg-slate-800 hover:bg-slate-700 border border-slate-700 text-slate-200 rounded-lg text-xs transition"
            >
              {templatesExpanded ? <ChevronUp size={14} /> : <ChevronDown size={14} />}
              {templatesExpanded ? 'Collapse list' : 'Show strategies'}
            </button>
          </div>
        </div>

        <div
          id="predefined-strategy-list"
          hidden={!templatesExpanded}
          className={`${templatesExpanded
            ? 'grid max-h-[34rem] grid-cols-1 gap-3 overflow-y-auto overscroll-contain pr-2 md:grid-cols-2 xl:grid-cols-3'
            : 'hidden'}`}
        >
          {templateError && (
            <p className="md:col-span-2 xl:col-span-3 text-center text-xs text-rose-300 py-4">
              Could not load predefined strategies: {templateError}
            </p>
          )}
          {filteredTemplates.map((tmpl, templateIndex) => {
            const metadata = tmpl.strategy_metadata as StrategyMetadata | undefined
            const legs = tmpl.cases?.[0]?.legs || []
            return (
              <article key={`${tmpl.id || 'template'}-${templateIndex}`} className="bg-slate-950/60 border border-slate-800 rounded-xl p-4 flex flex-col gap-3">
                <div className="flex items-start justify-between gap-2">
                  <div>
                    <h3 className="text-sm font-semibold text-slate-100">{tmpl.name}</h3>
                    <p className="text-[11px] text-indigo-300 mt-1">
                      {(metadata?.category || tmpl.folder || 'Strategy').replace(/_/g, ' ')}
                      {' · '}{metadata?.leg_count ?? legs.length} leg{(metadata?.leg_count ?? legs.length) === 1 ? '' : 's'}
                      {metadata?.market_outlook ? ` · ${metadata.market_outlook}` : ''}
                    </p>
                  </div>
                  {metadata?.risk_acknowledgement_required && (
                    <AlertTriangle size={16} className="shrink-0 text-amber-400" aria-label="Risk acknowledgement required" />
                  )}
                  {false && activeCase?.entry_when?.some((condition) => condition.children?.length || condition.conditions?.length) && (
                    <div className="space-y-2 rounded-xl border border-indigo-500/30 bg-indigo-950/20 p-3">
                      <p className="text-[11px] font-semibold text-indigo-300">Nested entry groups</p>
                      {activeCase.entry_when.map((group, groupIdx) => {
                        const children = group.children || group.conditions
                        if (!children?.length) return null
                        return (
                          <div key={group.id} className="space-y-2 rounded-lg border border-slate-800 bg-slate-950/70 p-2">
                            <div className="flex items-center justify-between">
                              <label className="text-[10px] text-slate-400">
                                Group operator
                                <select
                                  value={group.join || 'AND'}
                                  onChange={(e) => updateConditionGroup('entry_when', groupIdx, (current) => ({ ...current, join: e.target.value as 'AND' | 'OR' }))}
                                  className="ml-2 rounded border border-slate-700 bg-slate-800 px-2 py-1 text-[10px] text-indigo-300"
                                >
                                  <option value="AND">AND</option>
                                  <option value="OR">OR</option>
                                </select>
                              </label>
                              <div className="flex items-center gap-2">
                                <button
                                  onClick={() => updateConditionGroup('entry_when', groupIdx, (current) => ({
                                    ...current,
                                    children: [...(current.children || current.conditions || []), {
                                      id: `cond_${Date.now()}_child`,
                                      lhs: 'Current Candle Close',
                                      op: '>',
                                      rhs_type: 'value',
                                      rhs_value: 0,
                                    }],
                                    conditions: undefined,
                                  }))}
                                  className="text-[10px] text-indigo-300 hover:text-indigo-200"
                                >
                                  + child
                                </button>
                                <button onClick={() => removeCondition('entry_when', groupIdx)} className="text-slate-500 hover:text-rose-400" title="Remove group">
                                  <Trash2 size={13} />
                                </button>
                              </div>
                            </div>
                            {children.map((child, childIdx) => (
                              <div key={child.id} className="flex flex-wrap items-center gap-2">
                                <select
                                  value={child.lhs}
                                  onChange={(e) => updateConditionGroup('entry_when', groupIdx, (current) => {
                                    const next = [...(current.children || current.conditions || [])]
                                    next[childIdx] = { ...next[childIdx], lhs: e.target.value }
                                    return { ...current, children: next, conditions: undefined }
                                  })}
                                  className="min-w-[150px] flex-1 rounded border border-slate-700 bg-slate-800 px-2 py-1 text-xs text-white"
                                >
                                  {indicatorOptions.map((indicator) => <option key={indicator.value} value={indicator.value}>{indicator.label}</option>)}
                                </select>
                                <select
                                  value={child.op}
                                  onChange={(e) => updateConditionGroup('entry_when', groupIdx, (current) => {
                                    const next = [...(current.children || current.conditions || [])]
                                    next[childIdx] = { ...next[childIdx], op: e.target.value }
                                    return { ...current, children: next, conditions: undefined }
                                  })}
                                  className="w-32 rounded border border-slate-700 bg-slate-800 px-2 py-1 text-xs text-emerald-300"
                                >
                                  {OPERATOR_OPTIONS.map((operator) => <option key={operator.value} value={operator.value}>{operator.label}</option>)}
                                </select>
                                <input
                                  value={child.rhs_type === 'indicator' ? (child.rhs_indicator || '') : (child.rhs_value ?? '')}
                                  onChange={(e) => updateConditionGroup('entry_when', groupIdx, (current) => {
                                    const next = [...(current.children || current.conditions || [])]
                                    next[childIdx] = child.rhs_type === 'indicator'
                                      ? { ...next[childIdx], rhs_indicator: e.target.value }
                                      : { ...next[childIdx], rhs_value: e.target.value }
                                    return { ...current, children: next, conditions: undefined }
                                  })}
                                  className="min-w-[120px] flex-1 rounded border border-slate-700 bg-slate-800 px-2 py-1 text-xs text-white"
                                  aria-label="Nested condition target"
                                />
                              </div>
                            ))}
                          </div>
                        )
                      })}
                    </div>
                  )}
                </div>
                <p className="text-xs text-slate-400">{metadata?.purpose || tmpl.description}</p>
                {(metadata?.volatility_outlook || metadata?.risk_profile) && (
                  <p className="text-[11px] text-slate-500">
                    {metadata?.volatility_outlook}
                    {metadata?.volatility_outlook && metadata?.risk_profile ? ' · ' : ''}
                    {metadata?.risk_profile}
                  </p>
                )}
                {metadata?.ideal_market_conditions && (
                  <p className="text-[11px] text-slate-500">
                    <span className="text-slate-300">Ideal:</span> {metadata.ideal_market_conditions}
                  </p>
                )}
                {metadata?.when_to_use && (
                  <p className="text-[11px] text-slate-500">
                    <span className="text-slate-300">Use:</span> {metadata.when_to_use}
                  </p>
                )}
                {metadata?.when_to_avoid && (
                  <p className="text-[11px] text-slate-500">
                    <span className="text-slate-300">Avoid:</span> {metadata.when_to_avoid}
                  </p>
                )}
                {legs.length > 0 && (
                  <p className="text-[11px] text-slate-500">
                    <span className="text-slate-300">Legs:</span>{' '}
                    {legs.map((leg: LegDef) =>
                      `${leg.action} ${leg.lots}x ${leg.option_type} ${leg.strike_selection} (${leg.expiry})`
                    ).join(' · ')}
                  </p>
                )}
                {metadata?.strike_relationship && (
                  <p className="text-[11px] text-slate-500">
                    <span className="text-slate-300">Strikes:</span> {metadata.strike_relationship}
                  </p>
                )}
                {metadata?.expiry_relationship && (
                  <p className="text-[11px] text-slate-500">
                    <span className="text-slate-300">Expiry:</span> {metadata.expiry_relationship}
                  </p>
                )}
                {metadata?.maximum_theoretical_risk && (
                  <p className="text-[11px] text-slate-500">
                    <span className="text-slate-300">Risk:</span> {metadata.maximum_theoretical_risk}
                  </p>
                )}
                {metadata?.risk_warning && (
                  <p className="text-[11px] text-amber-300">
                    {metadata.risk_warning}
                  </p>
                )}
                <button
                  onClick={() => loadTemplate(tmpl)}
                  className="mt-auto w-full px-3 py-2 bg-indigo-600/20 hover:bg-indigo-600/30 text-indigo-200 text-xs font-semibold rounded-lg border border-indigo-500/30 transition"
                >
                  Load and edit strategy
                </button>
              </article>
            )
          })}
          {filteredTemplates.length === 0 && !templateError && (
            <p className="md:col-span-2 xl:col-span-3 text-center text-xs text-slate-500 py-6">
              No strategies match this search or category.
            </p>
          )}
        </div>
      </section>

      {activeTab === 'visual' ? (
        <div className="space-y-6">
          {/* SECTION 1: Strategy Core & Duration Settings */}
          <div className="bg-slate-900 border border-slate-800 rounded-2xl p-5 space-y-4">
            <h3 className="text-sm font-bold text-white flex items-center gap-2 border-b border-slate-800 pb-3">
              <Calendar size={16} className="text-indigo-400" />
              1. Strategy Basics, Timeframe &amp; Backtest Duration
            </h3>

            <div className="grid grid-cols-1 md:grid-cols-5 gap-4">
              <div>
                <label className="text-xs font-medium text-slate-400 block mb-1">Run Name</label>
                <input
                  type="text"
                  value={config.run_name}
                  onChange={(e) => updateConfig({ ...config, run_name: e.target.value })}
                  className="w-full px-3 py-2 bg-slate-800 border border-slate-700 text-white rounded-lg text-sm font-medium focus:outline-none focus:border-indigo-500"
                />
              </div>

              <div>
                <label className="text-xs font-medium text-slate-400 block mb-1">Folder Name</label>
                <input
                  type="text"
                  value={config.folder}
                  onChange={(e) => updateConfig({ ...config, folder: e.target.value })}
                  className="w-full px-3 py-2 bg-slate-800 border border-slate-700 text-white rounded-lg text-sm font-medium focus:outline-none focus:border-indigo-500"
                />
              </div>

              <div>
                <label className="text-xs font-medium text-slate-400 block mb-1">Strategy Based On (Instrument)</label>
                <select
                  value={config.instrument}
                  onChange={(e) => updateConfig({ ...config, instrument: e.target.value })}
                  className="w-full px-3 py-2 bg-slate-800 border border-slate-700 text-white rounded-lg text-sm font-medium focus:outline-none focus:border-indigo-500"
                >
                  {INSTRUMENTS.map((ins) => (
                    <option key={ins} value={ins}>{ins}</option>
                  ))}
                </select>
              </div>

              <div>
                <label className="text-xs font-medium text-slate-400 block mb-1">Market Segment</label>
                <select
                  value={config.segment || 'Index'}
                  onChange={(e) => updateConfig({ ...config, segment: e.target.value as StrategyConfig['segment'] })}
                  className="w-full px-3 py-2 bg-slate-800 border border-slate-700 text-white rounded-lg text-sm font-medium focus:outline-none focus:border-indigo-500"
                >
                  <option value="Index">Index</option>
                  <option value="Equity">Equity</option>
                  <option value="Futures">Futures</option>
                  <option value="Option">Option</option>
                </select>
              </div>

              <div>
                <label className="text-xs font-medium text-slate-400 block mb-1">Candle Interval</label>
                <select
                  value={config.timeframe}
                  onChange={(e) => updateConfig({ ...config, timeframe: e.target.value })}
                  className="w-full px-3 py-2 bg-slate-800 border border-slate-700 text-white rounded-lg text-sm font-medium focus:outline-none focus:border-indigo-500"
                >
                  {TIMEFRAMES.map((tf) => (
                    <option key={tf.value} value={tf.value}>{tf.label}</option>
                  ))}
                </select>
              </div>
            </div>
            <div>
              <label className="text-xs font-medium text-slate-400 block mb-1">Strategy Description</label>
              <textarea
                value={saveDescription}
                onChange={(e) => setSaveDescription(e.target.value)}
                rows={2}
                placeholder="Describe the setup, assumptions, and intended use."
                className="w-full resize-y px-3 py-2 bg-slate-800 border border-slate-700 text-white rounded-lg text-xs focus:outline-none focus:border-indigo-500"
              />
            </div>

            {/* Backtest Duration Date Range */}
            <div className="bg-slate-950/60 p-4 rounded-xl border border-slate-800/80 space-y-3">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <span className="text-xs font-semibold text-slate-300 flex items-center gap-1.5">
                  <Clock size={14} className="text-indigo-400" /> Backtest Duration &amp; Date Range Selection
                </span>
                <div className="flex items-center gap-1.5">
                  <span className="text-[11px] text-slate-500 mr-1">Quick Select:</span>
                  {[
                    { label: '1 Week', days: 7 },
                    { label: '1 Month', days: 30 },
                    { label: '3 Months', days: 90 },
                    { label: '6 Months', days: 180 },
                    { label: '1 Year', days: 365 }
                  ].map((preset) => (
                    <button
                      key={preset.label}
                      onClick={() => setDurationPreset(preset.days)}
                      className="px-2 py-1 text-[11px] font-medium bg-slate-800 hover:bg-slate-700 text-slate-300 rounded border border-slate-700 transition"
                    >
                      {preset.label}
                    </button>
                  ))}
                </div>
              </div>

              <div className="grid grid-cols-1 md:grid-cols-4 gap-3">
                <div>
                  <label className="text-[11px] text-slate-400 block mb-1">From Date</label>
                  <input
                    type="date"
                    value={config.from_date || ''}
                    onChange={(e) => updateConfig({ ...config, from_date: e.target.value })}
                    className="w-full px-3 py-1.5 bg-slate-800 border border-slate-700 text-white rounded-lg text-xs font-medium focus:outline-none focus:border-indigo-500"
                  />
                </div>

                <div>
                  <label className="text-[11px] text-slate-400 block mb-1">To Date</label>
                  <input
                    type="date"
                    value={config.to_date || ''}
                    onChange={(e) => updateConfig({ ...config, to_date: e.target.value })}
                    className="w-full px-3 py-1.5 bg-slate-800 border border-slate-700 text-white rounded-lg text-xs font-medium focus:outline-none focus:border-indigo-500"
                  />
                </div>

                <div>
                  <label className="text-[11px] text-slate-400 block mb-1">Strategy Type</label>
                  <select
                    value={config.strategy_type}
                    onChange={(e) => updateConfig({ ...config, strategy_type: e.target.value as any })}
                    className="w-full px-3 py-1.5 bg-slate-800 border border-slate-700 text-white rounded-lg text-xs font-medium focus:outline-none focus:border-indigo-500"
                  >
                    <option value="intraday">Intraday (Square-off at 15:14)</option>
                    <option value="positional">Positional / Delivery (Carry overnight)</option>
                  </select>
                </div>

                <div>
                  <label className="text-[11px] text-slate-400 block mb-1">Trading Hours (IST)</label>
                  <div className="flex items-center gap-1">
                    <input
                      type="text"
                      value={config.trading_window.start_time}
                      onChange={(e) => updateConfig({
                        ...config,
                        trading_window: { ...config.trading_window, start_time: e.target.value }
                      })}
                      className="w-1/2 px-2 py-1.5 bg-slate-800 border border-slate-700 text-white rounded-lg text-xs font-medium text-center"
                    />
                    <span className="text-slate-500 text-xs">to</span>
                    <input
                      type="text"
                      value={config.trading_window.end_time}
                      onChange={(e) => updateConfig({
                        ...config,
                        trading_window: { ...config.trading_window, end_time: e.target.value }
                      })}
                      className="w-1/2 px-2 py-1.5 bg-slate-800 border border-slate-700 text-white rounded-lg text-xs font-medium text-center"
                    />
                  </div>
                </div>
              </div>
              <fieldset className="mt-3">
                <legend className="mb-2 text-[11px] font-medium text-slate-400">
                  Trade on (IST weekdays)
                </legend>
                <div className="flex flex-wrap gap-2">
                  {WEEKDAYS.map(({ day, label }) => {
                    const selectedDays = config.trading_window.days_of_week
                      ?? DEFAULT_DAYS_OF_WEEK
                    const checked = selectedDays.includes(day)
                    return (
                      <label
                        key={day}
                        className={`inline-flex cursor-pointer items-center gap-1.5 rounded-lg border px-2.5 py-1.5 text-[11px] ${
                          checked
                            ? 'border-indigo-500/40 bg-indigo-500/10 text-indigo-200'
                            : 'border-slate-700 bg-slate-950/40 text-slate-500'
                        }`}
                      >
                        <input
                          type="checkbox"
                          checked={checked}
                          onChange={() => updateConfig({
                            ...config,
                            trading_window: {
                              ...config.trading_window,
                              days_of_week: checked
                                ? selectedDays.filter((selectedDay) => selectedDay !== day)
                                : [...selectedDays, day].sort((a, b) => a - b),
                            },
                          })}
                          className="accent-indigo-500"
                        />
                        {label}
                      </label>
                    )
                  })}
                </div>
                <p className="mt-1.5 text-[10px] text-slate-600">
                  Applies to backtest entries and deployed paper entries. Unselected days are skipped.
                </p>
              </fieldset>
            </div>

            {/* SECTION 2: Advanced Features & Risk Management */}
            <div className="grid grid-cols-1 md:grid-cols-4 gap-4 pt-2">
              <div className="p-3 bg-slate-800/40 border border-slate-800 rounded-xl space-y-2">
                <span className="text-xs font-bold text-slate-300 flex items-center gap-1.5">
                  <Shield size={14} className="text-indigo-400" /> Features Enablement
                </span>
                <div className="space-y-2 text-xs text-slate-400">
                  {/* Trailing Stop Loss */}
                  <div className="space-y-1">
                    <label className="flex items-center gap-2 cursor-pointer font-medium text-slate-300">
                      <input
                        type="checkbox"
                        checked={config.features.trailing_stop_loss}
                        onChange={(e) => updateConfig({
                          ...config,
                          features: { ...config.features, trailing_stop_loss: e.target.checked }
                        })}
                        className="rounded bg-slate-900 border-slate-700 text-indigo-600 focus:ring-0"
                      />
                      Trailing Stop Loss
                    </label>
                    {config.features.trailing_stop_loss && (
                      <div className="pl-5 pt-1 space-y-1 text-[11px] bg-slate-900/60 p-2 rounded-lg border border-slate-800">
                        <div className="flex items-center justify-between">
                          <span className="text-slate-400">When Profit &ge;:</span>
                          <div className="flex items-center gap-1">
                            <input
                              type="number"
                              min={1}
                              max={100}
                              value={config.features.trail_when_pct ?? 10}
                              onChange={(e) => updateConfig({
                                ...config,
                                features: { ...config.features, trail_when_pct: Number(e.target.value) }
                              })}
                              className="w-14 px-1.5 py-0.5 bg-slate-800 border border-slate-700 text-white rounded text-center"
                            />
                            <span className="text-slate-500">%</span>
                          </div>
                        </div>
                        <div className="flex items-center justify-between">
                          <span className="text-slate-400">Trail SL By:</span>
                          <div className="flex items-center gap-1">
                            <input
                              type="number"
                              min={1}
                              max={100}
                              value={config.features.trail_by_pct ?? 5}
                              onChange={(e) => updateConfig({
                                ...config,
                                features: { ...config.features, trail_by_pct: Number(e.target.value) }
                              })}
                              className="w-14 px-1.5 py-0.5 bg-slate-800 border border-slate-700 text-white rounded text-center"
                            />
                            <span className="text-slate-500">%</span>
                          </div>
                        </div>
                      </div>
                    )}
                  </div>

                  {/* Move SL to Cost */}
                  <div className="space-y-1">
                    <label className="flex items-center gap-2 cursor-pointer font-medium text-slate-300">
                      <input
                        type="checkbox"
                        checked={config.features.move_sl_to_cost}
                        onChange={(e) => updateConfig({
                          ...config,
                          features: { ...config.features, move_sl_to_cost: e.target.checked }
                        })}
                        className="rounded bg-slate-900 border-slate-700 text-indigo-600 focus:ring-0"
                      />
                      Move SL to Cost
                    </label>
                    {config.features.move_sl_to_cost && (
                      <div className="pl-5 pt-1 space-y-1 text-[11px] bg-slate-900/60 p-2 rounded-lg border border-slate-800">
                        <div className="flex items-center justify-between">
                          <span className="text-slate-400">Trigger at Profit:</span>
                          <div className="flex items-center gap-1">
                            <input
                              type="number"
                              min={1}
                              max={100}
                              value={config.features.move_to_cost_trigger_pct ?? 15}
                              onChange={(e) => updateConfig({
                                ...config,
                                features: { ...config.features, move_to_cost_trigger_pct: Number(e.target.value) }
                              })}
                              className="w-14 px-1.5 py-0.5 bg-slate-800 border border-slate-700 text-white rounded text-center"
                            />
                            <span className="text-slate-500">%</span>
                          </div>
                        </div>
                      </div>
                    )}
                  </div>

                  {/* Re-Entry */}
                  <div className="space-y-1">
                    <label className="flex items-center gap-2 cursor-pointer font-medium text-slate-300">
                      <input
                        type="checkbox"
                        checked={config.features.re_entry}
                        onChange={(e) => updateConfig({
                          ...config,
                          features: { ...config.features, re_entry: e.target.checked },
                          reentry_policy: {
                            ...config.reentry_policy,
                            enabled: e.target.checked,
                            max_reentries: config.features.max_re_entries ?? 2,
                          }
                        })}
                        className="rounded bg-slate-900 border-slate-700 text-indigo-600 focus:ring-0"
                      />
                      Re-Entry
                    </label>
                    {config.features.re_entry && (
                      <div className="pl-5 pt-1 space-y-1 text-[11px] bg-slate-900/60 p-2 rounded-lg border border-slate-800">
                        <div className="flex items-center justify-between">
                          <span className="text-slate-400">Max Re-entries Per Day:</span>
                          <input
                            type="number"
                            min={1}
                            max={10}
                            value={config.features.max_re_entries ?? 2}
                            onChange={(e) => updateConfig({
                              ...config,
                              features: { ...config.features, max_re_entries: Number(e.target.value) },
                              reentry_policy: {
                                ...config.reentry_policy,
                                enabled: true,
                                max_reentries: Number(e.target.value),
                              }
                            })}
                            className="w-14 px-1.5 py-0.5 bg-slate-800 border border-slate-700 text-white rounded text-center"
                          />
                        </div>
                        <div className="flex items-center justify-between">
                          <span className="text-slate-400">Cooldown / Breathing Space:</span>
                          <div className="flex items-center gap-1">
                            <input
                              type="number"
                              min={0}
                              max={60}
                              value={config.features.cooldown_candles ?? 0}
                              onChange={(e) => updateConfig({
                                ...config,
                                features: { ...config.features, cooldown_candles: Number(e.target.value) },
                                reentry_policy: {
                                  ...config.reentry_policy,
                                  cooldown_candles: Number(e.target.value),
                                }
                              })}
                              className="w-14 px-1.5 py-0.5 bg-slate-800 border border-slate-700 text-white rounded text-center"
                            />
                            <span className="text-slate-400 text-[10px]">candles</span>
                          </div>
                        </div>
                      </div>
                    )}
                  </div>

                  <p className="pl-5 text-[10px] text-amber-300">
                    Re-entry starts on a later candle after an exit, subject to the cooldown, daily trade limit, and configured maximum.
                  </p>
                </div>
              </div>

              <div className="p-3 bg-slate-800/40 border border-slate-800 rounded-xl space-y-2">
                <span className="text-xs font-bold text-slate-300 flex items-center gap-1.5">
                  <Sliders size={14} className="text-indigo-400" /> Capital &amp; Slippage
                </span>
                <div className="space-y-2 text-xs">
                  <div>
                    <label className="text-[10px] text-slate-400 block mb-0.5">Capital (₹)</label>
                    <input
                      type="number"
                      min={1}
                      step={1}
                      value={config.capital}
                      onChange={(e) => updateConfig({ ...config, capital: Number(e.target.value) })}
                      className="w-full px-2 py-1 bg-slate-800 border border-slate-700 text-white rounded text-xs"
                    />
                    <p className="mt-1 text-[10px] text-amber-300">
                      Long-option and long-equity purchase costs are checked against available capital. Short-position and futures margin is not modeled.
                    </p>
                  </div>
                  <div>
                    <label className="text-[10px] text-slate-400 block mb-0.5">Slippage %</label>
                    <input
                      type="number"
                      step={0.01}
                      value={config.slippage}
                      onChange={(e) => updateConfig({ ...config, slippage: Number(e.target.value) })}
                      className="w-full px-2 py-1 bg-slate-800 border border-slate-700 text-white rounded text-xs"
                    />
                  </div>
                  <p className="text-[10px] text-amber-300">
                    Derivative backtests use Upstox contract prices and API expiry dates only. Missing history stops the run; no estimates are substituted.
                  </p>
                  <details className="rounded border border-slate-700 p-2">
                    <summary className="cursor-pointer text-[11px] font-semibold text-slate-300">
                      Dated Upstox transaction charges
                    </summary>
                    <div className="mt-2 space-y-2">
                      <label className="block text-[10px] text-slate-400">
                        Exchange for underlying equity
                        <select
                          value={config.transaction_costs?.exchange ?? ''}
                          onChange={(e) => updateConfig({
                            ...config,
                            transaction_costs: {
                              ...config.transaction_costs,
                              exchange: e.target.value === 'NSE' || e.target.value === 'BSE'
                                ? e.target.value
                                : undefined
                            }
                          })}
                          className="mt-1 w-full px-2 py-1 bg-slate-800 border border-slate-700 text-white rounded text-xs"
                        >
                          <option value="">Infer from contract metadata</option>
                          <option value="NSE">NSE</option>
                          <option value="BSE">BSE</option>
                        </select>
                      </label>
                      <p className="text-[10px] text-slate-300">
                        Profile: Upstox public brokerage charges (copied 14 Nov 2026).
                        Rates are selected by each fill&apos;s trade date, instrument,
                        side, and exchange; older dates use the earliest listed rates.
                        Legacy flat-rate fields on saved strategies are preserved but
                        do not override this schedule.
                      </p>
                      <p className="text-[10px] text-amber-300">
                        BSE equity transaction charges vary by scrip group and are not
                        specified in this source. Those fills are labeled UNCONFIGURED.
                        After the copy date, the latest known rates are labeled
                        APPROXIMATED_WITH_CURRENT_RATES.
                      </p>
                    </div>
                  </details>
                </div>
              </div>

              <div className="p-3 bg-slate-800/40 border border-slate-800 rounded-xl space-y-2">
                <span className="text-xs font-bold text-slate-300 flex items-center gap-1.5">
                  <Layers size={14} className="text-indigo-400" /> Execution &amp; Sizing
                </span>
                <div className="space-y-2 text-xs">
                  <label className="text-[10px] text-slate-400 block">
                    Position sizing
                    <select
                      value={String(config.position_sizing?.mode || 'fixed_lots')}
                      onChange={(e) => updateConfig({
                        ...config,
                        position_sizing: { ...config.position_sizing, mode: e.target.value }
                      })}
                      className="mt-1 w-full px-2 py-1 bg-slate-800 border border-slate-700 text-white rounded text-xs"
                    >
                      <option value="fixed_lots">Fixed lots (leg settings)</option>
                      <option value="capital_percent">Capital percentage</option>
                    </select>
                  </label>
                  <label className="text-[10px] text-slate-400 block">
                    Fill assumption
                    <select
                      value={String(config.execution_assumptions?.fill_mode || 'market')}
                      onChange={(e) => updateConfig({
                        ...config,
                        execution_assumptions: { ...config.execution_assumptions, fill_mode: e.target.value }
                      })}
                      className="mt-1 w-full px-2 py-1 bg-slate-800 border border-slate-700 text-white rounded text-xs"
                    >
                      <option value="market">Market (modeled slippage)</option>
                      <option value="limit">Limit (historical close)</option>
                    </select>
                  </label>
                  <p className="text-[10px] text-amber-300">
                    Partial fills and historical bid/ask spreads are not simulated by the engine.
                  </p>
                </div>
              </div>

              <div className="p-3 bg-slate-800/40 border border-slate-800 rounded-xl space-y-2">
                <span className="text-xs font-bold text-slate-300 flex items-center gap-1.5">
                  <Shield size={14} className="text-indigo-400" /> Daily Targets
                </span>
                <div className="space-y-2 text-xs">
                  <div>
                    <label className="text-[10px] text-slate-400 block mb-0.5">Max Daily Profit (₹)</label>
                    <input
                      type="number"
                      step={1000}
                      value={config.risk_management.daily_max_profit ?? 20000}
                      onChange={(e) => updateConfig({
                        ...config,
                        risk_management: { ...config.risk_management, daily_max_profit: Number(e.target.value) }
                      })}
                      className="w-full px-2 py-1 bg-slate-800 border border-slate-700 text-white rounded text-xs"
                    />
                  </div>
                  <div>
                    <label className="text-[10px] text-slate-400 block mb-0.5">Max Daily Loss (₹)</label>
                    <input
                      type="number"
                      step={1000}
                      value={Math.abs(config.risk_management.daily_max_loss ?? -10000)}
                      onChange={(e) => updateConfig({
                        ...config,
                        risk_management: {
                          ...config.risk_management,
                          daily_max_loss: -Math.abs(Number(e.target.value) || 0)
                        }
                      })}
                      className="w-full px-2 py-1 bg-slate-800 border border-slate-700 text-white rounded text-xs"
                    />
                    <p className="mt-1 text-[10px] text-slate-500">Enter a positive loss amount.</p>
                  </div>
                </div>
              </div>

              <div className="p-3 bg-slate-800/40 border border-slate-800 rounded-xl space-y-2">
                <span className="text-xs font-bold text-slate-300 flex items-center gap-1.5">
                  <Clock size={14} className="text-indigo-400" /> Max Transactions
                </span>
                <div className="space-y-2 text-xs">
                  <div>
                    <label className="text-[10px] text-slate-400 block mb-0.5">Max Trades Per Day</label>
                    <input
                      type="number"
                      min={1}
                      max={20}
                      value={config.risk_management.max_transactions_per_day}
                      onChange={(e) => updateConfig({
                        ...config,
                        risk_management: { ...config.risk_management, max_transactions_per_day: Number(e.target.value) }
                      })}
                      className="w-full px-2 py-1 bg-slate-800 border border-slate-700 text-white rounded text-xs"
                    />
                  </div>
                  <div>
                    <label className="text-[10px] text-slate-400 block mb-0.5">Strategy SL %</label>
                    <input
                      type="number"
                      value={config.risk_management.transaction_sl_pct}
                      onChange={(e) => updateConfig({
                        ...config,
                        risk_management: { ...config.risk_management, transaction_sl_pct: Number(e.target.value) }
                      })}
                      className="w-full px-2 py-1 bg-slate-800 border border-slate-700 text-white rounded text-xs"
                    />
                  </div>
                  <div>
                    <label className="text-[10px] text-slate-400 block mb-0.5">Trade Cooldown / Breathing Space</label>
                    <div className="flex items-center gap-1.5">
                      <input
                        type="number"
                        min={0}
                        max={60}
                        value={Number(config.features?.cooldown_candles ?? (config.reentry_policy as any)?.cooldown_candles ?? 0)}
                        onChange={(e) => {
                          const val = Math.max(0, Number(e.target.value));
                          updateConfig({
                            ...config,
                            features: { ...(config.features || {}), cooldown_candles: val },
                            reentry_policy: { ...(config.reentry_policy || {}), cooldown_candles: val }
                          });
                        }}
                        className="w-full px-2 py-1 bg-slate-800 border border-slate-700 text-white rounded text-xs"
                      />
                      <span className="text-[10px] text-slate-400 whitespace-nowrap">candles</span>
                    </div>
                    <p className="mt-0.5 text-[9px] text-slate-500">Min candles to wait before entering next trade after exit</p>
                  </div>
                </div>
              </div>
            </div>
          </div>

          {/* SECTION 2: CASES MANAGER (Multiple Cases Tabs) */}
          <div className="bg-slate-900 border border-slate-800 rounded-2xl p-5 space-y-5">
            <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-800 pb-4">
              <div className="flex items-center gap-2">
                <h3 className="text-sm font-bold text-white flex items-center gap-2">
                  <Sliders size={16} className="text-indigo-400" />
                  Strategy Cases ({config.cases.length})
                </h3>
                <span className="text-xs text-slate-400">
                  Add multiple entry/exit scenarios (e.g. Case 1 for Bullish Breakout, Case 2 for Bearish Breakdown)
                </span>
              </div>

              <div className="flex items-center gap-2">
                <button
                  onClick={addCase}
                  className="flex items-center gap-1.5 px-3 py-1.5 bg-indigo-600 hover:bg-indigo-500 text-white text-xs font-semibold rounded-lg transition shadow-md"
                >
                  <Plus size={14} /> Add Case
                </button>
              </div>
            </div>

            {/* Case Tabs */}
            <div className="flex flex-wrap items-center gap-2">
              {config.cases.map((c, idx) => (
                <button
                  key={c.case_id}
                  onClick={() => setActiveCaseIdx(idx)}
                  className={`px-4 py-2 rounded-xl text-xs font-bold transition flex items-center gap-2 ${
                    activeCaseIdx === idx
                      ? 'bg-indigo-600 text-white shadow-lg shadow-indigo-600/30'
                      : 'bg-slate-800 text-slate-300 hover:bg-slate-700 hover:text-white'
                  }`}
                >
                  <span>{c.name || `Case ${c.case_id}`}</span>
                  {config.cases.length > 1 && (
                    <span
                      onClick={(e) => {
                        e.stopPropagation()
                        removeCase(idx)
                      }}
                      className="hover:text-rose-400 p-0.5 rounded"
                      title="Delete Case"
                    >
                      <Trash2 size={12} />
                    </span>
                  )}
                </button>
              ))}
            </div>

            {/* ACTIVE CASE DETAILS */}
            {activeCase && (
              <div className="p-5 bg-slate-950/70 border border-slate-800 rounded-xl space-y-6">
                <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-800 pb-3">
                  <div className="flex items-center gap-3">
                    <span className="px-2.5 py-1 rounded-md text-xs font-bold bg-indigo-500/20 text-indigo-400 border border-indigo-500/30">
                      Case #{activeCase.case_id}
                    </span>
                    <input
                      type="text"
                      value={activeCase.name}
                      onChange={(e) => updateActiveCase((c) => ({ ...c, name: e.target.value }))}
                      className="px-3 py-1 bg-slate-800 border border-slate-700 text-white rounded-lg text-xs font-bold focus:outline-none focus:border-indigo-500 w-64"
                    />
                  </div>

                  <div className="flex items-center gap-4 text-xs text-slate-400">
                    <div className="flex items-center gap-1.5">
                      <span>Priority:</span>
                      <input
                        type="number"
                        min={0}
                        value={activeCase.priority ?? activeCase.case_id}
                        onChange={(e) => updateActiveCase((c) => ({ ...c, priority: Number(e.target.value) }))}
                        className="w-16 px-2 py-0.5 bg-slate-800 border border-slate-700 text-white rounded text-xs text-center"
                      />
                    </div>
                    <div className="flex items-center gap-1.5">
                      <span>Case SL:</span>
                      <select
                        value={activeCase.sl_type || 'pct'}
                        onChange={(e) => updateActiveCase((c) => ({ ...c, sl_type: e.target.value as 'pct' | 'pts' }))}
                        className="px-1 py-0.5 bg-slate-800 border border-slate-700 text-amber-400 font-semibold rounded text-xs"
                      >
                        <option value="pct">%</option>
                        <option value="pts">pts</option>
                      </select>
                      <input
                        type="number"
                        step={activeCase.sl_type === 'pts' ? 1 : 0.5}
                        value={activeCase.sl_type === 'pts' ? (activeCase.stop_loss_pts ?? 20) : (activeCase.stop_loss_pct || 25)}
                        onChange={(e) => {
                          const val = Number(e.target.value);
                          updateActiveCase((c) => (c.sl_type === 'pts' ? { ...c, stop_loss_pts: val } : { ...c, stop_loss_pct: val }));
                        }}
                        className="w-16 px-2 py-0.5 bg-slate-800 border border-slate-700 text-white rounded text-xs text-center"
                      />
                    </div>
                    <div className="flex items-center gap-1.5">
                      <span>Case TP:</span>
                      <select
                        value={activeCase.tp_type || 'pct'}
                        onChange={(e) => updateActiveCase((c) => ({ ...c, tp_type: e.target.value as 'pct' | 'pts' }))}
                        className="px-1 py-0.5 bg-slate-800 border border-slate-700 text-emerald-400 font-semibold rounded text-xs"
                      >
                        <option value="pct">%</option>
                        <option value="pts">pts</option>
                      </select>
                      <input
                        type="number"
                        step={activeCase.tp_type === 'pts' ? 1 : 0.5}
                        value={activeCase.tp_type === 'pts' ? (activeCase.take_profit_pts ?? 40) : (activeCase.take_profit_pct || 50)}
                        onChange={(e) => {
                          const val = Number(e.target.value);
                          updateActiveCase((c) => (c.tp_type === 'pts' ? { ...c, take_profit_pts: val } : { ...c, take_profit_pct: val }));
                        }}
                        className="w-16 px-2 py-0.5 bg-slate-800 border border-slate-700 text-white rounded text-xs text-center"
                      />
                    </div>
                  </div>
                </div>

                {/* SUBSECTION: ENTRY WHEN (Indicator Rule Builder) */}
                <div className="space-y-3">
                  <div className="flex items-center justify-between">
                    <div>
                      <h4 className="text-xs font-bold text-emerald-400 uppercase tracking-wider flex items-center gap-1.5">
                        <TrendingUp size={14} /> Entry When (Rules Builder)
                      </h4>
                      <p className="text-[11px] text-slate-400">
                        Define trigger criteria using indicators, crossovers, or price thresholds.
                      </p>
                    </div>
                    <div className="flex items-center gap-2">
                      <button
                        onClick={() => addCondition('entry_when')}
                        className="flex items-center gap-1 px-2.5 py-1 bg-emerald-600/20 hover:bg-emerald-600/30 text-emerald-300 border border-emerald-500/30 text-xs font-semibold rounded-lg transition"
                      >
                        <Plus size={12} /> Add Entry Condition
                      </button>
                      <button
                        onClick={() => addConditionGroup('entry_when')}
                        className="flex items-center gap-1 px-2.5 py-1 bg-indigo-600/20 hover:bg-indigo-600/30 text-indigo-300 border border-indigo-500/30 text-xs font-semibold rounded-lg transition"
                      >
                        <Plus size={12} /> Add Group
                      </button>
                    </div>
                  </div>

                  {activeCase.entry_when.length === 0 ? (
                    <div className="p-4 bg-slate-900/50 border border-dashed border-slate-800 rounded-xl text-center text-xs text-slate-500">
                      No entry conditions added. Click "+ Add Entry Condition" to trigger this case.
                    </div>
                  ) : (
                    <div className="space-y-2">
                      {activeCase.entry_when.map((cond, cIdx) => (
                        <div key={cond.id} className="flex flex-wrap items-center gap-2 p-3 bg-slate-900 border border-slate-800 rounded-xl text-xs">
                          {cIdx > 0 && (
                            <select
                              value={activeCase.entry_when[cIdx - 1]?.join || 'AND'}
                              onChange={(e) => updateCondition('entry_when', cIdx - 1, 'join', e.target.value)}
                              className="px-2 py-1 bg-indigo-900/50 border border-indigo-700 text-indigo-300 rounded font-bold text-[11px]"
                            >
                              <option value="AND">AND</option>
                              <option value="OR">OR</option>
                            </select>
                          )}

                          {/* LHS Indicator */}
                          <div className="flex-1 min-w-[160px]">
                            <select
                              value={cond.lhs}
                              onChange={(e) => updateCondition('entry_when', cIdx, 'lhs', e.target.value)}
                              className="w-full px-2.5 py-1.5 bg-slate-800 border border-slate-700 text-white rounded-lg text-xs font-medium"
                            >
                              {indicatorOptions.map((ind) => (
                                <option key={ind.value} value={ind.value}>{ind.label}</option>
                              ))}
                            </select>
                          </div>

                          {/* Operator */}
                          <div className="w-36">
                            <select
                              value={cond.op}
                              onChange={(e) => updateCondition('entry_when', cIdx, 'op', e.target.value)}
                              className="w-full px-2.5 py-1.5 bg-slate-800 border border-slate-700 text-emerald-400 rounded-lg text-xs font-semibold"
                            >
                              {OPERATOR_OPTIONS.map((op) => (
                                <option key={op.value} value={op.value}>{op.label}</option>
                              ))}
                            </select>
                          </div>

                          {/* RHS Type Toggle */}
                          <div className="flex bg-slate-800 p-0.5 rounded border border-slate-700">
                            <button
                              onClick={() => updateCondition('entry_when', cIdx, 'rhs_type', 'indicator')}
                              className={`px-2 py-1 text-[10px] font-semibold rounded ${
                                cond.rhs_type === 'indicator' ? 'bg-indigo-600 text-white' : 'text-slate-400'
                              }`}
                            >
                              Indicator
                            </button>
                            <button
                              onClick={() => updateCondition('entry_when', cIdx, 'rhs_type', 'value')}
                              className={`px-2 py-1 text-[10px] font-semibold rounded ${
                                cond.rhs_type === 'value' ? 'bg-indigo-600 text-white' : 'text-slate-400'
                              }`}
                            >
                              Value
                            </button>
                          </div>

                          {/* RHS Target */}
                          <div className="flex-1 min-w-[140px]">
                            {cond.rhs_type === 'indicator' ? (
                              <select
                                value={cond.rhs_indicator || 'EMA 20'}
                                onChange={(e) => updateCondition('entry_when', cIdx, 'rhs_indicator', e.target.value)}
                                className="w-full px-2.5 py-1.5 bg-slate-800 border border-slate-700 text-white rounded-lg text-xs font-medium"
                              >
                                {indicatorOptions.map((ind) => (
                                  <option key={ind.value} value={ind.value}>{ind.label}</option>
                                ))}
                              </select>
                            ) : (
                              <input
                                type="text"
                                value={cond.rhs_value !== undefined ? cond.rhs_value : ''}
                                onChange={(e) => updateCondition('entry_when', cIdx, 'rhs_value', e.target.value)}
                                placeholder="e.g. 50 or 09:20"
                                className="w-full px-2.5 py-1.5 bg-slate-800 border border-slate-700 text-white rounded-lg text-xs font-medium"
                              />
                            )}
                          </div>

                          {['BETWEEN', 'OUTSIDE'].includes(cond.op) && (
                            <input
                              type="number"
                              value={cond.rhs_upper_value ?? ''}
                              onChange={(e) => updateCondition('entry_when', cIdx, 'rhs_upper_value', Number(e.target.value))}
                              placeholder="Upper bound"
                              className="w-24 px-2 py-1.5 bg-slate-800 border border-slate-700 text-white rounded-lg"
                              aria-label="Upper range bound"
                            />
                          )}
                          {cond.rhs_type === 'indicator' && (
                            <label className="flex items-center gap-1 text-[10px] text-slate-400">
                              RHS bars back
                              <input
                                type="number"
                                min={0}
                                max={500}
                                value={cond.rhs_offset ?? 0}
                                onChange={(e) => updateCondition('entry_when', cIdx, 'rhs_offset', Number(e.target.value))}
                                className="w-14 px-1 py-1 bg-slate-800 border border-slate-700 text-white rounded"
                              />
                            </label>
                          )}
                          <label className="flex items-center gap-1 text-[10px] text-slate-400">
                            LHS bars back
                            <input
                              type="number"
                              min={0}
                              max={500}
                              value={cond.lhs_offset ?? 0}
                              onChange={(e) => updateCondition('entry_when', cIdx, 'lhs_offset', Number(e.target.value))}
                              className="w-14 px-1 py-1 bg-slate-800 border border-slate-700 text-white rounded"
                            />
                          </label>
                          {['RISING', 'FALLING', 'INCREASING', 'DECREASING'].includes(cond.op) && (
                            <label className="flex items-center gap-1 text-[10px] text-slate-400">
                              Lookback
                              <input
                                type="number"
                                min={1}
                                max={500}
                                value={cond.lookback ?? 1}
                                onChange={(e) => updateCondition('entry_when', cIdx, 'lookback', Number(e.target.value))}
                                className="w-14 px-1 py-1 bg-slate-800 border border-slate-700 text-white rounded"
                              />
                            </label>
                          )}

                          <button
                            onClick={() => removeCondition('entry_when', cIdx)}
                            className="p-1.5 text-slate-500 hover:text-rose-400 transition"
                            title="Remove condition"
                          >
                            <Trash2 size={14} />
                          </button>
                        </div>
                      ))}
                    </div>
                  )}
                </div>

                {/* SUBSECTION: EXIT WHEN (Optional Custom Exit Rules) */}
                <div className="space-y-3 pt-2 border-t border-slate-800/80">
                  <div className="flex items-center justify-between">
                    <div>
                      <h4 className="text-xs font-bold text-rose-400 uppercase tracking-wider flex items-center gap-1.5">
                        <TrendingDown size={14} /> Exit When (Optional Rules)
                      </h4>
                      <p className="text-[11px] text-slate-400">
                        Optional indicator exit rules in addition to Stop Loss / Take Profit / 15:14 Intraday close.
                      </p>
                    </div>
                    <div className="flex items-center gap-2">
                      <button
                        onClick={() => addCondition('exit_when')}
                        className="flex items-center gap-1 px-2.5 py-1 bg-rose-600/20 hover:bg-rose-600/30 text-rose-300 border border-rose-500/30 text-xs font-semibold rounded-lg transition"
                      >
                        <Plus size={12} /> Add Exit Condition
                      </button>
                      <button
                        onClick={() => addConditionGroup('exit_when')}
                        className="flex items-center gap-1 px-2.5 py-1 bg-indigo-600/20 hover:bg-indigo-600/30 text-indigo-300 border border-indigo-500/30 text-xs font-semibold rounded-lg transition"
                      >
                        <Plus size={12} /> Add Group
                      </button>
                    </div>
                  </div>

                  {activeCase.exit_when.length > 0 && (
                    <div className="space-y-2">
                      {activeCase.exit_when.map((cond, cIdx) => (
                        <div key={cond.id} className="flex flex-wrap items-center gap-2 p-3 bg-slate-900 border border-slate-800 rounded-xl text-xs">
                          {cIdx > 0 && (
                            <select
                              value={activeCase.exit_when[cIdx - 1]?.join || 'OR'}
                              onChange={(e) => updateCondition('exit_when', cIdx - 1, 'join', e.target.value)}
                              className="px-2 py-1 bg-rose-900/50 border border-rose-700 text-rose-300 rounded font-bold text-[11px]"
                            >
                              <option value="AND">AND</option>
                              <option value="OR">OR</option>
                            </select>
                          )}

                          <div className="flex-1 min-w-[160px]">
                            <select
                              value={cond.lhs}
                              onChange={(e) => updateCondition('exit_when', cIdx, 'lhs', e.target.value)}
                              className="w-full px-2.5 py-1.5 bg-slate-800 border border-slate-700 text-white rounded-lg text-xs font-medium"
                            >
                              {indicatorOptions.map((ind) => (
                                <option key={ind.value} value={ind.value}>{ind.label}</option>
                              ))}
                            </select>
                          </div>

                          <div className="w-36">
                            <select
                              value={cond.op}
                              onChange={(e) => updateCondition('exit_when', cIdx, 'op', e.target.value)}
                              className="w-full px-2.5 py-1.5 bg-slate-800 border border-slate-700 text-rose-400 rounded-lg text-xs font-semibold"
                            >
                              {OPERATOR_OPTIONS.map((op) => (
                                <option key={op.value} value={op.value}>{op.label}</option>
                              ))}
                            </select>
                          </div>

                          <div className="flex bg-slate-800 p-0.5 rounded border border-slate-700">
                            <button
                              onClick={() => updateCondition('exit_when', cIdx, 'rhs_type', 'indicator')}
                              className={`px-2 py-1 text-[10px] font-semibold rounded ${
                                cond.rhs_type === 'indicator' ? 'bg-indigo-600 text-white' : 'text-slate-400'
                              }`}
                            >
                              Indicator
                            </button>
                            <button
                              onClick={() => updateCondition('exit_when', cIdx, 'rhs_type', 'value')}
                              className={`px-2 py-1 text-[10px] font-semibold rounded ${
                                cond.rhs_type === 'value' ? 'bg-indigo-600 text-white' : 'text-slate-400'
                              }`}
                            >
                              Value
                            </button>
                          </div>

                          <div className="flex-1 min-w-[140px]">
                            {cond.rhs_type === 'indicator' ? (
                              <select
                                value={cond.rhs_indicator || 'EMA 20'}
                                onChange={(e) => updateCondition('exit_when', cIdx, 'rhs_indicator', e.target.value)}
                                className="w-full px-2.5 py-1.5 bg-slate-800 border border-slate-700 text-white rounded-lg text-xs font-medium"
                              >
                                {indicatorOptions.map((ind) => (
                                  <option key={ind.value} value={ind.value}>{ind.label}</option>
                                ))}
                              </select>
                            ) : (
                              <input
                                type="text"
                                value={cond.rhs_value !== undefined ? cond.rhs_value : ''}
                                onChange={(e) => updateCondition('exit_when', cIdx, 'rhs_value', e.target.value)}
                                placeholder="e.g. 15:14"
                                className="w-full px-2.5 py-1.5 bg-slate-800 border border-slate-700 text-white rounded-lg text-xs font-medium"
                              />
                            )}
                          </div>

                          {['BETWEEN', 'OUTSIDE'].includes(cond.op) && (
                            <input
                              type="number"
                              value={cond.rhs_upper_value ?? ''}
                              onChange={(e) => updateCondition('exit_when', cIdx, 'rhs_upper_value', Number(e.target.value))}
                              placeholder="Upper bound"
                              className="w-24 px-2 py-1.5 bg-slate-800 border border-slate-700 text-white rounded-lg"
                              aria-label="Upper range bound"
                            />
                          )}
                          {cond.rhs_type === 'indicator' && (
                            <label className="flex items-center gap-1 text-[10px] text-slate-400">
                              RHS bars back
                              <input
                                type="number"
                                min={0}
                                max={500}
                                value={cond.rhs_offset ?? 0}
                                onChange={(e) => updateCondition('exit_when', cIdx, 'rhs_offset', Number(e.target.value))}
                                className="w-14 px-1 py-1 bg-slate-800 border border-slate-700 text-white rounded"
                              />
                            </label>
                          )}
                          <label className="flex items-center gap-1 text-[10px] text-slate-400">
                            LHS bars back
                            <input
                              type="number"
                              min={0}
                              max={500}
                              value={cond.lhs_offset ?? 0}
                              onChange={(e) => updateCondition('exit_when', cIdx, 'lhs_offset', Number(e.target.value))}
                              className="w-14 px-1 py-1 bg-slate-800 border border-slate-700 text-white rounded"
                            />
                          </label>
                          {['RISING', 'FALLING', 'INCREASING', 'DECREASING'].includes(cond.op) && (
                            <label className="flex items-center gap-1 text-[10px] text-slate-400">
                              Lookback
                              <input
                                type="number"
                                min={1}
                                max={500}
                                value={cond.lookback ?? 1}
                                onChange={(e) => updateCondition('exit_when', cIdx, 'lookback', Number(e.target.value))}
                                className="w-14 px-1 py-1 bg-slate-800 border border-slate-700 text-white rounded"
                              />
                            </label>
                          )}

                          <button
                            onClick={() => removeCondition('exit_when', cIdx)}
                            className="p-1.5 text-slate-500 hover:text-rose-400 transition"
                            title="Remove condition"
                          >
                            <Trash2 size={14} />
                          </button>
                        </div>
                      ))}
                    </div>
                  )}
                </div>

                {/* SUBSECTION: MULTI-LEG BUILDER FOR THIS CASE */}
                <div className="space-y-3 pt-2 border-t border-slate-800/80">
                  <div className="flex items-center justify-between">
                    <div>
                      <h4 className="text-xs font-bold text-white uppercase tracking-wider flex items-center gap-1.5">
                        <Layers size={14} className="text-indigo-400" /> Multi-Leg Option &amp; Futures Structure ({activeCase.legs.length} Legs)
                      </h4>
                      <p className="text-[11px] text-slate-400">
                        Supports up to 8 legs per case with dynamic ATM/OTM/ITM strike pricing.
                      </p>
                    </div>
                    <button
                      onClick={addLeg}
                      className="flex items-center gap-1 px-3 py-1.5 bg-indigo-600 hover:bg-indigo-500 text-white text-xs font-semibold rounded-lg transition shadow-md"
                    >
                      <Plus size={14} /> Add Leg
                    </button>
                  </div>

                  <div className="space-y-3">
                    {activeCase.legs.map((leg, legIdx) => (
                      <div
                        key={leg.leg_id}
                        className="bg-slate-900 border border-slate-800 p-4 rounded-xl flex flex-col md:flex-row items-center gap-3 justify-between hover:border-slate-700 transition"
                      >
                        <div className="flex items-center gap-2">
                          <span className="w-6 h-6 rounded-full bg-slate-800 flex items-center justify-center text-xs font-bold text-slate-400">
                            {legIdx + 1}
                          </span>
                          <span className="text-xs font-bold text-slate-300">Leg {legIdx + 1}</span>
                        </div>
                        <p className="mb-2 text-[10px] text-emerald-300">
                          Per-leg stop loss and take profit are applied independently; other legs can remain open.
                        </p>

                        <div className="grid grid-cols-2 md:grid-cols-8 gap-2 flex-1 w-full md:w-auto">
                          <div>
                            <label className="text-[10px] text-slate-400 block mb-0.5">Segment</label>
                            <select
                              value={leg.segment || 'Option'}
                              onChange={(e) => updateLeg(legIdx, 'segment', e.target.value as any)}
                              className="w-full px-2 py-1.5 bg-slate-800 border border-slate-700 text-indigo-300 rounded-lg text-xs font-semibold"
                            >
                              <option value="Option">Option</option>
                              <option value="Futures">Futures</option>
                              <option value="Equity">Equity</option>
                            </select>
                          </div>

                          <div>
                            <label className="text-[10px] text-slate-400 block mb-0.5">Action</label>
                            <select
                              value={leg.action}
                              onChange={(e) => updateLeg(legIdx, 'action', e.target.value)}
                              className={`w-full px-2 py-1.5 bg-slate-800 border border-slate-700 rounded-lg text-xs font-bold ${
                                leg.action === 'Buy' ? 'text-emerald-400' : 'text-rose-400'
                              }`}
                            >
                              <option value="Buy">Buy</option>
                              <option value="Sell">Sell</option>
                            </select>
                          </div>

                          <div>
                            <label className="text-[10px] text-slate-400 block mb-0.5">Type / Side</label>
                            <select
                              value={leg.option_type}
                              disabled={leg.segment === 'Futures' || leg.segment === 'Equity'}
                              onChange={(e) => updateLeg(legIdx, 'option_type', e.target.value)}
                              className="w-full px-2 py-1.5 bg-slate-800 border border-slate-700 text-white disabled:opacity-40 rounded-lg text-xs font-medium"
                            >
                              <option value="CE">CE (Call)</option>
                              <option value="PE">PE (Put)</option>
                            </select>
                          </div>

                          <div>
                            <label className="text-[10px] text-slate-400 block mb-0.5">Strike Selection</label>
                            <select
                              value={leg.strike_selection}
                              disabled={leg.segment === 'Futures' || leg.segment === 'Equity'}
                              onChange={(e) => updateLeg(legIdx, 'strike_selection', e.target.value)}
                              className="w-full px-2 py-1.5 bg-slate-800 border border-slate-700 text-indigo-300 disabled:opacity-40 rounded-lg text-xs font-semibold"
                            >
                              <option value="ATM">ATM (At the money)</option>
                              <option value="OTM 1">OTM 1</option>
                              <option value="OTM 2">OTM 2</option>
                              <option value="OTM 3">OTM 3</option>
                              <option value="OTM 4">OTM 4</option>
                              <option value="OTM 5">OTM 5</option>
                              <option value="ITM 1">ITM 1</option>
                              <option value="ITM 2">ITM 2</option>
                              <option value="ITM 3">ITM 3</option>
                              <option value="ITM 4">ITM 4</option>
                              <option value="ITM 5">ITM 5</option>
                            </select>
                          </div>

                          {leg.segment !== 'Equity' && (
                            <div>
                              <label className="text-[10px] text-slate-400 block mb-0.5">
                                Expiry {expiryChoicesLoading ? '(loading)' : ''}
                              </label>
                              <select
                                value={expiryDropdownValue(leg.expiry)}
                                onChange={(e) => updateLeg(
                                  legIdx,
                                  'expiry',
                                  e.target.value === 'EXACT_EXPIRY'
                                    ? (exactExpiryDate(leg.expiry) ? leg.expiry : 'EXACT_EXPIRY')
                                    : e.target.value,
                                )}
                                className="w-full px-2 py-1.5 bg-slate-800 border border-slate-700 text-white rounded-lg text-xs font-medium"
                              >
                                {!expiryChoices[leg.segment as 'Option' | 'Futures'].includes(expiryDropdownValue(leg.expiry)) && (
                                  <option value={expiryDropdownValue(leg.expiry)}>
                                    {leg.expiry || 'Current Week'} (not listed for selected date)
                                  </option>
                                )}
                                {(expiryChoicesLoaded
                                  ? expiryChoices[leg.segment as 'Option' | 'Futures']
                                  : expiryChoicesError
                                    ? ['NEAREST_EXPIRY', 'Current Week', 'Next Week', 'Monthly', 'Next Month', 'EXACT_EXPIRY']
                                    : []
                                ).map((expiry) => (
                                  <option key={expiry} value={expiry}>
                                    {expiry === 'NEAREST_EXPIRY'
                                      ? 'Nearest Expiry (Default)'
                                      : expiry === 'EXACT_EXPIRY'
                                        ? 'Exact Expiry'
                                        : expiry === 'Monthly'
                                          ? 'Monthly'
                                          : expiry}
                                  </option>
                                ))}
                              </select>
                              <span className="mt-1 block text-[10px] text-slate-400">
                                Nearest Expiry selects the closest valid listed expiry, whether weekly or monthly.
                              </span>
                              {expiryDropdownValue(leg.expiry) === 'EXACT_EXPIRY' && (
                                <input
                                  type="date"
                                  value={exactExpiryDate(leg.expiry)}
                                  min={config.from_date}
                                  onChange={(e) => updateLeg(
                                    legIdx,
                                    'expiry',
                                    e.target.value ? `EXACT_EXPIRY:${e.target.value}` : 'EXACT_EXPIRY',
                                  )}
                                  className="mt-1 w-full px-2 py-1.5 bg-slate-800 border border-slate-700 text-white rounded-lg text-xs"
                                  aria-label="Exact expiry date"
                                />
                              )}
                              {expiryChoicesLoaded && !expiryChoices[leg.segment as 'Option' | 'Futures'].length && (
                                <span className="mt-1 block text-[10px] text-rose-300">
                                  No listed expiry choices found for this segment and date.
                                </span>
                              )}
                            </div>
                          )}

                          <div>
                            <label className="text-[10px] text-slate-400 block mb-0.5">Lots</label>
                            <input
                              type="number"
                              min={1}
                              value={leg.lots}
                              onChange={(e) => updateLeg(legIdx, 'lots', Number(e.target.value))}
                              className="w-full px-2 py-1.5 bg-slate-800 border border-slate-700 text-white rounded-lg text-xs font-medium"
                            />
                          </div>

                          <div>
                            <div className="flex items-center justify-between mb-0.5">
                              <label className="text-[10px] text-slate-400">Stop Loss</label>
                              <div className="flex rounded bg-slate-900 border border-slate-700 p-0.5 text-[9px]">
                                <button
                                  type="button"
                                  onClick={() => updateLeg(legIdx, 'sl_type', 'pct')}
                                  className={`px-1.5 py-0.5 rounded ${(!leg.sl_type || leg.sl_type === 'pct') ? 'bg-indigo-600 text-white font-bold' : 'text-slate-400'}`}
                                >%</button>
                                <button
                                  type="button"
                                  onClick={() => updateLeg(legIdx, 'sl_type', 'pts')}
                                  className={`px-1.5 py-0.5 rounded ${leg.sl_type === 'pts' ? 'bg-indigo-600 text-white font-bold' : 'text-slate-400'}`}
                                >pts</button>
                              </div>
                            </div>
                            <input
                              type="number"
                              min={1}
                              max={leg.sl_type === 'pts' ? 1000 : 100}
                              step={1}
                              placeholder={leg.sl_type === 'pts' ? "e.g. 10 pts" : "e.g. 20%"}
                              value={leg.sl_type === 'pts' ? (leg.stop_loss_pts ?? 10) : (leg.stop_loss_pct ?? 20)}
                              onChange={(e) => {
                                const val = Number(e.target.value)
                                if (leg.sl_type === 'pts') {
                                  updateLeg(legIdx, 'stop_loss_pts', val)
                                } else {
                                  updateLeg(legIdx, 'stop_loss_pct', val)
                                }
                              }}
                              className="w-full px-2 py-1.5 bg-slate-800 border border-slate-700 text-white rounded-lg text-xs font-medium focus:border-indigo-500 focus:outline-none"
                            />
                          </div>

                          <div>
                            <div className="flex items-center justify-between mb-0.5">
                              <label className="text-[10px] text-slate-400">Take Profit</label>
                              <div className="flex rounded bg-slate-900 border border-slate-700 p-0.5 text-[9px]">
                                <button
                                  type="button"
                                  onClick={() => updateLeg(legIdx, 'tp_type', 'pct')}
                                  className={`px-1.5 py-0.5 rounded ${(!leg.tp_type || leg.tp_type === 'pct') ? 'bg-indigo-600 text-white font-bold' : 'text-slate-400'}`}
                                >%</button>
                                <button
                                  type="button"
                                  onClick={() => updateLeg(legIdx, 'tp_type', 'pts')}
                                  className={`px-1.5 py-0.5 rounded ${leg.tp_type === 'pts' ? 'bg-indigo-600 text-white font-bold' : 'text-slate-400'}`}
                                >pts</button>
                              </div>
                            </div>
                            <input
                              type="number"
                              min={1}
                              max={leg.tp_type === 'pts' ? 2000 : 1000}
                              step={1}
                              placeholder={leg.tp_type === 'pts' ? "e.g. 20 pts" : "e.g. 40%"}
                              value={leg.tp_type === 'pts' ? (leg.take_profit_pts ?? 20) : (leg.take_profit_pct ?? 40)}
                              onChange={(e) => {
                                const val = Number(e.target.value)
                                if (leg.tp_type === 'pts') {
                                  updateLeg(legIdx, 'take_profit_pts', val)
                                } else {
                                  updateLeg(legIdx, 'take_profit_pct', val)
                                }
                              }}
                              className="w-full px-2 py-1.5 bg-slate-800 border border-slate-700 text-white rounded-lg text-xs font-medium focus:border-indigo-500 focus:outline-none"
                            />
                          </div>
                          {expiryChoicesError && leg.segment !== 'Equity' && (
                            <p className="w-full text-[10px] text-amber-300">
                              Could not load listed expiries for {config.instrument} on {config.from_date}.
                              Choices are checked again against actual contracts when the backtest runs.
                            </p>
                          )}
                        </div>

                        <button
                          onClick={() => removeLeg(legIdx)}
                          className="p-2 text-slate-500 hover:text-rose-400 transition"
                          title="Remove Leg"
                        >
                          <Trash2 size={16} />
                        </button>
                      </div>
                    ))}
                  </div>
                </div>
              </div>
            )}
          </div>
        </div>
      ) : (
        /* Mode 2: JSON Code Editor (Algoverse DSL) */
        <div className="bg-slate-900 border border-slate-800 rounded-2xl p-5 space-y-3">
          <div className="flex items-center justify-between border-b border-slate-800 pb-3">
            <div>
              <h3 className="text-sm font-bold text-white flex items-center gap-2">
                <Code2 size={16} className="text-indigo-400" />
                Unified Algoverse Strategy JSON Specification
              </h3>
              <p className="text-xs text-slate-400">
                Directly edit, copy, or paste any strategy definition in JSON format.
              </p>
            </div>
            <div className="flex items-center gap-2">
              <button
                onClick={() => {
                  navigator.clipboard.writeText(jsonText)
                  alert('JSON copied to clipboard!')
                }}
                className="flex items-center gap-1 px-3 py-1.5 bg-slate-800 hover:bg-slate-700 text-slate-300 rounded-lg text-xs font-semibold"
              >
                <Copy size={12} /> Copy JSON
              </button>
              <button
                onClick={() => handleJsonChange(jsonText)}
                className="px-3 py-1.5 bg-indigo-600 hover:bg-indigo-500 text-white rounded-lg text-xs font-semibold"
              >
                Format &amp; Validate JSON
              </button>
            </div>
          </div>

          <textarea
            value={jsonText}
            onChange={(e) => handleJsonChange(e.target.value)}
            rows={26}
            className="w-full p-4 bg-slate-950 border border-slate-800 rounded-xl font-mono text-xs text-emerald-400 focus:outline-none focus:border-indigo-500 leading-relaxed"
          />
        </div>
      )}

      {/* ═════════════════════════════════════════════════════════════════ */}
      {/* ALGOVERSE COMPREHENSIVE RUN RESULT PAGE (Exact Upstox Layout) */}
      {/* ═════════════════════════════════════════════════════════════════ */}
      {results && (
        <div className="space-y-6 pt-4 border-t border-slate-800">
          {/* Header Summary */}
          <div className="bg-slate-900 border border-slate-800 rounded-2xl p-5 space-y-4">
            <div className="flex flex-wrap items-center justify-between gap-4 border-b border-slate-800 pb-4">
              <div>
                <div className="flex items-center gap-2">
                  <span className="text-xs font-bold text-indigo-400">Upstox Algoverse Result</span>
                  <span className="px-2 py-0.5 rounded text-[11px] font-bold bg-emerald-500/20 text-emerald-400 border border-emerald-500/30">
                    {results.status || 'Completed'}
                  </span>
                </div>
                <h2 className="text-xl font-bold text-white mt-1">{results.run_name}</h2>
              </div>

              <div className="flex flex-wrap items-center gap-3 text-xs text-slate-400">
                <button
                  type="button"
                  onClick={() => downloadStrategyReport(results, backtestedConfig || config)}
                  className="inline-flex items-center gap-2 rounded-lg border border-indigo-500/50 bg-indigo-500/15 px-3 py-2 font-semibold text-indigo-200 transition hover:bg-indigo-500/25"
                  title="Download complete strategy report as PDF"
                >
                  <Download size={15} />
                  Download PDF
                </button>
                <div>
                  <span className="block text-[10px] text-slate-500 uppercase">Run Type</span>
                  <strong className="text-white">{results.run_type}</strong>
                </div>
                <div className="border-l border-slate-800 pl-4">
                  <span className="block text-[10px] text-slate-500 uppercase">Instrument</span>
                  <strong className="text-white">{results.instrument}</strong>
                </div>
                <div className="border-l border-slate-800 pl-4">
                  <span className="block text-[10px] text-slate-500 uppercase">Date Range</span>
                  <strong className="text-emerald-400">
                    {results.first_trade_date && results.first_trade_date !== 'N/A'
                      ? `${results.first_trade_date} → ${results.last_trade_date}`
                      : `${results.actual_first_candle || results.requested_from_date || 'Historical'} → ${results.actual_last_candle || results.requested_to_date || 'Historical'}`}
                  </strong>
                </div>
                <div className="border-l border-slate-800 pl-4">
                  <span className="block text-[10px] text-slate-500 uppercase">Slippage</span>
                  <strong className="text-white">{results.slippage}%</strong>
                </div>
                <div className="border-l border-slate-800 pl-4">
                  <span className="block text-[10px] text-slate-500 uppercase">Pricing source</span>
                  <strong className="text-white">{results.data_source}</strong>
                </div>
                <div className="border-l border-slate-800 pl-4">
                  <span className="block text-[10px] text-slate-500 uppercase">Credits Consumed</span>
                  <strong className="text-emerald-400">1 Credit</strong>
                </div>
              </div>
            </div>

            {results.synthetic_option_pricing?.used && (
              <div className="rounded-lg border border-amber-500/40 bg-amber-500/10 px-4 py-3 text-xs text-amber-200">
                <strong className="block mb-1">Estimated historical option prices were used</strong>
                <p>{results.synthetic_option_pricing.model}</p>
                <p className="mt-1">
                  {results.synthetic_option_pricing.synthetic_price_lookups} simulated price lookups.
                  Actual option candles take precedence; these estimates are not historical market prices
                  and do not model historical implied-volatility skew, spreads, or liquidity.
                </p>
              </div>
            )}
            {results.capital_validation_warning && (
              <div className="rounded-lg border border-amber-500/40 bg-amber-500/10 px-4 py-3 text-xs text-amber-200">
                <strong className="block mb-1">Capital / margin limitation</strong>
                <span>{results.capital_validation_warning}</span>
              </div>
            )}
            {(results.cost_basis || (Array.isArray(results.financial_warnings) && results.financial_warnings.length > 0)) && (
              <div className="rounded-lg border border-amber-500/40 bg-amber-500/10 px-4 py-3 text-xs text-amber-200">
                <strong className="block mb-1">Financial assumptions</strong>
                <p className="mb-2 font-semibold">
                  Transaction cost basis:{' '}
                  {results.transaction_costs_included === false && Number(results.total_trades) === 0
                    ? 'NOT APPLICABLE (no fills executed)'
                    : results.cost_basis || 'UNCONFIGURED'}
                </p>
                {results.transaction_cost_profile?.profile_name && (
                  <p className="mb-2">
                    Fee schedule: {results.transaction_cost_profile.profile_name}
                    {' '}(copied {results.transaction_cost_profile.copied_date})
                    {results.transaction_cost_profile.source_url && (
                      <>
                        {' · '}
                        <a
                          href={results.transaction_cost_profile.source_url}
                          target="_blank"
                          rel="noreferrer"
                          className="underline"
                        >
                          Source
                        </a>
                      </>
                    )}
                  </p>
                )}
                {Array.isArray(results.financial_warnings) && results.financial_warnings.length > 0 && (
                  <ul className="list-disc space-y-1 pl-4">
                    {results.financial_warnings.map((warning: string, index: number) => (
                      <li key={`${index}-${warning}`}>{warning}</li>
                    ))}
                  </ul>
                )}
              </div>
            )}
            {Array.isArray(results.data_warnings) && results.data_warnings.length > 0 && (
              <div className="rounded-lg border border-amber-500/40 bg-amber-500/10 px-4 py-3 text-xs text-amber-200">
                <strong className="block mb-1">Market-data limitations</strong>
                <ul className="list-disc space-y-1 pl-4">
                  {results.data_warnings.map((warning: string, index: number) => (
                    <li key={`${index}-${warning}`}>{warning}</li>
                  ))}
                </ul>
              </div>
            )}
            {results.candle_archives?.underlying && (
              <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-sky-500/30 bg-sky-500/5 px-4 py-3 text-xs text-slate-300">
                <span>
                  Stored candle archive: underlying and{' '}
                  {Array.isArray(results.candle_archives.derivatives)
                    ? results.candle_archives.derivatives.length
                    : 0}{' '}
                  derivative series.
                </span>
                <button
                  type="button"
                  disabled={loading || !backtestedConfig}
                  onClick={() => runAlgoverseBacktest(true)}
                  className="rounded-md border border-sky-500/40 px-3 py-1.5 font-semibold text-sky-200 hover:bg-sky-500/10 disabled:cursor-not-allowed disabled:opacity-50"
                >
                  Replay stored candles
                </button>
              </div>
            )}
            {results.price_timestamp_convention && (
              <div className="text-xs text-slate-400">
                {results.price_timestamp_convention}
              </div>
            )}

            {/* Big Profit Card with Cumulative Profit/Loss */}
            <div className="grid grid-cols-1 md:grid-cols-3 gap-5 items-center">
              <div className="p-4 bg-slate-800/40 border border-slate-800 rounded-xl space-y-1">
                <span className="text-xs text-slate-400 font-medium">Profit / Loss</span>
                <div className={`text-3xl font-extrabold tracking-tight ${results.net_profit >= 0 ? 'text-emerald-400' : 'text-rose-400'}`}>
                  {results.net_profit >= 0 ? '+' : '-'}₹{Math.abs(results.net_profit).toLocaleString('en-IN')}
                </div>
                <span className="text-[11px] text-slate-400 block">
                  Net P&amp;L after configured slippage and charges. Review the financial-assumption warnings before relying on this result.
                </span>
              </div>

              {/* Equity Performance Chart Visual Area */}
              <div className="md:col-span-2 p-4 bg-slate-800/40 border border-slate-800 rounded-xl">
                <div className="flex items-center justify-between text-xs text-slate-400 mb-2">
                  <span className="font-semibold">Cumulative Profit Curve</span>
                  <span className="font-mono text-emerald-400">{results.trades.length} Data Points</span>
                </div>
                <div className="h-28 flex items-end gap-1 overflow-hidden pt-4">
                  {results.trades.map((tr: any, idx: number) => {
                    const maxP = Math.max(...results.trades.map((t: any) => Math.abs(t.cumulative_profit)), 1000)
                    const heightPct = Math.min(100, Math.max(10, (Math.abs(tr.cumulative_profit) / maxP) * 100))
                    return (
                      <div
                        key={idx}
                        className="flex-1 rounded-t transition hover:opacity-80 group relative"
                        style={{
                          height: `${heightPct}%`,
                          backgroundColor: tr.cumulative_profit >= 0 ? '#10b981' : '#f43f5e'
                        }}
                      >
                        <div className="hidden group-hover:block absolute bottom-full mb-1 left-1/2 -translate-x-1/2 bg-slate-900 border border-slate-700 p-1.5 rounded text-[10px] whitespace-nowrap z-20 text-white shadow-xl">
                          <div>Trade #{tr.trade_id}: ₹{tr.profit}</div>
                          <div>Cum: ₹{tr.cumulative_profit}</div>
                        </div>
                      </div>
                    )
                  })}
                </div>
              </div>
            </div>

            {/* Data Verification & Limits Info */}
            <div className="p-4 bg-indigo-950/30 border border-indigo-500/20 rounded-xl flex flex-wrap items-center justify-between gap-3">
              <div className="flex items-center gap-3 text-xs">
                <Info size={16} className="text-indigo-400 flex-shrink-0" />
                <div>
                  <div className="text-indigo-300 font-semibold">Data Verification</div>
                  <div className="text-slate-400 mt-0.5">
                    Actual candles fetched: <strong className="text-white">{results.candle_count?.toLocaleString()}</strong> bars
                    &nbsp;|&nbsp;
                    Range: <strong className="text-emerald-400">{results.actual_first_candle}</strong> → <strong className="text-emerald-400">{results.actual_last_candle}</strong>
                    &nbsp;|&nbsp;
                    Limit for this interval: <strong className="text-amber-400">{results.data_limit_note || 'N/A'}</strong>
                  </div>
                </div>
              </div>
              <div className="flex items-center gap-2">
                <CheckCircle2 size={14} className="text-emerald-400" />
                <span className="text-xs text-emerald-400 font-semibold">
                  {results.total_trades} trades from {results.entry_signal_count ?? 0} entry signals across {results.candle_count?.toLocaleString()} candles
                </span>
              </div>
              {results.total_trades === 0 && results.entry_signal_count === 0 && (
                <p className="text-xs text-amber-300">
                  No entry conditions matched this run. Review the strategy rules and backtest date range.
                </p>
              )}
              {results.volume_data_warning && (
                <p className="text-xs text-amber-300">
                  Volume-data limitation: {results.volume_data_warning}
                </p>
              )}
              {results.total_trades === 0 && results.entry_signal_count > 0 && (
                <p className="text-xs text-amber-300">
                  Entry signals occurred, but no trades were closed. Check the final candle and strategy exit rules.
                </p>
              )}
              {results.condition_diagnostics && (
                <details className="rounded-lg border border-slate-700 bg-slate-950/50 p-3">
                  <summary className="cursor-pointer text-xs font-semibold text-slate-200">
                    Entry condition diagnostics · VWAP first valid:{' '}
                    {results.condition_diagnostics.first_valid_vwap_timestamp || 'never (check volume)'}
                    {' · '}Volume source:{' '}
                    {results.condition_diagnostics.indicator_volume?.source || 'Underlying candle volume'}
                    {' · '}Positive candles:{' '}
                    {results.condition_diagnostics.indicator_volume?.positive_candles
                      ?? results.condition_diagnostics.volume?.positive_candles
                      ?? 'N/A'}
                    {' / '}{results.condition_diagnostics.indicator_volume?.evaluated_candles
                      ?? results.condition_diagnostics.volume?.evaluated_candles
                      ?? 'N/A'}
                  </summary>
                  <div className="mt-3 space-y-4">
                    <div className="overflow-x-auto">
                      <table className="w-full text-left text-[11px]">
                        <thead className="text-slate-400">
                          <tr>
                            <th className="p-2">Indicator</th>
                            <th className="p-2">Valid</th>
                            <th className="p-2">NaN</th>
                            <th className="p-2">Inf</th>
                            <th className="p-2">First valid (IST)</th>
                            <th className="p-2">Last valid (IST)</th>
                            <th className="p-2">Min / Max</th>
                            <th className="p-2">Samples</th>
                          </tr>
                        </thead>
                        <tbody>
                          {(results.condition_diagnostics.indicator_statistics || []).map((item: any) => (
                            <tr key={item.indicator} className="border-t border-slate-800 text-slate-300">
                              <td className="p-2 font-medium">{item.indicator}</td>
                              <td className="p-2">{item.valid}</td>
                              <td className="p-2">{item.nan}</td>
                              <td className="p-2">{item.infinite}</td>
                              <td className="p-2">{item.first_valid_timestamp || 'N/A'}</td>
                              <td className="p-2">{item.last_valid_timestamp || 'N/A'}</td>
                              <td className="p-2">
                                {item.minimum == null ? 'N/A' : `${item.minimum.toFixed(3)} / ${item.maximum.toFixed(3)}`}
                              </td>
                              <td className="p-2">
                                {(item.samples || []).map((sample: any) => sample.value.toFixed(3)).join(', ') || 'N/A'}
                              </td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                    {(results.condition_diagnostics.cases || []).map((item: any) => (
                      <div key={item.case_id} className="space-y-2">
                        <div className="text-xs font-semibold text-indigo-300">
                          {item.case_name} · complete matches: {item.final_combined_matches}
                          {' · '}first crossover: {item.first_crossover_timestamp || 'none'}
                          {' · '}first complete signal: {item.first_complete_entry_signal || 'none'}
                        </div>
                        <div className="flex flex-wrap gap-2">
                          {(item.isolation_tests || []).map((stage: any) => (
                            <span
                              key={stage.configuration}
                              className={`rounded border px-2 py-1 text-[10px] ${stage.applicable ? 'border-slate-700 text-slate-300' : 'border-slate-800 text-slate-600'}`}
                            >
                              {stage.configuration}: {stage.applicable ? stage.matches : 'N/A'}
                            </span>
                          ))}
                        </div>
                        <div className="overflow-x-auto">
                          <table className="w-full text-left text-[11px]">
                            <thead className="text-slate-400">
                              <tr>
                                <th className="p-2">Condition</th>
                                <th className="p-2">Evaluated</th>
                                <th className="p-2">Matched</th>
                                <th className="p-2">Failed / sample reason</th>
                                <th className="p-2">Invalid / reason</th>
                                <th className="p-2">Sequence matches</th>
                              </tr>
                            </thead>
                            <tbody>
                              {(item.conditions || []).map((condition: any, index: number) => (
                                <tr key={`${item.case_id}:${index}`} className="border-t border-slate-800 text-slate-300">
                                  <td className="p-2">{condition.condition}</td>
                                  <td className="p-2">{condition.evaluated}</td>
                                  <td className="p-2">{condition.matched}</td>
                                  <td className="p-2">
                                    {condition.failed}
                                    {condition.first_failure_reason && (
                                      <span className="ml-1 text-slate-400">{condition.first_failure_reason}</span>
                                    )}
                                  </td>
                                  <td className="p-2">
                                    {condition.invalid}
                                    {condition.invalid_reasons?.length > 0 && (
                                      <span className="ml-1 text-amber-300">
                                        {condition.invalid_reasons.map((reason: any) => `${reason.reason} (${reason.count})`).join('; ')}
                                      </span>
                                    )}
                                  </td>
                                  <td className="p-2">{item.sequential_matches?.[index]?.matched ?? 0}</td>
                                </tr>
                              ))}
                            </tbody>
                          </table>
                        </div>
                      </div>
                    ))}
                    {(results.entry_rejections || []).length > 0 && (
                      <p className="text-[11px] text-amber-300">
                        Entry rejections: {results.entry_rejections.map((item: any) => `${item.reason} (${item.count})`).join('; ')}
                      </p>
                    )}
                  </div>
                </details>
              )}
            </div>

            {/* Interactive Candlestick Chart with Buy/Sell Markers */}
            <div className="bg-slate-950/60 border border-slate-800 rounded-xl p-4 space-y-3">
              <div className="flex flex-wrap items-center justify-between gap-3 text-xs border-b border-slate-800 pb-3">
                <div>
                  <span className="font-bold text-white text-sm">Strategy Execution Chart</span>
                  <span className="text-slate-400 ml-2">
                    Candlesticks with <span className="text-emerald-400 font-semibold">▲ BUY CE/PE</span> &amp; <span className="text-rose-400 font-semibold">▼ EXIT PnL</span> markers
                  </span>
                  <div className="text-[11px] text-slate-500 mt-1">
                    Long ranges open on the latest 3 months. Use Fit All for the full range; long-range candles are OHLC-aggregated within each trading session.
                  </div>
                </div>

                {/* Filter and Zoom Controls */}
                <div className="flex flex-wrap items-center gap-2">
                  {/* Zoom Controls */}
                  <div className="flex items-center gap-1 bg-slate-900 p-0.5 rounded-lg border border-slate-800 text-[11px]">
                    <span className="text-slate-500 px-1.5 font-medium">Zoom:</span>
                    <button
                      onClick={() => zoomChart(5)}
                      className="px-2 py-0.5 rounded hover:bg-slate-800 text-slate-300 font-medium transition"
                    >
                      5D
                    </button>
                    <button
                      onClick={() => zoomChart(30)}
                      className="px-2 py-0.5 rounded hover:bg-slate-800 text-slate-300 font-medium transition"
                    >
                      1M
                    </button>
                    <button
                      onClick={() => zoomChart(90)}
                      className="px-2 py-0.5 rounded hover:bg-slate-800 text-slate-300 font-medium transition"
                    >
                      3M
                    </button>
                    <button
                      onClick={() => zoomChart(0)}
                      className="px-2 py-0.5 rounded hover:bg-slate-800 text-indigo-400 font-semibold transition"
                    >
                      Fit All
                    </button>
                  </div>

                  {/* Marker Filter to avoid clutter on long periods */}
                  <div className="flex items-center gap-1 bg-slate-900 p-0.5 rounded-lg border border-slate-800 text-[11px]">
                    <span className="text-slate-500 px-1.5 font-medium">Markers:</span>
                    <select
                      value={markerFilter}
                      onChange={(e) => setMarkerFilter(e.target.value as any)}
                      className="px-2 py-0.5 bg-slate-800 border-0 rounded text-slate-200 font-semibold focus:outline-none"
                    >
                      <option value="latest20">Latest 20 Trades (Clean)</option>
                      <option value="latest50">Latest 50 Trades</option>
                      <option value="all">All {results.total_trades} Trades</option>
                      <option value="wins">Profitable Trades Only</option>
                      <option value="losses">Loss Trades Only</option>
                      <option value="hidden">Hide All Markers</option>
                    </select>
                  </div>
                </div>
              </div>

              <IndicatorSettingsToolbar
                settings={indicatorSettings}
                onChange={updateIndicatorSettings}
              />
              {!backtestedConfig && (
                <p role="status" className="rounded border border-amber-500/30 bg-amber-500/5 p-2 text-xs text-amber-200">
                  Indicator settings changed since this run. The chart is recalculated, but strategy metrics and trades still reflect the previous run; rerun before relying on them or deploying.
                </p>
              )}
              {indicatorCalculationError && (
                <p role="alert" className="rounded border border-rose-500/30 bg-rose-500/10 p-2 text-xs text-rose-200">
                  {indicatorCalculationError}
                </p>
              )}
              <div className="overflow-hidden rounded-lg border border-slate-800 bg-[#090e1a]">
                <div ref={chartContainerRef} className="w-full rounded-lg overflow-hidden" />
                <IndicatorPanels
                  settings={chartIndicators?.indicator_config || indicatorSettings}
                  series={chartIndicators?.indicator_series || results.indicator_series || []}
                  timeScaleSync={timeScaleSync}
                />
              </div>
              {((chartIndicators?.indicator_status || results.indicator_status) || [])
                .some((item: { status: string }) => item.status !== 'available') && (
                <div role="status" className="rounded-lg border border-amber-500/30 bg-amber-500/5 p-3 text-xs text-amber-200">
                  {((chartIndicators?.indicator_status || results.indicator_status) || [])
                    .filter((item: { status: string }) => item.status !== 'available')
                    .map((item: { id: string; type: string; status: string; message: string }) => (
                      <p key={`${item.id}:${item.type}`}>
                        <strong>{item.type.replace(/_/g, ' ')} · {item.status.replace(/_/g, ' ')}:</strong> {item.message}
                      </p>
                    ))}
                </div>
              )}
              {markerFilter !== 'hidden' && results.trades.length > 12 && (
                <p className="text-[10px] text-slate-500">
                  Times are shown in IST. Entry markers identify the side and contract (for example, BUY CE or BUY PE); same-bar trades are grouped.
                </p>
              )}
            </div>

            {/* Performance Grid (Exact 10 Metrics from Algoverse & Risk Analytics) */}
            <div className="grid grid-cols-2 md:grid-cols-5 gap-3 pt-2">
              <div className="p-3 bg-slate-950/60 border border-slate-800 rounded-xl">
                <span className="text-[10px] text-slate-400 uppercase font-semibold">Winning Probability</span>
                <div className="text-lg font-bold text-emerald-400 mt-0.5">{results.winning_probability}%</div>
                <span className="text-[10px] text-slate-500">Hit rate ({results.trades?.filter((t: any) => (t.profit ?? 0) > 0).length || 0}W / {results.total_trades || 0}T)</span>
              </div>
              <div className="p-3 bg-slate-950/60 border border-slate-800 rounded-xl">
                <span className="text-[10px] text-slate-400 uppercase font-semibold">Profit Factor</span>
                <div className="text-lg font-bold text-indigo-400 mt-0.5">{results.profit_factor ?? (results.financial_metrics?.profit_factor ? Number(results.financial_metrics.profit_factor).toFixed(2) : '1.00')}</div>
                <span className="text-[10px] text-slate-500">Gross Win / Gross Loss</span>
              </div>
              <div className="p-3 bg-slate-950/60 border border-slate-800 rounded-xl">
                <span className="text-[10px] text-slate-400 uppercase font-semibold">Win / Loss Ratio</span>
                <div className="text-lg font-bold text-white mt-0.5">{results.win_loss_ratio}</div>
                <span className="text-[10px] text-slate-500">Avg Win / Avg Loss</span>
              </div>
              <div className="p-3 bg-slate-950/60 border border-slate-800 rounded-xl">
                <span className="text-[10px] text-slate-400 uppercase font-semibold">Trade Capital Required</span>
                <div className="text-lg font-bold text-amber-400 mt-0.5">
                  ₹{(results.max_capital_used || results.peak_capital_used || (results.trades?.[0]?.capital_required) || 0).toLocaleString('en-IN')}
                </div>
                <span className="text-[10px] text-slate-500">
                  Peak trade cost · Min: ₹{(results.min_capital_used || 0).toLocaleString('en-IN')}
                </span>
              </div>
              <div className="p-3 bg-slate-950/60 border border-slate-800 rounded-xl">
                <span className="text-[10px] text-slate-400 uppercase font-semibold">Max Drawdown</span>
                <div className="text-lg font-bold text-rose-400 mt-0.5">{results.max_drawdown}%</div>
                <span className="text-[10px] text-slate-500">
                  ₹{results.max_drawdown_amount?.toLocaleString('en-IN')} peak-to-trough · {results.drawdown_days} days below peak
                </span>
              </div>
              <div className="p-3 bg-slate-950/60 border border-slate-800 rounded-xl">
                <span className="text-[10px] text-slate-400 uppercase font-semibold">AVG Profit</span>
                <div className="text-lg font-bold text-emerald-400 mt-0.5">₹{results.avg_profit?.toLocaleString('en-IN')}</div>
                <span className="text-[10px] text-slate-500">Winning trades</span>
              </div>
              <div className="p-3 bg-slate-950/60 border border-slate-800 rounded-xl">
                <span className="text-[10px] text-slate-400 uppercase font-semibold">AVG Loss</span>
                <div className="text-lg font-bold text-rose-400 mt-0.5">₹{results.avg_loss?.toLocaleString('en-IN')}</div>
                <span className="text-[10px] text-slate-500">Losing trades</span>
              </div>
              <div className="p-3 bg-slate-950/60 border border-slate-800 rounded-xl">
                <span className="text-[10px] text-slate-400 uppercase font-semibold">Win / Loss Streaks</span>
                <div className="text-lg font-bold text-white mt-0.5">{results.win_streak} / {results.loss_streak}</div>
                <span className="text-[10px] text-slate-500">Max consecutive</span>
              </div>
              <div className="p-3 bg-slate-950/60 border border-slate-800 rounded-xl">
                <span className="text-[10px] text-slate-400 uppercase font-semibold">MAX Profit / Loss</span>
                <div className="text-lg font-bold text-indigo-400 mt-0.5">₹{results.max_profit} / ₹{results.max_loss}</div>
                <span className="text-[10px] text-slate-500">Single trade peak</span>
              </div>
              <div className="p-3 bg-slate-950/60 border border-slate-800 rounded-xl">
                <span className="text-[10px] text-slate-400 uppercase font-semibold">Account Capital</span>
                <div className="text-lg font-bold text-white mt-0.5">₹{results.initial_capital?.toLocaleString('en-IN')}</div>
                <span className="text-[10px] text-slate-500">Final: ₹{(results.final_equity || (results.initial_capital + (results.net_profit || 0)))?.toLocaleString('en-IN')}</span>
              </div>
            </div>
          </div>

          {/* Transactions Analytics Breakdown Tabs */}
          <div className="bg-slate-900 border border-slate-800 rounded-2xl p-5 space-y-4">
            <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-800 pb-3">
              <h3 className="text-sm font-bold text-white">Transactions Analytics Breakdown</h3>
              <div className="flex bg-slate-950 p-1 rounded-xl border border-slate-800 text-xs">
                {(['instruments', 'trade_type', 'day_of_week', 'monthly_matrix'] as const).map((tab) => (
                  <button
                    key={tab}
                    onClick={() => setActiveAnalyticsTab(tab)}
                    className={`px-3 py-1.5 rounded-lg font-semibold capitalize transition ${
                      activeAnalyticsTab === tab ? 'bg-indigo-600 text-white' : 'text-slate-400 hover:text-white'
                    }`}
                  >
                    {tab.replace('_', ' ')}
                  </button>
                ))}
              </div>
            </div>

            {/* TAB 1: Instruments */}
            {activeAnalyticsTab === 'instruments' && (
              <div className="overflow-x-auto">
                <table className="w-full text-left text-xs">
                  <thead className="bg-slate-800/60 text-slate-400 font-semibold uppercase text-[10px]">
                    <tr>
                      <th className="py-2.5 px-3">Instrument</th>
                      <th className="py-2.5 px-3">Total Trades</th>
                      <th className="py-2.5 px-3">Win Rate</th>
                      <th className="py-2.5 px-3">Total PnL</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-800">
                    {results.analytics.instruments?.map((ins: any, idx: number) => (
                      <tr key={idx} className="hover:bg-slate-800/40">
                        <td className="py-3 px-3 font-bold text-white">{ins.symbol}</td>
                        <td className="py-3 px-3 text-slate-300">{ins.trades}</td>
                        <td className="py-3 px-3 text-emerald-400">{ins.win_rate}%</td>
                        <td className={`py-3 px-3 font-bold ${ins.pnl >= 0 ? 'text-emerald-400' : 'text-rose-400'}`}>
                          ₹{ins.pnl.toLocaleString('en-IN')}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}

            {/* TAB 2: Trade Type */}
            {activeAnalyticsTab === 'trade_type' && (
              <div className="grid grid-cols-2 md:grid-cols-4 gap-3">
                {results.analytics.trade_types?.map((tt: any, idx: number) => (
                  <div key={idx} className="p-3 bg-slate-800/40 border border-slate-800 rounded-xl">
                    <span className="text-[11px] text-slate-400 block">{tt.type}</span>
                    <div className="text-xl font-bold text-white mt-1">{tt.trades} Trades</div>
                  </div>
                ))}
              </div>
            )}

            {/* TAB 3: Day of Week */}
            {activeAnalyticsTab === 'day_of_week' && (
              <div className="grid grid-cols-1 md:grid-cols-5 gap-3">
                {results.analytics.day_of_week?.map((dw: any, idx: number) => (
                  <div key={idx} className="p-3 bg-slate-800/40 border border-slate-800 rounded-xl space-y-1">
                    <span className="text-xs font-bold text-indigo-400 uppercase">{dw.day}</span>
                    <div className={`text-base font-bold ${dw.pnl >= 0 ? 'text-emerald-400' : 'text-rose-400'}`}>
                      ₹{dw.pnl.toLocaleString('en-IN')}
                    </div>
                    <div className="text-[10px] text-slate-400">
                      {dw.trades} trades ({dw.win_pct}% win)
                    </div>
                  </div>
                ))}
              </div>
            )}

            {/* TAB 4: Monthly Matrix */}
            {activeAnalyticsTab === 'monthly_matrix' && (
              <div className="grid grid-cols-3 md:grid-cols-6 gap-2">
                {results.analytics.monthly_matrix?.map((mm: any, idx: number) => (
                  <div key={idx} className="p-2.5 bg-slate-800/40 border border-slate-800 rounded-xl text-center space-y-0.5">
                    <span className="text-[10px] text-slate-400 font-bold uppercase">{mm.month}</span>
                    <div className={`text-xs font-bold ${mm.pnl >= 0 ? 'text-emerald-400' : 'text-rose-400'}`}>
                      ₹{mm.pnl.toLocaleString('en-IN')}
                    </div>
                    <span className="text-[9px] text-slate-500 block">{mm.trades} trades</span>
                  </div>
                ))}
              </div>
            )}
          </div>

          {/* Orders Details Table with Pagination */}
          <div className="bg-slate-900 border border-slate-800 rounded-2xl p-5 space-y-4">
            <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-800 pb-3">
              <div>
                <h3 className="text-sm font-bold text-white flex items-center gap-2">
                  <span>Order Details</span>
                  <span className="text-xs font-normal text-indigo-300 bg-indigo-500/20 px-2 py-0.5 rounded border border-indigo-500/30">
                    {results.first_trade_date && results.first_trade_date !== 'N/A'
                      ? `${results.first_trade_date} → ${results.last_trade_date}`
                      : `${results.actual_first_candle || results.requested_from_date || 'Historical'} → ${results.actual_last_candle || results.requested_to_date || 'Historical'}`}
                  </span>
                </h3>
                <p className="text-xs text-slate-400 mt-0.5">
                  Showing trades {(page - 1) * pageSize + 1} to {Math.min(page * pageSize, results.trades.length)} of {results.trades.length} executed transaction records (Page {page} of {Math.ceil(results.trades.length / pageSize) || 1})
                </p>
              </div>

              <div className="flex items-center gap-2">
                <span className="text-xs text-slate-400">Show</span>
                <select
                  value={pageSize}
                  onChange={(e) => {
                    setPageSize(Number(e.target.value))
                    setPage(1)
                  }}
                  className="px-2 py-1 bg-slate-800 border border-slate-700 text-white rounded text-xs font-medium"
                >
                  <option value={10}>10 orders</option>
                  <option value={25}>25 orders</option>
                  <option value={50}>50 orders</option>
                  <option value={100}>100 orders</option>
                  <option value={results.trades.length}>All ({results.trades.length} orders)</option>
                </select>
              </div>
            </div>

            <div className="overflow-x-auto">
              <table className="w-full text-left text-xs">
                <thead className="bg-slate-800/60 text-slate-400 font-semibold uppercase text-[10px]">
                  <tr>
                    <th className="py-2.5 px-3">T. ID</th>
                    <th className="py-2.5 px-3">Case</th>
                    <th className="py-2.5 px-3">Instrument</th>
                    <th className="py-2.5 px-3">Legs</th>
                    <th className="py-2.5 px-3">Entry Time</th>
                    <th className="py-2.5 px-3">Exit Time</th>
                    <th className="py-2.5 px-3">Exit Reason</th>
                    <th className="py-2.5 px-3">P&amp;L After Slippage</th>
                    <th className="py-2.5 px-3">Cumulative</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-800">
                  {results.trades
                    .slice((page - 1) * pageSize, page * pageSize)
                    .map((tr: any) => (
                      <tr key={tr.trade_id} className="hover:bg-slate-800/40">
                        <td className="py-3 px-3 font-mono text-slate-400">#{tr.trade_id}</td>
                        <td className="py-3 px-3 font-semibold text-indigo-300">
                          {tr.case_name || `Case ${tr.case_id}`}
                        </td>
                        <td className="py-3 px-3 font-bold text-white">{tr.instrument}</td>
                        <td className="py-3 px-3">
                          <div className="flex flex-wrap gap-1">
                            {tr.legs?.map((leg: any, lIdx: number) => (
                              <span
                                key={lIdx}
                                className={`px-1.5 py-0.5 rounded text-[10px] font-semibold border ${
                                  leg.action === 'Buy'
                                    ? 'bg-emerald-500/10 text-emerald-300 border-emerald-500/20'
                                    : 'bg-rose-500/10 text-rose-300 border-rose-500/20'
                                }`}
                              >
                                <span className="block">
                                  {leg.action} {leg.trading_symbol || `${leg.strike} ${leg.option_type}`}
                                </span>
                                {leg.entry_premium != null && leg.exit_premium != null && (
                                  <span className="block font-normal opacity-80">
                                    ₹{leg.entry_premium} → ₹{leg.exit_premium}
                                  </span>
                                )}
                                <span className="mt-1 block max-w-56 whitespace-normal font-normal text-slate-400">
                                  Exit: {resolveLegExitTime(leg)
                                    ? formatDateIST(resolveLegExitTime(leg))
                                    : 'Not recorded'}
                                </span>
                                <span className="block max-w-56 whitespace-normal font-normal text-slate-400">
                                  Why: {String(resolveLegExitReason(leg) || 'Not recorded')}
                                </span>
                              </span>
                            ))}
                          </div>
                        </td>
                        <td className="py-3 px-3 text-slate-300">{tr.entry_time}</td>
                        <td className="py-3 px-3 text-slate-300">{tr.exit_time}</td>
                        <td className="py-3 px-3 text-slate-400 text-[11px]">{tr.exit_reason}</td>
                        <td className={`py-3 px-3 font-bold ${tr.profit >= 0 ? 'text-emerald-400' : 'text-rose-400'}`}>
                          {tr.profit >= 0 ? '+' : ''}₹{tr.profit.toLocaleString('en-IN')}
                          <span className="block text-[10px] font-normal text-slate-500">
                            Gross ₹{Number(tr.gross_profit ?? tr.profit).toLocaleString('en-IN')} · Slip ₹{Number(tr.slippage_cost ?? 0).toLocaleString('en-IN')}{tr.transaction_costs ? ` · Charges ₹${Number(tr.transaction_costs).toLocaleString('en-IN')}` : ''}
                          </span>
                        </td>
                        <td className={`py-3 px-3 font-bold ${tr.cumulative_profit >= 0 ? 'text-emerald-400' : 'text-rose-400'}`}>
                          ₹{tr.cumulative_profit.toLocaleString('en-IN')}
                        </td>
                      </tr>
                    ))}
                </tbody>
              </table>
            </div>

            {/* Pagination Controls */}
            <div className="flex items-center justify-between border-t border-slate-800 pt-3 text-xs text-slate-400">
              <div>
                Page {page} of {Math.ceil(results.trades.length / pageSize) || 1}
              </div>
              <div className="flex items-center gap-2">
                <button
                  disabled={page <= 1}
                  onClick={() => setPage((p) => Math.max(1, p - 1))}
                  className="px-2.5 py-1 bg-slate-800 hover:bg-slate-700 disabled:opacity-40 text-white rounded transition flex items-center gap-1"
                >
                  <ChevronLeft size={14} /> Prev
                </button>
                <button
                  disabled={page * pageSize >= results.trades.length}
                  onClick={() => setPage((p) => p + 1)}
                  className="px-2.5 py-1 bg-slate-800 hover:bg-slate-700 disabled:opacity-40 text-white rounded transition flex items-center gap-1"
                >
                  Next <ChevronRight size={14} />
                </button>
              </div>
            </div>
          </div>
        </div>
      )}
    </div>
  )
}
