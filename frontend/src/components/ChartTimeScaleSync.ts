import {
  IChartApi,
  ISeriesApi,
  LogicalRange,
  MouseEventParams,
  SeriesType,
  Time,
} from 'lightweight-charts'

interface SyncedChart {
  visibleRangeHandler: (range: LogicalRange | null) => void
  crosshairHandler: (param: MouseEventParams<Time>) => void
  setCrosshairAtTime: (time: Time) => void
}

export default class ChartTimeScaleSync {
  private readonly charts = new Map<IChartApi, SyncedChart>()
  private syncing = false
  private syncingCrosshair = false

  register<TSeries extends SeriesType>(
    chart: IChartApi,
    series?: ISeriesApi<TSeries>,
  ): () => void {
    if (this.charts.has(chart)) return () => this.unregister(chart)

    const visibleRangeHandler = (range: LogicalRange | null) => {
      if (this.syncing || !range) return
      this.syncing = true
      try {
        for (const target of this.charts.keys()) {
          if (target !== chart) target.timeScale().setVisibleLogicalRange(range)
        }
      } finally {
        this.syncing = false
      }
    }

    const setCrosshairAtTime = (time: Time) => {
      if (!series) return
      const coordinate = chart.timeScale().timeToCoordinate(time)
      const logicalIndex = coordinate === null
        ? null
        : chart.timeScale().coordinateToLogical(coordinate)
      const data = logicalIndex === null ? null : series.dataByIndex(logicalIndex)
      const value = data && 'value' in data
        ? data.value
        : data && 'close' in data
          ? data.close
          : null
      if (typeof value === 'number' && Number.isFinite(value)) {
        chart.setCrosshairPosition(value, time, series)
      } else {
        chart.clearCrosshairPosition()
      }
    }

    const crosshairHandler = (param: MouseEventParams<Time>) => {
      if (this.syncingCrosshair) return
      this.syncingCrosshair = true
      try {
        for (const [target, syncedChart] of this.charts) {
          if (target === chart) continue
          if (param.time === undefined) {
            target.clearCrosshairPosition()
          } else {
            syncedChart.setCrosshairAtTime(param.time)
          }
        }
      } finally {
        this.syncingCrosshair = false
      }
    }

    const source = this.charts.keys().next().value as IChartApi | undefined
    this.charts.set(chart, {
      visibleRangeHandler,
      crosshairHandler,
      setCrosshairAtTime,
    })
    chart.timeScale().subscribeVisibleLogicalRangeChange(visibleRangeHandler)
    chart.subscribeCrosshairMove(crosshairHandler)

    const currentRange = source?.timeScale().getVisibleLogicalRange()
    if (currentRange) visibleRangeHandler(currentRange)

    return () => this.unregister(chart)
  }

  private unregister(chart: IChartApi): void {
    const listeners = this.charts.get(chart)
    if (!listeners) return
    chart.timeScale().unsubscribeVisibleLogicalRangeChange(listeners.visibleRangeHandler)
    chart.unsubscribeCrosshairMove(listeners.crosshairHandler)
    this.charts.delete(chart)
  }
}
