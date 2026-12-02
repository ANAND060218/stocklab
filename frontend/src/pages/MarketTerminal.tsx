import { useEffect, useRef, useState } from 'react'
import { createChart, ColorType, IChartApi, ISeriesApi, SeriesMarker, UTCTimestamp } from 'lightweight-charts'
import { RefreshCw, TrendingUp, TrendingDown, Layers, Eye, EyeOff, Plus, Search, X } from 'lucide-react'
import {
  IndicatorSetting,
  alignIndicatorPointsToCandles,
  indicatorChartSeriesNames,
  indicatorDisplayName,
  indicatorSeriesNames,
  indicatorEventMarkerNames,
  INDICATOR_PRESETS,
  INDICATOR_TYPES,
  loadIndicatorSettings,
  saveIndicatorSettings,
  subscribeIndicatorSettings,
} from '../indicators'
import IndicatorPanels, { IndicatorChartSeries } from '../components/IndicatorPanels'
import ChartTimeScaleSync from '../components/ChartTimeScaleSync'
import useChartIndicators from '../hooks/useChartIndicators'
import { subscribeMarket } from '../services/marketSocket'
import { getCachedJson } from '../services/api'
import { formatMarketPrice } from '../utils/marketPrice'

const IST_OFFSET_SECONDS = 19_800

interface IndicatorState {
  ltp: number
  change: number
  change_pct: number
  rsi: number
  ema9: number
  ema21: number
  supertrend: number
  status: string
  configured?: Record<string, number>
}

interface IndicatorDataStatus {
  id: string
  type: string
  status: string
  source: string
  message: string
}

interface MarketDataProvenance {
  source_type?: string
  provider?: string
  retrieved_at?: string
  timestamp_timezone?: string
  session_id_convention?: string
  is_approximation?: boolean
  volume_source?: string
  volume_fallback_error?: string | null
  volume_is_approximation?: boolean
}

interface VolumeProfileSnapshot {
  bins: { price: number; volume: number }[]
  poc: number | null
  vah: number | null
  val: number | null
  bin_size: number
  profile_mode: string
  data_quality: string
}

interface OrderFlowSnapshot {
  timestamp: string | number | null
  bid_levels: { price: number; quantity: number }[]
  ask_levels: { price: number; quantity: number }[]
  bid_volume: number
  ask_volume: number
  imbalance: number | null
  bid_ask_ratio: number | null
  data_provenance: { provider: string; aggregation: string; is_approximation: boolean }
}

interface ChartCandle {
  time: number
  session_id?: string
  open: number
  close: number
  volume?: number
  high: number
  low: number
  indicator_values: Record<string, number | null>
}

const INSTRUMENTS_LIST = [
  { group: 'Major Indices', items: [
    { label: 'NIFTY 50 (NSE Index)', value: 'NIFTY 50' },
    { label: 'BANK NIFTY (NSE Index)', value: 'BANK NIFTY' },
    { label: 'SENSEX (BSE Index)', value: 'SENSEX' },
    { label: 'FIN NIFTY (NSE Index)', value: 'FIN NIFTY' },
  ]},
  { group: 'Top Liquid Stocks', items: [
    { label: 'RELIANCE (Reliance Industries)', value: 'RELIANCE' },
    { label: 'HDFCBANK (HDFC Bank)', value: 'HDFCBANK' },
    { label: 'ICICIBANK (ICICI Bank)', value: 'ICICIBANK' },
    { label: 'BHARTIARTL (Bharti Airtel)', value: 'BHARTIARTL' },
    { label: 'TCS (Tata Consultancy Services)', value: 'TCS' },
    { label: 'INFY (Infosys)', value: 'INFY' },
    { label: 'SBIN (State Bank of India)', value: 'SBIN' },
    { label: 'LT (Larsen & Toubro)', value: 'LT' },
    { label: 'AXISBANK (Axis Bank)', value: 'AXISBANK' },
    { label: 'KOTAKBANK (Kotak Bank)', value: 'KOTAKBANK' },
    { label: 'BAJFINANCE (Bajaj Finance)', value: 'BAJFINANCE' },
    { label: 'MARUTI (Maruti Suzuki)', value: 'MARUTI' },
    { label: 'TITAN (Titan Company)', value: 'TITAN' },
    { label: 'SUNPHARMA (Sun Pharma)', value: 'SUNPHARMA' },
    { label: 'ITC (ITC Ltd)', value: 'ITC' },
    { label: 'TATASTEEL (Tata Steel)', value: 'TATASTEEL' },
  ]}
]

