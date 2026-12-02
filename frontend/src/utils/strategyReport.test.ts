import { describe, expect, it } from 'vitest'
import {
  describeOptionPricing,
  formatDateIST,
  resolveLegExitReason,
  resolveLegExitTime,
  resolveLegPremiumPrice,
} from './strategyReport'

describe('strategy report option premiums', () => {
  it('uses the persisted exit fill when the legacy exit premium is zero', () => {
    const leg = {
      entry_premium: 66.9,
      exit_premium: 0,
      entry_fill: { fill_price: 67.05 },
      exit_fill: { fill_price: 72.4, market_price: 72.1 },
    }

    expect(resolveLegPremiumPrice(leg, 'entry')).toBe(67.05)
    expect(resolveLegPremiumPrice(leg, 'exit')).toBe(72.4)
  })

  it('uses market prices as a fallback and leaves unavailable prices blank', () => {
    expect(resolveLegPremiumPrice({
      exit_fill: { market_price: 81.25 },
    }, 'exit')).toBe(81.25)
    expect(resolveLegPremiumPrice({}, 'exit')).toBeUndefined()
  })

  it('resolves distinct leg exit times and reasons and formats them in IST', () => {
    const leg = {
      exit_reason: 'Leg Stop Loss Hit',
      exit_fill: { time: '21 Nov 2026 09:25' },
    }

    expect(resolveLegExitTime(leg)).toBe('21 Nov 2026 09:25')
    expect(resolveLegExitReason(leg)).toBe('Leg Stop Loss Hit')
    expect(formatDateIST(resolveLegExitTime(leg))).toBe('21 Nov 2026 09:25')
    expect(formatDateIST('2026-11-21T04:00:00Z')).toBe('21 Nov 2026 09:30')
  })

  it('reports historical Upstox option candles instead of the Black-Scholes model', () => {
    expect(describeOptionPricing({
      data_source: 'Upstox underlying candles + Upstox historical derivative contract candles',
    })).toContain('no Black-Scholes estimate')
  })

  it('prefers the recorded pricing source when historical candles used a fallback', () => {
    expect(describeOptionPricing({
      option_pricing_source: 'Historical Upstox option candles with Black-Scholes fallback',
      data_source: 'Upstox underlying and historical derivative contract candles',
    })).toBe('Historical Upstox option candles with Black-Scholes fallback')
  })

  it('does not claim an unknown option pricing source', () => {
    expect(describeOptionPricing({}, {
      cases: [{ legs: [{ segment: 'Option' }] }],
    })).toBe('Option pricing source not recorded')
  })
})
