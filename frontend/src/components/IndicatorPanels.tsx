import { useEffect, useMemo, useRef } from 'react'
import { createChart, ColorType, IChartApi, ISeriesApi, Time, UTCTimestamp } from 'lightweight-charts'
import { IndicatorSetting, indicatorChartSeriesNames, indicatorSeriesNames } from '../indicators'
import ChartTimeScaleSync from './ChartTimeScaleSync'

export interface IndicatorChartSeries {
  name: string
  color: string
  histogram?: boolean
  points: { time: number; value: number }[]
  timeScaleTimes?: number[]
}

interface PanelInstance {
  chart: IChartApi
  lines: Map<string, ISeriesApi<'Line'>>
  histograms: Map<string, ISeriesApi<'Histogram'>>
  definition: string
  resizeObserver: ResizeObserver
  unregisterSync: () => void
  syncSeries: ISeriesApi<'Line'> | ISeriesApi<'Histogram'> | null
}

interface IndicatorPanelsProps {
  settings: IndicatorSetting[]
  series: IndicatorChartSeries[]
  hiddenIndicators?: Set<string>
  timeScaleSync?: ChartTimeScaleSync
}

function referenceLevels(setting: IndicatorSetting): number[] {
  switch (setting.type) {
    case 'RSI':
      return [setting.overbought ?? 70, 50, setting.oversold ?? 30]
    case 'MFI':
      return [setting.overbought ?? 80, 50, setting.oversold ?? 20]
    case 'STOCH_RSI':
    case 'STOCH':
      return [setting.overbought ?? 80, 50, setting.oversold ?? 20]
    case 'CCI':
      return [setting.overbought ?? 100, 0, setting.oversold ?? -100]
    case 'WILLIAMS_R':
      return [setting.overbought ?? -20, setting.oversold ?? -80]
    case 'ROC':
    case 'MOMENTUM':
    case 'TSI':
    case 'AWESOME':
    case 'TRIX':
    case 'FISHER':
    case 'MACD':
      return [0]
    case 'ULTIMATE':
      return [setting.overbought ?? 70, 50, setting.oversold ?? 30]
    case 'CMF':
      return [0]
    case 'VOLUME_ROC':
      return [0]
    case 'RVOL':
      return [1]
    case 'ADX':
      return [25]
    default:
      return []
  }
}

