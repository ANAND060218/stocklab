// Runtime validation coverage for volume and order-flow indicator wiring.
import { describe, expect, it } from 'vitest'
import {
  indicatorChartSeriesNames,
  indicatorConditionNames,
  indicatorEventMarkerNames,
  indicatorSeriesNames,
  IndicatorSetting,
} from './indicators'

function indicator(
  type: IndicatorSetting['type'],
  values: Partial<IndicatorSetting> = {},
): IndicatorSetting {
  return {
    id: type.toLowerCase(),
    type,
    enabled: true,
    color: '#ffffff',
    ...values,
  }
}

describe('volume indicator chart and strategy wiring', () => {
  it('exposes configurable VWAP bands and anchored VWAP names', () => {
    expect(indicatorSeriesNames(indicator('VWAP', {
      price_source: 'HLC3',
      band_multiplier: 2,
    }))).toEqual([
      'VWAP [HLC3]',
      'VWAP Upper Band (2) [HLC3]',
      'VWAP Lower Band (2) [HLC3]',
    ])
    expect(indicatorSeriesNames(indicator('ANCHORED_VWAP', {
      anchor_timestamp: '2026-11-10T09:15',
      price_source: 'HLC3',
    }))).toEqual(['Anchored VWAP (2026-11-10T09:15) [HLC3]'])
  })

  describe('price-action chart and strategy wiring', () => {
    it('exposes pivot variants, previous levels, and opening ranges as chart overlays', () => {
      expect(indicatorChartSeriesNames(indicator('PIVOT_POINTS', { method: 'CAMARILLA' }))).toEqual([
        'Pivot Camarilla PP',
        'Pivot Camarilla R1', 'Pivot Camarilla S1',
        'Pivot Camarilla R2', 'Pivot Camarilla S2',
        'Pivot Camarilla R3', 'Pivot Camarilla S3',
        'Pivot Camarilla R4', 'Pivot Camarilla S4',
      ])
      expect(indicatorChartSeriesNames(indicator('PREVIOUS_LEVELS', {
        previous_period: 'WEEK',
      }))).toEqual(['Previous Week High', 'Previous Week Low'])
      expect(indicatorChartSeriesNames(indicator('OPENING_RANGE', {
        minutes: 15,
      }))).toEqual(['Opening Range 15m High', 'Opening Range 15m Low'])
    })

    it('makes each structure event selectable and available as a chart marker', () => {
      const configured = indicator('STRUCTURE_EVENTS')
      const names = indicatorSeriesNames(configured)
      expect(indicatorConditionNames(configured)).toEqual(expect.arrayContaining([
        'Bullish BOS',
        'Bearish CHoCH',
        'Liquidity Sweep Above High',
        'Equal High Detected',
        'Equal Low Level',
      ]))
      expect(indicatorEventMarkerNames(configured)).toEqual(expect.arrayContaining([
        'Bullish BOS',
        'Bearish CHoCH',
        'Liquidity Sweep Above High',
        'Equal High Detected',
      ]))
      expect(names).toContain('Equal High Level')
    })

    it('exposes confirmed swing points, gaps and zone bounds without plotting boolean events as prices', () => {
      const swing = indicator('SWING_STRUCTURE')
      expect(indicatorChartSeriesNames(swing)).toContain('Swing Structure ZigZag Confirmed')
      expect(indicatorEventMarkerNames(swing)).toContain('Swing Structure Swing High Confirmed')

      const fvg = indicator('FAIR_VALUE_GAP')
      expect(indicatorChartSeriesNames(fvg)).toEqual(expect.arrayContaining([
        'Bullish FVG Top',
        'Bullish FVG Bottom',
        'Bearish FVG Top',
        'Bearish FVG Bottom',
      ]))
      expect(indicatorEventMarkerNames(fvg)).toContain('Bullish FVG Mitigated')

      const zones = indicator('ORDER_BLOCKS')
      expect(indicatorChartSeriesNames(zones)).toContain('Order Block Bullish Top')
      expect(indicatorEventMarkerNames(zones)).toContain('Order Block Bearish Invalidated')
    })
  })

  it('exposes each OHLCV volume output as a selectable condition', () => {
    const outputs = [
      indicator('OBV'),
      indicator('MFI', { period: 14 }),
      indicator('CMF', { period: 20 }),
      indicator('ADL'),
      indicator('VOLUME_ROC', { period: 14 }),
      indicator('VOLUME_SMA', { period: 20 }),
      indicator('VOLUME_EMA', { period: 20 }),
      indicator('RVOL', { period: 20 }),
    ]
    for (const configured of outputs) {
      expect(indicatorConditionNames(configured)).toContain(indicatorSeriesNames(configured)[0])
    }

    expect(indicatorConditionNames(indicator('MFI', { period: 14 }))).toContain('MFI (14)')
    expect(indicatorConditionNames(indicator('RVOL', { period: 20 }))).toContain('Relative Volume (20)')
    expect(indicatorConditionNames(indicator('VOLUME_PROFILE', {
      profile_mode: 'SESSION',
      bin_size: 0.05,
      value_area_pct: 70,
    }))).toEqual(expect.arrayContaining([
      'Volume Profile POC (SESSION, 0.05, 70%)',
      'Volume Profile VAH (SESSION, 0.05, 70%)',
      'Volume Profile VAL (SESSION, 0.05, 70%)',
    ]))
  })

  it('keeps unavailable historical order-flow components independently selectable', () => {
    expect(indicatorChartSeriesNames(indicator('CVD'))).toEqual(['Cumulative Volume Delta'])
    expect(indicatorConditionNames(indicator('CVD'))).toContain('Cumulative Volume Delta')
    expect(indicatorSeriesNames(indicator('BID_ASK_IMBALANCE'))).toEqual([
      'Bid-Ask Bid Volume',
      'Bid-Ask Ask Volume',
      'Bid-Ask Imbalance',
      'Bid-Ask Ratio',
    ])
  })
})
