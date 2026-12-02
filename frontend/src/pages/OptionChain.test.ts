import { describe, expect, it } from 'vitest'
import { selectStrikeWindow } from './OptionChain'

const strikes = Array.from({ length: 21 }, (_, index) => ({ strike: 90 + index }))

describe('option-chain strike window', () => {
  it('shows the selected number of strikes on each side of ATM', () => {
    expect(selectStrikeWindow(strikes, 100, 5).map((item) => item.strike)).toEqual(
      Array.from({ length: 11 }, (_, index) => 95 + index),
    )
  })

  it('includes all returned strikes when selected', () => {
    expect(selectStrikeWindow(strikes, 100, 'all')).toBe(strikes)
  })

  it('limits the window to available strikes near the ends of the chain', () => {
    expect(selectStrikeWindow(strikes, 90, 5).map((item) => item.strike)).toEqual(
      Array.from({ length: 6 }, (_, index) => 90 + index),
    )
  })
})