export default function IndicatorPanels({
  settings,
  series,
  hiddenIndicators = new Set(),
  timeScaleSync,
}: IndicatorPanelsProps) {
  const containers = useRef(new Map<string, HTMLDivElement>())
  const panels = useRef(new Map<string, PanelInstance>())
  const panelSettings = useMemo(() => settings.filter((item) =>
    item.enabled && [
      'RSI', 'ATR', 'MACD', 'ADX', 'AROON', 'STOCH_RSI', 'STOCH', 'CCI',
      'WILLIAMS_R', 'ROC', 'MOMENTUM', 'TSI', 'ULTIMATE', 'AWESOME', 'TRIX', 'FISHER',
      'OBV', 'MFI', 'CMF', 'ADL', 'VOLUME_ROC', 'VOLUME_SMA', 'VOLUME_EMA', 'RVOL',
    ].includes(item.type)
  ), [settings])

  useEffect(() => {
    const activeIds = new Set(panelSettings.map((item) => item.id))
    for (const [id, panel] of panels.current) {
      if (!activeIds.has(id)) {
        panel.unregisterSync()
        panel.chart.remove()
        panels.current.delete(id)
      }
    }

    for (const setting of panelSettings) {
      const container = containers.current.get(setting.id)
      if (!container) continue
      const settingSeries = series.filter((item) => indicatorChartSeriesNames(setting).includes(item.name))
      const definition = `${setting.type}:${setting.period}:${setting.fast}:${setting.slow}:${setting.signal}:${setting.oversold}:${setting.overbought}:${setting.rsi_period}:${setting.stoch_period}:${setting.k_smooth}:${setting.d_smooth}:${setting.k_smoothing}:${setting.d_smoothing}:${setting.long}:${setting.short}:${setting.medium}:${setting.price_source}:${setting.color}`
      let panel = panels.current.get(setting.id)
      if (panel && panel.definition !== definition) {
        panel.resizeObserver.disconnect()
        panel.unregisterSync()
        panel.chart.remove()
        panels.current.delete(setting.id)
        panel = undefined
      }
      if (!panel) {
        const chart = createChart(container, {
          layout: { background: { type: ColorType.Solid, color: '#090e1a' }, textColor: '#94a3b8' },
          grid: { vertLines: { color: '#161f38' }, horzLines: { color: '#161f38' } },
          width: container.clientWidth,
          height: 170,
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
        const lines = new Map<string, ISeriesApi<'Line'>>()
        const histograms = new Map<string, ISeriesApi<'Histogram'>>()
        const resizeObserver = new ResizeObserver((entries) => {
          for (const entry of entries) {
            const width = Math.floor(entry.contentRect.width)
            if (width > 0) chart.applyOptions({ width })
          }
        })
        resizeObserver.observe(container)
        panel = {
          chart,
          lines,
          histograms,
          definition,
          resizeObserver,
          unregisterSync: () => undefined,
          syncSeries: null,
        }
        panels.current.set(setting.id, panel)
      }
      for (const [seriesIndex, item] of settingSeries.entries()) {
        if (item.histogram) {
          let histogram = panel.histograms.get(item.name)
          if (!histogram) {
            histogram = panel.chart.addHistogramSeries({
              priceFormat: { type: 'price', precision: 2, minMove: 0.01 },
              title: item.name,
              priceLineVisible: false,
              lastValueVisible: true,
            })
            panel.histograms.set(item.name, histogram)
            if (seriesIndex === 0) {
              for (const level of referenceLevels(setting)) {
                histogram.createPriceLine({
                  price: level,
                  color: '#64748b',
                  lineStyle: 2,
                  title: String(level),
                })
              }
            }
          }
          histogram.setData(alignedData(item).map((point) => (
            point.value !== undefined
              ? { ...point, color: point.value >= 0 ? '#22c55e' : '#ef4444' }
              : point
          )))
          histogram.applyOptions({ visible: !hiddenIndicators.has(item.name) })
          if (!panel.syncSeries && timeScaleSync) {
            panel.syncSeries = histogram
            panel.unregisterSync = timeScaleSync.register(panel.chart, histogram)
          }
          continue
        }
        let line = panel.lines.get(item.name)
        if (!line) {
          line = panel.chart.addLineSeries({
            color: setting.type === 'ADX'
              ? ['#22c55e', '#ef4444', '#38bdf8'][seriesIndex % 3]
              : setting.type === 'BID_ASK_IMBALANCE'
                ? ['#22c55e', '#ef4444', '#38bdf8'][seriesIndex % 3]
              : setting.type === 'AROON'
                ? ['#22c55e', '#ef4444', '#a78bfa'][seriesIndex % 3]
                : setting.type === 'MACD' || setting.type === 'TSI' || setting.type === 'TRIX'
                  ? ['#38bdf8', '#facc15', '#a78bfa'][seriesIndex % 3]
                : item.color,
            lineWidth: 2,
            title: item.name,
            priceLineVisible: false,
          })
          panel.lines.set(item.name, line)
          if (seriesIndex === 0) {
            for (const level of referenceLevels(setting)) {
              line.createPriceLine({
                price: level,
                color: '#64748b',
                lineStyle: 2,
                title: String(level),
              })
            }
          }
        }
        line.setData(alignedData(item))
        line.applyOptions({ visible: !hiddenIndicators.has(item.name) })
        if (!panel.syncSeries && timeScaleSync) {
          panel.syncSeries = line
          panel.unregisterSync = timeScaleSync.register(panel.chart, line)
        }
      }
    }

  }, [panelSettings, series, hiddenIndicators, timeScaleSync])

  useEffect(() => () => {
    for (const panel of panels.current.values()) {
      panel.resizeObserver.disconnect()
      panel.unregisterSync()
      panel.chart.remove()
    }
    panels.current.clear()
  }, [])

  if (!panelSettings.length) return null

  return (
    <div className="space-y-3">
      {panelSettings.map((setting) => (
        <section
          key={setting.id}
          hidden={!indicatorSeriesNames(setting).some((name) => !hiddenIndicators.has(name))}
          className="overflow-hidden rounded-lg border border-slate-800 bg-slate-950/60"
        >
          <div className="border-b border-slate-800 px-3 py-2 text-xs font-semibold text-slate-300">
            {indicatorSeriesNames(setting).join(' / ')}
          </div>
          <div
            ref={(element) => {
              if (element) containers.current.set(setting.id, element)
              else containers.current.delete(setting.id)
            }}
            className="h-[170px] w-full"
          />
        </section>
      ))}
    </div>
  )
}

function alignedData(item: IndicatorChartSeries) {
  if (!item.timeScaleTimes?.length) {
    return item.points.map((point) => ({
      time: point.time as UTCTimestamp,
      value: point.value,
    }))
  }
  const valuesByTime = new Map(item.points.map((point) => [point.time, point.value]))
  return item.timeScaleTimes.map((time) => {
    const value = valuesByTime.get(time)
    return value === undefined
      ? { time: time as UTCTimestamp }
      : { time: time as UTCTimestamp, value }
  })
}
