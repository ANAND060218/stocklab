import { describe, expect, it } from 'vitest'
import { groupChildOrders, groupPaperTradeRows, updateOpenOrderLegMarks } from './liveOrderDetails'

describe('updateOpenOrderLegMarks', () => {
  it('updates current marks and per-leg P&L using live quotes for each open leg', () => {
    const updated = updateOpenOrderLegMarks({
      is_open_position: true,
      legs: [
        {
          leg_id: 1,
          action: 'BUY',
          fill_price: 100,
          quantity: 10,
          market_price_provenance: 'ACTUAL_UPSTOX_QUOTE',
        },
        {
          leg_id: 2,
          action: 'SELL',
          fill_price: 80,
          quantity: 10,
          market_price_provenance: 'ACTUAL_UPSTOX_QUOTE',
        },
      ],
    }, [
      { leg_id: 1, current_premium: 110, current_premium_provenance: 'Upstox', current_quote_timestamp: 't1' },
      { leg_id: 2, current_premium: 70, current_premium_provenance: 'Upstox', current_quote_timestamp: 't2' },
    ])

    expect(updated.legs).toMatchObject([
      { current_price: 110, unrealized_pnl: 100, current_quote_timestamp: 't1' },
      { current_price: 70, unrealized_pnl: 100, current_quote_timestamp: 't2' },
    ])
  })

  it('withholds P&L for theoretical entries and clears stale marks when a quote is unavailable', () => {
    const updated = updateOpenOrderLegMarks({
      is_open_position: true,
      legs: [
        {
          leg_id: 1,
          fill_price: 100,
          quantity: 10,
          market_price_provenance: 'THEORETICAL',
          unrealized_pnl: 50,
        },
      ],
    }, [{ leg_id: 1, current_premium: null }])

    expect(updated.legs[0]).toMatchObject({
      current_price: null,
      unrealized_pnl: null,
      pnl_unavailable_reason: 'Entry premium was not recorded from an actual Upstox quote.',
    })
  })

  describe('groupChildOrders', () => {
    it('shows a multi-leg parent once and keeps its legs available in the parent details', () => {
      const orders = [
        { id: 1, order_id: 'PAPER-GRP-1', legs: [{ leg_id: 1 }, { leg_id: 2 }] },
        { id: 2, order_id: 'PAPER-LEG-1', parent_order_id: 'PAPER-GRP-1' },
        { id: 3, order_id: 'PAPER-LEG-2', parent_order_id: 'PAPER-GRP-1' },
        { id: 4, order_id: 'PAPER-ORD-1' },
        { id: 5, order_id: 'PAPER-LEG-ORPHAN', parent_order_id: 'missing-parent' },
      ]

      expect(groupChildOrders(orders)).toEqual([
        orders[0],
        orders[3],
        orders[4],
      ])
    })

    describe('groupPaperTradeRows', () => {
      it('shows manual exits from one legacy basket once with individual legs and total P&L', () => {
        const trades = [
          {
            id: 1,
            trade_id: 'STRAT-12-1-a',
            entry_time: '2026-11-20T11:00:00+05:30',
            exit_time: '2026-11-20T11:54:00+05:30',
            manual_exit: true,
            quantity: 65,
            pnl: 902.64,
            legs: [{
              leg_id: 1,
              exit_time: '2026-11-20T11:54:00+05:30',
              exit_reason: 'Leg Stop Loss Hit',
              exit_fill: { fill_price: 81.7 },
            }],
          },
          {
            id: 2,
            trade_id: 'STRAT-12-2-b',
            entry_time: '2026-11-20T11:00:00+05:30',
            exit_time: '2026-11-20T11:56:00+05:30',
            manual_exit: true,
            quantity: 65,
            pnl: 3249.15,
            legs: [{
              leg_id: 2,
              exit_time: '2026-11-20T11:56:00+05:30',
              exit_reason: 'Strategy Exit',
              exit_fill: { fill_price: 100.75 },
            }],
          },
          {
            id: 3,
            trade_id: 'TRADE-duplicate',
            counts_toward_realized_pnl: false,
            parent_trade_id: 'PAPER-GRP-legacy',
            quantity: 65,
            pnl: 3249.15,
          },
        ]

        const grouped = groupPaperTradeRows(trades)

        expect(grouped).toHaveLength(1)
        expect(grouped[0]).toMatchObject({
          basket_group: true,
          basket_leg_count: 2,
          quantity: 130,
          entry_price: null,
          exit_price: null,
          pnl: 4151.79,
          exit_time: '2026-11-20T11:56:00+05:30',
          exit_reason: 'See per-leg exit details',
        })
        expect(grouped[0].legs).toHaveLength(2)
        expect(grouped[0]?.legs?.map((leg: Record<string, any>) => [
          leg.exit_time,
          leg.exit_reason,
        ])).toEqual([
          ['2026-11-20T11:54:00+05:30', 'Leg Stop Loss Hit'],
          ['2026-11-20T11:56:00+05:30', 'Strategy Exit'],
        ])
      })

      it('groups paper-execution leg trades by their original basket id', () => {
        const grouped = groupPaperTradeRows([
          { id: 1, parent_trade_id: 'PAPER-GRP-1', parent_basket_leg_count: 2, quantity: 65, pnl: 20, legs: [{ leg_id: 1 }] },
          { id: 2, parent_trade_id: 'PAPER-GRP-1', parent_basket_leg_count: 2, quantity: 65, pnl: 30, legs: [{ leg_id: 2 }] },
        ])

        expect(grouped).toHaveLength(1)
        expect(grouped[0]).toMatchObject({
          trade_id: 'PAPER-GRP-1',
          basket_leg_count: 2,
          quantity: 130,
          pnl: 50,
        })
      })

      it('keeps a single exited leg under its multi-leg parent basket', () => {
        const grouped = groupPaperTradeRows([{
          id: 1,
          parent_trade_id: 'PAPER-GRP-1',
          parent_basket_leg_count: 4,
          quantity: 65,
          pnl: 20,
          legs: [{ leg_id: 3 }],
        }])

        expect(grouped[0]).toMatchObject({
          basket_group: true,
          basket_leg_count: 4,
          legs: [{ leg_id: 3 }],
        })
      })
    })
  })

  it('updates live P&L when paper fills used actual bid/ask quotes', () => {
    const updated = updateOpenOrderLegMarks({
      is_open_position: true,
      legs: [{
        leg_id: '1',
        action: 'BUY',
        fill_price: 66.9,
        quantity: 65,
        market_price_provenance: 'ACTUAL_BID_ASK',
      }],
    }, [{
      leg_id: 1,
      qty: 65,
      current_premium: 68.05,
      current_premium_provenance: 'Upstox Market Data Feed V3',
    }])

    expect(updated.legs[0]).toMatchObject({
      current_price: 68.05,
      open_quantity: 65,
      unrealized_pnl: 74.75,
    })
  })

  it('marks removed leg IDs closed instead of shifting another leg quote onto them', () => {
    const updated = updateOpenOrderLegMarks({
      is_open_position: true,
      legs: [
        { leg_id: 1, action: 'BUY', fill_price: 127.71, quantity: 65, open_quantity: 65, market_price_provenance: 'ACTUAL_UPSTOX_QUOTE' },
        { leg_id: 2, action: 'SELL', fill_price: 170.96, quantity: 65, open_quantity: 65, market_price_provenance: 'ACTUAL_UPSTOX_QUOTE' },
        { leg_id: 3, action: 'SELL', fill_price: 194.65, quantity: 65, open_quantity: 65, market_price_provenance: 'ACTUAL_UPSTOX_QUOTE' },
        { leg_id: 4, action: 'BUY', fill_price: 147.87, quantity: 65, open_quantity: 65, market_price_provenance: 'ACTUAL_UPSTOX_QUOTE' },
      ],
    }, [
      { leg_id: 2, action: 'SELL', qty: 65, current_premium: 131 },
      { leg_id: 4, action: 'BUY', qty: 65, current_premium: 180.35 },
    ])

    expect(updated.legs).toMatchObject([
      { leg_id: 1, open_quantity: 0, position_status: 'closed', current_price: null, unrealized_pnl: null },
      { leg_id: 2, open_quantity: 65, current_price: 131, unrealized_pnl: 2597.4 },
      { leg_id: 3, open_quantity: 0, position_status: 'closed', current_price: null, unrealized_pnl: null },
      { leg_id: 4, open_quantity: 65, current_price: 180.35, unrealized_pnl: 2111.2 },
    ])
  })
})
