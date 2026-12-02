import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { createChart, ColorType, IChartApi, ISeriesApi, UTCTimestamp } from 'lightweight-charts'
import {
  Activity,
  ArrowDownRight,
  ArrowUpRight,
  BarChart3,
  Calendar,
  Layers,
  ListOrdered,
  RefreshCw,
  ShieldCheck,
  TrendingUp,
  Wallet,
} from 'lucide-react'
import { subscribeInstrument, subscribeMarket, subscribeStrategy } from '../services/marketSocket'
import { formatMarketPrice } from '../utils/marketPrice'

interface PortfolioSummaryData {
  initial_capital: number
  total_value: number
  realized_pnl: number
  unrealized_pnl: number
  total_pnl: number
  total_pnl_pct: number
  today_realized_pnl: number
  today_pnl: number
  today_pnl_pct: number
  gross_pnl: number
  total_charges: number
  total_trades: number
  winning_trades: number
  losing_trades: number
  win_rate: number
  profit_factor: number
  avg_win: number
  avg_loss: number
  best_trade: number
  worst_trade: number
  max_drawdown: number
  max_drawdown_pct: number
  total_orders: number
  filled_orders: number
  open_positions: number
  active_strategies: number
  total_strategies: number
}

interface EquityPoint {
  time: number
  date: string
  cumulative_pnl: number
  equity: number
  trade_pnl: number
  strategy_name: string
}

interface PeriodBreakdown {
  key: string
  label: string
  trades: number
  orders: number
  wins: number
  losses: number
  win_rate: number
  gross_pnl: number
  charges: number
  net_pnl: number
  cumulative_pnl: number
}

interface StrategyBreakdown {
  strategy_id: number
  instance_id: number
  name: string
  symbol: string
  timeframe: string
  mode: string
  status: string
  archived: boolean
  position: string
  quantity: number
  trades: number
  orders: number
  wins: number
  losses: number
  win_rate: number
  realized_pnl: number
  unrealized_pnl: number
  total_pnl: number
  charges: number
  legs: Array<Record<string, any>>
}

interface OpenPositionRow {
  strategy_id: number
  instance_id: number
  strategy_name: string
  symbol: string
  timeframe: string
  side: string
  quantity: number
  entry_price: number
  current_price: number
  stop_loss: number | null
  take_profit: number | null
  realized_pnl: number
  unrealized_pnl: number
  total_pnl: number
  legs: Array<Record<string, any>>
}

interface OrderRow {
  id: number
  order_id: string
  parent_order_id: string | null
  strategy_id: number | null
  strategy_name: string
  symbol: string
  trading_symbol: string
  side: string
  quantity: number
  price: number
  status: string
  created_at: string | null
}

interface TradeRow {
  id: number
  trade_id: string
  strategy_id: number | null
  strategy_name: string
  symbol: string
  trading_symbol: string
  side: string
  quantity: number
  entry_price: number
  exit_price: number
  gross_pnl: number
  charges: number
  net_pnl: number
  exit_reason: string
  entry_time: string
  exit_time: string
}

interface PortfolioAnalyticsResponse {
  mode: 'paper' | 'real'
  live_trading_enabled: boolean
  summary: PortfolioSummaryData
  equity_curve: EquityPoint[]
  breakdowns: {
    daily: PeriodBreakdown[]
    weekly: PeriodBreakdown[]
    monthly: PeriodBreakdown[]
    by_strategy: StrategyBreakdown[]
  }
  open_positions: OpenPositionRow[]
  recent_orders: OrderRow[]
  recent_trades: TradeRow[]
}

