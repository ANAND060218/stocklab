import { useEffect, useRef, useState } from 'react'
import { TrendingUp, TrendingDown, Play, Pause, Shield, Activity, RefreshCw } from 'lucide-react'
import { subscribeMarket, subscribeStrategy } from '../services/marketSocket'
import { useMarketStore } from '../stores/marketStore'
import { getCachedJson } from '../services/api'
import { formatMarketPrice } from '../utils/marketPrice'
import { markUnderlyingPosition } from '../utils/dashboardPositions'

interface PortfolioData {
  cash: number
  positions_value: number
  total_value: number
  today_pnl: number
  today_pnl_pct: number
  total_pnl: number
  total_pnl_pct: number
  open_positions: number
  margin_used: number
  active_strategies: number
  total_strategies: number
}

interface StrategyItem {
  id: number
  name: string
  instrument: string
  status: string
  capital: number
  pnl: number | null
  trades: number
  win_rate: number
}

interface PositionItem {
  id: number
  symbol: string
  side: string
  quantity: number
  entry_price: number
  current_price: number
  unrealized_pnl: number
  unrealized_pnl_pct: number
  is_option?: boolean
}

export default function Dashboard() {
  const [portfolio, setPortfolio] = useState<PortfolioData | null>(null)
  const [strategies, setStrategies] = useState<StrategyItem[]>([])
  const [positions, setPositions] = useState<PositionItem[]>([])
  const [niftyQuote, setNiftyQuote] = useState<any>(null)
  const [bankQuote, setBankQuote] = useState<any>(null)
  const [loading, setLoading] = useState<boolean>(false)
  const [performance, setPerformance] = useState<any>(null)
  const [performanceLoading, setPerformanceLoading] = useState(false)
  const positionsRef = useRef<PositionItem[]>([])
  const dashboardRequestRef = useRef<AbortController | null>(null)
  const performanceRequestRef = useRef<AbortController | null>(null)
  const { connected, lastTickAt } = useMarketStore()

  const fetchDashboardData = async () => {
    dashboardRequestRef.current?.abort()
    const controller = new AbortController()
    dashboardRequestRef.current = controller
    setLoading(true)
    try {
      const results = await Promise.allSettled([
        getCachedJson<PortfolioData>('/api/portfolio/state', {
          signal: controller.signal,
          ttlMs: 1500,
        }),
        getCachedJson<StrategyItem[]>('/api/strategies', {
          signal: controller.signal,
          ttlMs: 1500,
        }),
        getCachedJson<PositionItem[]>('/api/trading/positions', {
          signal: controller.signal,
          ttlMs: 1500,
        }),
      ])
      if (controller.signal.aborted) return
      if (results[0].status === 'fulfilled') setPortfolio(results[0].value)
      if (results[1].status === 'fulfilled') setStrategies(results[1].value)
      if (results[2].status === 'fulfilled') setPositions(results[2].value)
      const failed = results.find(
        result => result.status === 'rejected' && result.reason?.name !== 'AbortError',
      )
      if (failed?.status === 'rejected') {
        console.error('Failed to load part of the dashboard:', failed.reason)
      }
    } catch (err) {
      if ((err as Error)?.name !== 'AbortError') {
        console.error('Failed to load dashboard:', err)
      }
    } finally {
      if (dashboardRequestRef.current === controller) {
        dashboardRequestRef.current = null
        setLoading(false)
      }
    }
  }

  const fetchPerformanceData = async () => {
    performanceRequestRef.current?.abort()
    const controller = new AbortController()
    performanceRequestRef.current = controller
    setPerformanceLoading(true)
    try {
      const data = await getCachedJson<any>('/api/performance', {
        signal: controller.signal,
        ttlMs: 5000,
      })
      if (!controller.signal.aborted) setPerformance(data)
    } catch (reason) {
      if ((reason as Error)?.name !== 'AbortError') {
        console.error('Failed to load backend performance metrics:', reason)
      }
    } finally {
      if (performanceRequestRef.current === controller) {
        performanceRequestRef.current = null
        setPerformanceLoading(false)
      }
    }
  }

  useEffect(() => {
    void fetchDashboardData()
    void fetchPerformanceData()
    const unsubscribeNifty = subscribeMarket('NIFTY 50', tick => {
      setNiftyQuote((current: any) => ({
        ...current,
        ltp: tick.price,
        change: tick.change ?? current?.change ?? null,
        change_pct: tick.change_pct ?? current?.change_pct ?? null,
      }))
    })
    const unsubscribeBank = subscribeMarket('BANK NIFTY', tick => {
      setBankQuote((current: any) => ({
        ...current,
        ltp: tick.price,
        change: tick.change ?? current?.change ?? null,
        change_pct: tick.change_pct ?? current?.change_pct ?? null,
      }))
    })
    return () => {
      dashboardRequestRef.current?.abort()
      performanceRequestRef.current?.abort()
      unsubscribeNifty()
      unsubscribeBank()
    }
  }, [])

  useEffect(() => {
    positionsRef.current = positions
  }, [positions])

  useEffect(() => {
    const symbols = [...new Set(positions.map(position => position.symbol.trim().toUpperCase()))]
    const unsubscribe = symbols.map(symbol => subscribeMarket(symbol, tick => {
      const current = positionsRef.current
      let pnlDelta = 0
      const next = current.map(position => {
        if (position.symbol.trim().toUpperCase() !== symbol) return position
        const marked = markUnderlyingPosition(position, tick.price)
        if (!marked) return position
        pnlDelta += marked.unrealized_pnl - position.unrealized_pnl
        return marked
      })
      positionsRef.current = next
      setPositions(next)
      if (pnlDelta) {
        setPortfolio(currentPortfolio => currentPortfolio ? {
          ...currentPortfolio,
          today_pnl: currentPortfolio.today_pnl + pnlDelta,
          total_pnl: currentPortfolio.total_pnl + pnlDelta,
          total_value: currentPortfolio.total_value + pnlDelta,
        } : currentPortfolio)
      }
    }))
    return () => unsubscribe.forEach(stop => stop())
  }, [positions.map(position => position.symbol.trim().toUpperCase()).sort().join('|')])

  useEffect(() => {
    const unsubscribe = strategies.map(strategy => subscribeStrategy(strategy.id, message => {
      if (message.type !== 'strategy_update' || !message.pnl) return
      setStrategies(current => current.map(item => item.id === message.strategy_id ? {
        ...item,
        status: message.status ?? item.status,
        pnl: message.pnl.total == null ? null : Number(message.pnl.total),
      } : item))
    }))
    return () => unsubscribe.forEach(stop => stop())
  }, [strategies.map(strategy => strategy.id).sort((a, b) => a - b).join('|')])

  return (
    <div className="space-y-6">
      {/* Top Market Ticker Bar */}
      <div className="grid grid-cols-1 sm:grid-cols-2 md:grid-cols-4 gap-3 sm:gap-4">
        <TickerCard
          name="NIFTY 50"
          price={niftyQuote?.ltp != null ? formatMarketPrice(niftyQuote.ltp) : 'Waiting for live tick'}
          change={niftyQuote?.change}
          changePct={niftyQuote?.change_pct}
        />
        <TickerCard
          name="BANK NIFTY"
          price={bankQuote?.ltp != null ? formatMarketPrice(bankQuote.ltp) : 'Waiting for live tick'}
          change={bankQuote?.change}
          changePct={bankQuote?.change_pct}
        />
        <TickerCard
          name="INDIA VIX"
          price="Not streamed"
          change={null}
          changePct={null}
        />
        <div className="p-4 bg-slate-900 border border-slate-800 rounded-xl flex items-center justify-between">
          <div>
            <span className="text-xs text-slate-400 block font-medium">Paper Mode Engine</span>
            <span className={`text-sm font-bold flex items-center gap-1.5 mt-0.5 ${connected && !lastTickAt ? 'text-amber-300' : connected ? 'text-slate-300' : 'text-slate-400'}`}>
              <span className={`w-2 h-2 rounded-full ${connected && !lastTickAt ? 'bg-amber-300' : connected ? 'bg-slate-400' : 'bg-slate-500'}`}></span>
              {lastTickAt
                ? `Last market tick ${new Date(lastTickAt).toLocaleTimeString()}`
                : connected ? 'Socket open; waiting for tick' : 'Market socket offline'}
            </span>
          </div>
          <button
            onClick={fetchDashboardData}
            disabled={loading}
            className="p-2 bg-slate-800 hover:bg-slate-700 rounded-lg text-slate-300 transition"
            title="Refresh All Data"
          >
            <RefreshCw size={15} className={loading ? 'animate-spin' : ''} />
          </button>
        </div>
      </div>

      {/* Main Account Metrics */}
      <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-4 gap-4">
        <MetricCard
          title="Virtual Capital"
          value={portfolio ? `₹${portfolio.total_value.toLocaleString('en-IN')}` : '—'}
          trend={portfolio ? `${portfolio.total_pnl_pct}% Total` : 'Waiting for portfolio'}
          positive={true}
          subtitle={`Available Cash: ${portfolio ? `₹${portfolio.cash.toLocaleString('en-IN')}` : '—'}`}
        />
        <MetricCard
          title="Today's Paper P&L"
          value={portfolio ? `₹${portfolio.today_pnl.toLocaleString('en-IN')}` : '—'}
          trend={portfolio ? `${portfolio.today_pnl_pct}% today` : 'Waiting for portfolio'}
          positive={true}
          subtitle="Realized + MTM Unrealized"
        />
        <MetricCard
          title="Open Positions"
          value={positions.length.toString()}
          subtitle={`Margin Used: ${portfolio ? `₹${portfolio.margin_used.toLocaleString('en-IN')}` : '—'}`}
        />
        <MetricCard
          title="Active Strategies"
          value={portfolio ? `${portfolio.active_strategies} / ${portfolio.total_strategies}` : '—'}
          subtitle="Concurrent running engines"
        />
      </div>

      <section className="p-5 bg-slate-900 border border-slate-800 rounded-xl space-y-4">
        <div className="flex items-center justify-between border-b border-slate-800 pb-3">
          <div>
            <h3 className="text-sm font-semibold text-white">Backend Performance</h3>
            <p className="text-xs text-slate-400">Measured runtime and queue health; refresh on demand</p>
          </div>
          <button
            onClick={fetchPerformanceData}
            disabled={performanceLoading}
            className="p-2 bg-slate-800 hover:bg-slate-700 rounded-lg text-slate-300 transition"
            title="Refresh backend performance"
          >
            <RefreshCw size={15} className={performanceLoading ? 'animate-spin' : ''} />
          </button>
        </div>
        <div className="grid grid-cols-2 md:grid-cols-4 gap-3">
          <MetricCard title="Event-loop lag p95" value={latencyText(performance?.event_loop_lag_ms)} />
          <MetricCard title="Strategy eval p95" value={latencyText(performance?.strategy_evaluation_latency_ms)} />
          <MetricCard title="Tick processing p95" value={latencyText(performance?.tick_ingestion_latency_ms)} />
          <MetricCard title="WS queue" value={String(performance?.queue_depths?.websocket_total ?? '—')} />
          <MetricCard title="Process CPU" value={percentText(performance?.process?.cpu_percent)} />
          <MetricCard title="Process memory" value={memoryText(performance?.process?.memory_bytes)} />
          <MetricCard title="Backtests active / queued" value={`${performance?.backtests?.active ?? '—'} / ${performance?.backtests?.queued ?? '—'}`} />
          <MetricCard title="Optimizations active / queued" value={`${performance?.optimizations?.active ?? '—'} / ${performance?.optimizations?.queued ?? '—'}`} />
          <MetricCard title="Database query p95" value={latencyText(performance?.database?.query_latency_ms)} />
          <MetricCard title="Active strategies" value={String(performance?.active_strategies ?? '—')} />
          <MetricCard title="Worker failures" value={String(Object.entries(performance?.counters || {})
            .filter(([name]) => name.endsWith('.failures'))
            .reduce((total, [, count]) => total + Number(count), 0))} />
          <MetricCard title="WS coalesced" value={String(performance?.websocket?.messages_coalesced ?? '—')} />
        </div>
      </section>

      {/* Active Strategies & Open Positions Grid */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
        {/* Strategy Status Card */}
        <div className="p-5 bg-slate-900 border border-slate-800 rounded-xl space-y-4">
          <div className="flex items-center justify-between border-b border-slate-800 pb-3">
            <div>
              <h3 className="text-sm font-semibold text-white">Active Quant Strategies</h3>
              <p className="text-xs text-slate-400">Multi-strategy parallel execution instances</p>
            </div>
            <span className="px-2.5 py-0.5 rounded-full text-xs font-semibold bg-indigo-500/10 text-indigo-400 border border-indigo-500/20">
              {strategies.filter(s => s.status === 'running').length} Running
            </span>
          </div>

          <div className="space-y-3">
            {strategies.map((strat) => {
              const pnl = strat.pnl != null && Number.isFinite(strat.pnl) ? strat.pnl : null
              return (
              <div key={strat.id} className="flex items-center justify-between p-3 bg-slate-800/60 border border-slate-700/60 rounded-lg">
                <div className="space-y-0.5">
                  <div className="flex items-center gap-2">
                    <span className="font-semibold text-sm text-white">{strat.name}</span>
                    <span className="text-[10px] px-1.5 py-0.2 bg-slate-700 text-slate-300 rounded font-mono">
                      {strat.instrument}
                    </span>
                  </div>
                  <div className="text-xs text-slate-400">
                    Allocated: ₹{strat.capital.toLocaleString('en-IN')} | Win Rate: {strat.win_rate}%
                  </div>
                </div>

                <div className="text-right">
                  <div className={`text-sm font-bold font-mono ${pnl == null ? 'text-slate-400' : pnl >= 0 ? 'text-emerald-400' : 'text-rose-400'}`}>
                    {pnl == null ? 'P&L unavailable' : `${pnl >= 0 ? '+' : ''}₹${pnl.toLocaleString('en-IN')}`}
                  </div>
                  <span className={`text-[10px] font-semibold uppercase ${strat.status === 'running' ? 'text-emerald-400' : 'text-amber-400'}`}>
                    ● {strat.status}
                  </span>
                </div>
              </div>
              )
            })}
          </div>
        </div>

        {/* Open Paper Positions Card */}
        <div className="p-5 bg-slate-900 border border-slate-800 rounded-xl space-y-4">
          <div className="flex items-center justify-between border-b border-slate-800 pb-3">
            <div>
              <h3 className="text-sm font-semibold text-white">Open Paper Positions</h3>
              <p className="text-xs text-slate-400">Single-instrument marks; option baskets are shown under their strategy.</p>
            </div>
            <span className="px-2.5 py-0.5 rounded-full text-xs font-semibold bg-emerald-500/10 text-emerald-400 border border-emerald-500/20">
              {positions.length} Active
            </span>
          </div>

          <div className="space-y-3">
            {positions.map((pos) => (
              <div key={pos.id} className="p-3 bg-slate-800/60 border border-slate-700/60 rounded-lg space-y-2">
                <div className="flex items-center justify-between">
                  <div className="flex items-center gap-2">
                    <span className="font-bold text-white text-sm">{pos.symbol}</span>
                    <span className={`text-[10px] font-bold px-1.5 py-0.5 rounded ${
                      pos.side === 'LONG' ? 'bg-emerald-500/20 text-emerald-400' : 'bg-rose-500/20 text-rose-400'
                    }`}>
                      {pos.side} ({pos.quantity} qty)
                    </span>
                  </div>
                  <div className={`text-sm font-bold font-mono ${pos.unrealized_pnl >= 0 ? 'text-emerald-400' : 'text-rose-400'}`}>
                    {pos.unrealized_pnl >= 0 ? '+' : ''}₹{pos.unrealized_pnl.toLocaleString('en-IN')} ({pos.unrealized_pnl_pct}%)
                  </div>
                </div>

                <div className="flex items-center justify-between text-xs text-slate-400 font-mono">
                  <span>Entry: {formatMarketPrice(pos.entry_price)}</span>
                  <span className="tabular-nums">LTP: {formatMarketPrice(pos.current_price)}</span>
                  <span className="text-amber-400">Trailing SL: Active</span>
                </div>
              </div>
            ))}

            {positions.length === 0 && (
              <div className="text-center py-8 text-xs text-slate-500">
                No open single-instrument paper positions currently.
              </div>
            )}
          </div>
        </div>
      </div>
    </div>
  )
}

function latencyText(value: { p95?: number | null } | undefined) {
  return value?.p95 == null ? '—' : `${value.p95.toFixed(1)} ms`
}

function percentText(value: number | null | undefined) {
  return value == null ? '—' : `${value.toFixed(1)}%`
}

function memoryText(value: number | null | undefined) {
  return value == null ? '—' : `${(value / 1024 / 1024).toFixed(0)} MB`
}

function MetricCard({ title, value, trend, positive, subtitle }: any) {
  return (
    <div className="p-4 bg-slate-900 border border-slate-800 rounded-xl space-y-1">
      <div className="text-slate-400 text-xs font-medium">{title}</div>
      <div className="text-2xl font-bold text-white tracking-tight">{value}</div>
      <div className="flex items-center justify-between pt-1">
        {trend && (
          <span className={`text-xs font-semibold ${positive ? 'text-emerald-400' : 'text-rose-400'}`}>
            {trend}
          </span>
        )}
        {subtitle && <span className="text-[11px] text-slate-500">{subtitle}</span>}
      </div>
    </div>
  )
}

function TickerCard({ name, price, change, changePct }: any) {
  const isPos = Number(change) >= 0
  return (
    <div className="p-3.5 bg-slate-900 border border-slate-800 rounded-xl space-y-1">
      <span className="text-xs text-slate-400 font-medium">{name}</span>
      <div className="whitespace-nowrap text-lg font-bold tabular-nums text-white tracking-tight">{price}</div>
      {change != null && changePct != null && (
        <div className={`text-xs font-semibold flex items-center ${isPos ? 'text-emerald-400' : 'text-rose-400'}`}>
          {isPos ? <TrendingUp size={12} className="mr-1" /> : <TrendingDown size={12} className="mr-1" />}
          {isPos ? '+' : ''}{Number(change).toFixed(2)} ({Number(changePct).toFixed(2)}%)
        </div>
      )}
    </div>
  )
}
