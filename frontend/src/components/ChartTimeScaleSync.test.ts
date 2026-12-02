import { describe, expect, it, vi } from 'vitest'
import {
  IChartApi,
  ISeriesApi,
  MouseEventParams,
  Time,
} from 'lightweight-charts'
import ChartTimeScaleSync from './ChartTimeScaleSync'

function createChart(value: number) {
  let crosshairHandler: ((param: MouseEventParams<Time>) => void) | undefined
  const chart = {
    timeScale: () => ({
      subscribeVisibleLogicalRangeChange: vi.fn(),
      unsubscribeVisibleLogicalRangeChange: vi.fn(),
      getVisibleLogicalRange: vi.fn(() => null),
      timeToCoordinate: vi.fn(() => 1),
      coordinateToLogical: vi.fn(() => 1),
    }),
    subscribeCrosshairMove: vi.fn((handler: (param: MouseEventParams<Time>) => void) => {
      crosshairHandler = handler
    }),
    unsubscribeCrosshairMove: vi.fn(),
    setCrosshairPosition: vi.fn(),
    clearCrosshairPosition: vi.fn(),
  } as unknown as IChartApi
  const series = {
    dataByIndex: vi.fn(() => ({ time: 1, value })),
  } as unknown as ISeriesApi<'Line'>

  return {
    chart,
    series,
    hover(time: Time) {
      crosshairHandler?.({ time, seriesData: new Map() } as MouseEventParams<Time>)
    },
  }
}

describe('ChartTimeScaleSync', () => {
  it('synchronizes the crosshair when hovering either chart', () => {
    const sync = new ChartTimeScaleSync()
    const mainChart = createChart(25000)
    const indicatorChart = createChart(62)
    const time = 1_800_000_000 as Time
    const unregisterMain = sync.register(mainChart.chart, mainChart.series)
    const unregisterIndicator = sync.register(indicatorChart.chart, indicatorChart.series)

    mainChart.hover(time)
    expect(indicatorChart.chart.setCrosshairPosition)
      .toHaveBeenCalledWith(62, time, indicatorChart.series)

    indicatorChart.hover(time)
    expect(mainChart.chart.setCrosshairPosition)
      .toHaveBeenCalledWith(25000, time, mainChart.series)

    unregisterIndicator()
    unregisterMain()
  })
})
