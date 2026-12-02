export interface UnderlyingPosition {
  side: string
  entry_price: number
  quantity: number
  current_price: number
  unrealized_pnl: number
  unrealized_pnl_pct: number
  is_option?: boolean
}

export function markUnderlyingPosition<T extends UnderlyingPosition>(
  position: T,
  marketPrice: number,
): T | null {
  const entryPrice = Number(position.entry_price)
  const quantity = Number(position.quantity)
  if (
    position.is_option
    || !Number.isFinite(entryPrice)
    || entryPrice <= 0
    || !Number.isFinite(quantity)
    || quantity <= 0
    || !Number.isFinite(marketPrice)
    || marketPrice <= 0
  ) {
    return null
  }

  const direction = /^(SELL|SHORT)$/i.test(position.side) ? -1 : 1
  const unrealizedPnl = (marketPrice - entryPrice) * direction * quantity
  return {
    ...position,
    current_price: marketPrice,
    unrealized_pnl: unrealizedPnl,
    unrealized_pnl_pct: unrealizedPnl / (entryPrice * quantity) * 100,
  }
}
