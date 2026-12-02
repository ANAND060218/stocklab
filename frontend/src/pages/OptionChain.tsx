import { useEffect, useMemo, useState } from 'react'
import { AlertCircle, RefreshCw } from 'lucide-react'
import { subscribeInstrument, subscribeMarket } from '../services/marketSocket'
import { formatMarketPrice } from '../utils/marketPrice'

interface OptionStrike {
  strike: number
  is_atm: boolean
  call_instrument_key?: string | null
  call_ltp: number | null
  call_delta: number | null
  call_gamma: number | null
  call_theta: number | null
  call_vega: number | null
  call_iv: number | null
  call_oi: number
  call_oi_change: number | null
  call_oi_change_pct: number | null
  call_volume: number
  call_oi_interpretation: string | null
  put_instrument_key?: string | null
  put_ltp: number | null
  put_delta: number | null
  put_gamma: number | null
  put_theta: number | null
  put_vega: number | null
  put_iv: number | null
  put_oi: number
  put_oi_change: number | null
  put_oi_change_pct: number | null
  put_volume: number
  put_oi_interpretation: string | null
  strike_pcr: number | null
}

interface OptionChainData {
  symbol: string
  spot_price: number
  previous_spot_close: number | null
  atm_strike: number
  expiry_date: string
  dte: number | null
  pcr: number | null
  volume_pcr: number | null
  atm_pcr: number | null
  max_pain: number | null
  total_call_oi_change: number | null
  total_put_oi_change: number | null
  total_call_oi_change_pct: number | null
  total_put_oi_change_pct: number | null
  highest_call_oi: number | null
  highest_put_oi: number | null
  top_three_call_oi_share_pct: number | null
  top_three_put_oi_share_pct: number | null
  total_call_oi: number
  total_put_oi: number
  total_call_vol: number
  total_put_vol: number
  atm_straddle_premium: number | null
  atm_straddle_change: number | null
  atm_iv: number | null
  atm_iv_skew_put_minus_call: number | null
  risk_reversal_25d_put_minus_call: number | null
  expected_move_1sigma: number | null
  iv_rank: { value: number | null; status: string; reason: string }
  iv_percentile: { value: number | null; status: string; reason: string }
  historical_volatility: { value: number | null; status: string; reason: string }
  data_provenance: { provider: string; source_type: string; retrieved_at: string; is_approximation: boolean }
  strikes: OptionStrike[]
}

type StrikeMetric = 'oi' | 'oi_change' | 'volume'

interface PositionQuantity {
  call: number
  put: number
}

const strikeMetricConfig: Record<StrikeMetric, { title: string; call: (strike: OptionStrike) => number | null; put: (strike: OptionStrike) => number | null }> = {
  oi: {
    title: 'Open Interest by Strike',
    call: (strike) => strike.call_oi,
    put: (strike) => strike.put_oi,
  },
  oi_change: {
    title: 'Change in OI by Strike',
    call: (strike) => strike.call_oi_change,
    put: (strike) => strike.put_oi_change,
  },
  volume: {
    title: 'Volume by Strike',
    call: (strike) => strike.call_volume,
    put: (strike) => strike.put_volume,
  },
}

export function selectStrikeWindow<T extends { strike: number }>(
  strikes: T[],
  atmStrike: number,
  range: number | 'all',
): T[] {
  if (range === 'all' || strikes.length === 0) return strikes
  const atmIndex = strikes.reduce((closest, strike, index, rows) =>
    Math.abs(strike.strike - atmStrike) < Math.abs(rows[closest].strike - atmStrike)
      ? index
      : closest, 0)
  return strikes.slice(Math.max(0, atmIndex - range), atmIndex + range + 1)
}

