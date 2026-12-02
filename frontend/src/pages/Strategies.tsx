import { Fragment, useCallback, useEffect, useRef, useState } from 'react'
import { createChart, ColorType, IChartApi, ISeriesApi, SeriesMarker, Time, UTCTimestamp } from 'lightweight-charts'
import {
  Activity,
  Archive,
  ArchiveRestore,
  AlertTriangle,
  ArrowDownRight,
  ArrowUpRight,
  ChevronDown,
  ChevronUp,
  Download,
  Pause,
  Play,
  RefreshCw,
  Save,
  Settings,
  ShieldCheck,
  Sliders,
  Square,
  X,
} from 'lucide-react'
import { subscribeInstrument, subscribeMarket, subscribeStrategy } from '../services/marketSocket'
import {
  getCachedJson,
  getPaperConfiguration,
  quotePaperStrategyMargin,
  updatePaperConfiguration,
} from '../services/api'
import IndicatorPanels, { IndicatorChartSeries } from '../components/IndicatorPanels'
import IndicatorSettingsToolbar from '../components/IndicatorSettingsToolbar'
import ChartTimeScaleSync from '../components/ChartTimeScaleSync'
import { formatMarketPrice } from '../utils/marketPrice'
import {
  downloadStrategyReport,
  formatDateIST,
  resolveLegExitReason,
  resolveLegExitTime,
} from '../utils/strategyReport'
import { groupChildOrders, groupPaperTradeRows, updateOpenOrderLegMarks } from '../utils/liveOrderDetails'
import {
  INDICATOR_TYPES,
  IndicatorSetting,
  alignIndicatorPointsToCandles,
  indicatorSeriesNames,
} from '../indicators'
import useChartIndicators from '../hooks/useChartIndicators'
import useIndicatorSettings from '../hooks/useIndicatorSettings'

interface StrategyItem {
  id: number
  name: string
  description: string
  strategy_type: string
  source: string
  mode: 'paper' | 'live'
  manual_controls_supported?: boolean
  status: string
  archived: boolean
  capital: number
  instrument: string
  timeframe: string
  price: number | null
  price_source: string | null
  pnl: number | null
  realized_pnl: number
  unrealized_pnl: number | null
  trades: number
  win_rate: number
  position: string
  quantity: number
  entry_price: number
  legs?: Array<Record<string, any>>
  last_signal: string | null
  last_signal_time: string | null
  last_error: string | null
}

interface CandlePoint {
  time: number
  open: number
  high: number
  low: number
  close: number
  volume: number
}

interface StrategyDetail extends Omit<StrategyItem, 'pnl' | 'position' | 'trades'> {
  symbol: string
  quote_timestamp: string | null
  feed: { connected: boolean; last_error: string | null; last_tick_at: string | null }
  pnl: { realized: number; unrealized: number | null; total: number | null }
  stats: { trades: number; wins: number; win_rate: number; max_drawdown: number; max_profit: number }
  position: {
    side: string
    quantity: number
    entry_price: number
    current_price: number
    stop_loss: number | null
    take_profit: number | null
    unrealized_pnl: number | null
    premium_entry_price?: number | null
    premium_current_price?: number | null
    pricing_source?: string | null
    pricing_status?: string | null
    manual_controls?: Record<string, any> | null
    legs?: Array<Record<string, any>>
    partial_exits?: Array<Record<string, any>>
    case_risk?: Record<string, any> | null
  }
  candles: CandlePoint[]
  markers: Array<{
    time: number
    position: 'aboveBar' | 'belowBar' | 'inBar'
    color: string
    shape: 'arrowUp' | 'arrowDown' | 'circle' | 'square'
    text: string
  }>
  trades: Array<Record<string, any>>
  broker_trades: Array<Record<string, any>>
  orders: Array<Record<string, any>>
  signals: Array<Record<string, any>>
  pending_entry?: {
    case_name: string | null
    entry_time: string | null
    message: string
  } | null
  open_positions: Array<Record<string, any>>
  history_revision: number
}

interface PaperConfigurationResponse {
  configuration: Record<string, unknown>
  source: string
  mode: string
  editable: boolean
  edit_blocker: string | null
}

interface PaperMarginResponse {
  status: string
  reason?: string
  required_margin?: number
  final_margin?: number
  provenance?: { retrieved_at?: string }
}

const API = '/api/strategies'
const money = (value: number | null | undefined) => value == null
  ? '—'
  : `₹${Number(value).toLocaleString('en-IN', { maximumFractionDigits: 2 })}`
const timeText = (value: string | null | undefined) => {
  if (!value) return '—'
  const date = new Date(value)
  return Number.isNaN(date.getTime())
    ? value
    : date.toLocaleString('en-IN', { timeZone: 'Asia/Kolkata' })
}
const apiErrorMessage = (reason: unknown, fallback: string) => {
  if (reason && typeof reason === 'object' && 'response' in reason) {
    const response = (reason as { response?: { data?: { detail?: unknown } } }).response
    const detail = response?.data?.detail
    if (typeof detail === 'string') return detail
    if (detail != null) return JSON.stringify(detail)
  }
  return reason instanceof Error ? reason.message || fallback : fallback
}

const applyOptionTickToLegs = (
  legs: Array<Record<string, any>>,
  instrumentKey: string,
  price: number,
  source: string | undefined,
  quoteTimestamp: string | null | undefined,
  realizedPnl: number,
) => {
  const liveLegs = legs.map(leg => (
    leg.instrument_key === instrumentKey
      ? {
        ...leg,
        current_premium: price,
        current_premium_provenance: source || 'Upstox Market Data Feed V3',
        current_quote_timestamp: quoteTimestamp ?? null,
      }
      : leg
  ))
  const totalQty = liveLegs.reduce((sum, leg) => sum + Number(leg.qty || 0), 0)
  const allMarked = liveLegs.length > 0 && liveLegs.every(leg => leg.current_premium != null && Number.isFinite(Number(leg.current_premium)))
  if (!allMarked || totalQty <= 0) {
    return { liveLegs, changed: false, unrealized: null as number | null, total: null as number | null, premiumCurrent: undefined as number | undefined }
  }
  const signedCurrent = liveLegs.reduce((sum, leg) => {
    const dir = String(leg.action || 'BUY').toUpperCase() === 'BUY' ? 1 : -1
    return sum + Number(leg.current_premium) * Number(leg.qty || 0) * dir
  }, 0)
  const premiumCurrent = Math.round((signedCurrent / totalQty) * 10000) / 10000
  const unrealizedRaw = liveLegs.reduce((sum, leg) => {
    const dir = String(leg.action || 'BUY').toUpperCase() === 'BUY' ? 1 : -1
    const entry = Number(leg.entry_fill_price ?? leg.entry_market_price ?? leg.entry_premium ?? 0)
    if (!entry) return sum
    return sum + (Number(leg.current_premium) - entry) * Number(leg.qty || 0) * dir
  }, 0)
  const unrealized = Math.round(unrealizedRaw * 100) / 100
  const total = Math.round((Number(realizedPnl || 0) + unrealized) * 100) / 100
  return { liveLegs, changed: true, unrealized, total, premiumCurrent }
}

