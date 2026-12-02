import { describe, expect, it } from 'vitest'
import { formatMarketPrice } from './marketPrice'

describe('formatMarketPrice', () => {
  it('uses fixed two-decimal precision and Indian digit grouping', () => {
    expect(formatMarketPrice(25123)).toBe('₹25,123.00')
    expect(formatMarketPrice(25123.4)).toBe('₹25,123.40')
  })

  it('shows a placeholder for unavailable prices', () => {
    expect(formatMarketPrice(null)).toBe('—')
    expect(formatMarketPrice(Number.NaN)).toBe('—')
  })
})
