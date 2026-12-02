type OrderLeg = Record<string, any>
type LivePositionLeg = Record<string, any>

export function groupPaperTradeRows<T extends Record<string, any>>(trades: T[]): T[] {
  const grouped = new Map<string, T[]>()
  const ungrouped: T[] = []
  const parentCounts = new Map<string, number>()

  for (const trade of trades) {
    if (trade.parent_trade_id) {
      const parentId = String(trade.parent_trade_id)
      parentCounts.set(parentId, (parentCounts.get(parentId) || 0) + 1)
    }
  }

  for (const trade of trades) {
    if (trade.counts_toward_realized_pnl === false) continue

    const parentId = trade.parent_trade_id ? String(trade.parent_trade_id) : null
    const isParentBasket = parentId
      && (
        Number(trade.parent_basket_leg_count || 0) > 1
        || Number(parentCounts.get(parentId) || 0) > 1
      )
    const basketKey = isParentBasket
      ? `parent:${trade.parent_trade_id}`
      : trade.manual_exit
        && String(trade.trade_id || '').startsWith('STRAT-')
        && trade.entry_time
        ? `legacy:${trade.entry_time}`
        : null
    if (!basketKey) {
      ungrouped.push(trade)
      continue
    }
    const rows = grouped.get(basketKey) || []
    rows.push(trade)
    grouped.set(basketKey, rows)
  }

  const baskets = Array.from(grouped, ([key, rows]) => {
    const legs = rows.flatMap(row => Array.isArray(row.legs) ? row.legs : [])
    const legIds = new Set(legs.map((leg: Record<string, any>, index: number) =>
      String(leg.leg_id ?? `${key}:${index}`),
    ))
    const basketLegCount = Math.max(
      legIds.size,
      ...rows.map(row => Number(row.parent_basket_leg_count || 0)),
    )
    if (rows.length === 1 && !rows[0].manual_exit && basketLegCount <= 1) {
      return rows[0]
    }
    const exitTimes = rows
      .map(row => row.exit_time)
      .filter(Boolean)
      .sort()
    const latestExit = exitTimes[exitTimes.length - 1]

    return {
      ...rows[0],
      id: `basket:${key}`,
      trade_id: rows[0].parent_trade_id || `Basket ${rows[0].entry_time}`,
      basket_group: true,
      basket_leg_count: basketLegCount,
      legs,
      quantity: rows.reduce((total, row) => total + Number(row.quantity || 0), 0),
      entry_price: null,
      exit_price: null,
      pnl: rows.reduce((total, row) => total + Number(row.pnl || 0), 0),
      gross_pnl: rows.reduce((total, row) => total + Number(row.gross_pnl || 0), 0),
      total_charges: rows.reduce((total, row) => total + Number(row.total_charges || 0), 0),
      exit_time: latestExit,
      exit_reason: 'See per-leg exit details',
      reason: 'See per-leg exit details',
      manual_exit: rows.some(row => row.manual_exit),
      manual_exit_reason: 'Manual exit',
      partial_exits: rows.flatMap(row => row.partial_exits || []),
    } as T
  })

  return [...ungrouped, ...baskets].sort((a, b) =>
    String(b.exit_time || '').localeCompare(String(a.exit_time || '')),
  )
}

export function groupChildOrders<T extends Record<string, any>>(orders: T[]): T[] {
  const parentOrderIds = new Set(
    orders
      .filter(order => !order.parent_order_id && order.order_id)
      .map(order => String(order.order_id)),
  )
  return orders.filter(
    order => !order.parent_order_id || !parentOrderIds.has(String(order.parent_order_id)),
  )
}

export function updateOpenOrderLegMarks(
  order: Record<string, any>,
  liveLegs: LivePositionLeg[],
): Record<string, any> {
  if (!order.is_open_position || !Array.isArray(order.legs)) return order

  return {
    ...order,
    legs: order.legs.map((leg: OrderLeg, index: number) => {
      const liveLeg = leg.leg_id != null
        ? liveLegs.find(
          candidate => String(candidate.leg_id) === String(leg.leg_id),
        )
        : liveLegs.length === order.legs.length
          ? liveLegs[index]
          : undefined
      if (!liveLeg) {
        return leg.leg_id != null && liveLegs.length > 0
          ? {
            ...leg,
            open_quantity: 0,
            position_status: 'closed',
            current_price: null,
            current_price_provenance: null,
            current_quote_timestamp: null,
            unrealized_pnl: null,
          }
          : leg
      }

      const currentPrice = liveLeg.current_premium == null
        ? null
        : Number(liveLeg.current_premium)
      const hasCurrentPrice = currentPrice != null && Number.isFinite(currentPrice)
      const fillPrice = Number(leg.fill_price)
      const quantity = Number(liveLeg.qty ?? leg.open_quantity ?? leg.quantity)
      const isActualEntry = [
        'ACTUAL_UPSTOX_QUOTE',
        'ACTUAL_BID_ASK',
        'ACTUAL_LTP_ESTIMATE',
      ].includes(String(leg.market_price_provenance || ''))
      const canCalculatePnl = isActualEntry
        && hasCurrentPrice
        && Number.isFinite(fillPrice)
        && Number.isFinite(quantity)
      const direction = String(leg.action || liveLeg.action || 'BUY').toUpperCase() === 'BUY'
        ? 1
        : -1

      return {
        ...leg,
        open_quantity: quantity,
        position_status: undefined,
        current_price: hasCurrentPrice ? currentPrice : null,
        current_price_provenance: liveLeg.current_premium_provenance
          || 'Live option quote unavailable',
        current_quote_timestamp: liveLeg.current_quote_timestamp ?? null,
        unrealized_pnl: canCalculatePnl
          ? Math.round((Number(currentPrice) - fillPrice) * quantity * direction * 100) / 100
          : null,
        pnl_unavailable_reason: !isActualEntry
          ? 'Entry premium was not recorded from an actual Upstox quote.'
          : !hasCurrentPrice
            ? 'Waiting for a fresh Upstox option quote.'
            : canCalculatePnl
              ? undefined
              : 'Stored fill details are incomplete.',
      }
    }),
  }
}