export default function Strategies() {
  const [strategies, setStrategies] = useState<StrategyItem[]>([])
  const [selectedId, setSelectedId] = useState<number | null>(null)
  const [detail, setDetail] = useState<StrategyDetail | null>(null)
  const [loading, setLoading] = useState(false)
  const [showArchived, setShowArchived] = useState(false)
  const [error, setError] = useState('')
  const [controlId, setControlId] = useState<number | null>(null)
  const [manualActionBusy, setManualActionBusy] = useState(false)
  const [manualActionStatus, setManualActionStatus] = useState('')
  const [manualExitQuantity, setManualExitQuantity] = useState('')
  const [manualTargetPnl, setManualTargetPnl] = useState('')
  const [manualStopPnl, setManualStopPnl] = useState('')
  const [paperConfigOpen, setPaperConfigOpen] = useState(false)
  const [paperConfigLoading, setPaperConfigLoading] = useState(false)
  const [paperConfigSaving, setPaperConfigSaving] = useState(false)
  const [paperConfigText, setPaperConfigText] = useState('')
  const [paperConfigState, setPaperConfigState] = useState<PaperConfigurationResponse | null>(null)
  const [paperConfigError, setPaperConfigError] = useState('')
  const [paperConfigSaved, setPaperConfigSaved] = useState('')
  const [marginLoading, setMarginLoading] = useState(false)
  const [marginQuote, setMarginQuote] = useState<PaperMarginResponse | null>(null)
  const [selectedOrderId, setSelectedOrderId] = useState<number | null>(null)
  const [selectedOrderLegId, setSelectedOrderLegId] = useState<string | null>(null)
  const [legRiskDraft, setLegRiskDraft] = useState<{
    sl_type: 'pct' | 'pts'
    sl_value: string
    tp_type: 'pct' | 'pts'
    tp_value: string
    stop_loss_price: string
    target_price: string
    exit_lots: string
  } | null>(null)
  const [caseRiskEditOpen, setCaseRiskEditOpen] = useState(false)
  const [caseRiskDraft, setCaseRiskDraft] = useState<{
    sl_type: 'pct' | 'pts'
    sl_value: string
    tp_type: 'pct' | 'pts'
    tp_value: string
    trailing_sl_enabled: boolean
    trail_when_pct: string
    trail_by_pct: string
  } | null>(null)
  const [selectedTradeId, setSelectedTradeId] = useState<string | number | null>(null)
  const [section, setSection] = useState<'trades' | 'orders' | 'signals'>('trades')
  const { settings: indicatorSettings, updateSettings: updateIndicatorSettings } = useIndicatorSettings()
  const {
    result: chartIndicators,
    error: indicatorCalculationError,
  } = useChartIndicators(detail?.candles, indicatorSettings, 0)
  const allStrategySymbolsKey = [...new Set(
    strategies.map(strategy => String(strategy.instrument || '').trim().toUpperCase()).filter(Boolean),
  )].sort().join('|')
  const strategyIdsKey = strategies.map(strategy => strategy.id).sort((a, b) => a - b).join('|')
  const optionInstrumentKeys = JSON.stringify([...new Set([
    ...strategies.flatMap(strategy => (strategy.legs || [])
      .map(leg => String(leg.instrument_key || ''))
      .filter(key => key.startsWith('NSE_FO|') || key.startsWith('BSE_FO|'))),
    ...(detail?.position?.legs || [])
      .map(leg => String(leg.instrument_key || ''))
      .filter(key => key.startsWith('NSE_FO|') || key.startsWith('BSE_FO|')),
  ])].sort())
  const chartElement = useRef<HTMLDivElement>(null)
  const chartRef = useRef<IChartApi | null>(null)
  const candleSeries = useRef<ISeriesApi<'Candlestick'> | null>(null)
  const indicatorSeries = useRef<Map<string, ISeriesApi<'Line'>>>(new Map())
  const [timeScaleSync] = useState(() => new ChartTimeScaleSync())
  const liveCandleTime = useRef<number | null>(null)
  const liveCandleOpen = useRef<number | null>(null)
  const liveCandleHigh = useRef<number | null>(null)
  const liveCandleLow = useRef<number | null>(null)
  const loadedCandleTime = useRef<number | null>(null)
  const selectedRef = useRef<number | null>(selectedId)
  const detailRef = useRef<StrategyDetail | null>(detail)
  const requestedHistoryRevision = useRef<number | null>(null)
  const strategiesRequestRef = useRef<AbortController | null>(null)
  const detailRequestRef = useRef<AbortController | null>(null)

  useEffect(() => { selectedRef.current = selectedId }, [selectedId])
  useEffect(() => { detailRef.current = detail }, [detail])
  useEffect(() => { requestedHistoryRevision.current = detail?.history_revision ?? null }, [selectedId, detail?.history_revision])
  useEffect(() => {
    setPaperConfigOpen(false)
    setPaperConfigState(null)
    setPaperConfigError('')
    setPaperConfigSaved('')
    setMarginQuote(null)
  }, [selectedId])

  const fetchStrategies = useCallback(async (showLoading = false, includeArchived = false) => {
    strategiesRequestRef.current?.abort()
    const controller = new AbortController()
    strategiesRequestRef.current = controller
    if (showLoading) setLoading(true)
    try {
      const data = await getCachedJson<unknown>(
        includeArchived ? `${API}?include_archived=true` : API,
        {
          signal: controller.signal,
          ttlMs: 2000,
        },
      )
      if (controller.signal.aborted) return
      const rows = Array.isArray(data) ? data as StrategyItem[] : []
      setStrategies(rows)
      setSelectedId(current => current && rows.some(row => row.id === current) ? current : (rows[0]?.id ?? null))
      setError('')
    } catch (reason) {
      if (reason instanceof Error && reason.name !== 'AbortError') {
        setError(reason.message || 'Could not load deployed strategies.')
      }
    } finally {
      if (strategiesRequestRef.current === controller) {
        strategiesRequestRef.current = null
        setLoading(false)
      }
    }
  }, [])

  const fetchDetail = useCallback(async (id: number) => {
    detailRequestRef.current?.abort()
    const controller = new AbortController()
    detailRequestRef.current = controller
    try {
      const data = await getCachedJson<StrategyDetail>(`${API}/${id}`, {
        signal: controller.signal,
      })
      if (controller.signal.aborted) return
      setDetail(data as StrategyDetail)
      setError('')
    } catch (reason) {
      if (reason instanceof Error && reason.name !== 'AbortError') setError(reason.message)
    } finally {
      if (detailRequestRef.current === controller) detailRequestRef.current = null
    }
  }, [])

  useEffect(() => {
    void fetchStrategies(true, showArchived)
    return () => strategiesRequestRef.current?.abort()
  }, [fetchStrategies, showArchived])

  useEffect(() => {
    setSelectedOrderId(null)
    setManualActionStatus('')
    setSelectedOrderLegId(null)
    setLegRiskDraft(null)
    setCaseRiskEditOpen(false)
    setCaseRiskDraft(null)
    setSelectedTradeId(null)
    if (selectedId === null) {
      setDetail(null)
      return
    }
    setDetail(null)
    void fetchDetail(selectedId)
    return () => detailRequestRef.current?.abort()
  }, [selectedId, fetchDetail, fetchStrategies])

  useEffect(() => {
    setManualActionStatus('')
  }, [selectedOrderId])

  useEffect(() => {
    const unsubscribe = strategies.map(strategy => subscribeStrategy(strategy.id, message => {
      if (message.type !== 'strategy_update') return
      setStrategies(current => current.map(item => item.id === message.strategy_id ? {
        ...item,
        status: message.status ?? item.status,
        price: message.price ?? item.price,
        price_source: message.price ? 'Upstox WebSocket' : item.price_source,
        pnl: message.pnl?.total === null ? null : Number(message.pnl?.total ?? item.pnl),
        realized_pnl: Number(message.pnl?.realized ?? item.realized_pnl),
        unrealized_pnl: message.pnl?.unrealized === null
          ? null
          : Number(message.pnl?.unrealized ?? item.unrealized_pnl),
        position: message.position?.side ?? item.position,
        quantity: Number(message.position?.quantity ?? item.quantity),
        legs: Array.isArray(message.position?.legs) ? message.position.legs : item.legs,
        trades: Number(message.trades ?? item.trades),
        win_rate: Number(message.win_rate ?? item.win_rate),
        last_error: message.last_error ?? null,
      } : item))
      if (message.strategy_id !== selectedRef.current) return
      const historyRevision = Number(message.history_revision)
      if (Number.isFinite(historyRevision)
        && historyRevision !== detailRef.current?.history_revision
        && requestedHistoryRevision.current !== historyRevision) {
        requestedHistoryRevision.current = historyRevision
        void fetchDetail(message.strategy_id)
      }
      if (message.live_candle) {
        const candle = message.live_candle
        liveCandleTime.current = Number(candle.time)
        liveCandleOpen.current = Number(candle.open)
        liveCandleHigh.current = Number(candle.high)
        liveCandleLow.current = Number(candle.low)
        candleSeries.current?.update({
          time: Number(candle.time) as UTCTimestamp,
          open: Number(candle.open),
          high: Number(candle.high),
          low: Number(candle.low),
          close: Number(candle.close),
        })
      }
      const snapshotCandles = Array.isArray(message.candles)
        ? message.candles as CandlePoint[]
        : null
      const livePositionLegs = Array.isArray(message.position?.legs)
        ? message.position.legs as Array<Record<string, any>>
        : null
      setDetail(current => {
        if (!current) return current
        const latestSnapshotTime = snapshotCandles?.[snapshotCandles.length - 1]?.time
        const latestDetailTime = current.candles[current.candles.length - 1]?.time
        const hasNewCompletedCandles = snapshotCandles?.length
          && latestSnapshotTime !== latestDetailTime
        return {
          ...current,
          ...(hasNewCompletedCandles ? {
            candles: snapshotCandles,
            markers: Array.isArray(message.markers) ? message.markers : current.markers,
          } : {}),
          status: message.status ?? current.status,
          mode: message.mode ?? current.mode,
          price: message.price ?? current.price,
          quote_timestamp: message.quote_timestamp ?? current.quote_timestamp,
          pnl: message.pnl ?? current.pnl,
          position: { ...current.position, ...(message.position || {}) },
          orders: livePositionLegs
            ? current.orders.map(order => updateOpenOrderLegMarks(order, livePositionLegs))
            : current.orders,
          last_error: message.last_error ?? null,
          history_revision: Number.isFinite(historyRevision) ? historyRevision : current.history_revision,
        }
      })
    }))
    return () => unsubscribe.forEach(stop => stop())
  }, [strategyIdsKey, fetchDetail])

  useEffect(() => {
    const instrumentKeys = JSON.parse(optionInstrumentKeys) as string[]
    const unsubscribe = instrumentKeys.map(instrumentKey => subscribeInstrument(
      instrumentKey,
      message => {
        if (message.type !== 'market_tick' || message.instrument_key !== instrumentKey) return
        const price = Number(message.price)
        if (!Number.isFinite(price) || price <= 0) return
        setStrategies(prev => prev.map(item => {
          const itemLegs = item.legs || []
          if (!itemLegs.some(leg => leg.instrument_key === instrumentKey)) return item
          const updated = applyOptionTickToLegs(
            itemLegs,
            instrumentKey,
            price,
            message.source,
            message.quote_timestamp,
            item.realized_pnl,
          )
          return {
            ...item,
            legs: updated.liveLegs,
            unrealized_pnl: updated.changed ? updated.unrealized : item.unrealized_pnl,
            pnl: updated.changed ? updated.total : item.pnl,
          }
        }))
        setDetail(current => {
          if (!current) return current
          const currentLegs = current.position.legs || []
          if (!currentLegs.some(leg => leg.instrument_key === instrumentKey)) return current
          const updated = applyOptionTickToLegs(
            currentLegs,
            instrumentKey,
            price,
            message.source,
            message.quote_timestamp,
            current.pnl.realized,
          )
          return {
            ...current,
            pnl: {
              ...current.pnl,
              unrealized: updated.changed ? updated.unrealized : current.pnl.unrealized,
              total: updated.changed ? updated.total : current.pnl.total,
            },
            position: {
              ...current.position,
              legs: updated.liveLegs,
              unrealized_pnl: updated.changed ? updated.unrealized : current.position.unrealized_pnl,
              premium_current_price: updated.changed ? updated.premiumCurrent : current.position.premium_current_price,
            },
            orders: current.orders.map(order => updateOpenOrderLegMarks(order, updated.liveLegs)),
          }
        })
      },
    ))
    return () => unsubscribe.forEach(stop => stop())
  }, [optionInstrumentKeys])

  useEffect(() => {
    const symbols = allStrategySymbolsKey.split('|').filter(Boolean)
    if (!symbols.length) return
    const unsubscribe = symbols.map(symbol => subscribeMarket(symbol, message => {
      if (message.type !== 'market_tick') return
      const price = Number(message.price)
      if (!Number.isFinite(price) || price <= 0) return
      setStrategies(prev => prev.map(item => (
        String(item.instrument || '').trim().toUpperCase() === symbol
          ? { ...item, price, price_source: message.source || item.price_source }
          : item
      )))
      if (String(detailRef.current?.symbol || '').trim().toUpperCase() !== symbol) return
      setDetail(current => current && String(current.symbol || '').trim().toUpperCase() === symbol ? {
        ...current,
        price,
        quote_timestamp: message.quote_timestamp,
        position: { ...current.position, current_price: price },
      } : current)
      const timeframeSeconds = ({ '1m': 60, '3m': 180, '5m': 300, '10m': 600, '15m': 900, '30m': 1800, '1h': 3600, '1d': 86400 } as Record<string, number>)[detailRef.current?.timeframe || '5m'] || 300
      const receivedAt = Date.parse(message.quote_timestamp || '')
      const now = Math.floor((Number.isFinite(receivedAt) ? receivedAt : Date.now()) / 1000)
      const bucket = Math.floor(now / timeframeSeconds) * timeframeSeconds
      const candles = detailRef.current?.candles || []
      const previousClose = candles.length ? candles[candles.length - 1].close : price
      if (liveCandleTime.current !== bucket) {
        liveCandleTime.current = bucket
        liveCandleOpen.current = previousClose
        liveCandleHigh.current = Math.max(previousClose, price)
        liveCandleLow.current = Math.min(previousClose, price)
      } else {
        liveCandleHigh.current = Math.max(liveCandleHigh.current ?? price, price)
        liveCandleLow.current = Math.min(liveCandleLow.current ?? price, price)
      }
      candleSeries.current?.update({
        time: bucket as UTCTimestamp,
        open: liveCandleOpen.current ?? price,
        high: liveCandleHigh.current ?? price,
        low: liveCandleLow.current ?? price,
        close: price,
      })
    }))
    return () => unsubscribe.forEach(stop => stop())
  }, [allStrategySymbolsKey])

  useEffect(() => {
    if (!chartElement.current || !detail) return
    indicatorSeries.current.clear()
    chartRef.current?.remove()
    const chart = createChart(chartElement.current, {
      width: chartElement.current.clientWidth,
      height: 360,
      layout: { background: { type: ColorType.Solid, color: '#090e1a' }, textColor: '#94a3b8' },
      grid: { vertLines: { color: '#161f38' }, horzLines: { color: '#161f38' } },
      timeScale: { timeVisible: true, secondsVisible: false, borderColor: '#1e293b' },
      localization: {
        timeFormatter: (time: Time) => new Date(Number(time) * 1000).toLocaleString('en-IN', {
          timeZone: 'Asia/Kolkata',
          day: '2-digit',
          month: 'short',
          hour: '2-digit',
          minute: '2-digit',
          hour12: false,
        }),
      },
      rightPriceScale: { borderColor: '#1e293b' },
    })
    const series = chart.addCandlestickSeries({
      upColor: '#10b981', downColor: '#ef4444',
      borderUpColor: '#10b981', borderDownColor: '#ef4444',
      wickUpColor: '#10b981', wickDownColor: '#ef4444',
    })
    candleSeries.current = series
    chartRef.current = chart
    const unregisterSync = timeScaleSync.register(chart, series)
    liveCandleTime.current = null
    liveCandleOpen.current = null
    liveCandleHigh.current = null
    liveCandleLow.current = null
    loadedCandleTime.current = null
    const observer = new ResizeObserver(entries => {
      const width = entries[0]?.contentRect.width
      if (width) chart.applyOptions({ width })
    })
    observer.observe(chartElement.current)
    return () => {
      observer.disconnect()
      unregisterSync()
      indicatorSeries.current.clear()
      chart.remove()
      chartRef.current = null
      candleSeries.current = null
    }
  }, [selectedId, Boolean(detail)])

  useEffect(() => {
    const chart = chartRef.current
    for (const series of indicatorSeries.current.values()) {
      chart?.removeSeries(series)
    }
    indicatorSeries.current.clear()
    if (!chart || !detail?.candles.length || !chartIndicators) return

    const overlayNames = new Set(
      indicatorSettings
        .filter((setting) => setting.enabled
          && INDICATOR_TYPES.find((type) => type.type === setting.type)?.overlay)
        .flatMap(indicatorSeriesNames)
    )
    const candleTimes = detail.candles.map((candle) => candle.time)
    for (const item of chartIndicators.indicator_series) {
      if (!overlayNames.has(item.name)) continue
      const setting = chartIndicators.indicator_config.find((configured: IndicatorSetting) =>
        indicatorSeriesNames(configured).includes(item.name)
      )
      const line = chart.addLineSeries({
        color: item.name.includes('POC')
          ? '#facc15'
          : item.name.includes('VAH')
            ? '#22c55e'
            : item.name.includes('VAL')
              ? '#ef4444'
              : item.name.includes('Upper Band')
                ? '#fbbf24'
                : item.name.includes('Lower Band')
                  ? '#f59e0b'
                  : item.color,
        lineWidth: 2,
        title: item.name,
        priceLineVisible: false,
      })
      const points = setting
        ? alignIndicatorPointsToCandles(item.points, candleTimes, setting, item.name)
        : item.points
      line.setData(points.map((point) => ({
        time: point.time as UTCTimestamp,
        value: point.value,
      })))
      indicatorSeries.current.set(item.name, line)
    }
  }, [detail?.candles, indicatorSettings, chartIndicators])

  useEffect(() => {
    if (!detail || !candleSeries.current || !chartRef.current) return
    if (detail.candles.length) {
      const latestCandleTime = detail.candles[detail.candles.length - 1].time
      if (latestCandleTime !== loadedCandleTime.current) {
        candleSeries.current.setData(detail.candles.map(candle => ({
          time: candle.time as UTCTimestamp,
          open: candle.open,
          high: candle.high,
          low: candle.low,
          close: candle.close,
        })))
        loadedCandleTime.current = latestCandleTime
        chartRef.current.timeScale().fitContent()
      }
      const markers: SeriesMarker<UTCTimestamp>[] = detail.markers
        .filter(marker => detail.candles.some(candle => candle.time === marker.time))
        .map(marker => ({ ...marker, time: marker.time as UTCTimestamp }))
        .sort((a, b) => Number(a.time) - Number(b.time))
      candleSeries.current.setMarkers(markers)
    }
  }, [detail?.candles, detail?.markers])

  const control = async (item: StrategyItem, action: 'start' | 'pause' | 'stop') => {
    if (action === 'start' && item.mode === 'live' && !window.confirm('Resume live execution? This can place real Upstox orders.')) return
    if (action === 'stop' && item.position !== 'FLAT' && !window.confirm('Stop new entries? Existing positions and order history will be retained.')) return
    setControlId(item.id)
    try {
      const response = await fetch(`${API}/${item.id}/${action}`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: action === 'start' && item.mode === 'live' ? JSON.stringify({ confirm_live: true }) : undefined,
      })
      const result = await response.json()
      if (!response.ok) throw new Error(result.detail || `Could not ${action} strategy (${response.status}).`)
      await fetchStrategies(false, showArchived)
      await fetchDetail(item.id)
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : `Could not ${action} strategy.`)
    } finally {
      setControlId(null)
    }
  }

  const submitManualAction = async (
    payload: Record<string, unknown>,
    confirmation: string,
  ) => {
    if (!detail || !current) return
    if (current.mode === 'live' && !window.confirm(confirmation)) return
    setManualActionBusy(true)
    setManualActionStatus('')
    setError('')
    try {
      const response = await fetch(`${API}/${current.id}/position/manual`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          ...payload,
          ...(current.mode === 'live' ? { confirm_live: true } : {}),
        }),
      })
      const result = await response.json()
      if (!response.ok) {
        throw new Error(result.detail || `Manual action failed (${response.status}).`)
      }
      setManualActionStatus(result.message || 'Manual control updated.')
      await fetchDetail(current.id)
      await fetchStrategies(false, showArchived)
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Manual action failed.')
    } finally {
      setManualActionBusy(false)
    }
  }

  const clearManualProtection = () => {
    void submitManualAction(
      { action: 'clear_protection', scope: 'position' },
      'Clear this trade’s manual protection controls? This does not cancel an already submitted live broker order.',
    )
  }

  const openPaperConfiguration = async () => {
    if (!current) return
    setPaperConfigOpen(true)
    setPaperConfigLoading(true)
    setPaperConfigError('')
    setPaperConfigSaved('')
    try {
      const { data } = await getPaperConfiguration(current.id)
      const config = data as PaperConfigurationResponse
      setPaperConfigState(config)
      setPaperConfigText(JSON.stringify(config.configuration, null, 2))
    } catch (reason) {
      setPaperConfigError(apiErrorMessage(reason, 'Could not load this strategy configuration.'))
    } finally {
      setPaperConfigLoading(false)
    }
  }

  const savePaperConfiguration = async () => {
    if (!current || !paperConfigState?.editable) return
    let configuration: unknown
    try {
      configuration = JSON.parse(paperConfigText)
    } catch {
      setPaperConfigError('Configuration is not valid JSON.')
      return
    }
    if (!configuration || typeof configuration !== 'object' || Array.isArray(configuration)) {
      setPaperConfigError('Configuration must be a JSON object.')
      return
    }
    setPaperConfigSaving(true)
    setPaperConfigError('')
    setPaperConfigSaved('')
    try {
      const { data } = await updatePaperConfiguration(
        current.id,
        configuration as Record<string, unknown>,
      )
      const saved = data as PaperConfigurationResponse
      setPaperConfigState(saved)
      setPaperConfigText(JSON.stringify(saved.configuration, null, 2))
      setPaperConfigSaved('Configuration saved. Resume the paused strategy to apply it.')
      await fetchDetail(current.id)
      await fetchStrategies(false, showArchived)
    } catch (reason) {
      setPaperConfigError(apiErrorMessage(reason, 'Could not save this strategy configuration.'))
    } finally {
      setPaperConfigSaving(false)
    }
  }

  const fetchMarginQuote = useCallback(async (strategyId?: number) => {
    const id = strategyId ?? selectedId
    if (!id) return
    setMarginLoading(true)
    try {
      const { data } = await quotePaperStrategyMargin(id)
      setMarginQuote(data as PaperMarginResponse)
    } catch (reason) {
      setMarginQuote({
        status: 'unavailable',
        reason: apiErrorMessage(reason, 'Could not retrieve current Upstox margin.'),
      })
    } finally {
      setMarginLoading(false)
    }
  }, [selectedId])

  useEffect(() => {
    if (detail?.position && detail.position.side !== 'FLAT' && detail.mode === 'paper' && selectedId) {
      void fetchMarginQuote(selectedId)
    }
  }, [detail?.id, detail?.position?.side, selectedId, fetchMarginQuote])

  useEffect(() => {
    if (detail?.position?.case_risk) {
      const cr = detail.position.case_risk
      setCaseRiskDraft({
        sl_type: cr.sl_type === 'pts' ? 'pts' : 'pct',
        sl_value: String(cr.sl_type === 'pts' ? (cr.sl_pts ?? '') : (cr.sl_pct ?? '')),
        tp_type: cr.tp_type === 'pts' ? 'pts' : 'pct',
        tp_value: String(cr.tp_type === 'pts' ? (cr.tp_pts ?? '') : (cr.tp_pct ?? '')),
        trailing_sl_enabled: Boolean(cr.trailing_sl?.enabled),
        trail_when_pct: String(cr.trailing_sl?.trail_when_pct ?? '10'),
        trail_by_pct: String(cr.trailing_sl?.trail_by_pct ?? '5'),
      })
    }
  }, [detail?.position?.case_risk])

  useEffect(() => {
    if (detail?.position && detail.position.side !== 'FLAT') {
      setSection('orders')
    }
  }, [detail?.id, detail?.position?.side])

  const setLegProtection = (leg: Record<string, any>) => {
    const target = window.prompt(`Target option premium for leg ${leg.leg_id ?? ''} (blank to omit):`)
    if (target === null) return
    const stop = window.prompt(`Stop option premium for leg ${leg.leg_id ?? ''} (blank to omit):`)
    if (stop === null || (!target.trim() && !stop.trim())) return
    const quantity = manualExitQuantity.trim() ? Number(manualExitQuantity) : undefined
    void submitManualAction(
      {
        action: 'set_protection',
        scope: 'leg',
        leg_id: leg.leg_id,
        ...(quantity
          ? {
            quantity: current?.source === 'algoverse'
              ? quantity * Number(leg.lot_size || 1)
              : quantity,
          }
          : {}),
        ...(target.trim() ? { target_price: Number(target) } : {}),
        ...(stop.trim() ? { stop_loss_price: Number(stop) } : {}),
      },
      `Set option-price protection for leg ${leg.leg_id ?? ''}? A trigger will submit a real market exit.`,
    )
  }

  const archive = async (item: StrategyItem, restore = false) => {
    if (!restore && !window.confirm(`Archive "${item.name}"? It will be stopped and hidden from the active list. Its orders and trade history will be preserved. You can restore it later.`)) return
    setControlId(item.id)
    try {
      const response = await fetch(`${API}/${item.id}/${restore ? 'restore' : 'archive'}`, { method: 'POST' })
      const result = await response.json()
      if (!response.ok) throw new Error(result.detail || `Could not ${restore ? 'restore' : 'archive'} strategy (${response.status}).`)
      await fetchStrategies(false, showArchived)
      if (showArchived) await fetchDetail(item.id)
      else if (!restore) setDetail(null)
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : `Could not ${restore ? 'restore' : 'archive'} strategy.`)
    } finally {
      setControlId(null)
    }
  }

  const current = strategies.find(strategy => strategy.id === selectedId)
  const downloadLiveReport = () => {
    if (!detail) return
    downloadStrategyReport({
      run_name: detail.name,
      status: detail.status,
      instrument: detail.symbol,
      timeframe: detail.timeframe,
      data_source: detail.price_source || 'Persisted strategy data',
      pricing_mode: detail.mode,
      net_profit: detail.pnl.total,
      total_trades: detail.stats.trades,
      winning_probability: detail.stats.win_rate,
      max_drawdown: detail.stats.max_drawdown,
      candles: detail.candles,
      trades: groupPaperTradeRows(detail.trades || []),
      requested_from_date: detail.candles[0]?.time,
      requested_to_date: detail.candles[detail.candles.length - 1]?.time,
      price_timestamp_convention: 'Times are rendered in Asia/Kolkata (IST).',
    })
  }
  const visibleOrders = groupChildOrders(detail?.orders || [])
  const visibleTrades = groupPaperTradeRows(detail?.trades || [])
  const historyRows = section === 'trades'
    ? [...visibleTrades, ...(detail?.broker_trades || [])]
    : section === 'orders' ? visibleOrders : detail?.signals || []
  const openOrder = detail?.orders.find(order => order.is_open_position)
  const activeOrderId = selectedOrderId ?? openOrder?.id ?? (detail?.orders[0]?.id ?? null)
  const selectedOrder = detail?.orders.find(order => order.id === activeOrderId)
  const selectedTrade = visibleTrades.find(trade => trade.id === selectedTradeId)
  const manualExitPending = Boolean(
    detail?.position.manual_controls?.exit_all
    || detail?.position.manual_controls?.pending_exit
    || detail?.position.legs?.some(leg => leg.manual_control?.exit_quantity != null),
  )

  return (
    <div className="space-y-5">
      <header className="flex flex-wrap items-center justify-between gap-4 rounded-xl border border-slate-800 bg-slate-900 p-5">
        <div>
          <h1 className="flex items-center gap-2 text-xl font-bold text-white">
            <Activity className="text-indigo-400" size={20} /> Live Strategy Control Center
          </h1>
          <p className="mt-1 text-xs text-slate-400">Deploy completed backtests from the Backtest tab. Paper mode never sends broker orders.</p>
        </div>
        <div className="flex items-center gap-2">
          <span className="flex items-center gap-1.5 rounded-lg border border-indigo-500/30 bg-indigo-500/10 px-3 py-2 text-xs font-semibold text-indigo-300">
            <ShieldCheck size={14} /> {strategies.filter(item => item.status === 'running').length} running / {strategies.length}
          </span>
          <button onClick={() => setShowArchived(value => !value)} className="inline-flex items-center gap-2 rounded-lg border border-slate-700 bg-slate-800 px-3 py-2 text-xs text-slate-300 hover:bg-slate-700">
            {showArchived ? <ArchiveRestore size={13} /> : <Archive size={13} />}
            {showArchived ? 'Hide archived' : 'Show archived'}
          </button>
          <button onClick={() => void fetchStrategies(true, showArchived)} disabled={loading} className="inline-flex items-center gap-2 rounded-lg border border-slate-700 bg-slate-800 px-3 py-2 text-xs text-slate-300 hover:bg-slate-700 disabled:opacity-50">
            <RefreshCw size={13} className={loading ? 'animate-spin' : ''} /> Refresh
          </button>
        </div>
      </header>

      {error && <div role="alert" className="flex items-start gap-2 rounded-lg border border-rose-500/30 bg-rose-500/10 p-3 text-xs text-rose-200"><AlertTriangle size={15} className="mt-0.5 shrink-0" />{error}</div>}

      {paperConfigOpen && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 p-4">
          <section
            role="dialog"
            aria-modal="true"
            aria-labelledby="paper-config-title"
            className="flex max-h-[90vh] w-full max-w-3xl flex-col rounded-xl border border-slate-700 bg-slate-900 p-4 shadow-2xl"
          >
            <header className="flex items-start justify-between gap-3 border-b border-slate-800 pb-3">
              <div>
                <h2 id="paper-config-title" className="font-semibold text-white">Strategy configuration</h2>
                <p className="mt-1 text-[11px] text-slate-400">
                  JSON settings for this deployment. Updates are limited to paused, flat paper strategies.
                </p>
              </div>
              <button
                type="button"
                aria-label="Close configuration"
                onClick={() => setPaperConfigOpen(false)}
                className="rounded p-1 text-slate-400 hover:bg-slate-800 hover:text-white"
              >
                <X size={17} />
              </button>
            </header>
            {paperConfigLoading ? (
              <p className="py-8 text-center text-xs text-slate-400">Loading configuration…</p>
            ) : (
              <>
                {paperConfigState?.edit_blocker && (
                  <p className="mt-3 rounded border border-amber-500/30 bg-amber-500/10 p-2 text-xs text-amber-200">
                    {paperConfigState.edit_blocker}
                  </p>
                )}
                <textarea
                  aria-label="Strategy configuration JSON"
                  spellCheck={false}
                  readOnly={!paperConfigState?.editable}
                  value={paperConfigText}
                  onChange={event => setPaperConfigText(event.target.value)}
                  className="mt-3 min-h-[45vh] flex-1 resize-y rounded border border-slate-700 bg-slate-950 p-3 font-mono text-xs leading-5 text-slate-200 outline-none focus:border-indigo-500 read-only:text-slate-400"
                />
              </>
            )}
            {paperConfigError && <p role="alert" className="mt-2 text-xs text-rose-300">{paperConfigError}</p>}
            {paperConfigSaved && <p role="status" className="mt-2 text-xs text-emerald-300">{paperConfigSaved}</p>}
            <footer className="mt-3 flex justify-end gap-2">
              <button
                type="button"
                onClick={() => setPaperConfigOpen(false)}
                className="rounded border border-slate-700 px-3 py-2 text-xs text-slate-300 hover:bg-slate-800"
              >
                Close
              </button>
              {paperConfigState?.editable && (
                <button
                  type="button"
                  disabled={paperConfigSaving || paperConfigLoading}
                  onClick={() => void savePaperConfiguration()}
                  className="inline-flex items-center gap-1.5 rounded border border-indigo-500/40 bg-indigo-500/15 px-3 py-2 text-xs font-semibold text-indigo-200 disabled:opacity-50"
                >
                  <Save size={13} /> {paperConfigSaving ? 'Saving…' : 'Save configuration'}
                </button>
              )}
            </footer>
          </section>
        </div>
      )}

      {strategies.length === 0 && !loading ? (
        <div className="rounded-xl border border-dashed border-slate-700 bg-slate-900/60 p-10 text-center">
          <Activity className="mx-auto text-slate-500" size={28} />
          <h2 className="mt-3 font-semibold text-white">No strategies in this view</h2>
          <p className="mt-1 text-sm text-slate-400">Run a backtest, then use “Deploy strategy” to start a paper or supported live strategy.</p>
        </div>
      ) : (
        <>
          <div className="grid grid-cols-1 gap-4 md:grid-cols-2 xl:grid-cols-3">
            {strategies.map(item => {
              const active = item.status === 'running'
              const selected = item.id === selectedId
              return (
                <article key={item.id} onClick={() => setSelectedId(item.id)} className={`cursor-pointer space-y-4 rounded-xl border bg-slate-900 p-4 transition ${selected ? 'border-indigo-500/70 ring-1 ring-indigo-500/20' : 'border-slate-800 hover:border-slate-600'}`}>
                  <div className="flex items-start justify-between gap-2">
                    <div className="min-w-0">
                      <h2 className="truncate font-semibold text-white">{item.name}</h2>
                      <p className="mt-1 text-xs text-slate-400">{item.instrument} · {item.timeframe}</p>
                    </div>
                    <span className={`shrink-0 rounded px-2 py-1 text-[10px] font-bold uppercase ${item.mode === 'live' ? 'bg-rose-500/15 text-rose-300' : 'bg-cyan-500/15 text-cyan-300'}`}>{item.mode}</span>
                  </div>
                  <div className="grid grid-cols-3 gap-2 border-y border-slate-800 py-3 text-center">
                    <Metric label="Total P&L" value={money(item.pnl)} positive={item.pnl == null ? undefined : item.pnl >= 0} />
                    <Metric label="Realized" value={money(item.realized_pnl)} positive={item.realized_pnl >= 0} />
                    <Metric label="Unrealized" value={money(item.unrealized_pnl)} positive={item.unrealized_pnl == null ? undefined : item.unrealized_pnl >= 0} />
                  </div>
                  <div className="flex items-center justify-between text-xs">
                    <span className={`capitalize ${item.archived ? 'text-slate-400' : active ? 'text-emerald-300' : item.status === 'error' ? 'text-rose-300' : 'text-amber-300'}`}>{item.archived ? 'archived' : item.status}</span>
                    <span className="text-slate-400">{item.position === 'FLAT' ? 'Flat' : `${item.position} ${item.quantity}`} · {item.trades} closed trades</span>
                  </div>
                  <div className="flex gap-2">
                    {item.archived ? (
                      <button disabled={controlId === item.id} onClick={event => { event.stopPropagation(); void archive(item, true) }} className="inline-flex flex-1 items-center justify-center gap-1.5 rounded border border-indigo-500/30 bg-indigo-500/10 py-2 text-xs text-indigo-200 disabled:opacity-50"><ArchiveRestore size={13} /> Restore</button>
                    ) : (
                      <>
                        {active ? (
                          <button disabled={controlId === item.id} onClick={event => { event.stopPropagation(); void control(item, 'pause') }} className="inline-flex flex-1 items-center justify-center gap-1.5 rounded border border-amber-500/30 bg-amber-500/10 py-2 text-xs text-amber-200 disabled:opacity-50"><Pause size={13} /> Pause</button>
                        ) : (
                          <button disabled={controlId === item.id} onClick={event => { event.stopPropagation(); void control(item, 'start') }} className="inline-flex flex-1 items-center justify-center gap-1.5 rounded border border-emerald-500/30 bg-emerald-500/10 py-2 text-xs text-emerald-200 disabled:opacity-50"><Play size={13} /> Resume</button>
                        )}
                        <button disabled={controlId === item.id || item.status === 'stopped'} onClick={event => { event.stopPropagation(); void control(item, 'stop') }} className="inline-flex items-center justify-center gap-1.5 rounded border border-rose-500/30 bg-rose-500/10 px-3 py-2 text-xs text-rose-200 disabled:opacity-40"><Square size={12} /> Stop</button>
                        <button disabled={controlId === item.id || item.position !== 'FLAT'} title={item.position !== 'FLAT' ? 'Close the open position before archiving.' : 'Archive and hide this strategy'} onClick={event => { event.stopPropagation(); void archive(item) }} className="inline-flex items-center justify-center gap-1.5 rounded border border-slate-600 bg-slate-800 px-3 py-2 text-xs text-slate-200 disabled:opacity-40"><Archive size={12} /> Archive</button>
                      </>
                    )}
                  </div>
                </article>
              )
            })}
          </div>

          {detail && current && (
            <section className="space-y-4 rounded-xl border border-slate-800 bg-slate-900 p-4 md:p-5">
              <div className="flex flex-wrap items-start justify-between gap-3">
                <div>
                  <h2 className="text-lg font-bold text-white">{detail.name}</h2>
                  <p className="mt-1 text-xs text-slate-400">{detail.description} · {detail.symbol} · {detail.timeframe}</p>
                  <p className="mt-1 text-[11px] text-slate-500">Last quote: {timeText(detail.quote_timestamp)} · {detail.price_source || 'Waiting for quote'} · Feed {detail.feed?.connected ? 'connected' : 'disconnected'}</p>
                </div>
                <div className="text-right">
                  <button
                    type="button"
                    onClick={() => void openPaperConfiguration()}
                    className="mb-2 mr-2 inline-flex items-center gap-2 rounded-lg border border-slate-700 bg-slate-800 px-3 py-2 text-xs text-slate-200 transition hover:bg-slate-700"
                    title="View or edit paper strategy configuration"
                  >
                    <Settings size={14} /> Settings
                  </button>
                  <button
                    type="button"
                    onClick={downloadLiveReport}
                    className="mb-2 inline-flex items-center gap-2 rounded-lg border border-indigo-500/50 bg-indigo-500/15 px-3 py-2 text-xs font-semibold text-indigo-200 transition hover:bg-indigo-500/25"
                    title="Download complete strategy report as PDF"
                  >
                    <Download size={14} /> Download PDF
                  </button>
                  <div className="text-xs text-slate-400">Live price</div>
                  <div className="min-w-[10ch] whitespace-nowrap text-right font-mono text-lg font-bold tabular-nums text-white">
                    {formatMarketPrice(detail.price)}
                  </div>
                </div>
              </div>
              {detail.last_error && <div className="rounded border border-amber-500/30 bg-amber-500/10 p-2 text-xs text-amber-200">Runtime: {detail.last_error}</div>}
              {detail.pending_entry && (
                <div role="status" className="rounded border border-amber-500/30 bg-amber-500/10 p-2 text-xs text-amber-200">
                  <strong>Pending paper entry{detail.pending_entry.case_name ? ` · ${detail.pending_entry.case_name}` : ''}</strong>
                  {detail.pending_entry.entry_time ? ` · detected ${detail.pending_entry.entry_time}` : ''}. {detail.pending_entry.message}
                </div>
              )}
              <div className="grid grid-cols-2 gap-3 md:grid-cols-5">
                <MetricCard label="Total P&L" value={money(detail.pnl.total)} positive={detail.pnl.total == null ? undefined : detail.pnl.total >= 0} />
                <MetricCard label="Realized P&L" value={money(detail.pnl.realized)} positive={detail.pnl.realized >= 0} />
                <MetricCard label="Unrealized P&L" value={money(detail.pnl.unrealized)} positive={detail.pnl.unrealized == null ? undefined : detail.pnl.unrealized >= 0} />
                <MetricCard label="Win rate" value={`${detail.stats.win_rate}%`} />
                <MetricCard label="Completed trades" value={String(detail.stats.trades)} />
              </div>
              <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
                <MetricCard label="Position" value={detail.position.side || 'FLAT'} />
                <MetricCard label="Quantity" value={String(detail.position.quantity || 0)} />
                <MetricCard
                  label="Entry premium"
                  value={money(detail.position.premium_entry_price ?? detail.position.entry_price)}
                />
                <MetricCard
                  label="Current premium"
                  value={money(detail.position.premium_current_price)}
                />
                <MetricCard label="Stop / target" value={`${money(detail.position.stop_loss)} / ${money(detail.position.take_profit)}`} />
              </div>
              {detail.position.pricing_source && (
                <p className="text-[11px] text-amber-300">
                  Current mark source: {detail.position.pricing_source}. Eligible Algoverse paper entries and engine-driven exits use fresh Upstox option quotes; stale or missing exit quotes keep the position open. Older positions are resumed only when actual entry quotes and every contract can be verified; otherwise no modeled fallback exit is used. Configured slippage and charges remain estimates, and no broker order is placed.
                </p>
              )}
              {detail.position.legs?.length ? (
                <div className="flex flex-wrap gap-2 text-[11px] text-slate-300">
                  {detail.position.legs.map((leg, index) => (
                    <span key={leg.leg_id || index} className="rounded border border-slate-700 bg-slate-950 px-2 py-1">
                      {leg.action} {leg.qty} {leg.segment === 'Option' ? `${leg.strike} ${leg.option_type}` : leg.segment}
                      {' · entry '}{money(leg.entry_premium)}
                      {' · current '}{money(leg.current_premium)}
                    </span>
                  ))}
                </div>
              ) : null}
              {detail.position.partial_exits?.length ? (
                <div className="rounded border border-indigo-500/20 bg-indigo-500/5 p-2 text-[11px] text-slate-300">
                  <p className="mb-1 font-medium text-indigo-200">Partial exits recorded</p>
                  {detail.position.partial_exits.map((exit, index) => (
                    <p key={`${exit.manual_action_id || exit.timestamp || index}-${index}`}>
                      {exit.reason} · Leg {exit.leg_id ?? '—'} · Qty {exit.quantity ?? '—'} · P&amp;L {money(exit.pnl)} · {formatDateIST(exit.exit_time ?? exit.time ?? exit.timestamp)}
                    </p>
                  ))}
                </div>
              ) : null}
              <div className="overflow-hidden rounded-lg border border-slate-800 bg-[#090e1a]">
                <div className="flex items-center justify-between border-b border-slate-800 px-3 py-2 text-xs">
                  <span className="font-semibold text-white">Live strategy chart</span>
                  <span className="text-slate-500">Configured indicators · live price · signal arrows · persisted candles</span>
                </div>
                <div ref={chartElement} className="h-[360px] w-full" />
                {!detail.candles.length && <div className="p-5 text-center text-xs text-slate-500">Waiting for completed Upstox candles…</div>}
                <IndicatorPanels
                  settings={chartIndicators?.indicator_config || indicatorSettings}
                  series={chartIndicators?.indicator_series || []}
                  timeScaleSync={timeScaleSync}
                />
              </div>
              <IndicatorSettingsToolbar
                settings={indicatorSettings}
                onChange={updateIndicatorSettings}
              />
              {indicatorCalculationError && (
                <p role="alert" className="rounded border border-rose-500/30 bg-rose-500/10 p-2 text-xs text-rose-200">
                  {indicatorCalculationError}
                </p>
              )}
              {chartIndicators?.indicator_status.some(item => item.status !== 'available') && (
                <div role="status" className="rounded-lg border border-amber-500/30 bg-amber-500/5 p-3 text-xs text-amber-200">
                  {chartIndicators.indicator_status
                    .filter(item => item.status !== 'available')
                    .map(item => (
                      <p key={`${item.id}:${item.type}`}>
                        <strong>{item.type.replace(/_/g, ' ')} · {item.status.replace(/_/g, ' ')}:</strong> {item.message}
                      </p>
                    ))}
                </div>
              )}
              <div>
                {section === 'orders' && (
                  <p className="mb-2 text-[11px] text-slate-500">
                    Multi-leg baskets appear once; select an order to inspect each leg.
                  </p>
                )}
                {section === 'trades' && (
                  <p className="mb-2 text-[11px] text-slate-500">
                    Basket trades appear once; expand a row to inspect each leg's exit price and time.
                  </p>
                )}
                <div className="flex gap-2 border-b border-slate-800">
                  {(['trades', 'orders', 'signals'] as const).map(value => (
                    <button key={value} onClick={() => setSection(value)} className={`px-3 py-2 text-xs capitalize ${section === value ? 'border-b-2 border-indigo-400 text-white' : 'text-slate-400'}`}>{value}</button>
                  ))}
                </div>
                <div className="max-h-72 overflow-auto">
                  {historyRows.length ? (
                    <table className="w-full text-left text-xs">
                      <thead className="sticky top-0 bg-slate-950 text-slate-400"><tr>
                        {(section === 'trades' ? ['Side', 'Quantity', 'Entry', 'Exit', 'P&L', 'Exit time'] : section === 'orders' ? ['Order', 'Side', 'Quantity', 'Fill price', 'Status', 'Time'] : ['Signal', 'Price', 'Executed', 'Time', 'Details']).map(label => <th key={label} className="px-3 py-2 font-medium">{label}</th>)}
                      </tr></thead>
                      <tbody>
                        {historyRows.map((row, index) => <tr key={row.id || row.trade_id || row.order_id || index} className="border-t border-slate-800/80 text-slate-300">
                          {section === 'trades' ? <>
                            <td className="px-3 py-2">
                              {row.legs?.length ? (
                                <button
                                  type="button"
                                  onClick={() => setSelectedTradeId(current => current === row.id ? null : row.id)}
                                  aria-expanded={selectedTradeId === row.id}
                                  className="font-medium text-indigo-300 underline decoration-indigo-500/40 underline-offset-2 hover:text-indigo-200"
                                >
                                  {row.basket_group
                                    ? `Basket · ${row.basket_leg_count} ${row.basket_leg_count === 1 ? 'leg' : 'legs'}`
                                    : row.manual_exit
                                    ? `${row.side || row.type || 'Trade'} · ${row.manual_exit_reason || 'Manual exit'}`
                                    : row.side || row.type || '—'}
                                </button>
                              ) : row.manual_exit
                                ? `${row.side || row.type || 'Trade'} · ${row.manual_exit_reason || 'Manual exit'}`
                                : row.side || row.type || '—'}
                            </td>
                            <td className="px-3 py-2">{row.basket_group ? `${row.basket_leg_count} legs · ${row.quantity}` : row.quantity ?? '—'}</td>
                            <td className="px-3 py-2">{row.basket_group ? 'See legs' : money(row.entry_price)}</td>
                            <td className="px-3 py-2">{row.basket_group ? 'See legs' : money(row.exit_price)}</td>
                            <td className={`px-3 py-2 ${Number(row.pnl) >= 0 ? 'text-emerald-300' : 'text-rose-300'}`}>{money(row.pnl)}</td>
                            <td className="px-3 py-2">{timeText(row.exit_time)}</td>
                          </> : section === 'orders' ? <>
                            <td className="px-3 py-2">
                              <button
                                type="button"
                                onClick={() => setSelectedOrderId(current => current === row.id ? null : row.id)}
                                aria-expanded={selectedOrderId === row.id}
                                className="font-medium text-indigo-300 underline decoration-indigo-500/40 underline-offset-2 hover:text-indigo-200"
                              >
                                {row.order_id || `#${row.id}`}
                              </button>
                            </td>
                            <td className="px-3 py-2">
                              {row.legs?.length > 1
                                ? `Basket · ${row.legs.length} legs`
                                : row.side || '—'}
                            </td>
                            <td className="px-3 py-2">
                              {row.legs?.length > 1
                                ? `${row.legs.length} legs · ${row.quantity ?? '—'} total`
                                : row.remaining_quantity != null && row.filled_quantity != null && row.quantity != null
                                ? `${row.filled_quantity} / ${row.quantity}`
                                : row.quantity ?? '—'}
                            </td>
                            <td className="px-3 py-2">{money(row.avg_fill_price || row.price)}</td>
                            <td className="px-3 py-2">
                              {(() => {
                                const st = String(row.status || '').toUpperCase()
                                const badgeCls = st === 'FILLED'
                                  ? 'bg-emerald-500/10 text-emerald-400 border border-emerald-500/30'
                                  : st === 'PARTIALLY_FILLED'
                                  ? 'bg-amber-500/10 text-amber-400 border border-amber-500/30'
                                  : st === 'REJECTED'
                                  ? 'bg-rose-500/10 text-rose-400 border border-rose-500/30'
                                  : st === 'UNAVAILABLE'
                                  ? 'bg-purple-500/10 text-purple-400 border border-purple-500/30'
                                  : 'bg-blue-500/10 text-blue-400 border border-blue-500/30'
                                return (
                                  <span className={`inline-block rounded px-1.5 py-0.5 text-[10px] font-semibold ${badgeCls}`}>
                                    {row.status || '—'}
                                  </span>
                                )
                              })()}
                            </td>
                            <td className="px-3 py-2">{timeText(row.created_at)}</td>
                          </> : <>
                            <td className="px-3 py-2">{row.type || '—'}</td>
                            <td className="px-3 py-2">{money(row.price)}</td>
                            <td className="px-3 py-2">{row.executed ? 'Yes' : 'No'}</td>
                            <td className="px-3 py-2">{timeText(row.time)}</td>
                            <td className="px-3 py-2">{row.notes || '—'}</td>
                          </>}
                        </tr>)}
                      </tbody>
                    </table>
                  ) : <p className="py-6 text-center text-xs text-slate-500">No {section} recorded yet.</p>}
                </div>
                {section === 'trades' && selectedTrade && (
                  <div className="space-y-3 border-t border-slate-800 bg-slate-950/60 p-4">
                    <div className="flex flex-wrap items-start justify-between gap-2">
                      <div>
                        <h3 className="text-sm font-semibold text-white">
                          Exit details · {selectedTrade.trade_id || `#${selectedTrade.id}`}
                        </h3>
                        {selectedTrade.basket_group
                          && selectedTrade.legs.length < selectedTrade.basket_leg_count && (
                          <p className="mt-1 text-[11px] text-slate-400">
                            Showing closed legs; remaining legs continue in the open basket.
                          </p>
                        )}
                        <p className="mt-1 text-[11px] text-slate-400">
                          {selectedTrade.manual_exit
                            ? `${selectedTrade.manual_exit_reason || 'Manual exit'} · `
                            : ''}
                          Market source: {selectedTrade.price_provenance || 'Not recorded'} · Net P&amp;L {money(selectedTrade.pnl)}
                        </p>
                      </div>
                      <span className="text-[11px] text-amber-300">
                        {selectedTrade.counts_toward_realized_pnl === false
                          ? 'Modeled replay only; excluded from realized paper P&L.'
                          : 'Paper quote-based result; configured slippage and charges are estimates, not broker-confirmed fills.'}
                      </span>
                    </div>
                    {selectedTrade.partial_exits?.length ? (
                      <div className="rounded border border-indigo-500/20 bg-indigo-500/5 p-2 text-[11px] text-slate-300">
                        <p className="mb-1 font-medium text-indigo-200">Partial exits</p>
                        {selectedTrade.partial_exits.map((exit: Record<string, any>, index: number) => (
                          <p key={`${exit.manual_action_id || exit.timestamp || index}-${index}`}>
                            {exit.reason} · Leg {exit.leg_id ?? '—'} · Qty {exit.quantity ?? '—'} · P&amp;L {money(exit.pnl)} · {formatDateIST(exit.exit_time ?? exit.time ?? exit.timestamp)}
                          </p>
                        ))}
                      </div>
                    ) : null}
                    {selectedTrade.charges_breakdown ? (
                      <div className="rounded-lg border border-slate-800 bg-slate-900/60 p-3 text-xs">
                        <h4 className="mb-2 text-[11px] font-semibold uppercase text-slate-400">
                          Upstox Statutory Charges Breakdown
                        </h4>
                        <div className="grid grid-cols-2 gap-2 text-[11px] sm:grid-cols-4">
                          <div><span className="block text-slate-500">Brokerage</span><span className="font-medium text-slate-200">{money(selectedTrade.brokerage ?? selectedTrade.charges_breakdown.brokerage ?? 0)}</span></div>
                          <div><span className="block text-slate-500">STT / CTT</span><span className="font-medium text-slate-200">{money(selectedTrade.stt ?? selectedTrade.charges_breakdown.stt ?? 0)}</span></div>
                          <div><span className="block text-slate-500">Exchange Fees</span><span className="font-medium text-slate-200">{money(selectedTrade.exchange_charges ?? selectedTrade.charges_breakdown.exchange_charges ?? 0)}</span></div>
                          <div><span className="block text-slate-500">GST (18%)</span><span className="font-medium text-slate-200">{money(selectedTrade.gst ?? selectedTrade.charges_breakdown.gst ?? 0)}</span></div>
                          <div><span className="block text-slate-500">Stamp Duty</span><span className="font-medium text-slate-200">{money(selectedTrade.stamp_duty ?? selectedTrade.charges_breakdown.stamp_duty ?? 0)}</span></div>
                          <div><span className="block text-slate-500">SEBI Charges</span><span className="font-medium text-slate-200">{money(selectedTrade.sebi_charges ?? selectedTrade.charges_breakdown.sebi_charges ?? 0)}</span></div>
                          <div><span className="block text-slate-500">IPFT Charges</span><span className="font-medium text-slate-200">{money(selectedTrade.ipft_charges ?? selectedTrade.charges_breakdown.ipft_charges ?? 0)}</span></div>
                          <div><span className="block font-semibold text-amber-300">Total Charges</span><span className="font-bold text-amber-300">{money(selectedTrade.total_charges ?? selectedTrade.charges_breakdown.total_charges ?? 0)}</span></div>
                        </div>
                      </div>
                    ) : null}
                    <div className="overflow-x-auto">
                      <table className="w-full min-w-[1100px] text-left text-xs">
                        <thead className="text-slate-400">
                          <tr>
                            {['Leg', 'Action', 'Contract', 'Qty', 'Market at exit', 'Paper fill', 'Exit time', 'Exit reason', 'Leg net P&L'].map(label => (
                              <th key={label} className="px-2 py-2 font-medium">{label}</th>
                            ))}
                          </tr>
                        </thead>
                        <tbody>
                          {selectedTrade.legs.map((leg: Record<string, any>, index: number) => (
                            <tr key={`${leg.leg_id ?? index}-${index}`} className="border-t border-slate-800/80 text-slate-300">
                              <td className="px-2 py-2">{leg.leg_id ?? index + 1}</td>
                              <td className="px-2 py-2">{leg.action || '—'}</td>
                              <td className="px-2 py-2">
                                {leg.trading_symbol || [leg.strike, leg.option_type, leg.expiry].filter(Boolean).join(' ') || leg.instrument_key || '—'}
                              </td>
                              <td className="px-2 py-2">{leg.qty ?? '—'}</td>
                              <td className="px-2 py-2">
                                {leg.exit_fill?.market_price == null ? '—' : money(leg.exit_fill.market_price)}
                                {leg.exit_fill?.market_price_provenance && <span className="ml-1 text-[10px] text-slate-500">{leg.exit_fill.market_price_provenance}</span>}
                              </td>
                              <td className="px-2 py-2">
                                {leg.exit_fill?.fill_price == null ? '—' : money(leg.exit_fill.fill_price)}
                                {leg.exit_fill?.fill_price_provenance && <span className="ml-1 text-[10px] text-slate-500">{leg.exit_fill.fill_price_provenance}</span>}
                              </td>
                              <td className="px-2 py-2">{formatDateIST(resolveLegExitTime(leg))}</td>
                              <td className="px-2 py-2">{String(resolveLegExitReason(leg) || 'Not recorded')}</td>
                              <td className={`px-2 py-2 font-medium ${Number(leg.pnl) >= 0 ? 'text-emerald-300' : 'text-rose-300'}`}>
                                {leg.pnl == null ? '—' : money(leg.pnl)}
                              </td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                      <p className="mt-2 text-[10px] text-slate-500">
                        Exit time and reason are recorded per closed leg. Net P&amp;L includes configured paper slippage and recorded charges.
                        Charges: {money(selectedTrade.total_charges)} · Slippage estimate: {money(selectedTrade.slippage_cost)}.
                      </p>
                    </div>
                  </div>
                )}
                {section === 'orders' && selectedOrder && (
                  <div className="space-y-4 border-t border-slate-800 bg-slate-950/70 p-4">
                    {/* Header: Order ID, Status, and Action Buttons */}
                    <div className="flex flex-wrap items-center justify-between gap-3">
                      <div>
                        <div className="flex items-center gap-2">
                          <h3 className="text-sm font-bold text-white">
                            Order details · {selectedOrder.order_id || `#${selectedOrder.id}`}
                          </h3>
                          {selectedOrder.is_open_position ? (
                            <span className="rounded-full bg-emerald-500/20 px-2.5 py-0.5 text-[10px] font-semibold text-emerald-300 animate-pulse">
                              Active Open Basket
                            </span>
                          ) : (
                            <span className="rounded bg-slate-800 px-2 py-0.5 text-[10px] text-slate-400">
                              {selectedOrder.status}
                            </span>
                          )}
                        </div>
                        <p className="mt-1 text-[11px] text-slate-400">
                          {selectedOrder.side} · {selectedOrder.status} · Filled {timeText(selectedOrder.filled_at || selectedOrder.created_at)}
                          {selectedOrder.legs?.length ? ` · ${selectedOrder.legs.length} Legs Basket` : ''}
                        </p>
                      </div>

                      {/* Right Header Buttons: Single-click Exit Full Basket & Case Risk Settings */}
                      {selectedOrder.is_open_position && (
                        <div className="flex items-center gap-2">
                          <button
                            type="button"
                            disabled={!detail.manual_controls_supported}
                            title={!detail.manual_controls_supported
                              ? 'Case SL / TSL requires an active position with actual quote-backed option entries.'
                              : 'Updates risk settings for this active trade only.'}
                            onClick={() => setCaseRiskEditOpen(prev => !prev)}
                            className="inline-flex items-center gap-1.5 rounded-md border border-indigo-500/40 bg-indigo-500/15 px-3 py-1.5 text-xs font-semibold text-indigo-200 hover:bg-indigo-500/25 transition-colors disabled:cursor-not-allowed disabled:opacity-50"
                          >
                            <Sliders size={13} />
                            {caseRiskEditOpen ? 'Hide Case Risk Form' : 'Case Risk & Trailing SL'}
                          </button>
                          <button
                            type="button"
                            disabled={!detail.manual_controls_supported || manualActionBusy || manualExitPending}
                            onClick={() => void submitManualAction(
                              { action: 'exit', scope: 'position' },
                              `Exit full ${selectedOrder.side} basket (${detail.position.quantity} units / all open legs) at market?`
                            )}
                            className="inline-flex items-center gap-1.5 rounded-md border border-rose-500/60 bg-rose-600/25 px-4 py-1.5 text-xs font-bold text-rose-200 hover:bg-rose-600/40 transition-colors shadow-sm disabled:cursor-not-allowed disabled:opacity-50"
                          >
                            <X size={13} />
                            Exit Full Basket
                          </button>
                        </div>
                      )}
                    </div>

                    {selectedOrder.rejection_reason && (
                      <div className="rounded border border-rose-500/30 bg-rose-500/10 p-2.5 text-xs text-rose-300">
                        <span className="font-semibold">Rejection reason: </span>{selectedOrder.rejection_reason}
                      </div>
                    )}

                    {/* Summary Metrics Grid */}
                    <div className="grid grid-cols-2 gap-2 text-xs sm:grid-cols-4 rounded-lg border border-slate-800 bg-slate-900/60 p-3">
                      <div>
                        <span className="block text-[10px] uppercase text-slate-500">Entry / Fill Price</span>
                        <span className="font-medium text-slate-200">{money(selectedOrder.avg_fill_price || selectedOrder.price)}</span>
                      </div>
                      <div>
                        <span className="block text-[10px] uppercase text-slate-500">Basket Required Margin</span>
                        <span className="font-semibold text-amber-300">
                          {marginQuote?.required_margin != null
                            ? money(marginQuote.required_margin)
                            : marginLoading
                            ? 'Calculating…'
                            : selectedOrder.is_open_position
                            ? 'Calculated at entry'
                            : '—'}
                        </span>
                        {marginQuote?.final_margin != null && (
                          <span className="block text-[10px] text-slate-500">Final: {money(marginQuote.final_margin)}</span>
                        )}
                      </div>
                      <div>
                        <span className="block text-[10px] uppercase text-slate-500">Live Basket P&amp;L</span>
                        <span className={`font-semibold ${selectedOrder.is_open_position && Number(detail.position.unrealized_pnl) >= 0 ? 'text-emerald-300' : 'text-rose-300'}`}>
                          {selectedOrder.is_open_position && detail.position.unrealized_pnl != null ? money(detail.position.unrealized_pnl) : '—'}
                        </span>
                      </div>
                      <div>
                        <span className="block text-[10px] uppercase text-slate-500">Provenance / Slippage</span>
                        <span className="font-medium text-indigo-300">
                          {selectedOrder.pricing_provenance || 'ESTIMATE'} {selectedOrder.slippage ? `(${money(selectedOrder.slippage)})` : ''}
                        </span>
                      </div>
                    </div>

                    {manualActionStatus && (
                      <div role="status" className="rounded border border-emerald-500/30 bg-emerald-500/10 p-2.5 text-xs text-emerald-200">
                        {manualActionStatus}
                        {selectedOrder.is_open_position && (
                          <span className="ml-1 text-emerald-100">
                            Case risk edits apply to this open trade only; future entries are unchanged.
                          </span>
                        )}
                      </div>
                    )}
                    {!selectedOrder.is_open_position && (
                      <div role="note" className="rounded border border-amber-500/30 bg-amber-500/10 p-2.5 text-xs text-amber-200">
                        This order has no open quantity, so SL / trailing SL cannot be added retroactively. Open the active position order to manage its basket risk.
                      </div>
                    )}
                    {selectedOrder.is_open_position && !detail.manual_controls_supported && (
                      <div role="note" className="rounded border border-amber-500/30 bg-amber-500/10 p-2.5 text-xs text-amber-200">
                        Trade-level SL / trailing SL is unavailable for this position because its option legs are not actual quote-backed entries. The attached estimate-only order cannot be safely monitored for exits.
                      </div>
                    )}
                    {selectedOrder.is_open_position && detail.manual_controls_supported && (
                      <p className="text-[11px] text-slate-400">
                        These basket P&amp;L settings apply to this open trade only. For future entries, configure case SL / target and Trailing Stop Loss in Algoverse Studio before deployment.
                      </p>
                    )}

                    {/* Case Risk & Trailing SL Box on Order */}
                    {selectedOrder.is_open_position && (
                      <div className="rounded-lg border border-indigo-500/25 bg-indigo-500/5 p-3 text-xs">
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <div className="flex flex-wrap items-center gap-4">
                            <span className="font-semibold text-white">Case Risk Settings:</span>
                            <span className="text-slate-300">
                              SL:{' '}
                              <strong className="text-rose-300">
                                {detail.position.case_risk?.sl_pct ? `${detail.position.case_risk.sl_pct}%` : detail.position.case_risk?.sl_pts ? `${detail.position.case_risk.sl_pts} pts` : '25%'}
                              </strong>
                            </span>
                            <span className="text-slate-300">
                              Target:{' '}
                              <strong className="text-emerald-300">
                                {detail.position.case_risk?.tp_pct ? `${detail.position.case_risk.tp_pct}%` : detail.position.case_risk?.tp_pts ? `${detail.position.case_risk.tp_pts} pts` : '50%'}
                              </strong>
                            </span>
                            <span className="text-slate-300">
                              Trailing SL:{' '}
                              <strong className={detail.position.case_risk?.trailing_sl?.enabled ? 'text-indigo-300' : 'text-slate-500'}>
                                {detail.position.case_risk?.trailing_sl?.enabled
                                  ? `ON (+${detail.position.case_risk?.trailing_sl?.trail_when_pct || 10}% trigger, trail ${detail.position.case_risk?.trailing_sl?.trail_by_pct || 5}%)`
                                  : 'OFF'}
                              </strong>
                            </span>
                            {detail.position.case_risk?.trailing_sl_active && (
                              <span className="rounded bg-indigo-500/20 px-2 py-0.5 text-[11px] font-semibold text-indigo-300">
                                TSL Active · Trigger: {money(detail.position.case_risk.trailing_sl_pnl)} · Peak: {money(detail.position.case_risk.peak_pnl)}
                              </span>
                            )}
                          </div>
                          <button
                            type="button"
                            disabled={!detail.manual_controls_supported}
                            title={!detail.manual_controls_supported
                              ? 'Case SL / TSL requires actual quote-backed option entries.'
                              : 'These settings affect this open trade only.'}
                            onClick={() => setCaseRiskEditOpen(prev => !prev)}
                            className="rounded border border-indigo-500/40 bg-indigo-500/10 px-2.5 py-1 text-xs font-semibold text-indigo-200 hover:bg-indigo-500/20 transition-colors disabled:cursor-not-allowed disabled:opacity-50"
                          >
                            {caseRiskEditOpen ? 'Close Editor' : 'Edit Case SL / Target / TSL'}
                          </button>
                        </div>

                        {caseRiskEditOpen && caseRiskDraft && detail.manual_controls_supported && (() => {
                          const currentUnrealizedPnl = Number(detail.position.unrealized_pnl || 0)
                          const posCost = Number(detail.position.case_risk?.total_cost || (detail.position.entry_price * (detail.position.quantity || 1)) || 0)
                          const totalPosQty = Math.max(1, detail.position.legs?.reduce((acc, l) => acc + (Number(l.qty) || 1), 0) || 1)

                          let caseSlTriggerPnl: number | null = null
                          if (caseRiskDraft.sl_value.trim()) {
                            const val = Number(caseRiskDraft.sl_value)
                            if (val > 0) {
                              caseSlTriggerPnl = caseRiskDraft.sl_type === 'pts'
                                ? -(val * totalPosQty)
                                : (posCost > 0 ? -(posCost * val / 100) : null)
                            }
                          }

                          let caseTpTriggerPnl: number | null = null
                          if (caseRiskDraft.tp_value.trim()) {
                            const val = Number(caseRiskDraft.tp_value)
                            if (val > 0) {
                              caseTpTriggerPnl = caseRiskDraft.tp_type === 'pts'
                                ? (val * totalPosQty)
                                : (posCost > 0 ? (posCost * val / 100) : null)
                            }
                          }

                          let caseSlError: string | null = null
                          if (caseSlTriggerPnl !== null && posCost > 0) {
                            if (currentUnrealizedPnl <= caseSlTriggerPnl) {
                              caseSlError = `Case SL (-₹${Math.abs(caseSlTriggerPnl).toFixed(2)}) is already breached by current P&L (${money(currentUnrealizedPnl)}). SL threshold must be lower than current P&L.`
                            }
                          }

                          let caseTpError: string | null = null
                          if (caseTpTriggerPnl !== null && posCost > 0) {
                            if (currentUnrealizedPnl >= caseTpTriggerPnl) {
                              caseTpError = `Case Target (+₹${caseTpTriggerPnl.toFixed(2)}) is already reached by current P&L (${money(currentUnrealizedPnl)}). Target threshold must be higher than current P&L.`
                            }
                          }

                          const isCaseRiskValid = !caseSlError && !caseTpError

                          return (
                          <div className="mt-3 grid grid-cols-1 sm:grid-cols-3 gap-3 border-t border-slate-800/80 pt-3">
                            <div>
                              <label className="block text-[11px] text-slate-400 mb-1">
                                Case Stop Loss ({caseRiskDraft.sl_type})
                              </label>
                              <div className="flex gap-1">
                                <select
                                  value={caseRiskDraft.sl_type}
                                  onChange={e => setCaseRiskDraft({ ...caseRiskDraft, sl_type: e.target.value as 'pct' | 'pts' })}
                                  className="rounded border border-slate-700 bg-slate-950 px-2 py-1 text-white"
                                >
                                  <option value="pct">%</option>
                                  <option value="pts">pts</option>
                                </select>
                                <input
                                  type="number"
                                  min="0"
                                  step="0.1"
                                  value={caseRiskDraft.sl_value}
                                  onChange={e => setCaseRiskDraft({ ...caseRiskDraft, sl_value: e.target.value })}
                                  className="w-full rounded border border-slate-700 bg-slate-950 px-2 py-1 text-white"
                                />
                              </div>
                            </div>
                            <div>
                              <label className="block text-[11px] text-slate-400 mb-1">
                                Case Target / Take Profit ({caseRiskDraft.tp_type})
                              </label>
                              <div className="flex gap-1">
                                <select
                                  value={caseRiskDraft.tp_type}
                                  onChange={e => setCaseRiskDraft({ ...caseRiskDraft, tp_type: e.target.value as 'pct' | 'pts' })}
                                  className="rounded border border-slate-700 bg-slate-950 px-2 py-1 text-white"
                                >
                                  <option value="pct">%</option>
                                  <option value="pts">pts</option>
                                </select>
                                <input
                                  type="number"
                                  min="0"
                                  step="0.1"
                                  value={caseRiskDraft.tp_value}
                                  onChange={e => setCaseRiskDraft({ ...caseRiskDraft, tp_value: e.target.value })}
                                  className="w-full rounded border border-slate-700 bg-slate-950 px-2 py-1 text-white"
                                />
                              </div>
                            </div>
                            <div>
                              <label className="flex items-center gap-2 text-[11px] text-slate-400 mb-1 cursor-pointer">
                                <input
                                  type="checkbox"
                                  checked={caseRiskDraft.trailing_sl_enabled}
                                  onChange={e => setCaseRiskDraft({ ...caseRiskDraft, trailing_sl_enabled: e.target.checked })}
                                  className="rounded border-slate-700 bg-slate-950 text-indigo-500"
                                />
                                Enable Trailing Stop Loss
                              </label>
                              {caseRiskDraft.trailing_sl_enabled && (
                                <div className="flex gap-2">
                                  <input
                                    type="number"
                                    min="0.1"
                                    step="0.1"
                                    placeholder="When +%"
                                    title="Trail when profit reaches this %"
                                    value={caseRiskDraft.trail_when_pct}
                                    onChange={e => setCaseRiskDraft({ ...caseRiskDraft, trail_when_pct: e.target.value })}
                                    className="w-1/2 rounded border border-slate-700 bg-slate-950 px-2 py-1 text-white placeholder-slate-500"
                                  />
                                  <input
                                    type="number"
                                    min="0.1"
                                    step="0.1"
                                    placeholder="Trail by %"
                                    title="Distance to trail by %"
                                    value={caseRiskDraft.trail_by_pct}
                                    onChange={e => setCaseRiskDraft({ ...caseRiskDraft, trail_by_pct: e.target.value })}
                                    className="w-1/2 rounded border border-slate-700 bg-slate-950 px-2 py-1 text-white placeholder-slate-500"
                                  />
                                </div>
                              )}
                            </div>
                            {(caseSlError || caseTpError) && (
                              <div className="sm:col-span-3 rounded border border-rose-500/40 bg-rose-950/30 p-2 text-xs text-rose-300">
                                {caseSlError && <p>⚠️ {caseSlError}</p>}
                                {caseTpError && <p>⚠️ {caseTpError}</p>}
                              </div>
                            )}
                            <div className="sm:col-span-3 flex justify-end gap-2 pt-2">
                              <button
                                type="button"
                                onClick={() => setCaseRiskEditOpen(false)}
                                className="rounded border border-slate-700 px-3 py-1 text-slate-300 hover:bg-slate-800"
                              >
                                Cancel
                              </button>
                              <button
                                type="button"
                                disabled={!detail.manual_controls_supported || manualActionBusy || !isCaseRiskValid}
                                title={!isCaseRiskValid ? 'Fix Case SL / Target direction before saving' : 'Saves protection for this active trade only'}
                                onClick={() => {
                                  if (!isCaseRiskValid) return
                                  const payload: Record<string, unknown> = {
                                    action: 'update_trade_risk',
                                    scope: 'case',
                                    sl_type: caseRiskDraft.sl_type,
                                    ...(caseRiskDraft.sl_type === 'pts'
                                      ? { sl_pts: Number(caseRiskDraft.sl_value || 0) }
                                      : { sl_pct: Number(caseRiskDraft.sl_value || 0) }),
                                    tp_type: caseRiskDraft.tp_type,
                                    ...(caseRiskDraft.tp_type === 'pts'
                                      ? { tp_pts: Number(caseRiskDraft.tp_value || 0) }
                                      : { tp_pct: Number(caseRiskDraft.tp_value || 0) }),
                                    trailing_sl_enabled: Boolean(caseRiskDraft.trailing_sl_enabled),
                                    ...(caseRiskDraft.trailing_sl_enabled
                                      ? {
                                          trail_when_pct: Number(caseRiskDraft.trail_when_pct || 10),
                                          trail_by_pct: Number(caseRiskDraft.trail_by_pct || 5),
                                        }
                                      : {}),
                                  }
                                  setCaseRiskEditOpen(false)
                                  void submitManualAction(payload, 'Update Case SL / Target / Trailing SL for this open trade only? Saved strategy template will not change.')
                                }}
                                className={`rounded border px-4 py-1 font-semibold transition-colors ${isCaseRiskValid ? 'border-emerald-500/40 bg-emerald-500/20 text-emerald-200 hover:bg-emerald-500/30 cursor-pointer' : 'border-slate-700 bg-slate-800 text-slate-500 cursor-not-allowed'}`}
                              >
                                Save for this trade
                              </button>
                            </div>
                          </div>
                          )
                        })()}
                      </div>
                    )}

                    {/* Legs Table & Inline Dropdown Editors */}
                    {selectedOrder.legs?.length ? (
                      <div className="overflow-x-auto">
                        <table className="w-full min-w-[1000px] text-left text-xs">
                          <thead className="text-slate-400 border-b border-slate-800 pb-2">
                            <tr>
                              {['Leg', 'Action', 'Contract', 'Qty', 'Entry Fill', 'Current', 'SL / Target', 'Unrealized P&L', 'Action'].map(label => (
                                <th key={label} className="px-2 py-2 font-medium">{label}</th>
                              ))}
                            </tr>
                          </thead>
                          <tbody>
                            {selectedOrder.legs.map((leg: Record<string, any>, index: number) => {
                              const legKey = String(leg.leg_id ?? index + 1)
                              const isLegOpen = leg.position_status === 'open' || (Boolean(selectedOrder.is_open_position) && (leg.open_quantity == null || Number(leg.open_quantity) > 0))
                              const isLegSelected = selectedOrderLegId === legKey
                              const isBuy = String(leg.action || '').toUpperCase() === 'BUY'
                              const entryPrice = Number(leg.fill_price || leg.market_price || 0)

                              const currentPrice = Number(leg.current_price || leg.fill_price || leg.market_price || 0)

                              // Dynamic calculated trigger prices & directional validity
                              let effSlPrice: number | null = null
                              if (legRiskDraft && isLegSelected) {
                                if (legRiskDraft.stop_loss_price.trim()) {
                                  effSlPrice = Number(legRiskDraft.stop_loss_price)
                                } else if (legRiskDraft.sl_value.trim()) {
                                  const val = Number(legRiskDraft.sl_value)
                                  if (val > 0 && entryPrice > 0) {
                                    effSlPrice = legRiskDraft.sl_type === 'pts'
                                      ? (isBuy ? Math.max(0.05, entryPrice - val) : entryPrice + val)
                                      : (isBuy ? Math.max(0.05, entryPrice * (1 - val / 100)) : entryPrice * (1 + val / 100))
                                  }
                                }
                              }

                              let effTpPrice: number | null = null
                              if (legRiskDraft && isLegSelected) {
                                if (legRiskDraft.target_price.trim()) {
                                  effTpPrice = Number(legRiskDraft.target_price)
                                } else if (legRiskDraft.tp_value.trim()) {
                                  const val = Number(legRiskDraft.tp_value)
                                  if (val > 0 && entryPrice > 0) {
                                    effTpPrice = legRiskDraft.tp_type === 'pts'
                                      ? (isBuy ? entryPrice + val : Math.max(0.05, entryPrice - val))
                                      : (isBuy ? entryPrice * (1 + val / 100) : Math.max(0.05, entryPrice * (1 - val / 100)))
                                  }
                                }
                              }

                              let slError: string | null = null
                              if (effSlPrice !== null && currentPrice > 0) {
                                if (isBuy && effSlPrice >= currentPrice) {
                                  slError = `SL price (₹${effSlPrice.toFixed(2)}) is ≥ current price (₹${currentPrice.toFixed(2)}). For BUY leg, SL must be set strictly BELOW current price.`
                                } else if (!isBuy && effSlPrice <= currentPrice) {
                                  slError = `SL price (₹${effSlPrice.toFixed(2)}) is ≤ current price (₹${currentPrice.toFixed(2)}). For SELL leg, SL must be set strictly ABOVE current price.`
                                }
                              }

                              let tpError: string | null = null
                              if (effTpPrice !== null && currentPrice > 0) {
                                if (isBuy && effTpPrice <= currentPrice) {
                                  tpError = `Target price (₹${effTpPrice.toFixed(2)}) is ≤ current price (₹${currentPrice.toFixed(2)}). For BUY leg, Target must be set strictly ABOVE current price.`
                                } else if (!isBuy && effTpPrice >= currentPrice) {
                                  tpError = `Target price (₹${effTpPrice.toFixed(2)}) is ≥ current price (₹${currentPrice.toFixed(2)}). For SELL leg, Target must be set strictly BELOW current price.`
                                }
                              }

                              const isLegRiskValid = !slError && !tpError

                              const slLabel = leg.manual_control?.stop_loss_price != null
                                ? `₹${leg.manual_control.stop_loss_price}`
                                : leg.sl_type === 'pts' && leg.sl_pts != null
                                ? `${leg.sl_pts} pts`
                                : leg.sl_pct != null
                                ? `${leg.sl_pct}%`
                                : '—'
                              const tpLabel = leg.manual_control?.target_price != null
                                ? `₹${leg.manual_control.target_price}`
                                : leg.tp_type === 'pts' && leg.tp_pts != null
                                ? `${leg.tp_pts} pts`
                                : leg.tp_pct != null
                                ? `${leg.tp_pct}%`
                                : '—'

                              return (
                                <Fragment key={`${legKey}-${index}`}>
                                  <tr
                                    onClick={() => {
                                      if (!isLegOpen) return
                                      if (isLegSelected) {
                                        setSelectedOrderLegId(null)
                                        setLegRiskDraft(null)
                                        return
                                      }
                                      setSelectedOrderLegId(legKey)
                                      setLegRiskDraft({
                                        sl_type: leg.sl_type === 'pts' ? 'pts' : 'pct',
                                        sl_value: String(leg.sl_type === 'pts' ? (leg.sl_pts ?? '') : (leg.sl_pct ?? '')),
                                        tp_type: leg.tp_type === 'pts' ? 'pts' : 'pct',
                                        tp_value: String(leg.tp_type === 'pts' ? (leg.tp_pts ?? '') : (leg.tp_pct ?? '')),
                                        stop_loss_price: leg.manual_control?.stop_loss_price != null ? String(leg.manual_control.stop_loss_price) : '',
                                        target_price: leg.manual_control?.target_price != null ? String(leg.manual_control.target_price) : '',
                                        exit_lots: '',
                                      })
                                    }}
                                    className={`border-t border-slate-800/80 text-slate-300 transition-colors ${isLegOpen ? 'cursor-pointer hover:bg-slate-800/50' : ''} ${isLegSelected ? 'bg-slate-800/80' : ''}`}
                                  >
                                    <td className="px-2 py-2.5">
                                      <div className="flex items-center gap-1.5">
                                        {isLegOpen && (
                                          isLegSelected ? <ChevronUp size={13} className="text-indigo-400" /> : <ChevronDown size={13} className="text-slate-500" />
                                        )}
                                        <span className={isLegOpen ? 'font-medium text-indigo-300 underline decoration-indigo-500/40 underline-offset-2' : ''}>
                                          Leg {legKey}
                                        </span>
                                      </div>
                                    </td>
                                    <td className="px-2 py-2.5">
                                      <span className={`rounded px-1.5 py-0.5 text-[11px] font-bold ${isBuy ? 'bg-emerald-500/20 text-emerald-300' : 'bg-rose-500/20 text-rose-300'}`}>
                                        {leg.action || '—'}
                                      </span>
                                    </td>
                                    <td className="px-2 py-2.5 font-medium text-slate-200">
                                      {leg.trading_symbol || [leg.strike, leg.option_type, leg.expiry].filter(Boolean).join(' ') || leg.instrument_key || '—'}
                                    </td>
                                    <td className="px-2 py-2.5 text-slate-400">
                                      {leg.open_quantity != null
                                        ? `${leg.open_quantity} open / ${leg.quantity ?? '—'}`
                                        : leg.quantity ?? '—'}
                                    </td>
                                    <td className="px-2 py-2.5">
                                      {leg.fill_price == null ? '—' : money(leg.fill_price)}
                                    </td>
                                    <td className="px-2 py-2.5 font-medium text-indigo-300">
                                      {leg.current_price == null ? '—' : money(leg.current_price)}
                                    </td>
                                    <td className="px-2 py-2.5 text-[11px]">
                                      {isLegOpen ? `${slLabel} / ${tpLabel}` : '—'}
                                    </td>
                                    <td className={`px-2 py-2.5 font-semibold ${leg.unrealized_pnl == null ? 'text-slate-500' : Number(leg.unrealized_pnl) >= 0 ? 'text-emerald-400' : 'text-rose-400'}`}>
                                      {leg.unrealized_pnl == null ? '—' : money(leg.unrealized_pnl)}
                                    </td>
                                    <td className="px-2 py-2.5" onClick={e => e.stopPropagation()}>
                                      {isLegOpen ? (
                                        <div className="flex items-center gap-2">
                                          <button
                                            type="button"
                                            onClick={() => {
                                              if (isLegSelected) {
                                                setSelectedOrderLegId(null)
                                                setLegRiskDraft(null)
                                              } else {
                                                setSelectedOrderLegId(legKey)
                                                setLegRiskDraft({
                                                  sl_type: leg.sl_type === 'pts' ? 'pts' : 'pct',
                                                  sl_value: String(leg.sl_type === 'pts' ? (leg.sl_pts ?? '') : (leg.sl_pct ?? '')),
                                                  tp_type: leg.tp_type === 'pts' ? 'pts' : 'pct',
                                                  tp_value: String(leg.tp_type === 'pts' ? (leg.tp_pts ?? '') : (leg.tp_pct ?? '')),
                                                  stop_loss_price: leg.manual_control?.stop_loss_price != null ? String(leg.manual_control.stop_loss_price) : '',
                                                  target_price: leg.manual_control?.target_price != null ? String(leg.manual_control.target_price) : '',
                                                  exit_lots: '',
                                                })
                                              }
                                            }}
                                            className="rounded border border-indigo-500/40 bg-indigo-500/10 px-2 py-1 text-[11px] font-semibold text-indigo-200 hover:bg-indigo-500/20 transition-colors"
                                          >
                                            {isLegSelected ? 'Close' : 'Edit SL/TP'}
                                          </button>
                                          <button
                                            type="button"
                                            disabled={!detail.manual_controls_supported || manualActionBusy || manualExitPending}
                                            onClick={() => void submitManualAction(
                                              { action: 'exit', scope: 'leg', leg_id: leg.leg_id ?? legKey },
                                              `Exit Leg ${legKey} (${leg.trading_symbol || leg.strike}) at the next fresh market quote?`
                                            )}
                                            className="rounded border border-rose-500/30 bg-rose-500/10 px-2 py-1 text-[11px] font-semibold text-rose-200 hover:bg-rose-500/20 transition-colors disabled:opacity-50"
                                          >
                                            Exit
                                          </button>
                                        </div>
                                      ) : (
                                        <span className="text-slate-500">Closed</span>
                                      )}
                                    </td>
                                  </tr>

                                  {/* Expandable Leg Dropdown Drawer Screen */}
                                  {isLegOpen && isLegSelected && legRiskDraft && (
                                    <tr className="bg-slate-900/95 border-b border-indigo-500/40">
                                      <td colSpan={9} className="p-4">
                                        <div className="space-y-4 rounded-lg border border-indigo-500/30 bg-[#0d1424] p-4 text-xs">
                                          {/* Drawer Top Header: Action Badge, Contract Name, Open Qty, and Live Premiums */}
                                          <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-800 pb-3">
                                            <div className="flex items-center gap-2">
                                              <span className={`rounded px-2 py-0.5 text-xs font-bold ${isBuy ? 'bg-emerald-500/20 text-emerald-300' : 'bg-rose-500/20 text-rose-300'}`}>
                                                {leg.action}
                                              </span>
                                              <span className="font-semibold text-white text-sm">
                                                Leg {legKey} · {leg.trading_symbol || [leg.strike, leg.option_type, leg.expiry].filter(Boolean).join(' ')}
                                              </span>
                                              <span className="rounded bg-slate-800 px-2 py-0.5 text-[11px] text-slate-300">
                                                {leg.open_quantity} open / {leg.quantity} entered
                                              </span>
                                            </div>
                                            <div className="flex items-center gap-4 text-xs">
                                              <div>
                                                <span className="text-slate-500 mr-1.5">Entry Premium:</span>
                                                <strong className="text-slate-200">{money(leg.fill_price)}</strong>
                                              </div>
                                              <div>
                                                <span className="text-slate-500 mr-1.5">Live Premium:</span>
                                                <strong className="text-indigo-300">{money(leg.current_price)}</strong>
                                              </div>
                                              <div>
                                                <span className="text-slate-500 mr-1.5">Unrealized P&amp;L:</span>
                                                <strong className={Number(leg.unrealized_pnl) >= 0 ? 'text-emerald-400' : 'text-rose-400'}>
                                                  {money(leg.unrealized_pnl)}
                                                </strong>
                                              </div>
                                            </div>
                                          </div>

                                          {/* SL & Target Editor Grid */}
                                          <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-4 gap-4">
                                            {/* Stop Loss Config */}
                                            <div className={`rounded border p-3 ${slError ? 'border-rose-500/80 bg-rose-950/20' : 'border-slate-800 bg-slate-950/60'}`}>
                                              <div className="flex items-center justify-between mb-1.5">
                                                <div>
                                                  <span className="font-medium text-slate-300">Stop Loss</span>
                                                  <span className="ml-1 text-[10px] text-slate-400">
                                                    ({isBuy ? '<' : '>'} ₹{currentPrice.toFixed(2)})
                                                  </span>
                                                </div>
                                                <select
                                                  value={legRiskDraft.sl_type}
                                                  onChange={e => setLegRiskDraft({ ...legRiskDraft, sl_type: e.target.value as 'pct' | 'pts' })}
                                                  className="rounded border border-slate-700 bg-slate-900 px-1.5 py-0.5 text-[11px] text-white"
                                                >
                                                  <option value="pct">%</option>
                                                  <option value="pts">pts</option>
                                                </select>
                                              </div>
                                              <input
                                                type="number"
                                                min="0"
                                                step="0.1"
                                                placeholder={legRiskDraft.sl_type === 'pct' ? 'e.g. 25%' : 'e.g. 30 pts'}
                                                value={legRiskDraft.sl_value}
                                                onChange={e => setLegRiskDraft({ ...legRiskDraft, sl_value: e.target.value })}
                                                className={`w-full rounded border px-2 py-1.5 text-xs text-white ${slError ? 'border-rose-500 bg-rose-950/40 text-rose-200' : 'border-slate-700 bg-slate-900'}`}
                                              />
                                              {effSlPrice != null && (
                                                <div className={`mt-1.5 text-[11px] font-medium ${slError ? 'text-rose-400' : 'text-slate-300'}`}>
                                                  Calculated Trigger: ≈ ₹{effSlPrice.toFixed(2)}
                                                </div>
                                              )}
                                              {slError && (
                                                <p className="mt-1 text-[10px] font-semibold text-rose-400 leading-tight">
                                                  ⚠️ {slError}
                                                </p>
                                              )}
                                            </div>

                                            {/* Target / Take Profit Config */}
                                            <div className={`rounded border p-3 ${tpError ? 'border-rose-500/80 bg-rose-950/20' : 'border-slate-800 bg-slate-950/60'}`}>
                                              <div className="flex items-center justify-between mb-1.5">
                                                <div>
                                                  <span className="font-medium text-slate-300">Target / TP</span>
                                                  <span className="ml-1 text-[10px] text-slate-400">
                                                    ({isBuy ? '>' : '<'} ₹{currentPrice.toFixed(2)})
                                                  </span>
                                                </div>
                                                <select
                                                  value={legRiskDraft.tp_type}
                                                  onChange={e => setLegRiskDraft({ ...legRiskDraft, tp_type: e.target.value as 'pct' | 'pts' })}
                                                  className="rounded border border-slate-700 bg-slate-900 px-1.5 py-0.5 text-[11px] text-white"
                                                >
                                                  <option value="pct">%</option>
                                                  <option value="pts">pts</option>
                                                </select>
                                              </div>
                                              <input
                                                type="number"
                                                min="0"
                                                step="0.1"
                                                placeholder={legRiskDraft.tp_type === 'pct' ? 'e.g. 50%' : 'e.g. 60 pts'}
                                                value={legRiskDraft.tp_value}
                                                onChange={e => setLegRiskDraft({ ...legRiskDraft, tp_value: e.target.value })}
                                                className={`w-full rounded border px-2 py-1.5 text-xs text-white ${tpError ? 'border-rose-500 bg-rose-950/40 text-rose-200' : 'border-slate-700 bg-slate-900'}`}
                                              />
                                              {effTpPrice != null && (
                                                <div className={`mt-1.5 text-[11px] font-medium ${tpError ? 'text-rose-400' : 'text-emerald-300'}`}>
                                                  Calculated Trigger: ≈ ₹{effTpPrice.toFixed(2)}
                                                </div>
                                              )}
                                              {tpError && (
                                                <p className="mt-1 text-[10px] font-semibold text-rose-400 leading-tight">
                                                  ⚠️ {tpError}
                                                </p>
                                              )}
                                            </div>

                                            {/* Direct Exact Price Overrides */}
                                            <div className="rounded border border-slate-800 bg-slate-950/60 p-3">
                                              <span className="block font-medium text-slate-300 mb-1.5">Exact Price Overrides (₹)</span>
                                              <div className="space-y-1.5">
                                                <input
                                                  type="number"
                                                  min="0.05"
                                                  step="0.05"
                                                  placeholder={`Exact SL (${isBuy ? '<' : '>'} ₹${currentPrice.toFixed(2)})`}
                                                  value={legRiskDraft.stop_loss_price}
                                                  onChange={e => setLegRiskDraft({ ...legRiskDraft, stop_loss_price: e.target.value })}
                                                  className={`w-full rounded border px-2 py-1 text-xs text-white placeholder-slate-500 ${slError && legRiskDraft.stop_loss_price.trim() ? 'border-rose-500 bg-rose-950/40' : 'border-slate-700 bg-slate-900'}`}
                                                />
                                                <input
                                                  type="number"
                                                  min="0.05"
                                                  step="0.05"
                                                  placeholder={`Exact Target (${isBuy ? '>' : '<'} ₹${currentPrice.toFixed(2)})`}
                                                  value={legRiskDraft.target_price}
                                                  onChange={e => setLegRiskDraft({ ...legRiskDraft, target_price: e.target.value })}
                                                  className={`w-full rounded border px-2 py-1 text-xs text-white placeholder-slate-500 ${tpError && legRiskDraft.target_price.trim() ? 'border-rose-500 bg-rose-950/40' : 'border-slate-700 bg-slate-900'}`}
                                                />
                                              </div>
                                            </div>

                                            {/* Exit Leg Controls */}
                                            <div className="rounded border border-slate-800 bg-slate-950/60 p-3 flex flex-col justify-between">
                                              <span className="block font-medium text-slate-300 mb-1.5">Exit This Leg</span>
                                              <div>
                                                <label className="block text-[10px] text-slate-400 mb-1">Exit Lots (blank for all)</label>
                                                <input
                                                  type="number"
                                                  min="1"
                                                  step="1"
                                                  placeholder="All open lots"
                                                  value={legRiskDraft.exit_lots}
                                                  onChange={e => setLegRiskDraft({ ...legRiskDraft, exit_lots: e.target.value })}
                                                  className="w-full rounded border border-slate-700 bg-slate-900 px-2 py-1 text-xs text-white placeholder-slate-500"
                                                />
                                              </div>
                                              <button
                                                type="button"
                                                disabled={!detail.manual_controls_supported || manualActionBusy || manualExitPending}
                                                onClick={() => void submitManualAction(
                                                  {
                                                    action: 'exit',
                                                    scope: 'leg',
                                                    leg_id: leg.leg_id ?? legKey,
                                                    ...(legRiskDraft.exit_lots.trim()
                                                      ? { quantity: Number(legRiskDraft.exit_lots) * Number(leg.lot_size || 1) }
                                                      : {}),
                                                  },
                                                  `Exit ${legRiskDraft.exit_lots.trim() ? `${legRiskDraft.exit_lots} lots of` : 'entire'} Leg ${legKey} at the next fresh market quote?`
                                                )}
                                                className="mt-2 w-full rounded border border-rose-500/40 bg-rose-500/20 py-1.5 text-xs font-semibold text-rose-200 hover:bg-rose-500/30 transition-colors"
                                              >
                                                Exit This Leg Now
                                              </button>
                                            </div>
                                          </div>

                                          {/* Bottom Bar: Save Button & Info */}
                                          <div className="flex flex-wrap items-center justify-between border-t border-slate-800 pt-3 gap-2">
                                            <span className="text-[11px] text-slate-400">
                                              * Changes apply strictly to this open trade. Saved strategy template remains unchanged.
                                            </span>
                                            <div className="flex items-center gap-2">
                                              <button
                                                type="button"
                                                onClick={() => {
                                                  setSelectedOrderLegId(null)
                                                  setLegRiskDraft(null)
                                                }}
                                                className="rounded border border-slate-700 px-3 py-1.5 text-xs text-slate-300 hover:bg-slate-800"
                                              >
                                                Close Panel
                                              </button>
                                              <button
                                                type="button"
                                                disabled={!detail.manual_controls_supported || manualActionBusy || !isLegRiskValid}
                                                title={!isLegRiskValid ? 'Fix invalid SL / Target direction before saving' : undefined}
                                                onClick={() => {
                                                  if (!isLegRiskValid) return
                                                  const payload: Record<string, unknown> = {
                                                    action: 'update_trade_risk',
                                                    scope: 'leg',
                                                    leg_id: leg.leg_id ?? legKey,
                                                    sl_type: legRiskDraft.sl_type,
                                                    ...(legRiskDraft.sl_type === 'pts'
                                                      ? { sl_pts: Number(legRiskDraft.sl_value || 0) }
                                                      : { sl_pct: Number(legRiskDraft.sl_value || 0) }),
                                                    tp_type: legRiskDraft.tp_type,
                                                    ...(legRiskDraft.tp_type === 'pts'
                                                      ? { tp_pts: Number(legRiskDraft.tp_value || 0) }
                                                      : { tp_pct: Number(legRiskDraft.tp_value || 0) }),
                                                    ...(legRiskDraft.stop_loss_price.trim()
                                                      ? { stop_loss_price: Number(legRiskDraft.stop_loss_price) }
                                                      : {}),
                                                    ...(legRiskDraft.target_price.trim()
                                                      ? { target_price: Number(legRiskDraft.target_price) }
                                                      : {}),
                                                  }
                                                  void submitManualAction(payload, `Save Leg ${legKey} SL / Target for this trade only?`)
                                                }}
                                                className={`rounded border px-4 py-1.5 text-xs font-semibold transition-colors ${isLegRiskValid ? 'border-emerald-500/50 bg-emerald-500/20 text-emerald-200 hover:bg-emerald-500/30 cursor-pointer' : 'border-slate-700 bg-slate-800 text-slate-500 cursor-not-allowed'}`}
                                              >
                                                Save Leg SL &amp; Target
                                              </button>
                                            </div>
                                          </div>
                                        </div>
                                      </td>
                                    </tr>
                                  )}
                                </Fragment>
                              )
                            })}
                          </tbody>
                        </table>
                        <p className="mt-2 text-[10px] text-slate-500">
                          Per-leg P&amp;L is gross, before exit charges. Click any open leg row to expand its SL/Target controls and live premium details.
                        </p>
                      </div>
                    ) : (
                      <p className="text-xs text-slate-500">
                        Per-leg details are unavailable for this order; no leg fills were recorded.
                      </p>
                    )}
                  </div>
                )}</div>
              <p className="text-[11px] text-slate-500">Pause prevents new entries while an open position continues to be monitored. Stop halts runtime processing and retains the position and history; check any open live broker position before stopping.</p>
            </section>
          )}
        </>
      )}
    </div>
  )
}

function Metric({ label, value, positive }: { label: string; value: string; positive?: boolean }) {
  return <div><span className="block text-[10px] uppercase text-slate-500">{label}</span><span className={`text-xs font-bold ${positive === undefined ? 'text-white' : positive ? 'text-emerald-300' : 'text-rose-300'}`}>{value}</span></div>
}

function MetricCard({ label, value, positive }: { label: string; value: string; positive?: boolean }) {
  const positiveIcon = positive === undefined ? null : positive ? <ArrowUpRight size={13} /> : <ArrowDownRight size={13} />
  return <div className="rounded-lg border border-slate-800 bg-slate-950/60 p-3"><span className="block text-[10px] uppercase text-slate-500">{label}</span><span className={`mt-1 flex items-center gap-1 text-sm font-bold ${positive === undefined ? 'text-white' : positive ? 'text-emerald-300' : 'text-rose-300'}`}>{positiveIcon}{value}</span></div>
}
