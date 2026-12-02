import { describe, expect, it } from 'vitest'
import { markUnderlyingPosition } from './dashboardPositions'

describe('markUnderlyingPosition', () => {
  const position = {
    side: 'BUY',
    entry_price: 100,
    quantity: 10,
    current_price: 100,
    unrealized_pnl: 0,
    unrealized_pnl_pct: 0,
  }

  it('marks a valid single-instrument position from the matching market price', () => {
    expect(markUnderlyingPosition(position, 110)).toMatchObject({
      current_price: 110,
      unrealized_pnl: 100,
      unrealized_pnl_pct: 10,
    })
  })

  it('does not apply an underlying quote to options or invalid premium entries', () => {
    expect(markUnderlyingPosition({ ...position, is_option: true }, 110)).toBeNull()
    expect(markUnderlyingPosition({ ...position, entry_price: -21.89 }, 25715.85)).toBeNull()
    expect(markUnderlyingPosition({ ...position, entry_price: 0 }, 110)).toBeNull()
  })
})