export default function MarketTerminal() {
  const chartContainerRef = useRef<HTMLDivElement>(null)
  const chartRef = useRef<IChartApi | null>(null)
  const candleSeriesRef = useRef<ISeriesApi<'Candlestick'> | null>(null)
  const volumeSeriesRef = useRef<ISeriesApi<'Histogram'> | null>(null)
  const indicatorSeriesRef = useRef<Map<string, ISeriesApi<'Line'>>>(new Map())
  const chartCandlesRef = useRef<ChartCandle[]>([])
  const [timeScaleSync] = useState(() => new ChartTimeScaleSync())

  const [symbol, setSymbol] = useState<string>('NIFTY 50')
  const [timeframe, setTimeframe] = useState<string>('5m')
  const [days, setDays] = useState<number>(5)
  const [loading, setLoading] = useState<boolean>(false)
  const [autoRefresh, setAutoRefresh] = useState<boolean>(true)
  const [indicators, setIndicators] = useState<IndicatorState>({
    ltp: 0,
    change: 0,
    change_pct: 0,
    rsi: 50,
    ema9: 0,
    ema21: 0,
    supertrend: 0,
    status: 'neutral'
  })

  // Indicator Visibility States
  const [showCandles, setShowCandles] = useState<boolean>(true)
  const [showVolume, setShowVolume] = useState<boolean>(true)
  const [indicatorSettings, setIndicatorSettings] = useState<IndicatorSetting[]>(loadIndicatorSettings)
  const [hiddenIndicators, setHiddenIndicators] = useState<Set<string>>(new Set())
  const [indicatorPanelSeries, setIndicatorPanelSeries] = useState<IndicatorChartSeries[]>([])
  const [chartCandles, setChartCandles] = useState<ChartCandle[]>([])
  const [indicatorDataStatus, setIndicatorDataStatus] = useState<IndicatorDataStatus[]>([])
  const [dataProvenance, setDataProvenance] = useState<MarketDataProvenance>({})
  const [indicatorProfiles, setIndicatorProfiles] = useState<Record<string, VolumeProfileSnapshot>>({})
  const [orderFlowSnapshot, setOrderFlowSnapshot] = useState<OrderFlowSnapshot | null>(null)
  const [orderFlowError, setOrderFlowError] = useState('')
  const [indicatorPickerOpen, setIndicatorPickerOpen] = useState(false)
  const [indicatorSearch, setIndicatorSearch] = useState('')
  const [indicatorMessage, setIndicatorMessage] = useState('')
  const historyRequestRef = useRef<AbortController | null>(null)
  const { result: liveIndicatorResult, error: liveIndicatorError } = useChartIndicators(
    chartCandles,
    indicatorSettings,
    0,
    500,
    `${symbol}|${timeframe}|${days}`,
  )

  useEffect(() => {
    if (!liveIndicatorResult) return

    const candleTimes = chartCandles.map((candle) => candle.time)
    const overlays = indicatorSettings.filter((setting) =>
      setting.enabled && (
        INDICATOR_TYPES.find((type) => type.type === setting.type)?.overlay
        || ['VOLUME_SMA', 'VOLUME_EMA'].includes(setting.type)
      )
    )
    for (const setting of overlays) {
      for (const name of indicatorChartSeriesNames(setting)) {
        const chartSeries = indicatorSeriesRef.current.get(name)
        const calculatedSeries = liveIndicatorResult.indicator_series.find((item) => item.name === name)
        if (!chartSeries || !calculatedSeries) continue
        chartSeries.setData(alignIndicatorPointsToCandles(
          calculatedSeries.points,
          candleTimes,
          setting,
          name,
        ).map((point) => ({ ...point, time: point.time as UTCTimestamp })))
      }
    }

    const panelNames = new Set(indicatorSettings
      .filter((setting) => setting.enabled
        && !INDICATOR_TYPES.find((type) => type.type === setting.type)?.overlay
        && !['VOLUME_SMA', 'VOLUME_EMA'].includes(setting.type))
      .flatMap(indicatorChartSeriesNames))
    setIndicatorPanelSeries(liveIndicatorResult.indicator_series.filter((item) => panelNames.has(item.name)))
    setIndicatorDataStatus(liveIndicatorResult.indicator_status)
    if (liveIndicatorResult.indicator_profiles) {
      setIndicatorProfiles(liveIndicatorResult.indicator_profiles)
    }

    const latestTime = candleTimes[candleTimes.length - 1]
    const latestValues: Record<string, number> = {}
    for (const series of liveIndicatorResult.indicator_series) {
      const latestPoint = [...series.points].reverse().find((point) => point.time === latestTime)
      if (latestPoint && Number.isFinite(latestPoint.value)) latestValues[series.name] = latestPoint.value
    }
    const latestForSetting = (type: string, period: number | undefined, previous: number) => {
      const setting = indicatorSettings.find((item) =>
        item.enabled && item.type === type && (period == null || item.period === period)
      )
      const name = setting && indicatorChartSeriesNames(setting)[0]
      return name && latestValues[name] != null ? latestValues[name] : previous
    }
    setIndicators((previous) => ({
      ...previous,
      rsi: latestForSetting('RSI', undefined, previous.rsi),
      ema9: latestForSetting('EMA', 9, previous.ema9),
      ema21: latestForSetting('EMA', 21, previous.ema21),
      supertrend: latestForSetting('SUPERTREND', undefined, previous.supertrend),
      configured: { ...previous.configured, ...latestValues },
    }))
  }, [liveIndicatorResult, chartCandles, indicatorSettings])

  useEffect(() => {
    if (liveIndicatorError) {
      setIndicatorMessage(`Live indicator refresh failed: ${liveIndicatorError}`)
    }
  }, [liveIndicatorError])

  useEffect(() => {
    const candleSeries = candleSeriesRef.current
    if (!candleSeries || chartCandles.length === 0) return
    const markers: SeriesMarker<UTCTimestamp>[] = []
    const calculatedValues = new Map<string, Map<number, number>>()
    for (const series of liveIndicatorResult?.indicator_series || []) {
      calculatedValues.set(series.name, new Map(series.points.map((point) => [point.time, point.value])))
    }
    for (const setting of indicatorSettings.filter((item) => item.enabled)) {
      for (const name of indicatorEventMarkerNames(setting)) {
        if (hiddenIndicators.has(name)) continue
        for (const candle of chartCandles) {
          const value = calculatedValues.has(name)
            ? calculatedValues.get(name)?.get(candle.time)
            : candle.indicator_values?.[name]
          const isSwing = setting.type === 'SWING_STRUCTURE'
          if (isSwing ? !Number.isFinite(value) : value !== 1) continue
          const bullish = /Bullish|Demand|Low|Below/.test(name)
          const text = name.includes('CHoCH') ? (bullish ? 'CHoCH +' : 'CHoCH -')
            : name.includes('BOS') ? (bullish ? 'BOS +' : 'BOS -')
              : name.includes('Sweep') ? (name.includes('Above') ? 'Sweep H' : 'Sweep L')
                : name.includes('FVG') ? (bullish ? 'FVG +' : 'FVG -')
                  : name.includes('Order Block') ? (bullish ? 'OB +' : 'OB -')
                    : name.includes('Equal High') ? 'EQH'
                      : name.includes('Equal Low') ? 'EQL'
                        : name.includes('Swing High') ? 'SH'
                          : name.includes('Swing Low') ? 'SL'
                            : name.includes('Fractal High') ? 'FH'
                              : name.includes('Fractal Low') ? 'FL' : 'ZZ'
          markers.push({
            time: candle.time as UTCTimestamp,
            position: bullish ? 'belowBar' : 'aboveBar',
            color: setting.color,
            shape: bullish ? 'arrowUp' : 'arrowDown',
            text,
          })
        }
      }
    }
    markers.sort((a, b) => Number(a.time) - Number(b.time))
    candleSeries.setMarkers(markers)
  }, [chartCandles, indicatorSettings, hiddenIndicators, liveIndicatorResult])

  // Initialize Lightweight Chart
  useEffect(() => {
    if (!chartContainerRef.current) return

    const chart = createChart(chartContainerRef.current, {
      layout: {
        background: { type: ColorType.Solid, color: '#090e1a' },
        textColor: '#94a3b8',
      },
      grid: {
        vertLines: { color: '#161f38' },
        horzLines: { color: '#161f38' },
      },
      timeScale: {
        timeVisible: true,
        secondsVisible: false,
        borderColor: '#1e293b',
      },
      rightPriceScale: {
        borderColor: '#1e293b',
      },
      crosshair: {
        mode: 1,
      },
      width: chartContainerRef.current.clientWidth,
      height: 480,
    })

    const candleSeries = chart.addCandlestickSeries({
      upColor: '#10b981',
      downColor: '#ef4444',
      borderDownColor: '#ef4444',
      borderUpColor: '#10b981',
      wickDownColor: '#ef4444',
      wickUpColor: '#10b981',
    })

    const volumeSeries = chart.addHistogramSeries({
      color: '#3b82f6',
      priceFormat: { type: 'volume' },
      priceScaleId: '',
    })
    volumeSeries.priceScale().applyOptions({
      scaleMargins: { top: 0.8, bottom: 0 },
    })

    chartRef.current = chart
    candleSeriesRef.current = candleSeries
    volumeSeriesRef.current = volumeSeries
    const unregisterSync = timeScaleSync.register(chart, candleSeries)

    const handleResize = () => {
      if (chartContainerRef.current && chartRef.current) {
        chartRef.current.applyOptions({ width: chartContainerRef.current.clientWidth })
      }
    }

    window.addEventListener('resize', handleResize)

    return () => {
      window.removeEventListener('resize', handleResize)
      unregisterSync()
      indicatorSeriesRef.current.clear()
      chart.remove()
    }
  }, [])

  // Initial full load (loads full history and fits chart)
  const loadInitialData = async () => {
    historyRequestRef.current?.abort()
    const controller = new AbortController()
    historyRequestRef.current = controller
    setLoading(true)
    try {
      const encSym = encodeURIComponent(symbol)
      const params = new URLSearchParams({
        timeframe,
        days: String(days),
        indicator_config: JSON.stringify(indicatorSettings),
      })
      const data = await getCachedJson<any>(
        `/api/market/candles/${encSym}?${params}`,
        { signal: controller.signal, ttlMs: 3000 },
      )
      if (controller.signal.aborted) return
      setIndicatorDataStatus(data.indicator_status || [])
      setDataProvenance(data.data_provenance || {})
      setIndicatorProfiles(data.indicator_profiles || {})
      const loadedCandles = data.candles || []
      chartCandlesRef.current = loadedCandles
      setChartCandles(loadedCandles)
      const panelSeries = indicatorSettings
        .filter((setting) => setting.enabled
          && !INDICATOR_TYPES.find((type) => type.type === setting.type)?.overlay
          && !['VOLUME_SMA', 'VOLUME_EMA'].includes(setting.type))
        .flatMap((setting) => indicatorChartSeriesNames(setting).map((name) => ({
          name,
          color: setting.color,
          histogram: setting.type === 'AWESOME' || name.includes('Histogram'),
          timeScaleTimes: data.candles.map((c: any) => c.time),
          points: alignIndicatorPointsToCandles(data.candles
            .filter((c: any) => Number.isFinite(c.indicator_values?.[name]))
            .map((c: any) => ({ time: c.time, value: c.indicator_values[name] })),
          data.candles.map((c: any) => c.time),
          setting,
          name),
        })))
      setIndicatorPanelSeries(panelSeries)

      if (data.candles && data.candles.length > 0 && candleSeriesRef.current) {
        const formattedCandles = data.candles.map((c: any) => ({
          time: c.time as UTCTimestamp,
          open: c.open,
          high: c.high,
          low: c.low,
          close: c.close,
        }))
        candleSeriesRef.current.setData(formattedCandles)

        if (volumeSeriesRef.current) {
          const formattedVols = data.candles.map((c: any) => ({
            time: c.time as UTCTimestamp,
            value: c.volume ?? 0,
            color: c.close >= c.open ? 'rgba(16, 185, 129, 0.25)' : 'rgba(239, 68, 68, 0.25)'
          }))
          volumeSeriesRef.current.setData(formattedVols)
        }

        const enabledOverlays = indicatorSettings.filter((setting) =>
          setting.enabled && (
            INDICATOR_TYPES.find((type) => type.type === setting.type)?.overlay
            || ['VOLUME_SMA', 'VOLUME_EMA'].includes(setting.type)
          )
        )
        const activeNames = new Set(enabledOverlays.flatMap(indicatorChartSeriesNames))
        for (const [name, series] of indicatorSeriesRef.current) {
          if (!activeNames.has(name)) {
            chartRef.current?.removeSeries(series)
            indicatorSeriesRef.current.delete(name)
          }
        }
        for (const setting of enabledOverlays) {
          for (const name of indicatorChartSeriesNames(setting)) {
            let series = indicatorSeriesRef.current.get(name)
            if (!series && chartRef.current) {
              series = chartRef.current.addLineSeries({
                priceScaleId: ['VOLUME_SMA', 'VOLUME_EMA'].includes(setting.type) ? '' : 'right',
                color: name.includes('POC')
                  ? '#facc15'
                  : name.includes('VAH')
                    ? '#22c55e'
                    : name.includes('VAL')
                      ? '#ef4444'
                      : name.includes('Upper Band')
                        ? '#fbbf24'
                        : name.includes('Lower Band')
                          ? '#f59e0b'
                          : setting.color,
                lineWidth: 2,
                title: name,
                priceLineVisible: false,
              })
              indicatorSeriesRef.current.set(name, series)
            }
            series?.applyOptions({
              color: name.includes('POC')
                ? '#facc15'
                : name.includes('VAH')
                  ? '#22c55e'
                  : name.includes('VAL')
                    ? '#ef4444'
                    : name.includes('Upper Band')
                      ? '#fbbf24'
                      : name.includes('Lower Band')
                        ? '#f59e0b'
                        : setting.color,
              visible: !hiddenIndicators.has(name),
            })
            series?.setData(alignIndicatorPointsToCandles(
              data.candles
                .filter((c: any) => Number.isFinite(c.indicator_values?.[name]))
                .map((c: any) => ({ time: c.time, value: c.indicator_values[name] })),
              data.candles.map((c: any) => c.time),
              setting,
              name,
            ).map((point) => ({ ...point, time: point.time as UTCTimestamp })))
          }
        }

        chartRef.current?.timeScale().fitContent()
      }

      if (data.indicators) {
        setIndicators(data.indicators)
      }
    } catch (err: any) {
      if (err?.name !== 'AbortError') {
        console.error('Failed to load initial market data:', err)
      }
    } finally {
      if (historyRequestRef.current === controller) {
        historyRequestRef.current = null
        setLoading(false)
      }
    }
  }

  // Load once on symbol/timeframe/days change
  useEffect(() => {
    void loadInitialData()
    return () => {
      historyRequestRef.current?.abort()
      historyRequestRef.current = null
    }
  }, [symbol, timeframe, days, indicatorSettings])

  useEffect(() => subscribeIndicatorSettings(() => {
    setIndicatorSettings(loadIndicatorSettings())
  }), [])

  useEffect(() => {
    if (!autoRefresh) return
    return subscribeMarket(symbol, tick => {
      const price = Number(tick.price)
      if (!Number.isFinite(price) || price <= 0) return
      setIndicators(previous => ({
        ...previous,
        ltp: price,
        change: tick.change ?? previous.change,
        change_pct: tick.change_pct ?? previous.change_pct,
        status: tick.change == null ? previous.status : tick.change >= 0 ? 'bullish' : 'bearish',
      }))

      const candles = chartCandlesRef.current
      const last = candles[candles.length - 1]
      if (!last || !candleSeriesRef.current) return
      const today = new Intl.DateTimeFormat('en-CA', { timeZone: 'Asia/Kolkata' }).format(new Date())
      const liveCandle = tick.candles?.[timeframe]
      const timeframeSeconds = ({
        '1m': 60, '3m': 180, '5m': 300, '10m': 600,
        '15m': 900, '30m': 1800, '1h': 3600, '1d': 86400,
      } as Record<string, number>)[timeframe] || 300
      const receivedAt = Date.parse(tick.quote_timestamp)
      const epoch = Math.floor((Number.isFinite(receivedAt) ? receivedAt : Date.now()) / 1000)
      const bucket = liveCandle
        ? liveCandle.time + IST_OFFSET_SECONDS
        : Math.floor((epoch + IST_OFFSET_SECONDS) / timeframeSeconds) * timeframeSeconds
      if (bucket < last.time) return

      const startsNewBar = bucket > last.time
      const nextCandle: ChartCandle = startsNewBar
        ? {
          time: bucket,
          session_id: today,
          open: liveCandle?.open ?? price,
          high: liveCandle?.high ?? price,
          low: liveCandle?.low ?? price,
          close: liveCandle?.close ?? price,
          volume: liveCandle?.volume ?? 0,
          indicator_values: {},
        }
        : {
          ...last,
          high: liveCandle?.high ?? Math.max(last.high, price),
          low: liveCandle?.low ?? Math.min(last.low, price),
          close: liveCandle?.close ?? price,
          volume: liveCandle?.volume ?? last.volume,
        }
      const nextCandles = startsNewBar
        ? [...candles, nextCandle]
        : [...candles.slice(0, -1), nextCandle]
      chartCandlesRef.current = nextCandles
      setChartCandles(nextCandles)
      candleSeriesRef.current.update({
        time: bucket as UTCTimestamp,
        open: nextCandle.open ?? liveCandle?.open ?? price,
        high: nextCandle.high,
        low: nextCandle.low,
        close: nextCandle.close ?? price,
      })
      volumeSeriesRef.current?.update({
        time: bucket as UTCTimestamp,
        value: nextCandle.volume ?? 0,
        color: (nextCandle.close ?? price) >= (nextCandle.open ?? price)
          ? 'rgba(16, 185, 129, 0.25)'
          : 'rgba(239, 68, 68, 0.25)',
      })
    })
  }, [symbol, timeframe, autoRefresh])

  useEffect(() => {
    const needsDepth = indicatorSettings.some(
      setting => setting.enabled && setting.type === 'BID_ASK_IMBALANCE',
    )
    if (!needsDepth) {
      setOrderFlowSnapshot(null)
      setOrderFlowError('')
      return
    }

    let active = true
    let refreshTimer: number | undefined
    const controller = new AbortController()
    const encSym = encodeURIComponent(symbol)
    const refreshOrderFlow = async () => {
      try {
        const response = await fetch(`/api/market/order-flow/${encSym}`, { signal: controller.signal })
        if (!response.ok) {
          const errorBody = await response.json().catch(() => ({}))
          throw new Error(errorBody.detail || `Upstox order book unavailable (HTTP ${response.status}).`)
        }
        const snapshot = await response.json()
        if (!active) return
        setOrderFlowSnapshot(snapshot)
        setOrderFlowError('')
      } catch (reason) {
        if (!active || (reason instanceof Error && reason.name === 'AbortError')) return
        setOrderFlowSnapshot(null)
        setOrderFlowError(reason instanceof Error ? reason.message : 'Could not load Upstox order book.')
      } finally {
        if (active && autoRefresh) {
          refreshTimer = window.setTimeout(() => void refreshOrderFlow(), 2000)
        }
      }
    }
    void refreshOrderFlow()
    return () => {
      active = false
      if (refreshTimer != null) window.clearTimeout(refreshTimer)
      controller.abort()
    }
  }, [symbol, indicatorSettings, autoRefresh])

  const toggleSeries = (type: string) => {
    switch (type) {
      case 'candles':
        setShowCandles(!showCandles)
        candleSeriesRef.current?.applyOptions({ visible: !showCandles })
        break
      case 'volume':
        setShowVolume(!showVolume)
        volumeSeriesRef.current?.applyOptions({ visible: !showVolume })
        break
      default: {
        const series = indicatorSeriesRef.current.get(type)
        if (series) {
          const visible = hiddenIndicators.has(type)
          setHiddenIndicators((current) => {
            const next = new Set(current)
            if (visible) next.delete(type)
            else next.add(type)
            return next
          })
          series.applyOptions({ visible })
        }
      }
    }
  }

  const addIndicator = (preset: IndicatorSetting) => {
    const presetNames = indicatorSeriesNames(preset)
    if (indicatorSettings.some((setting) =>
      setting.enabled
      && setting.type === preset.type
      && indicatorSeriesNames(setting).join('|') === presetNames.join('|')
    )) {
      setIndicatorMessage(`${indicatorDisplayName(preset)} is already on the chart.`)
      return
    }

    const setting = {
      ...preset,
      id: `${preset.type.toLowerCase()}-${Date.now()}-${Math.random().toString(36).slice(2, 7)}`,
      enabled: true,
    }
    const next = [...indicatorSettings, setting]
    setIndicatorSettings(next)
    saveIndicatorSettings(next)
    setIndicatorMessage(`${indicatorDisplayName(setting)} added to the chart.`)
    setIndicatorSearch('')
    setIndicatorPickerOpen(false)
  }

  const removeIndicator = (setting: IndicatorSetting) => {
    const names = indicatorSeriesNames(setting)
    const next = indicatorSettings.filter((item) => item.id !== setting.id)
    setIndicatorSettings(next)
    saveIndicatorSettings(next)
    setHiddenIndicators((current) => {
      const updated = new Set(current)
      names.forEach((name) => updated.delete(name))
      return updated
    })
    setIndicatorMessage(`${indicatorDisplayName(setting)} removed.`)
  }

  const toggleIndicatorVisibility = (setting: IndicatorSetting) => {
    const names = indicatorSeriesNames(setting)
    const isVisible = names.some((name) => !hiddenIndicators.has(name))
    setHiddenIndicators((current) => {
      const next = new Set(current)
      names.forEach((name) => {
        if (isVisible) next.add(name)
        else next.delete(name)
      })
      return next
    })
    names.forEach((name) => {
      const series = indicatorSeriesRef.current.get(name)
      series?.applyOptions({ visible: !isVisible })
    })
  }

  const filteredPresets = INDICATOR_PRESETS.filter((preset) => {
    const type = INDICATOR_TYPES.find((item) => item.type === preset.type)
    const query = indicatorSearch.trim().toLowerCase()
    return !query
      || indicatorDisplayName(preset).toLowerCase().includes(query)
      || preset.type.toLowerCase().includes(query)
      || type?.label.toLowerCase().includes(query)
      || type?.category.toLowerCase().includes(query)
  })

  return (
    <div className="space-y-5">
      {/* Top Header Card */}
      <div className="p-4 bg-slate-900 border border-slate-800 rounded-xl">
        <div className="flex flex-wrap items-center justify-between gap-4">
          <div className="flex items-center gap-4">
            <div>
              <div className="flex items-center gap-2">
                <span className="w-2.5 h-2.5 rounded-full bg-emerald-500 animate-pulse"></span>
                <h2 className="text-xl font-bold text-white tracking-tight">{symbol}</h2>
              </div>
              <p className="text-xs text-slate-400 mt-0.5">
                Live & Historical Candlestick Terminal • IST Indian Market Hours (09:15 - 15:30)
              </p>
            </div>

            <div className="flex items-baseline gap-2 pl-4 border-l border-slate-800">
              <span className="min-w-[10ch] whitespace-nowrap text-right text-2xl font-bold font-mono tabular-nums text-white">
                {indicators.ltp > 0 ? formatMarketPrice(indicators.ltp) : 'Loading...'}
              </span>
              <span className={`w-[20ch] shrink-0 whitespace-nowrap text-xs font-semibold font-mono tabular-nums flex items-center gap-0.5 ${indicators.change >= 0 ? 'text-emerald-400' : 'text-rose-400'}`}>
                {indicators.change >= 0 ? <TrendingUp size={14} /> : <TrendingDown size={14} />}
                {indicators.change >= 0 ? '+' : ''}{indicators.change.toFixed(2)} ({indicators.change_pct >= 0 ? '+' : ''}{indicators.change_pct.toFixed(2)}%)
              </span>
            </div>
          </div>

          {/* Controls: Symbol, Timeframe, Period */}
          <div className="flex flex-wrap items-center gap-3">
            <select
              value={symbol}
              onChange={(e) => setSymbol(e.target.value)}
              className="px-3 py-1.5 bg-slate-800 border border-slate-700 text-white rounded-lg text-xs font-medium focus:outline-none focus:border-indigo-500"
            >
              {INSTRUMENTS_LIST.map((grp) => (
                <optgroup key={grp.group} label={grp.group}>
                  {grp.items.map((it) => (
                    <option key={it.value} value={it.value}>{it.label}</option>
                  ))}
                </optgroup>
              ))}
            </select>

            <div className="flex items-center bg-slate-800 border border-slate-700 rounded-lg p-0.5 text-xs">
              {['1m', '5m', '15m', '1h', '1d'].map((tf) => (
                <button
                  key={tf}
                  onClick={() => setTimeframe(tf)}
                  className={`px-2.5 py-1 rounded transition ${timeframe === tf ? 'bg-indigo-600 text-white font-semibold' : 'text-slate-400 hover:text-white'}`}
                >
                  {tf}
                </button>
              ))}
            </div>

            <select
              value={days}
              onChange={(e) => setDays(Number(e.target.value))}
              className="px-3 py-1.5 bg-slate-800 border border-slate-700 text-white rounded-lg text-xs font-medium focus:outline-none focus:border-indigo-500"
            >
              <option value={1}>1 Day</option>
              <option value={5}>5 Days</option>
              <option value={15}>15 Days</option>
              <option value={30}>30 Days</option>
            </select>

            <button
              onClick={() => setAutoRefresh(!autoRefresh)}
              className={`flex items-center gap-1.5 px-3 py-1.5 rounded-lg border text-xs font-semibold transition ${
                autoRefresh
                  ? 'bg-emerald-500/10 border-emerald-500/30 text-emerald-400'
                  : 'bg-slate-800 border-slate-700 text-slate-400 hover:text-white'
              }`}
              title="Toggle Live Auto-Refresh every 3 seconds"
            >
              <span className={`w-2 h-2 rounded-full ${autoRefresh ? 'bg-emerald-400 animate-pulse' : 'bg-slate-500'}`}></span>
              {autoRefresh ? 'LIVE (3s)' : 'PAUSED'}
            </button>

            <button
              onClick={loadInitialData}
              disabled={loading}
              className="p-2 bg-slate-800 hover:bg-slate-700 border border-slate-700 text-slate-300 rounded-lg transition"
              title="Manual Full Refresh"
            >
              <RefreshCw size={14} className={loading ? 'animate-spin' : ''} />
            </button>
          </div>
        </div>
      </div>

      {/* Main Chart Card */}
      <div className="p-5 bg-slate-900 border border-slate-800 rounded-xl space-y-3">
        {/* Indicator Selection Legend / Toolbar */}
        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-800 pb-3">
          <div className="flex flex-wrap items-center gap-2 text-xs">
            <span className="text-slate-400 font-semibold flex items-center gap-1.5 mr-1">
              <Layers size={13} className="text-indigo-400" />
              Indicators:
            </span>

            {/* Candles Toggle */}
            <button
              onClick={() => toggleSeries('candles')}
              className={`flex items-center gap-1.5 px-2.5 py-1 rounded transition border ${showCandles ? 'bg-slate-800 text-white border-slate-600' : 'bg-transparent text-slate-500 border-slate-800 line-through'}`}
            >
              <span className="w-2 h-2 rounded-sm bg-emerald-400"></span>
              <span>Candles</span>
              {showCandles ? <Eye size={12} className="text-slate-400" /> : <EyeOff size={12} className="text-slate-600" />}
            </button>

            {indicatorSettings.filter((setting) => setting.enabled).flatMap((setting) => {
              const names = indicatorSeriesNames(setting)
              const visible = names.some((name) => !hiddenIndicators.has(name))
              const latestValues = names
                .map((name) => indicators.configured?.[name])
                .filter((value) => value != null)
                .slice(0, 1)
              return (
                <div
                  key={setting.id}
                  className={`flex items-center gap-1 rounded border px-1.5 py-1 ${visible ? 'border-slate-700 bg-slate-800 text-slate-200' : 'border-slate-800 text-slate-500'}`}
                  title={names.join(' / ')}
                >
                  <button
                    onClick={() => toggleIndicatorVisibility(setting)}
                    aria-label={`${visible ? 'Hide' : 'Show'} ${indicatorDisplayName(setting)}`}
                    className="flex items-center gap-1.5 px-1 hover:text-white"
                  >
                    <span className="h-2 w-2 rounded-full" style={{ backgroundColor: setting.color }} />
                    <span className={visible ? '' : 'line-through'}>
                      {indicatorDisplayName(setting)}
                      {latestValues.length ? ` (${Number(latestValues[0]).toFixed(2)})` : ''}
                    </span>
                    {visible
                      ? <Eye size={12} style={{ color: setting.color }} />
                      : <EyeOff size={12} className="text-slate-600" />}
                  </button>
                  <button
                    onClick={() => removeIndicator(setting)}
                    aria-label={`Remove ${indicatorDisplayName(setting)}`}
                    title={`Remove ${indicatorDisplayName(setting)}`}
                    className="rounded p-0.5 text-slate-500 hover:bg-rose-500/10 hover:text-rose-400"
                  >
                    <X size={12} />
                  </button>
                </div>
              )
            })}

            <div className="relative">
              <button
                onClick={() => {
                  setIndicatorPickerOpen((open) => !open)
                  setIndicatorMessage('')
                }}
                aria-expanded={indicatorPickerOpen}
                className="flex items-center gap-1.5 rounded border border-indigo-500/40 bg-indigo-500/10 px-2.5 py-1.5 font-semibold text-indigo-200 hover:bg-indigo-500/20"
              >
                <Plus size={13} /> Add indicator
              </button>
              {indicatorPickerOpen && (
                <div className="absolute left-0 top-full z-30 mt-2 w-72 sm:w-80 max-w-[calc(100vw-2rem)] rounded-xl border border-slate-700 bg-slate-950 p-3 shadow-2xl">
                  <label className="flex items-center gap-2 rounded-lg border border-slate-700 bg-slate-900 px-2.5 py-2">
                    <Search size={14} className="text-slate-500" />
                    <input
                      autoFocus
                      value={indicatorSearch}
                      onChange={(event) => setIndicatorSearch(event.target.value)}
                      placeholder="Search indicators or categories"
                      className="min-w-0 flex-1 bg-transparent text-xs text-white outline-none placeholder:text-slate-500"
                    />
                    <button
                      onClick={() => setIndicatorPickerOpen(false)}
                      aria-label="Close indicator picker"
                      className="text-slate-500 hover:text-white"
                    >
                      <X size={14} />
                    </button>
                  </label>
                  <div className="mt-2 max-h-72 overflow-y-auto">
                    {filteredPresets.length ? filteredPresets.map((preset) => {
                      const type = INDICATOR_TYPES.find((item) => item.type === preset.type)
                      const alreadyAdded = indicatorSettings.some((setting) =>
                        setting.enabled
                        && setting.type === preset.type
                        && indicatorSeriesNames(setting).join('|') === indicatorSeriesNames(preset).join('|')
                      )
                      return (
                        <button
                          key={preset.id}
                          onClick={() => addIndicator(preset)}
                          disabled={alreadyAdded}
                          className="flex w-full items-center justify-between gap-3 rounded-lg px-2.5 py-2 text-left hover:bg-slate-800 disabled:cursor-default disabled:opacity-45"
                        >
                          <span className="min-w-0">
                            <span className="block truncate text-xs font-medium text-slate-100">{indicatorDisplayName(preset)}</span>
                            <span className="mt-0.5 block text-[10px] text-slate-500">{type?.category} · {type?.overlay ? 'Chart overlay' : 'Indicator panel'}</span>
                          </span>
                          {alreadyAdded
                            ? <span className="text-[10px] text-slate-500">Added</span>
                            : <Plus size={14} className="shrink-0 text-indigo-300" />}
                        </button>
                      )
                    }) : (
                      <p className="px-2.5 py-4 text-center text-xs text-slate-500">No matching indicators.</p>
                    )}
                  </div>
                </div>
              )}
            </div>

            {/* Volume Toggle */}
            <button
              onClick={() => toggleSeries('volume')}
              className={`flex items-center gap-1.5 px-2.5 py-1 rounded transition border ${showVolume ? 'bg-slate-800 text-white border-blue-500/40' : 'bg-transparent text-slate-500 border-slate-800 line-through'}`}
            >
              <span className="w-2 h-2 rounded-sm bg-blue-400"></span>
              <span>Volume</span>
              {showVolume ? <Eye size={12} className="text-blue-400" /> : <EyeOff size={12} className="text-slate-600" />}
            </button>

          </div>

          <div className="flex items-center gap-3">
            {indicatorMessage && (
              <span role="status" className="text-[11px] text-slate-400">{indicatorMessage}</span>
            )}
            <button
              onClick={() => chartRef.current?.timeScale().fitContent()}
              className="px-2.5 py-1 bg-slate-800 hover:bg-slate-700 text-slate-300 rounded text-xs transition"
            >
              Reset Zoom
            </button>
          </div>
        </div>

        {indicatorDataStatus.some((item) => item.status !== 'available') && (
          <div className="flex flex-wrap gap-2" role="status" aria-label="Indicator data quality">
            {indicatorDataStatus.filter((item) => item.status !== 'available').map((item) => (
              <div
                key={`${item.id}:${item.type}`}
                className={`rounded-md border px-2.5 py-1.5 text-[10px] ${
                  item.status === 'unsupported' || item.status === 'needs_configuration'
                    ? 'border-amber-500/30 bg-amber-500/5 text-amber-200'
                    : 'border-sky-500/30 bg-sky-500/5 text-sky-200'
                }`}
                title={`${item.source}: ${item.message}`}
              >
                <span className="font-semibold">{item.type.replace(/_/g, ' ')} · {item.status.replace(/_/g, ' ')}</span>
                <span className="ml-1.5 text-slate-400">{item.message}</span>
              </div>
            ))}
          </div>
        )}
        {dataProvenance.provider && (
          <div className="text-[10px] text-slate-500">
            Candle source: {dataProvenance.provider} · {dataProvenance.source_type}
            {dataProvenance.timestamp_timezone ? ` · ${dataProvenance.timestamp_timezone}` : ''}
            {dataProvenance.volume_source ? ` · Volume: ${dataProvenance.volume_source}` : ''}
            {dataProvenance.volume_fallback_error
              ? ` · Futures-volume fallback unavailable: ${dataProvenance.volume_fallback_error}`
              : ''}
          </div>
        )}
        {indicatorSettings.some((setting) => setting.enabled && setting.type === 'BID_ASK_IMBALANCE') && (
          <section className="rounded-lg border border-slate-800 bg-slate-950/60 p-3">
            <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
              <div>
                <h3 className="text-xs font-semibold text-slate-200">Live Upstox bid-ask depth</h3>
                <p className="text-[10px] text-slate-500">
                  Aggregated actual quote depth; snapshot only, not historical order flow or trade-side CVD.
                </p>
              </div>
              {orderFlowSnapshot && (
                <div className="flex flex-wrap gap-3 text-[10px]">
                  <span className="text-emerald-300">Bid qty {orderFlowSnapshot.bid_volume.toLocaleString()}</span>
                  <span className="text-rose-300">Ask qty {orderFlowSnapshot.ask_volume.toLocaleString()}</span>
                  <span className="text-sky-300">
                    Imbalance {orderFlowSnapshot.imbalance === null ? '—' : `${(orderFlowSnapshot.imbalance * 100).toFixed(1)}%`}
                  </span>
                  <span className="text-slate-300">
                    Bid/ask {orderFlowSnapshot.bid_ask_ratio === null ? '—' : orderFlowSnapshot.bid_ask_ratio.toFixed(2)}
                  </span>
                  {orderFlowSnapshot.timestamp && (
                    <span className="text-slate-500">
                      {new Date(orderFlowSnapshot.timestamp).toLocaleTimeString('en-IN', { timeZone: 'Asia/Kolkata' })} IST
                    </span>
                  )}
                </div>
              )}
            </div>
            {orderFlowError ? (
              <p role="status" className="text-[11px] text-amber-300">{orderFlowError}</p>
            ) : orderFlowSnapshot ? (
              <div className="grid gap-3 text-[10px] sm:grid-cols-2">
                {([
                  { label: 'Bid depth', levels: orderFlowSnapshot.bid_levels, color: 'text-emerald-300' },
                  { label: 'Ask depth', levels: orderFlowSnapshot.ask_levels, color: 'text-rose-300' },
                ]).map(({ label, levels, color }) => (
                  <div key={label} className="space-y-1">
                    <div className={`font-semibold ${color}`}>{label}</div>
                    {levels.map((level, index) => (
                      <div key={`${level.price}:${index}`} className="flex justify-between text-slate-400">
                        <span>{level.price.toFixed(2)}</span>
                        <span>{level.quantity.toLocaleString()}</span>
                      </div>
                    ))}
                  </div>
                ))}
              </div>
            ) : (
              <p className="text-[11px] text-slate-500">Waiting for the first Upstox order-book snapshot.</p>
            )}
          </section>
        )}

        {/* Chart Canvas */}
        <div className="relative w-full rounded-lg overflow-hidden border border-slate-800/80 bg-[#090e1a]">
          <div ref={chartContainerRef} className="w-full h-[480px]" />
          <div className="absolute top-3 left-4 pointer-events-none text-xs text-slate-400 space-y-0.5 bg-slate-900/80 backdrop-blur px-2.5 py-1.5 rounded border border-slate-800">
            <div className="font-semibold text-white">{symbol} • {timeframe}</div>
            <div className="text-[11px] text-slate-400">Indian Market Hours (09:15 - 15:30 IST)            </div>
          </div>
          <IndicatorPanels
            settings={indicatorSettings}
            series={indicatorPanelSeries}
            hiddenIndicators={hiddenIndicators}
            timeScaleSync={timeScaleSync}
          />
        </div>
        {indicatorSettings
          .filter((setting) => setting.enabled && setting.type === 'VOLUME_PROFILE'
            && indicatorSeriesNames(setting).some((name) => !hiddenIndicators.has(name)))
          .map((setting) => {
            const profile = indicatorProfiles[setting.id]
            if (!profile?.bins.length) return null
            const groupSize = Math.max(1, Math.ceil(profile.bins.length / 70))
            const displayBins = []
            for (let i = 0; i < profile.bins.length; i += groupSize) {
              const bins = profile.bins.slice(i, i + groupSize)
              displayBins.push({
                low: bins[0].price - profile.bin_size / 2,
                high: bins[bins.length - 1].price + profile.bin_size / 2,
                volume: bins.reduce((total, bin) => total + bin.volume, 0),
              })
            }
            const maxVolume = Math.max(...displayBins.map((bin) => bin.volume), 1)
            return (
              <section key={setting.id} className="rounded-lg border border-slate-800 bg-slate-950/60 p-3">
                <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
                  <div>
                    <h3 className="text-xs font-semibold text-slate-200">
                      Developing {profile.profile_mode.toLowerCase()} volume profile
                    </h3>
                    <p className="text-[10px] text-slate-500">
                      OHLCV estimate · each candle&apos;s volume is distributed uniformly over its high-low range
                    </p>
                  </div>
                  <div className="flex gap-3 text-[10px]">
                    <span className="text-amber-300">POC {profile.poc?.toFixed(2) ?? '—'}</span>
                    <span className="text-emerald-300">VAH {profile.vah?.toFixed(2) ?? '—'}</span>
                    <span className="text-rose-300">VAL {profile.val?.toFixed(2) ?? '—'}</span>
                  </div>
                </div>
                <div className="max-h-56 space-y-px overflow-y-auto" role="img" aria-label="Approximate volume profile histogram by price">
                  {displayBins.slice().reverse().map((bin, index) => {
                    const pocBin = profile.poc !== null && profile.poc >= bin.low && profile.poc < bin.high
                    const valueArea = profile.vah !== null && profile.val !== null
                      && bin.high > profile.val && bin.low < profile.vah
                    return (
                      <div key={`${bin.low}:${index}`} className="grid grid-cols-[78px_1fr_70px] items-center gap-2 text-[9px] leading-3">
                        <span className="text-right tabular-nums text-slate-500">
                          {bin.low.toFixed(2)}–{bin.high.toFixed(2)}
                        </span>
                        <div className="h-2 overflow-hidden rounded-sm bg-slate-900">
                          <div
                            className={`h-full ${pocBin ? 'bg-amber-400' : valueArea ? 'bg-indigo-400/80' : 'bg-slate-600'}`}
                            style={{ width: `${(bin.volume / maxVolume) * 100}%` }}
                          />
                        </div>
                        <span className="tabular-nums text-slate-500">{bin.volume.toFixed(0)}</span>
                      </div>
                    )
                  })}
                </div>
              </section>
            )
          })}
      </div>
    </div>
  )
}
