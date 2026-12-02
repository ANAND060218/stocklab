import { useEffect, useRef, useState } from 'react'
import { IndicatorSetting } from '../indicators'
import { IndicatorChartSeries } from '../components/IndicatorPanels'

export interface ChartIndicatorCandle {
  time: number
  open: number
  high: number
  low: number
  close: number
  volume?: number
}

export interface ChartIndicatorResult {
  indicator_config: IndicatorSetting[]
  indicator_series: IndicatorChartSeries[]
  indicator_profiles?: Record<string, {
    bins: { price: number; volume: number }[]
    poc: number | null
    vah: number | null
    val: number | null
    bin_size: number
    profile_mode: string
    data_quality: string
  }>
  indicator_status: Array<{
    id: string
    type: string
    status: string
    source: string
    message: string
  }>
}

export default function useChartIndicators(
  candles: ChartIndicatorCandle[] | undefined,
  settings: IndicatorSetting[],
  timeOffsetSeconds: number,
  minRefreshIntervalMs = 500,
  requestKey?: string,
) {
  const [result, setResult] = useState<ChartIndicatorResult | null>(null)
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(false)
  const latestRequest = useRef<{
    candles: ChartIndicatorCandle[]
    settings: IndicatorSetting[]
    timeOffsetSeconds: number
  } | null>(null)
  const requestVersion = useRef(0)
  const lastRequestAt = useRef(0)
  const inFlight = useRef(false)
  const controllerRef = useRef<AbortController | null>(null)
  const timerRef = useRef<ReturnType<typeof setTimeout> | null>(null)
  const scheduleRefresh = useRef<() => void>(() => undefined)
  const requestIdentity = useRef({ key: requestKey, settings })

  scheduleRefresh.current = () => {
    if (timerRef.current || inFlight.current || !latestRequest.current) return
    const remaining = Math.max(
      0,
      minRefreshIntervalMs - (Date.now() - lastRequestAt.current),
    )
    timerRef.current = setTimeout(() => {
      timerRef.current = null
      const request = latestRequest.current
      if (!request) return

      const version = requestVersion.current
      const controller = new AbortController()
      controllerRef.current = controller
      inFlight.current = true
      lastRequestAt.current = Date.now()
      setLoading(true)

      void fetch('/api/market/indicators/calculate', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        signal: controller.signal,
        body: JSON.stringify({
          candles: request.candles,
          indicator_config: request.settings,
          time_offset_seconds: request.timeOffsetSeconds,
        }),
      })
        .then(async (response) => {
          let payload: unknown
          try {
            payload = await response.json()
          } catch {
            throw new Error(`The indicator service returned an invalid response (HTTP ${response.status}).`)
          }
          if (!response.ok) {
            const detail = (payload as { detail?: string })?.detail
            throw new Error(detail || `Indicator calculation failed (HTTP ${response.status}).`)
          }
          if (version === requestVersion.current) {
            setResult(payload as ChartIndicatorResult)
            setError('')
          }
        })
        .catch((reason: unknown) => {
          if (version === requestVersion.current && reason instanceof Error && reason.name !== 'AbortError') {
            setError(reason.message || 'Could not calculate chart indicators.')
          }
        })
        .finally(() => {
          if (controllerRef.current === controller) controllerRef.current = null
          inFlight.current = false
          if (version === requestVersion.current) setLoading(false)
          else scheduleRefresh.current()
        })
    }, remaining)
  }

  useEffect(() => {
    requestVersion.current += 1
    if (requestIdentity.current.key !== requestKey || requestIdentity.current.settings !== settings) {
      requestIdentity.current = { key: requestKey, settings }
      setResult(null)
    }
    if (!candles?.length || !settings.some((setting) => setting.enabled)) {
      latestRequest.current = null
      if (timerRef.current) clearTimeout(timerRef.current)
      timerRef.current = null
      controllerRef.current?.abort()
      setResult(null)
      setError('')
      setLoading(false)
      return
    }

    latestRequest.current = { candles, settings, timeOffsetSeconds }
    setError('')
    scheduleRefresh.current()
  }, [candles, settings, timeOffsetSeconds, requestKey])

  useEffect(() => () => {
    requestVersion.current += 1
    latestRequest.current = null
    if (timerRef.current) clearTimeout(timerRef.current)
    controllerRef.current?.abort()
  }, [])

  return { result, error, loading }
}