function StrikeBarChart({ strikes, metric }: { strikes: OptionStrike[]; metric: StrikeMetric }) {
  const config = strikeMetricConfig[metric]
  const width = 760
  const rowHeight = 28
  const height = Math.max(220, strikes.length * rowHeight + 42)
  const center = 380
  const halfBarWidth = 272
  const maximum = Math.max(
    1,
    ...strikes.flatMap((strike) => [
      Math.abs(config.call(strike) ?? 0),
      Math.abs(config.put(strike) ?? 0),
    ]),
  )

  if (!strikes.length || (metric === 'oi_change' && !strikes.some(
    (strike) => strike.call_oi_change != null || strike.put_oi_change != null,
  ))) {
    return (
      <div className="flex h-56 items-center justify-center text-xs text-slate-500">
        {strikes.length ? 'OI change is not available in this snapshot.' : 'No strike data available.'}
      </div>
    )
  }

  return (
    <div className="max-h-80 overflow-y-auto">
      <svg
        viewBox={`0 0 ${width} ${height}`}
        className="w-full"
        role="img"
        aria-label={`${config.title}: calls and puts by strike`}
      >
        <line x1={center} y1="8" x2={center} y2={height - 8} stroke="#475569" strokeDasharray="3 4" />
        {strikes.map((strike, index) => {
          const y = index * rowHeight + 24
          const callValue = config.call(strike)
          const putValue = config.put(strike)
          const callWidth = Math.abs(callValue ?? 0) / maximum * halfBarWidth
          const putWidth = Math.abs(putValue ?? 0) / maximum * halfBarWidth
          const callColor = metric === 'oi_change' && callValue != null && callValue < 0 ? '#f87171' : '#34d399'
          const putColor = metric === 'oi_change' && putValue != null && putValue < 0 ? '#f87171' : '#fb7185'

          return (
            <g key={strike.strike}>
              <title>
                {`${strike.strike} — Calls: ${callValue == null ? 'unavailable' : callValue.toLocaleString('en-IN')}, Puts: ${putValue == null ? 'unavailable' : putValue.toLocaleString('en-IN')}`}
              </title>
              <rect x={center - callWidth} y={y - 7} width={callWidth} height="14" rx="2" fill={callColor} opacity="0.8" />
              <rect x={center} y={y - 7} width={putWidth} height="14" rx="2" fill={putColor} opacity="0.8" />
              <text x={center} y={y + 4} textAnchor="middle" fill={strike.is_atm ? '#fbbf24' : '#cbd5e1'} fontSize="10" fontWeight={strike.is_atm ? 700 : 400}>
                {strike.strike}
              </text>
            </g>
          )
        })}
      </svg>
    </div>
  )
}

function IvSmileChart({ strikes }: { strikes: OptionStrike[] }) {
  const width = 720
  const height = 240
  const padding = { top: 16, right: 18, bottom: 32, left: 42 }
  const values = strikes.flatMap((strike) => [strike.call_iv, strike.put_iv])
    .filter((value): value is number => value != null && Number.isFinite(value))

  if (!strikes.length || values.length === 0) {
    return <div className="flex h-56 items-center justify-center text-xs text-slate-500">IV values are not available in this snapshot.</div>
  }

  const minStrike = Math.min(...strikes.map((strike) => strike.strike))
  const maxStrike = Math.max(...strikes.map((strike) => strike.strike))
  const minIv = Math.min(...values)
  const maxIv = Math.max(...values)
  const ivRange = maxIv - minIv || 1
  const strikeRange = maxStrike - minStrike || 1
  const plotWidth = width - padding.left - padding.right
  const plotHeight = height - padding.top - padding.bottom
  const x = (strike: number) => padding.left + ((strike - minStrike) / strikeRange) * plotWidth
  const y = (iv: number) => padding.top + ((maxIv - iv) / ivRange) * plotHeight
  const callPoints = strikes.filter((strike) => strike.call_iv != null)
  const putPoints = strikes.filter((strike) => strike.put_iv != null)
  const xLabels = [...new Set([strikes[0].strike, strikes[Math.floor((strikes.length - 1) / 2)].strike, strikes[strikes.length - 1].strike])]
  const lineSegments = (side: 'call_iv' | 'put_iv') => {
    const segments: OptionStrike[][] = []
    let currentSegment: OptionStrike[] = []
    for (const strike of strikes) {
      if (strike[side] == null) {
        if (currentSegment.length) segments.push(currentSegment)
        currentSegment = []
      } else {
        currentSegment.push(strike)
      }
    }
    if (currentSegment.length) segments.push(currentSegment)
    return segments
  }

  return (
    <svg viewBox={`0 0 ${width} ${height}`} className="w-full" role="img" aria-label="Call and put implied volatility by strike">
      {[0, 0.5, 1].map((fraction) => {
        const gridY = padding.top + plotHeight * fraction
        const value = maxIv - ivRange * fraction
        return (
          <g key={fraction}>
            <line x1={padding.left} y1={gridY} x2={width - padding.right} y2={gridY} stroke="#1e293b" />
            <text x={padding.left - 7} y={gridY + 4} textAnchor="end" fill="#64748b" fontSize="10">{value.toFixed(1)}%</text>
          </g>
        )
      })}
      {xLabels.map((strike) => (
        <text key={strike} x={x(strike)} y={height - 8} textAnchor="middle" fill="#64748b" fontSize="10">{strike}</text>
      ))}
      {lineSegments('call_iv').map((segment) => (
        <polyline key={`call-line-${segment[0].strike}`} points={segment.map((strike) => `${x(strike.strike)},${y(strike.call_iv!)}`).join(' ')} fill="none" stroke="#34d399" strokeWidth="2" />
      ))}
      {lineSegments('put_iv').map((segment) => (
        <polyline key={`put-line-${segment[0].strike}`} points={segment.map((strike) => `${x(strike.strike)},${y(strike.put_iv!)}`).join(' ')} fill="none" stroke="#fb7185" strokeWidth="2" />
      ))}
      {callPoints.map((strike) => (
        <circle key={`call-${strike.strike}`} cx={x(strike.strike)} cy={y(strike.call_iv!)} r="3" fill="#34d399">
          <title>{`${strike.strike} Call IV: ${strike.call_iv}%`}</title>
        </circle>
      ))}
      {putPoints.map((strike) => (
        <circle key={`put-${strike.strike}`} cx={x(strike.strike)} cy={y(strike.put_iv!)} r="3" fill="#fb7185">
          <title>{`${strike.strike} Put IV: ${strike.put_iv}%`}</title>
        </circle>
      ))}
    </svg>
  )
}

