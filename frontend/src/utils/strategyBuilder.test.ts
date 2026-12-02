import { describe, expect, it } from 'vitest'
import { canonicalBuilderConfig, conditionDescription, createConditionGroup, explainStrategy } from './strategyBuilder'
import type { StrategyConfig } from '../components/AlgoverseStudio'

const strategy: StrategyConfig = {
  run_name: 'Test',
  folder: 'Tests',
  instrument: 'NIFTY 50',
  strategy_type: 'intraday',
  timeframe: '5m',
  pricing_mode: 'historical',
  from_date: '2026-11-01',
  to_date: '2026-11-13',
  days: 12,
  capital: 100000,
  slippage: 0,
  features: {
    trailing_stop_loss: false,
    re_entry: false,
    re_execute: false,
    move_sl_to_cost: false,
  },
  trading_window: { start_time: '09:15', end_time: '15:15' },
  risk_management: {
    max_transactions_per_day: 1,
    transaction_sl_pct: 25,
    transaction_tp_pct: 50,
  },
  cases: [{
    case_id: 1,
    name: 'Breakout',
    entry_when: [{
      id: 'ema',
      lhs: 'EMA 9',
      op: 'Crosses Above',
      rhs_type: 'indicator',
      rhs_indicator: 'EMA 21',
    }],
    exit_when: [],
    legs: [{
      leg_id: 1,
      action: 'Buy',
      segment: 'Option',
      expiry: 'Current Week',
      strike_selection: 'ATM',
      option_type: 'CE',
      lots: 1,
      stop_loss_pct: 25,
      take_profit_pct: 50,
    }],
  }],
}

describe('canonical strategy builder helpers', () => {
  it('creates readable explanations from the configured strategy', () => {
    expect(explainStrategy(strategy)).toContain('Enter NIFTY 50 on the 5m timeframe')
    expect(explainStrategy(strategy)).toContain('EMA 9 crosses above EMA 21')
  })

  it('describes nested AND/OR groups without maintaining separate prose', () => {
    const group = createConditionGroup([
      { id: 'a', lhs: 'RSI (14)', op: '>', rhs_type: 'value', rhs_value: 55 },
      { id: 'b', lhs: 'Current Candle Close', op: '>', rhs_type: 'value', rhs_value: 100 },
    ], 'OR')
    expect(conditionDescription(group)).toContain('RSI (14) is above 55 OR Current Candle Close is above 100')
  })

  it('adds indicator configuration to the exact canonical builder payload', () => {
    const result = canonicalBuilderConfig(strategy, [{ id: 'ema-9', type: 'EMA', enabled: true }])
    expect(result.schema_version).toBe(2)
    expect(result.indicator_config).toEqual([{ id: 'ema-9', type: 'EMA', enabled: true }])
  })

  it('preserves selected weekdays in the canonical backtest payload', () => {
    const result = canonicalBuilderConfig({
      ...strategy,
      trading_window: {
        ...strategy.trading_window,
        days_of_week: [0, 2, 3, 4],
      },
    }, [])

    expect(result.trading_window.days_of_week).toEqual([0, 2, 3, 4])
  })

  it('maps the visible re-entry setting to the executable policy', () => {
    const result = canonicalBuilderConfig({
      ...strategy,
      features: { ...strategy.features, re_entry: true, max_re_entries: 2 },
    }, [])
    expect(result.reentry_policy).toMatchObject({ enabled: true, max_reentries: 2 })
  })
})