const money = (value: number | null | undefined, signed = false) => {
  if (value == null || Number.isNaN(Number(value))) return '—'
  const num = Number(value)
  const abs = Math.abs(num).toLocaleString('en-IN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })
  if (num < 0) return `-₹${abs}`
  if (signed && num > 0) return `+₹${abs}`
  return `₹${abs}`
}

const timeIST = (value: string | null | undefined) => {
  if (!value) return '—'
  const d = new Date(value)
  return Number.isNaN(d.getTime()) ? value : d.toLocaleString('en-IN', { timeZone: 'Asia/Kolkata' })
}

export default function Portfolio() {
  const [data, setData] = useState<PortfolioAnalyticsResponse | null>(null)
  const [modeFilter, setModeFilter] = useState<'auto' | 'paper' | 'real'>('auto')
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')
  const [breakdownTab, setBreakdownTab] = useState<'daily' | 'weekly' | 'monthly' | 'strategy'>('daily')
  const [activityTab, setActivityTab] = useState<'positions' | 'orders' | 'trades'>('positions')

  const chartContainerRef = useRef<HTMLDivElement>(null)
  const chartRef = useRef<IChartApi | null>(null)
  const areaSeriesRef = useRef<ISeriesApi<'Area'> | null>(null)
  const strategyTradesRef = useRef<Record<number, number>>({})
  const strategyHistoryRef = useRef<Record<number, number>>({})
  const refreshPendingRef = useRef(false)

  const fetchAnalytics = useCallback(async (selectedMode = modeFilter) => {
    setLoading(true)
    try {
      const res = await fetch(`/api/portfolio/analytics?mode=${selectedMode}`)
      if (!res.ok) throw new Error(`Failed to load portfolio (${res.status})`)
      const json = (await res.json()) as PortfolioAnalyticsResponse
      setData(json)
      setError('')
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to load portfolio analytics')
    } finally {
      setLoading(false)
    }
  }, [modeFilter])

  useEffect(() => {
    void fetchAnalytics(modeFilter)
  }, [fetchAnalytics, modeFilter])

  // Live WebSocket updates for all strategies in this portfolio mode
  const strategyIdsKey = useMemo(
    () => (data?.breakdowns.by_strategy || []).map(s => s.strategy_id).sort((a, b) => a - b).join('|'),
    [data?.breakdowns.by_strategy],
  )

  const optionInstrumentKeys = useMemo(() => {
    const keys = new Set<string>()
    for (const s of data?.breakdowns.by_strategy || []) {
      for (const leg of s.legs || []) {
        const k = String(leg.instrument_key || '')
        if (k.startsWith('NSE_FO|') || k.startsWith('BSE_FO|')) keys.add(k)
      }
    }
    return [...keys].sort().join('|')
  }, [data?.breakdowns.by_strategy])

  const symbolsKey = useMemo(() => {
    const syms = new Set<string>()
    for (const s of data?.breakdowns.by_strategy || []) {
      const sym = String(s.symbol || '').trim().toUpperCase()
      if (sym) syms.add(sym)
    }
    return [...syms].sort().join('|')
  }, [data?.breakdowns.by_strategy])

  useEffect(() => {
    for (const s of data?.breakdowns.by_strategy || []) {
      if (strategyTradesRef.current[s.strategy_id] === undefined) {
        strategyTradesRef.current[s.strategy_id] = s.trades
      }
    }
  }, [data?.breakdowns.by_strategy])

  useEffect(() => {
    const ids = strategyIdsKey.split('|').filter(Boolean).map(Number)
    if (!ids.length) return
    const unsubs = ids.map(id => subscribeStrategy(id, msg => {
      if (msg.type !== 'strategy_update' || msg.strategy_id !== id) return
      const nextTrades = msg.trades != null ? Number(msg.trades) : null
      const nextRev = msg.history_revision != null ? Number(msg.history_revision) : null
      const tradesChanged = nextTrades != null && strategyTradesRef.current[id] !== undefined && strategyTradesRef.current[id] !== nextTrades
      const revChanged = nextRev != null && strategyHistoryRef.current[id] !== undefined && strategyHistoryRef.current[id] !== nextRev
      if (nextTrades != null) strategyTradesRef.current[id] = nextTrades
      if (nextRev != null) strategyHistoryRef.current[id] = nextRev
      if ((tradesChanged || revChanged) && !refreshPendingRef.current) {
        refreshPendingRef.current = true
        void fetchAnalytics(modeFilter).finally(() => {
          refreshPendingRef.current = false
        })
      }
      setData(prev => {
        if (!prev) return prev
        const nextUnrealized = msg.pnl?.unrealized != null ? Number(msg.pnl.unrealized) : null
        const nextRealized = msg.pnl?.realized != null ? Number(msg.pnl.realized) : null
        const byStrategy = prev.breakdowns.by_strategy.map(s => {
          if (s.strategy_id !== id) return s
          const r = nextRealized ?? s.realized_pnl
          const u = nextUnrealized ?? s.unrealized_pnl
          return {
            ...s,
            status: msg.status ?? s.status,
            position: msg.position?.side ?? s.position,
            quantity: Number(msg.position?.quantity ?? s.quantity),
            realized_pnl: r,
            unrealized_pnl: u,
            total_pnl: Math.round((r + u) * 100) / 100,
            legs: Array.isArray(msg.position?.legs) ? msg.position.legs : s.legs,
          }
        })
        const totalUnrealized = Math.round(byStrategy.reduce((sum, s) => sum + Number(s.unrealized_pnl || 0), 0) * 100) / 100
        const totalRealized = prev.summary.realized_pnl
        const totalPnl = Math.round((totalRealized + totalUnrealized) * 100) / 100
        const todayPnl = Math.round((prev.summary.today_realized_pnl + totalUnrealized) * 100) / 100
        const cap = prev.summary.initial_capital || 500000
        const openPositions = prev.open_positions.map(p => (
          p.strategy_id === id
            ? {
              ...p,
              unrealized_pnl: nextUnrealized ?? p.unrealized_pnl,
              total_pnl: Math.round(((nextRealized ?? p.realized_pnl) + (nextUnrealized ?? p.unrealized_pnl)) * 100) / 100,
              legs: Array.isArray(msg.position?.legs) ? msg.position.legs : p.legs,
            }
            : p
        ))
        return {
          ...prev,
          summary: {
            ...prev.summary,
            unrealized_pnl: totalUnrealized,
            total_pnl: totalPnl,
            total_pnl_pct: Math.round((totalPnl / cap) * 10000) / 100,
            today_pnl: todayPnl,
            today_pnl_pct: Math.round((todayPnl / cap) * 10000) / 100,
            total_value: Math.round((cap + totalPnl) * 100) / 100,
          },
          breakdowns: { ...prev.breakdowns, by_strategy: byStrategy },
          open_positions: openPositions,
        }
      })
    }))
    return () => unsubs.forEach(u => u())
  }, [strategyIdsKey, fetchAnalytics, modeFilter])

  useEffect(() => {
    const symbols = symbolsKey.split('|').filter(Boolean)
    if (!symbols.length) return
    const unsubs = symbols.map(symbol => subscribeMarket(symbol, msg => {
      if (msg.type !== 'market_tick') return
      const price = Number(msg.price)
      if (!Number.isFinite(price) || price <= 0) return
      setData(prev => {
        if (!prev) return prev
        let changed = false
        const openPositions = prev.open_positions.map(pos => {
          if (String(pos.symbol || '').trim().toUpperCase() !== symbol) return pos
          changed = true
          return { ...pos, current_price: price }
        })
        return changed ? { ...prev, open_positions: openPositions } : prev
      })
    }))
    return () => unsubs.forEach(u => u())
  }, [symbolsKey])

  useEffect(() => {
    const keys = optionInstrumentKeys.split('|').filter(Boolean)
    if (!keys.length) return
    const unsubs = keys.map(key => subscribeInstrument(key, msg => {
      if (msg.type !== 'market_tick' || msg.instrument_key !== key) return
      const price = Number(msg.price)
      if (!Number.isFinite(price) || price <= 0) return
      setData(prev => {
        if (!prev) return prev
        const computeLegsUnrealized = (legs: Array<Record<string, any>>, fallback: number) => {
          const updated = legs.map(leg => leg.instrument_key === key ? { ...leg, current_premium: price } : leg)
          const allMarked = updated.length > 0 && updated.every(l => l.current_premium != null && Number.isFinite(Number(l.current_premium)))
          if (!allMarked) return { updated, unrealized: fallback }
          const u = updated.reduce((sum, l) => {
            const dir = String(l.action || 'BUY').toUpperCase() === 'BUY' ? 1 : -1
            const entry = Number(l.entry_fill_price ?? l.entry_market_price ?? l.entry_premium ?? 0)
            if (!entry) return sum
            return sum + (Number(l.current_premium) - entry) * Number(l.qty || 0) * dir
          }, 0)
          return { updated, unrealized: Math.round(u * 100) / 100 }
        }
        const byStrategy = prev.breakdowns.by_strategy.map(s => {
          if (!(s.legs || []).some(l => l.instrument_key === key)) return s
          const { updated, unrealized } = computeLegsUnrealized(s.legs, s.unrealized_pnl)
          return {
            ...s,
            legs: updated,
            unrealized_pnl: unrealized,
            total_pnl: Math.round((s.realized_pnl + unrealized) * 100) / 100,
          }
        })
        const openPositions = prev.open_positions.map(p => {
          if (!(p.legs || []).some(l => l.instrument_key === key)) return p
          const { updated, unrealized } = computeLegsUnrealized(p.legs, p.unrealized_pnl)
          return {
            ...p,
            legs: updated,
            unrealized_pnl: unrealized,
            total_pnl: Math.round((p.realized_pnl + unrealized) * 100) / 100,
          }
        })
        const totalUnrealized = Math.round(byStrategy.reduce((sum, s) => sum + Number(s.unrealized_pnl || 0), 0) * 100) / 100
        const totalPnl = Math.round((prev.summary.realized_pnl + totalUnrealized) * 100) / 100
        const todayPnl = Math.round((prev.summary.today_realized_pnl + totalUnrealized) * 100) / 100
        const cap = prev.summary.initial_capital || 500000
        return {
          ...prev,
          summary: {
            ...prev.summary,
            unrealized_pnl: totalUnrealized,
            total_pnl: totalPnl,
            total_pnl_pct: Math.round((totalPnl / cap) * 10000) / 100,
            today_pnl: todayPnl,
            today_pnl_pct: Math.round((todayPnl / cap) * 10000) / 100,
            total_value: Math.round((cap + totalPnl) * 100) / 100,
          },
          breakdowns: { ...prev.breakdowns, by_strategy: byStrategy },
          open_positions: openPositions,
        }
      })
    }))
    return () => unsubs.forEach(u => u())
  }, [optionInstrumentKeys])

  // Render Cumulative P&L Chart
  useEffect(() => {
    const container = chartContainerRef.current
    if (!container) return
    chartRef.current?.remove()
    const chart = createChart(container, {
      width: container.clientWidth,
      height: 260,
      layout: { background: { type: ColorType.Solid, color: '#0b1120' }, textColor: '#94a3b8' },
      grid: { vertLines: { color: '#162036' }, horzLines: { color: '#162036' } },
      timeScale: { timeVisible: true, secondsVisible: false, borderColor: '#1e293b' },
      rightPriceScale: { borderColor: '#1e293b' },
    })
    const latestPnl = data?.summary.total_pnl ?? 0
    const isPositive = latestPnl >= 0
    const areaSeries = chart.addAreaSeries({
      lineColor: isPositive ? '#10b981' : '#f43f5e',
      topColor: isPositive ? 'rgba(16, 185, 129, 0.35)' : 'rgba(244, 63, 94, 0.35)',
      bottomColor: isPositive ? 'rgba(16, 185, 129, 0.02)' : 'rgba(244, 63, 94, 0.02)',
      lineWidth: 2,
    })
    chartRef.current = chart
    areaSeriesRef.current = areaSeries

    const rawPoints = data?.equity_curve || []
    // Deduplicate timestamps for lightweight-charts (requires strictly increasing time)
    const deduped: Array<{ time: UTCTimestamp; value: number }> = []
    let lastTs = 0
    for (const pt of rawPoints) {
      const ts = pt.time <= lastTs ? lastTs + 1 : pt.time
      lastTs = ts
      deduped.push({ time: ts as UTCTimestamp, value: pt.cumulative_pnl })
    }
    if (deduped.length) {
      areaSeries.setData(deduped)
      chart.timeScale().fitContent()
    }

    const observer = new ResizeObserver(entries => {
      const w = entries[0]?.contentRect.width
      if (w) chart.applyOptions({ width: w })
    })
    observer.observe(container)
    return () => {
      observer.disconnect()
      chart.remove()
      chartRef.current = null
      areaSeriesRef.current = null
    }
  }, [data?.equity_curve, data?.summary.total_pnl])

  const summary = data?.summary
  const periodRows: PeriodBreakdown[] = useMemo(() => {
    if (!data) return []
    if (breakdownTab === 'daily') return data.breakdowns.daily
    if (breakdownTab === 'weekly') return data.breakdowns.weekly
    if (breakdownTab === 'monthly') return data.breakdowns.monthly
    return []
  }, [data, breakdownTab])

  const maxPeriodAbs = useMemo(
    () => Math.max(1, ...periodRows.map(r => Math.abs(r.net_pnl))),
    [periodRows],
  )
  const maxStratAbs = useMemo(
    () => Math.max(1, ...(data?.breakdowns.by_strategy || []).map(s => Math.abs(s.total_pnl))),
    [data?.breakdowns.by_strategy],
  )

  return (
    <div className="space-y-6">
      {/* Header + Mode Badge */}
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-slate-800 bg-slate-900/80 px-5 py-4">
        <div className="flex items-center gap-3">
          <div className="flex h-10 w-10 items-center justify-center rounded-lg bg-indigo-500/15 text-indigo-400">
            <Wallet size={20} />
          </div>
          <div>
            <div className="flex items-center gap-2.5">
              <h1 className="text-lg font-bold text-white">Portfolio & Performance Analytics</h1>
              <span
                className={`inline-flex items-center gap-1 rounded-full px-2.5 py-0.5 text-[11px] font-bold uppercase tracking-wider ${
                  data?.mode === 'real'
                    ? 'border border-rose-500/40 bg-rose-500/15 text-rose-300'
                    : 'border border-cyan-500/40 bg-cyan-500/15 text-cyan-300'
                }`}
              >
                <ShieldCheck size={12} />
                {data?.mode === 'real' ? 'REAL TRADING' : 'PAPER TRADING'}
              </span>
            </div>
            <p className="text-xs text-slate-400">
              {data?.mode === 'real'
                ? 'Live broker-executed P&L, orders, and strategy performance from Upstox.'
                : 'Live virtual paper trading P&L, orders, and strategy breakdowns synced from deployed strategies.'}
            </p>
          </div>
        </div>

        <div className="flex items-center gap-2">
          {data?.live_trading_enabled && (
            <div className="flex rounded-lg border border-slate-700 bg-slate-950 p-0.5 text-xs">
              <button
                type="button"
                onClick={() => setModeFilter('paper')}
                className={`rounded-md px-3 py-1.5 font-semibold transition ${
                  data.mode === 'paper' ? 'bg-cyan-500/20 text-cyan-300' : 'text-slate-400 hover:text-white'
                }`}
              >
                Paper
              </button>
              <button
                type="button"
                onClick={() => setModeFilter('real')}
                className={`rounded-md px-3 py-1.5 font-semibold transition ${
                  data.mode === 'real' ? 'bg-rose-500/20 text-rose-300' : 'text-slate-400 hover:text-white'
                }`}
              >
                Real
              </button>
            </div>
          )}
          <button
            type="button"
            onClick={() => void fetchAnalytics(modeFilter)}
            disabled={loading}
            className="inline-flex items-center gap-1.5 rounded-lg border border-slate-700 bg-slate-800 px-3 py-2 text-xs font-medium text-slate-200 transition hover:bg-slate-700 disabled:opacity-50"
          >
            <RefreshCw size={13} className={loading ? 'animate-spin' : ''} />
            Refresh
          </button>
        </div>
      </div>

      {error && (
        <div className="rounded-xl border border-rose-500/30 bg-rose-500/10 p-3 text-xs text-rose-300">
          {error}
        </div>
      )}

      {/* Primary KPI Cards */}
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-5">
        <div className="rounded-xl border border-slate-800 bg-slate-900 p-4">
          <div className="flex items-center justify-between text-xs font-medium text-slate-400">
            <span>Cumulative P&L (Live)</span>
            {summary && summary.total_pnl >= 0 ? (
              <ArrowUpRight size={15} className="text-emerald-400" />
            ) : (
              <ArrowDownRight size={15} className="text-rose-400" />
            )}
          </div>
          <div className={`mt-1 text-2xl font-bold tracking-tight tabular-nums ${
            (summary?.total_pnl ?? 0) >= 0 ? 'text-emerald-400' : 'text-rose-400'
          }`}>
            {money(summary?.total_pnl, true)}
          </div>
          <div className="mt-1 text-xs text-slate-500">
            {(summary?.total_pnl_pct ?? 0) >= 0 ? '+' : ''}{summary?.total_pnl_pct ?? 0}% on {money(summary?.initial_capital)}
          </div>
        </div>

        <div className="rounded-xl border border-slate-800 bg-slate-900 p-4">
          <div className="text-xs font-medium text-slate-400">Realized P&L (Net)</div>
          <div className={`mt-1 text-2xl font-bold tracking-tight tabular-nums ${
            (summary?.realized_pnl ?? 0) >= 0 ? 'text-emerald-400' : 'text-rose-400'
          }`}>
            {money(summary?.realized_pnl, true)}
          </div>
          <div className="mt-1 text-xs text-slate-500">
            Gross {money(summary?.gross_pnl, true)} · Charges {money(summary?.total_charges)}
          </div>
        </div>

        <div className="rounded-xl border border-slate-800 bg-slate-900 p-4">
          <div className="text-xs font-medium text-slate-400">Live Unrealized MTM</div>
          <div className={`mt-1 text-2xl font-bold tracking-tight tabular-nums ${
            (summary?.unrealized_pnl ?? 0) >= 0 ? 'text-emerald-400' : 'text-rose-400'
          }`}>
            {money(summary?.unrealized_pnl, true)}
          </div>
          <div className="mt-1 text-xs text-slate-500">
            {summary?.open_positions ?? 0} open · {summary?.active_strategies ?? 0}/{summary?.total_strategies ?? 0} running
          </div>
        </div>

        <div className="rounded-xl border border-slate-800 bg-slate-900 p-4">
          <div className="text-xs font-medium text-slate-400">Today&apos;s P&L</div>
          <div className={`mt-1 text-2xl font-bold tracking-tight tabular-nums ${
            (summary?.today_pnl ?? 0) >= 0 ? 'text-emerald-400' : 'text-rose-400'
          }`}>
            {money(summary?.today_pnl, true)}
          </div>
          <div className="mt-1 text-xs text-slate-500">
            Realized today {money(summary?.today_realized_pnl, true)}
          </div>
        </div>

        <div className="rounded-xl border border-slate-800 bg-slate-900 p-4">
          <div className="text-xs font-medium text-slate-400">Win Rate &amp; Orders</div>
          <div className="mt-1 text-2xl font-bold tracking-tight text-white tabular-nums">
            {summary?.win_rate ?? 0}%
          </div>
          <div className="mt-1 text-xs text-slate-500">
            {summary?.winning_trades ?? 0}W / {summary?.losing_trades ?? 0}L ({summary?.total_trades ?? 0} trades · {summary?.total_orders ?? 0} orders)
          </div>
        </div>
      </div>

      {/* Secondary Performance Stats Strip */}
      <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-6">
        <StatPill label="Portfolio Equity" value={money(summary?.total_value)} />
        <StatPill label="Profit Factor" value={String(summary?.profit_factor ?? 0)} />
        <StatPill label="Avg Win" value={money(summary?.avg_win, true)} positive />
        <StatPill label="Avg Loss" value={money(summary?.avg_loss, true)} positive={false} />
        <StatPill label="Best / Worst Trade" value={`${money(summary?.best_trade, true)} / ${money(summary?.worst_trade, true)}`} />
        <StatPill label="Max Drawdown" value={`${money(summary?.max_drawdown)} (${summary?.max_drawdown_pct ?? 0}%)`} positive={false} />
      </div>

      {/* Cumulative P&L Chart */}
      <div className="rounded-xl border border-slate-800 bg-slate-900 p-5">
        <div className="mb-3 flex items-center justify-between">
          <div>
            <h2 className="flex items-center gap-2 text-sm font-semibold text-white">
              <TrendingUp size={16} className="text-emerald-400" />
              Cumulative P&amp;L Curve
            </h2>
            <p className="text-xs text-slate-400">Chronological realized net P&amp;L progression across closed trades</p>
          </div>
          <span className="text-xs font-mono text-slate-400">
            {data?.equity_curve.length ?? 0} closed trade points
          </span>
        </div>
        {data?.equity_curve.length ? (
          <div ref={chartContainerRef} className="h-[260px] w-full overflow-hidden rounded-lg border border-slate-800" />
        ) : (
          <div className="flex h-[200px] items-center justify-center rounded-lg border border-dashed border-slate-800 text-xs text-slate-500">
            No closed trades yet to plot cumulative P&amp;L curve.
          </div>
        )}
      </div>

      {/* Breakdowns: Day-wise, Week-wise, Month-wise, Strategy-wise */}
      <div className="rounded-xl border border-slate-800 bg-slate-900 p-5 space-y-5">
        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-800 pb-3">
          <div>
            <h2 className="flex items-center gap-2 text-sm font-semibold text-white">
              <BarChart3 size={16} className="text-indigo-400" />
              P&amp;L &amp; Order Breakdown
            </h2>
            <p className="text-xs text-slate-400">Analyze performance day-wise, week-wise, month-wise, and strategy-wise</p>
          </div>
          <div className="flex flex-wrap gap-1.5 rounded-lg border border-slate-800 bg-slate-950 p-1 text-xs">
            {([
              ['daily', 'Day-wise', Calendar],
              ['weekly', 'Week-wise', Calendar],
              ['monthly', 'Month-wise', Calendar],
              ['strategy', 'Strategy-wise', Layers],
            ] as const).map(([key, label, Icon]) => (
              <button
                key={key}
                type="button"
                onClick={() => setBreakdownTab(key)}
                className={`inline-flex items-center gap-1.5 rounded-md px-3 py-1.5 font-medium transition ${
                  breakdownTab === key
                    ? 'bg-indigo-600 text-white shadow'
                    : 'text-slate-400 hover:bg-slate-800 hover:text-slate-200'
                }`}
              >
                <Icon size={13} />
                {label}
              </button>
            ))}
          </div>
        </div>

        {breakdownTab !== 'strategy' ? (
          periodRows.length === 0 ? (
            <div className="py-10 text-center text-xs text-slate-500">
              No trades or orders recorded for this breakdown yet.
            </div>
          ) : (
            <div className="space-y-5">
              {/* Visual Bar Chart */}
              <div className="rounded-lg border border-slate-800 bg-slate-950/70 p-4">
                <div className="mb-3 flex items-center justify-between text-xs text-slate-400">
                  <span>Net P&amp;L by {breakdownTab === 'daily' ? 'Day' : breakdownTab === 'weekly' ? 'Week' : 'Month'}</span>
                  <span className="flex items-center gap-3">
                    <span className="inline-flex items-center gap-1"><span className="h-2.5 w-2.5 rounded-sm bg-emerald-500" /> Profit</span>
                    <span className="inline-flex items-center gap-1"><span className="h-2.5 w-2.5 rounded-sm bg-rose-500" /> Loss</span>
                  </span>
                </div>
                <div className="flex h-44 items-end gap-2 overflow-x-auto pb-2">
                  {periodRows.slice(-24).map(row => {
                    const heightPct = Math.max(8, Math.round((Math.abs(row.net_pnl) / maxPeriodAbs) * 100))
                    const positive = row.net_pnl >= 0
                    return (
                      <div key={row.key} className="group flex min-w-[44px] flex-1 flex-col items-center justify-end gap-1.5 h-full">
                        <div className="text-[10px] font-mono text-slate-400 opacity-0 transition group-hover:opacity-100 whitespace-nowrap">
                          {money(row.net_pnl, true)}
                        </div>
                        <div className="flex w-full flex-1 items-end justify-center">
                          <div
                            title={`${row.label}\nNet P&L: ${money(row.net_pnl, true)}\nTrades: ${row.trades} | Orders: ${row.orders}\nWin Rate: ${row.win_rate}%`}
                            style={{ height: `${heightPct}%` }}
                            className={`w-full max-w-[34px] rounded-t-md transition-all ${
                              positive
                                ? 'bg-gradient-to-t from-emerald-600/80 to-emerald-400 group-hover:from-emerald-500 group-hover:to-emerald-300'
                                : 'bg-gradient-to-t from-rose-600/80 to-rose-400 group-hover:from-rose-500 group-hover:to-rose-300'
                            }`}
                          />
                        </div>
                        <div className="truncate max-w-[60px] text-[10px] text-slate-400" title={row.label}>
                          {row.label}
                        </div>
                      </div>
                    )
                  })}
                </div>
              </div>

              {/* Breakdown Table */}
              <div className="overflow-x-auto">
                <table className="w-full text-left text-xs">
                  <thead>
                    <tr className="border-b border-slate-800 text-[11px] uppercase tracking-wider text-slate-400">
                      <th className="px-3 py-2.5">Period</th>
                      <th className="px-3 py-2.5 text-right">Trades</th>
                      <th className="px-3 py-2.5 text-right">Orders</th>
                      <th className="px-3 py-2.5 text-right">W / L</th>
                      <th className="px-3 py-2.5 text-right">Win Rate</th>
                      <th className="px-3 py-2.5 text-right">Gross P&amp;L</th>
                      <th className="px-3 py-2.5 text-right">Charges</th>
                      <th className="px-3 py-2.5 text-right">Net P&amp;L</th>
                      <th className="px-3 py-2.5 text-right">Cumulative P&amp;L</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-800/60 font-mono">
                    {[...periodRows].reverse().map(row => (
                      <tr key={row.key} className="hover:bg-slate-800/30">
                        <td className="px-3 py-2.5 font-sans font-semibold text-white">{row.label}</td>
                        <td className="px-3 py-2.5 text-right text-slate-300">{row.trades}</td>
                        <td className="px-3 py-2.5 text-right text-slate-300">{row.orders}</td>
                        <td className="px-3 py-2.5 text-right text-slate-400">{row.wins} / {row.losses}</td>
                        <td className="px-3 py-2.5 text-right text-slate-200">{row.win_rate}%</td>
                        <td className={`px-3 py-2.5 text-right ${row.gross_pnl >= 0 ? 'text-emerald-400' : 'text-rose-400'}`}>
                          {money(row.gross_pnl, true)}
                        </td>
                        <td className="px-3 py-2.5 text-right text-amber-300/90">{money(row.charges)}</td>
                        <td className={`px-3 py-2.5 text-right font-bold ${row.net_pnl >= 0 ? 'text-emerald-400' : 'text-rose-400'}`}>
                          {money(row.net_pnl, true)}
                        </td>
                        <td className={`px-3 py-2.5 text-right font-semibold ${row.cumulative_pnl >= 0 ? 'text-cyan-300' : 'text-rose-300'}`}>
                          {money(row.cumulative_pnl, true)}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          )
        ) : (
          /* Strategy-wise Breakdown */
          <div className="space-y-5">
            {(data?.breakdowns.by_strategy || []).length === 0 ? (
              <div className="py-10 text-center text-xs text-slate-500">
                No deployed strategies found for this mode.
              </div>
            ) : (
              <>
                <div className="space-y-2.5 rounded-lg border border-slate-800 bg-slate-950/70 p-4">
                  <div className="text-xs font-medium text-slate-400">Strategy Total P&amp;L Comparison</div>
                  {data!.breakdowns.by_strategy.map(s => {
                    const widthPct = Math.max(4, Math.round((Math.abs(s.total_pnl) / maxStratAbs) * 100))
                    const positive = s.total_pnl >= 0
                    return (
                      <div key={s.strategy_id} className="space-y-1">
                        <div className="flex items-center justify-between text-xs">
                          <span className="truncate font-medium text-slate-200 pr-4">
                            {s.name} <span className="text-slate-500">({s.symbol} · {s.timeframe})</span>
                          </span>
                          <span className={`font-mono font-semibold shrink-0 ${positive ? 'text-emerald-400' : 'text-rose-400'}`}>
                            {money(s.total_pnl, true)}
                          </span>
                        </div>
                        <div className="h-2 w-full overflow-hidden rounded-full bg-slate-800">
                          <div
                            style={{ width: `${widthPct}%` }}
                            className={`h-full rounded-full ${positive ? 'bg-emerald-500' : 'bg-rose-500'}`}
                          />
                        </div>
                      </div>
                    )
                  })}
                </div>

                <div className="overflow-x-auto">
                  <table className="w-full text-left text-xs">
                    <thead>
                      <tr className="border-b border-slate-800 text-[11px] uppercase tracking-wider text-slate-400">
                        <th className="px-3 py-2.5">Strategy</th>
                        <th className="px-3 py-2.5">Symbol / TF</th>
                        <th className="px-3 py-2.5">Status</th>
                        <th className="px-3 py-2.5">Position</th>
                        <th className="px-3 py-2.5 text-right">Trades</th>
                        <th className="px-3 py-2.5 text-right">Orders</th>
                        <th className="px-3 py-2.5 text-right">Win Rate</th>
                        <th className="px-3 py-2.5 text-right">Realized</th>
                        <th className="px-3 py-2.5 text-right">Unrealized</th>
                        <th className="px-3 py-2.5 text-right">Total P&amp;L</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-800/60 font-mono">
                      {data!.breakdowns.by_strategy.map(s => (
                        <tr key={s.strategy_id} className="hover:bg-slate-800/30">
                          <td className="px-3 py-2.5 font-sans font-semibold text-white max-w-[260px] truncate" title={s.name}>
                            {s.name}
                          </td>
                          <td className="px-3 py-2.5 font-sans text-slate-400">{s.symbol} · {s.timeframe}</td>
                          <td className="px-3 py-2.5 font-sans">
                            <span className={`rounded px-2 py-0.5 text-[10px] font-semibold uppercase ${
                              s.archived
                                ? 'bg-slate-700/60 text-slate-400'
                                : s.status === 'running'
                                  ? 'bg-emerald-500/15 text-emerald-300'
                                  : 'bg-amber-500/15 text-amber-300'
                            }`}>
                              {s.archived ? 'archived' : s.status}
                            </span>
                          </td>
                          <td className="px-3 py-2.5 font-sans text-slate-300">
                            {s.position === 'FLAT' ? 'Flat' : `${s.position} (${s.quantity})`}
                          </td>
                          <td className="px-3 py-2.5 text-right text-slate-300">{s.trades}</td>
                          <td className="px-3 py-2.5 text-right text-slate-300">{s.orders}</td>
                          <td className="px-3 py-2.5 text-right text-slate-200">{s.win_rate}%</td>
                          <td className={`px-3 py-2.5 text-right ${s.realized_pnl >= 0 ? 'text-emerald-400' : 'text-rose-400'}`}>
                            {money(s.realized_pnl, true)}
                          </td>
                          <td className={`px-3 py-2.5 text-right ${s.unrealized_pnl >= 0 ? 'text-emerald-400' : 'text-rose-400'}`}>
                            {money(s.unrealized_pnl, true)}
                          </td>
                          <td className={`px-3 py-2.5 text-right font-bold ${s.total_pnl >= 0 ? 'text-emerald-400' : 'text-rose-400'}`}>
                            {money(s.total_pnl, true)}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </>
            )}
          </div>
        )}
      </div>

      {/* Open Positions, Orders & Closed Trades */}
      <div className="rounded-xl border border-slate-800 bg-slate-900 p-5 space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-800 pb-3">
          <div className="flex gap-1.5 rounded-lg border border-slate-800 bg-slate-950 p-1 text-xs">
            <button
              type="button"
              onClick={() => setActivityTab('positions')}
              className={`inline-flex items-center gap-1.5 rounded-md px-3 py-1.5 font-medium transition ${
                activityTab === 'positions' ? 'bg-indigo-600 text-white' : 'text-slate-400 hover:text-white'
              }`}
            >
              <Activity size={13} />
              Open Positions ({data?.open_positions.length ?? 0})
            </button>
            <button
              type="button"
              onClick={() => setActivityTab('orders')}
              className={`inline-flex items-center gap-1.5 rounded-md px-3 py-1.5 font-medium transition ${
                activityTab === 'orders' ? 'bg-indigo-600 text-white' : 'text-slate-400 hover:text-white'
              }`}
            >
              <ListOrdered size={13} />
              Orders ({data?.recent_orders.length ?? 0})
            </button>
            <button
              type="button"
              onClick={() => setActivityTab('trades')}
              className={`inline-flex items-center gap-1.5 rounded-md px-3 py-1.5 font-medium transition ${
                activityTab === 'trades' ? 'bg-indigo-600 text-white' : 'text-slate-400 hover:text-white'
              }`}
            >
              <TrendingUp size={13} />
              Closed Trades ({data?.recent_trades.length ?? 0})
            </button>
          </div>
        </div>

        {activityTab === 'positions' && (
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead>
                <tr className="border-b border-slate-800 text-[11px] uppercase tracking-wider text-slate-400">
                  <th className="px-3 py-2.5">Strategy</th>
                  <th className="px-3 py-2.5">Symbol</th>
                  <th className="px-3 py-2.5">Side</th>
                  <th className="px-3 py-2.5 text-right">Qty</th>
                  <th className="px-3 py-2.5 text-right">Entry Spot</th>
                  <th className="px-3 py-2.5 text-right">Live Spot</th>
                  <th className="px-3 py-2.5 text-right">Unrealized P&amp;L</th>
                  <th className="px-3 py-2.5 text-right">Total Strategy P&amp;L</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/60 font-mono">
                {(data?.open_positions || []).map(pos => (
                  <tr key={pos.strategy_id} className="hover:bg-slate-800/30">
                    <td className="px-3 py-2.5 font-sans font-semibold text-white">{pos.strategy_name}</td>
                    <td className="px-3 py-2.5 font-sans text-slate-300">{pos.symbol} · {pos.timeframe}</td>
                    <td className="px-3 py-2.5">
                      <span className={`rounded px-2 py-0.5 text-[10px] font-bold ${
                        pos.side === 'LONG' ? 'bg-emerald-500/15 text-emerald-300' : 'bg-rose-500/15 text-rose-300'
                      }`}>
                        {pos.side}
                      </span>
                    </td>
                    <td className="px-3 py-2.5 text-right text-slate-300">{pos.quantity}</td>
                    <td className="px-3 py-2.5 text-right text-slate-300">{formatMarketPrice(pos.entry_price)}</td>
                    <td className="px-3 py-2.5 text-right text-white font-semibold">{formatMarketPrice(pos.current_price)}</td>
                    <td className={`px-3 py-2.5 text-right font-bold ${pos.unrealized_pnl >= 0 ? 'text-emerald-400' : 'text-rose-400'}`}>
                      {money(pos.unrealized_pnl, true)}
                    </td>
                    <td className={`px-3 py-2.5 text-right font-semibold ${pos.total_pnl >= 0 ? 'text-emerald-400' : 'text-rose-400'}`}>
                      {money(pos.total_pnl, true)}
                    </td>
                  </tr>
                ))}
                {(data?.open_positions || []).length === 0 && (
                  <tr>
                    <td colSpan={8} className="py-8 text-center font-sans text-xs text-slate-500">
                      No open positions right now.
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>
        )}

        {activityTab === 'orders' && (
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead>
                <tr className="border-b border-slate-800 text-[11px] uppercase tracking-wider text-slate-400">
                  <th className="px-3 py-2.5">Time (IST)</th>
                  <th className="px-3 py-2.5">Strategy</th>
                  <th className="px-3 py-2.5">Instrument</th>
                  <th className="px-3 py-2.5">Side</th>
                  <th className="px-3 py-2.5 text-right">Qty</th>
                  <th className="px-3 py-2.5 text-right">Fill Price</th>
                  <th className="px-3 py-2.5">Status</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/60 font-mono">
                {(data?.recent_orders || []).map(ord => (
                  <tr key={ord.id} className="hover:bg-slate-800/30">
                    <td className="px-3 py-2.5 font-sans text-slate-400 whitespace-nowrap">{timeIST(ord.created_at)}</td>
                    <td className="px-3 py-2.5 font-sans font-medium text-white max-w-[220px] truncate" title={ord.strategy_name}>{ord.strategy_name}</td>
                    <td className="px-3 py-2.5 font-sans text-slate-300">{ord.trading_symbol || ord.symbol}</td>
                    <td className="px-3 py-2.5">
                      <span className={`rounded px-2 py-0.5 text-[10px] font-bold ${
                        ord.side.toUpperCase() === 'BUY' ? 'bg-emerald-500/15 text-emerald-300' : 'bg-rose-500/15 text-rose-300'
                      }`}>
                        {ord.side}
                      </span>
                    </td>
                    <td className="px-3 py-2.5 text-right text-slate-300">{ord.quantity}</td>
                    <td className="px-3 py-2.5 text-right text-white">{formatMarketPrice(ord.price)}</td>
                    <td className="px-3 py-2.5 font-sans">
                      <span className="rounded bg-slate-800 px-2 py-0.5 text-[10px] font-semibold uppercase text-slate-300">
                        {ord.status}
                      </span>
                    </td>
                  </tr>
                ))}
                {(data?.recent_orders || []).length === 0 && (
                  <tr>
                    <td colSpan={7} className="py-8 text-center font-sans text-xs text-slate-500">
                      No orders recorded yet.
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>
        )}

        {activityTab === 'trades' && (
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead>
                <tr className="border-b border-slate-800 text-[11px] uppercase tracking-wider text-slate-400">
                  <th className="px-3 py-2.5">Exit Time (IST)</th>
                  <th className="px-3 py-2.5">Strategy</th>
                  <th className="px-3 py-2.5">Instrument</th>
                  <th className="px-3 py-2.5">Side</th>
                  <th className="px-3 py-2.5 text-right">Qty</th>
                  <th className="px-3 py-2.5 text-right">Entry</th>
                  <th className="px-3 py-2.5 text-right">Exit</th>
                  <th className="px-3 py-2.5 text-right">Charges</th>
                  <th className="px-3 py-2.5 text-right">Net P&amp;L</th>
                  <th className="px-3 py-2.5">Reason</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/60 font-mono">
                {(data?.recent_trades || []).map(tr => (
                  <tr key={tr.id} className="hover:bg-slate-800/30">
                    <td className="px-3 py-2.5 font-sans text-slate-400 whitespace-nowrap">{timeIST(tr.exit_time)}</td>
                    <td className="px-3 py-2.5 font-sans font-medium text-white max-w-[200px] truncate" title={tr.strategy_name}>{tr.strategy_name}</td>
                    <td className="px-3 py-2.5 font-sans text-slate-300">{tr.trading_symbol || tr.symbol}</td>
                    <td className="px-3 py-2.5 text-slate-300">{tr.side}</td>
                    <td className="px-3 py-2.5 text-right text-slate-300">{tr.quantity}</td>
                    <td className="px-3 py-2.5 text-right text-slate-300">{formatMarketPrice(tr.entry_price)}</td>
                    <td className="px-3 py-2.5 text-right text-slate-300">{formatMarketPrice(tr.exit_price)}</td>
                    <td className="px-3 py-2.5 text-right text-amber-300/90">{money(tr.charges)}</td>
                    <td className={`px-3 py-2.5 text-right font-bold ${tr.net_pnl >= 0 ? 'text-emerald-400' : 'text-rose-400'}`}>
                      {money(tr.net_pnl, true)}
                    </td>
                    <td className="px-3 py-2.5 font-sans text-slate-400">{tr.exit_reason}</td>
                  </tr>
                ))}
                {(data?.recent_trades || []).length === 0 && (
                  <tr>
                    <td colSpan={10} className="py-8 text-center font-sans text-xs text-slate-500">
                      No closed trades recorded yet.
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </div>
  )
}

function StatPill({ label, value, positive }: { label: string; value: string; positive?: boolean }) {
  const color = positive === undefined ? 'text-white' : positive ? 'text-emerald-400' : 'text-rose-400'
  return (
    <div className="rounded-xl border border-slate-800 bg-slate-900/70 px-3.5 py-2.5">
      <div className="text-[11px] text-slate-400">{label}</div>
      <div className={`mt-0.5 text-sm font-semibold font-mono tabular-nums ${color}`}>{value}</div>
    </div>
  )
}