export default function OptionChain() {
  const [symbol, setSymbol] = useState<string>('NIFTY')
  const [strikeRange, setStrikeRange] = useState<number | 'all'>(10)
  const [loading, setLoading] = useState<boolean>(false)
  const [data, setData] = useState<OptionChainData | null>(null)
  const [expiries, setExpiries] = useState<string[]>([])
  const [expiry, setExpiry] = useState('')
  const [positionQuantities, setPositionQuantities] = useState<Record<string, PositionQuantity>>({})
  const [error, setError] = useState('')
  const [showGreeks, setShowGreeks] = useState<boolean>(false)
  const [autoRefresh, setAutoRefresh] = useState<boolean>(true)

  const visibleStrikes = useMemo(() => {
    return data ? selectStrikeWindow(data.strikes, data.atm_strike, strikeRange) : []
  }, [data, strikeRange])
  const visibleInstrumentKeys = [...new Set(visibleStrikes.flatMap(strike => [
    strike.call_instrument_key,
    strike.put_instrument_key,
  ]).filter((key): key is string => Boolean(key)))].sort().join('\n')

  const fetchOptionChain = async (isBackground = false) => {
    if (!isBackground) setLoading(true)
    try {
      const query = new URLSearchParams({ symbol })
      if (expiry) query.set('expiry_date', expiry)
      const res = await fetch(`/api/market/option-chain?${query}`)
      if (!res.ok) {
        const body = await res.json().catch(() => ({}))
        throw new Error(body.detail ?? `HTTP ${res.status}`)
      }
      const json = await res.json()
      setData(json)
      setError('')
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to load the Upstox option chain.')
    } finally {
      if (!isBackground) setLoading(false)
    }
  }

  useEffect(() => {
    let active = true
    const fetchExpiries = async () => {
      try {
        const query = new URLSearchParams({ symbol })
        const res = await fetch(`/api/market/option-expiries?${query}`)
        if (!res.ok) return
        const json = await res.json()
        if (!active || !Array.isArray(json.expiries)) return
        setExpiries(json.expiries)
        const nextExpiry = json.expiries[0] ?? ''
        setExpiry(nextExpiry)
      } catch {
        if (active) setExpiries([])
      }
    }
    setExpiry('')
    fetchExpiries()
    return () => { active = false }
  }, [symbol])

  useEffect(() => {
    void fetchOptionChain(false)
  }, [symbol, expiry])

  useEffect(() => {
    if (!autoRefresh) return
    const unsubscribe = visibleInstrumentKeys
      ? visibleInstrumentKeys.split('\n').map(instrumentKey => subscribeInstrument(instrumentKey, message => {
        if (message.type !== 'market_tick') return
        setData(current => {
          if (!current) return current
          const strikes = current.strikes.map(strike => ({
            ...strike,
            ...(strike.call_instrument_key === message.instrument_key ? { call_ltp: message.price } : {}),
            ...(strike.put_instrument_key === message.instrument_key ? { put_ltp: message.price } : {}),
          }))
          const atm = strikes.find(strike => strike.is_atm)
          return {
            ...current,
            strikes,
            atm_straddle_premium: atm?.call_ltp != null && atm.put_ltp != null
              ? atm.call_ltp + atm.put_ltp
              : current.atm_straddle_premium,
          }
        })
      }))
      : []
    const unsubscribeSpot = subscribeMarket(symbol, message => {
      if (message.type !== 'market_tick') return
      setData(current => {
        if (!current || !current.strikes.length) return current
        const atmStrike = current.strikes.reduce((closest, strike) =>
          Math.abs(strike.strike - message.price) < Math.abs(closest.strike - message.price)
            ? strike
            : closest, current.strikes[0])
        return {
          ...current,
          spot_price: message.price,
          atm_strike: atmStrike.strike,
          strikes: current.strikes.map(strike => ({ ...strike, is_atm: strike.strike === atmStrike.strike })),
        }
      })
    })
    return () => {
      unsubscribe.forEach(stop => stop())
      unsubscribeSpot()
    }
  }, [symbol, autoRefresh, visibleInstrumentKeys])

  useEffect(() => {
    setPositionQuantities({})
  }, [symbol, expiry])

  const scenarioGreeks = useMemo(() => {
    const totals = { delta: 0, gamma: 0, theta: 0, vega: 0 }
    const unavailable = { delta: false, gamma: false, theta: false, vega: false }
    data?.strikes.forEach((strike) => {
      const quantities = positionQuantities[String(strike.strike)]
      if (!quantities) return
      const positions = [
        { quantity: quantities.call, greeks: { delta: strike.call_delta, gamma: strike.call_gamma, theta: strike.call_theta, vega: strike.call_vega } },
        { quantity: quantities.put, greeks: { delta: strike.put_delta, gamma: strike.put_gamma, theta: strike.put_theta, vega: strike.put_vega } },
      ]
      positions.forEach(({ quantity, greeks }) => {
        if (quantity === 0) return
        Object.keys(totals).forEach((key) => {
          const metric = key as keyof typeof totals
          const greek = greeks[metric]
          if (greek == null) unavailable[metric] = true
          else totals[metric] += greek * quantity
        })
      })
    })
    return {
      delta: unavailable.delta ? null : totals.delta,
      gamma: unavailable.gamma ? null : totals.gamma,
      theta: unavailable.theta ? null : totals.theta,
      vega: unavailable.vega ? null : totals.vega,
    }
  }, [data, positionQuantities])

  const updatePositionQuantity = (strike: number, side: 'call' | 'put', value: number) => {
    const key = String(strike)
    setPositionQuantities((current) => ({
      ...current,
      [key]: {
        call: current[key]?.call ?? 0,
        put: current[key]?.put ?? 0,
        [side]: value,
      },
    }))
  }

  const formatNum = (num: number | null | undefined) => {
    if (num == null || !Number.isFinite(num)) return '--'
    if (Math.abs(num) >= 100000) return (num / 100000).toFixed(2) + 'L'
    if (Math.abs(num) >= 1000) return (num / 1000).toFixed(1) + 'k'
    return num.toLocaleString('en-IN')
  }
  const formatPrice = (num: number | null | undefined) => num == null ? '--' : formatMarketPrice(num)
  const oiInterpretationLabel = (value: string | null) => value?.replace(/_/g, ' ') ?? 'n/a'

  return (
    <div className="space-y-4">
      {/* Top Header Controls */}
      <div className="card flex flex-wrap items-center justify-between gap-4 p-4 bg-slate-900 border border-slate-800 rounded-xl">
        <div className="flex flex-wrap items-center gap-4">
          <div>
            <label className="text-xs text-slate-400 block mb-1">Underlying Index</label>
            <select
              value={symbol}
              onChange={(e) => setSymbol(e.target.value)}
              className="px-3 py-1.5 bg-slate-800 border border-slate-700 text-white rounded-lg font-medium text-sm focus:outline-none focus:border-indigo-500"
            >
              <option value="NIFTY">NIFTY 50 (NSE)</option>
              <option value="BANKNIFTY">BANK NIFTY (NSE)</option>
              <option value="FINNIFTY">FIN NIFTY (NSE)</option>
              <option value="MIDCPNIFTY">MIDCAP NIFTY SELECT (NSE)</option>
              <option value="SENSEX">SENSEX (BSE)</option>
            </select>
          </div>

          <div className="pl-4 border-l border-slate-800">
            <span className="text-xs text-slate-400 block">Spot Price</span>
            <span className="min-w-[10ch] whitespace-nowrap text-lg font-bold tabular-nums text-white tracking-tight">
              {data ? formatMarketPrice(data.spot_price) : '--'}
            </span>
          </div>

          <div className="pl-4 border-l border-slate-800">
            <label className="text-xs text-slate-400 block mb-1">Expiry</label>
            <select
              value={expiry}
              onChange={(e) => setExpiry(e.target.value)}
              className="bg-slate-800 text-sm font-semibold text-indigo-300 border border-slate-700 rounded px-2 py-1"
              aria-label="Option expiry date"
            >
              {expiries.length === 0 && <option value="">Current week</option>}
              {expiries.map((date) => <option key={date} value={date}>{date}</option>)}
            </select>
            <span className="text-[10px] text-slate-500 block">{data ? `${data.dte ?? '--'} DTE` : ''}</span>
          </div>

          <div className="pl-4 border-l border-slate-800">
            <label className="text-xs text-slate-400 block mb-1">Strikes around ATM</label>
            <select
              value={String(strikeRange)}
              onChange={(event) => setStrikeRange(event.target.value === 'all' ? 'all' : Number(event.target.value))}
              className="bg-slate-800 text-sm font-semibold text-indigo-300 border border-slate-700 rounded px-2 py-1"
              aria-label="Number of strikes to show on each side of ATM"
            >
              <option value="5">±5 strikes</option>
              <option value="10">±10 strikes</option>
              <option value="20">±20 strikes</option>
              <option value="all">All strikes</option>
            </select>
            <span className="text-[10px] text-slate-500 block">Centered on the nearest ATM strike</span>
          </div>

          <div className="pl-4 border-l border-slate-800">
            <span className="text-xs text-slate-400 block">ATM Straddle</span>
            <span className="text-sm font-semibold text-indigo-400">
              {data ? formatPrice(data.atm_straddle_premium) : '--'}
            </span>
            <span className="text-[10px] text-slate-500 block">
              {data ? `change ${formatPrice(data.atm_straddle_change)}` : ''}
            </span>
          </div>
        </div>

        <div className="flex items-center gap-4">
          <div className="flex items-center gap-3 bg-slate-800/80 px-3 py-1.5 rounded-lg border border-slate-700 text-xs">
            <span>
              <span className="text-slate-400">PCR: </span>
              <strong className={data?.pcr != null && data.pcr >= 1 ? 'text-emerald-400' : 'text-rose-400'}>
                {formatNum(data?.pcr)}
              </strong>
            </span>
            <span className="text-slate-600">|</span>
            <span>
              <span className="text-slate-400">Max Pain: </span>
              <strong className="text-amber-400">{formatNum(data?.max_pain)}</strong>
            </span>
          </div>

          <button
            onClick={() => setShowGreeks(!showGreeks)}
            className={`px-3 py-1.5 text-xs font-semibold rounded-lg border transition ${
              showGreeks
                ? 'bg-indigo-600 border-indigo-500 text-white'
                : 'bg-slate-800 border-slate-700 text-slate-300 hover:text-white'
            }`}
          >
            {showGreeks ? 'Hide Greeks' : 'Show Greeks (Δ, Θ, ν)'}
          </button>

          <button
            onClick={() => setAutoRefresh(!autoRefresh)}
            className={`flex items-center gap-1.5 px-3 py-1.5 rounded-lg border text-xs font-semibold transition ${
              autoRefresh
                ? 'bg-emerald-500/10 border-emerald-500/30 text-emerald-400'
                : 'bg-slate-800 border-slate-700 text-slate-400 hover:text-white'
            }`}
            title="Toggle Upstox refresh every 15 seconds"
          >
            <span className={`w-2 h-2 rounded-full ${autoRefresh ? 'bg-emerald-400 animate-pulse' : 'bg-slate-500'}`}></span>
            {autoRefresh ? 'LIVE TICKS' : 'PAUSED'}
          </button>

          <button
            onClick={() => fetchOptionChain(false)}
            disabled={loading}
            className="p-2 bg-slate-800 hover:bg-slate-700 border border-slate-700 text-slate-300 rounded-lg transition"
            title="Refresh Option Chain"
          >
            <RefreshCw size={15} className={loading ? 'animate-spin' : ''} />
          </button>
        </div>
        <p className="text-[11px] text-slate-500">
          Option LTP and underlying spot stream by WebSocket. OI, volume and Greeks are from the last chain snapshot.
        </p>
      </div>

      {error && (
        <div className="flex items-start gap-2 rounded-lg border border-amber-500/30 bg-amber-500/10 p-3 text-sm text-amber-200" role="alert">
          <AlertCircle size={16} className="mt-0.5 shrink-0" />
          <span>{error}. Showing only the last successful snapshot, if available; no simulated values are used.</span>
        </div>
      )}

      {data && (
        <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
          <div className="rounded-lg border border-slate-800 bg-slate-900 p-3">
            <div className="text-xs text-slate-400">ATM IV / 1σ Expected Move</div>
            <div className="mt-1 font-semibold text-white">{formatNum(data.atm_iv)}% / {formatNum(data.expected_move_1sigma)} pts</div>
            <div className="text-[10px] text-slate-500">Expected move uses calendar DTE and annualized snapshot IV.</div>
          </div>
          <div className="rounded-lg border border-slate-800 bg-slate-900 p-3">
            <div className="text-xs text-slate-400">Highest OI Strikes (CE / PE)</div>
            <div className="mt-1 font-semibold text-white">{formatNum(data.highest_call_oi)} / {formatNum(data.highest_put_oi)}</div>
            <div className="text-[10px] text-slate-500">Top-three concentration: {formatNum(data.top_three_call_oi_share_pct)}% / {formatNum(data.top_three_put_oi_share_pct)}%</div>
          </div>
          <div className="rounded-lg border border-slate-800 bg-slate-900 p-3">
            <div className="text-xs text-slate-400">PCR (OI / Volume / ATM strike)</div>
            <div className="mt-1 font-semibold text-white">{formatNum(data.pcr)} / {formatNum(data.volume_pcr)} / {formatNum(data.atm_pcr)}</div>
            <div className="text-[10px] text-slate-500">Aggregate ratios use returned strikes; ATM PCR is for the nearest strike.</div>
          </div>
          <div className="rounded-lg border border-slate-800 bg-slate-900 p-3">
            <div className="text-xs text-slate-400">IV Skew (ATM / 25Δ put − call)</div>
            <div className="mt-1 font-semibold text-white">{formatNum(data.atm_iv_skew_put_minus_call)} / {formatNum(data.risk_reversal_25d_put_minus_call)}</div>
            <div className="text-[10px] text-slate-500">IV values and strike-by-strike smile are from Upstox's live snapshot.</div>
          </div>
          <div className="rounded-lg border border-slate-800 bg-slate-900 p-3">
            <div className="text-xs text-slate-400">Total OI Change (CE / PE)</div>
            <div className="mt-1 font-semibold text-white">{formatNum(data.total_call_oi_change)} / {formatNum(data.total_put_oi_change)}</div>
            <div className="text-[10px] text-slate-500">{formatNum(data.total_call_oi_change_pct)}% / {formatNum(data.total_put_oi_change_pct)}% versus previous OI.</div>
          </div>
          <div className="rounded-lg border border-slate-800 bg-slate-900 p-3">
            <div className="text-xs text-slate-400">History-dependent volatility metrics</div>
            <div className="mt-1 font-semibold text-amber-300">IV Rank / Percentile unavailable</div>
            <div className="text-[10px] text-slate-500">Requires stored historical IV snapshots; no values are fabricated.</div>
          </div>
        </div>
      )}

      {data && (
        <div className="flex flex-wrap items-center justify-between gap-2 text-[10px] text-slate-500">
          <span>Source: {data.data_provenance.provider} {data.data_provenance.source_type.replace(/_/g, ' ')} · captured {new Date(data.data_provenance.retrieved_at).toLocaleTimeString()}</span>
          <span>OI buildup labels are conventional day-over-day interpretations, not participant identity or trading advice.</span>
        </div>
      )}

      {data && (
        <section className="space-y-3" aria-label="Option chain charts">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h2 className="text-sm font-semibold text-white">Strike Analytics</h2>
            <span className="text-[10px] text-slate-500">
              Showing {visibleStrikes.length} of {data.strikes.length} strikes · chart window only; summary metrics use the full snapshot
            </span>
          </div>
          <div className="grid gap-3 xl:grid-cols-2">
            {(['oi', 'oi_change', 'volume'] as const).map((metric) => (
              <article key={metric} className="rounded-lg border border-slate-800 bg-slate-900 p-3">
                <div className="mb-2 flex items-center justify-between gap-2">
                  <h3 className="text-xs font-semibold text-slate-200">{strikeMetricConfig[metric].title}</h3>
                  <div className="flex gap-3 text-[10px]">
                    <span className="text-emerald-400">Calls ←</span>
                    <span className="text-rose-400">Puts →</span>
                  </div>
                </div>
                <StrikeBarChart strikes={visibleStrikes} metric={metric} />
              </article>
            ))}
            <article className="rounded-lg border border-slate-800 bg-slate-900 p-3">
              <div className="mb-2 flex items-center justify-between gap-2">
                <h3 className="text-xs font-semibold text-slate-200">Implied Volatility Smile</h3>
                <div className="flex gap-3 text-[10px]">
                  <span className="text-emerald-400">Calls</span>
                  <span className="text-rose-400">Puts</span>
                </div>
              </div>
              <IvSmileChart strikes={visibleStrikes} />
            </article>
          </div>
        </section>
      )}

      {data && (
        <div className="rounded-lg border border-indigo-500/20 bg-slate-900 p-3">
          <div className="text-xs font-semibold text-indigo-300">Scenario net Greeks</div>
          <div className="mt-1 grid grid-cols-2 gap-3 text-sm sm:grid-cols-4">
            <span>Delta <strong className="text-white">{formatNum(scenarioGreeks.delta)}</strong></span>
            <span>Gamma <strong className="text-white">{formatNum(scenarioGreeks.gamma)}</strong></span>
            <span>Theta/day <strong className="text-white">{formatNum(scenarioGreeks.theta)}</strong></span>
            <span>Vega <strong className="text-white">{formatNum(scenarioGreeks.vega)}</strong></span>
          </div>
          <div className="mt-1 text-[10px] text-slate-500">
            Enter signed option-unit quantities in the chain (positive = long, negative = short). Values sum the Upstox per-unit Greeks; quantities reset when the underlying or expiry changes.
          </div>
        </div>
      )}

      {/* Option Chain Table */}
      <div className="card overflow-x-auto bg-slate-900 border border-slate-800 rounded-xl">
        <table className="w-full text-xs text-slate-300">
          <thead>
            <tr className="border-b border-slate-800 text-[11px] font-bold uppercase tracking-wider">
              <th colSpan={showGreeks ? 8 : 6} className="py-2.5 text-center bg-emerald-950/40 text-emerald-400 border-r border-slate-800">
                CALLS (CE)
              </th>
              <th className="py-2.5 px-4 text-center bg-slate-800 text-white">
                STRIKE
              </th>
              <th colSpan={showGreeks ? 8 : 6} className="py-2.5 text-center bg-rose-950/40 text-rose-400 border-l border-slate-800">
                PUTS (PE)
              </th>
            </tr>
            <tr className="border-b border-slate-800 text-[10px] text-slate-400 bg-slate-900/90 font-semibold">
              <th className="py-2 px-2 text-right">OI</th>
              <th className="py-2 px-2 text-right">Chg OI</th>
              <th className="py-2 px-2 text-right">Volume</th>
              <th className="py-2 px-1 text-right text-indigo-300">Qty ±</th>
              {showGreeks && (
                <>
                  <th className="py-2 px-1 text-right text-indigo-300">Delta</th>
                  <th className="py-2 px-1 text-right text-indigo-300">Theta</th>
                </>
              )}
              <th className="py-2 px-2 text-right">IV</th>
              <th className="py-2 px-3 text-right bg-emerald-950/20 text-emerald-300 font-bold border-r border-slate-800">LTP</th>

              <th className="py-2 px-4 text-center bg-slate-800 text-amber-400 font-bold">ATM</th>

              <th className="py-2 px-3 text-left bg-rose-950/20 text-rose-300 font-bold border-l border-slate-800">LTP</th>
              <th className="py-2 px-2 text-left">IV</th>
              {showGreeks && (
                <>
                  <th className="py-2 px-1 text-left text-indigo-300">Delta</th>
                  <th className="py-2 px-1 text-left text-indigo-300">Theta</th>
                </>
              )}
              <th className="py-2 px-2 text-left">Volume</th>
              <th className="py-2 px-1 text-left text-indigo-300">Qty ±</th>
              <th className="py-2 px-2 text-left">Chg OI</th>
              <th className="py-2 px-2 text-left">OI</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-800/60 font-mono">
            {visibleStrikes.map((s) => {
              const isCallITM = data && s.strike < data.spot_price
              const isPutITM = data && s.strike > data.spot_price

              return (
                <tr
                  key={s.strike}
                  className={`hover:bg-slate-800/50 transition ${
                    s.is_atm ? 'bg-amber-500/10 font-bold' : ''
                  }`}
                >
                  {/* Calls Left */}
                  <td className={`py-2 px-2 text-right ${isCallITM ? 'bg-emerald-950/15' : ''}`}>
                    {formatNum(s.call_oi)}
                  </td>
                  <td title={`Conventional: ${oiInterpretationLabel(s.call_oi_interpretation)}`} className={`py-2 px-2 text-right ${isCallITM ? 'bg-emerald-950/15' : ''} ${s.call_oi_change != null && s.call_oi_change >= 0 ? 'text-emerald-400' : 'text-rose-400'}`}>
                    {s.call_oi_change != null && s.call_oi_change >= 0 ? '+' : ''}{formatNum(s.call_oi_change)}
                    {s.call_oi_change_pct != null && <span className="block text-[9px] text-slate-500">{s.call_oi_change_pct.toFixed(1)}%</span>}
                  </td>
                  <td className={`py-2 px-2 text-right text-slate-400 ${isCallITM ? 'bg-emerald-950/15' : ''}`}>
                    {formatNum(s.call_volume)}
                  </td>
                  <td className="px-1 text-right">
                    <input
                      type="number"
                      step="1"
                      value={positionQuantities[String(s.strike)]?.call ?? 0}
                      onChange={(event) => updatePositionQuantity(s.strike, 'call', Number(event.target.value))}
                      aria-label={`${s.strike} call signed quantity`}
                      className="w-16 rounded border border-slate-700 bg-slate-800 px-1 py-1 text-right text-indigo-200"
                    />
                  </td>
                  {showGreeks && (
                    <>
                      <td className={`py-2 px-1 text-right text-indigo-300 text-[11px] ${isCallITM ? 'bg-emerald-950/15' : ''}`}>
                        {s.call_delta}
                      </td>
                      <td className={`py-2 px-1 text-right text-slate-400 text-[11px] ${isCallITM ? 'bg-emerald-950/15' : ''}`}>
                        {s.call_theta}
                      </td>
                    </>
                  )}
                  <td className={`py-2 px-2 text-right text-slate-400 ${isCallITM ? 'bg-emerald-950/15' : ''}`}>
                    {formatNum(s.call_iv)}%
                  </td>
                  <td className={`py-2 px-3 text-right font-bold text-emerald-400 border-r border-slate-800 ${isCallITM ? 'bg-emerald-950/30' : 'bg-emerald-950/10'}`}>
                    {formatPrice(s.call_ltp)}
                  </td>

                  {/* Strike Center */}
                  <td className={`py-2 px-4 text-center font-bold font-sans ${
                    s.is_atm ? 'bg-amber-500/30 text-amber-300' : 'bg-slate-800/80 text-white'
                  }`}>
                    {s.strike}
                    {s.is_atm && <span className="ml-1 text-[9px] text-amber-300 font-extrabold">ATM</span>}
                  </td>

                  {/* Puts Right */}
                  <td className={`py-2 px-3 text-left font-bold text-rose-400 border-l border-slate-800 ${isPutITM ? 'bg-rose-950/30' : 'bg-rose-950/10'}`}>
                    {formatPrice(s.put_ltp)}
                  </td>
                  <td className={`py-2 px-2 text-left text-slate-400 ${isPutITM ? 'bg-rose-950/15' : ''}`}>
                    {formatNum(s.put_iv)}%
                  </td>
                  {showGreeks && (
                    <>
                      <td className={`py-2 px-1 text-left text-indigo-300 text-[11px] ${isPutITM ? 'bg-rose-950/15' : ''}`}>
                        {s.put_delta}
                      </td>
                      <td className={`py-2 px-1 text-left text-slate-400 text-[11px] ${isPutITM ? 'bg-rose-950/15' : ''}`}>
                        {s.put_theta}
                      </td>
                    </>
                  )}
                  <td className={`py-2 px-2 text-left text-slate-400 ${isPutITM ? 'bg-rose-950/15' : ''}`}>
                    {formatNum(s.put_volume)}
                  </td>
                  <td className="px-1 text-left">
                    <input
                      type="number"
                      step="1"
                      value={positionQuantities[String(s.strike)]?.put ?? 0}
                      onChange={(event) => updatePositionQuantity(s.strike, 'put', Number(event.target.value))}
                      aria-label={`${s.strike} put signed quantity`}
                      className="w-16 rounded border border-slate-700 bg-slate-800 px-1 py-1 text-indigo-200"
                    />
                  </td>
                  <td title={`Conventional: ${oiInterpretationLabel(s.put_oi_interpretation)}`} className={`py-2 px-2 text-left ${isPutITM ? 'bg-rose-950/15' : ''} ${s.put_oi_change != null && s.put_oi_change >= 0 ? 'text-emerald-400' : 'text-rose-400'}`}>
                    {s.put_oi_change != null && s.put_oi_change >= 0 ? '+' : ''}{formatNum(s.put_oi_change)}
                    {s.put_oi_change_pct != null && <span className="block text-[9px] text-slate-500">{s.put_oi_change_pct.toFixed(1)}%</span>}
                  </td>
                  <td className={`py-2 px-2 text-left ${isPutITM ? 'bg-rose-950/15' : ''}`}>
                    {formatNum(s.put_oi)}
                  </td>
                </tr>
              )
            })}
          </tbody>
        </table>
      </div>
    </div>
  )
}
