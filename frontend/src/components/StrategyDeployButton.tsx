import { useState } from 'react'
import { AlertTriangle, Rocket } from 'lucide-react'

interface StrategyDeployButtonProps {
  source: 'pine' | 'algoverse'
  symbol: string
  timeframe: string
  capital: number
  strategy?: string
  executionMode?: string
  parameters?: Record<string, unknown>
  strategyConfig?: object
  backtestSummary?: Record<string, unknown>
  disabled?: boolean
  buttonLabel?: string
}

export default function StrategyDeployButton(props: StrategyDeployButtonProps) {
  const [open, setOpen] = useState(false)
  const [mode, setMode] = useState<'paper' | 'live'>('paper')
  const [quantity, setQuantity] = useState(1)
  const [maxDailyLoss, setMaxDailyLoss] = useState(1000)
  const [confirmLive, setConfirmLive] = useState(false)
  const [submitting, setSubmitting] = useState(false)
  const [message, setMessage] = useState('')

  const deploy = async () => {
    setSubmitting(true)
    setMessage('')
    try {
      const response = await fetch('/api/strategies/deploy', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          source: props.source,
          mode,
          strategy: props.strategy,
          symbol: props.symbol,
          timeframe: props.timeframe,
          capital: props.capital,
          execution_mode: props.executionMode || 'underlying',
          parameters: props.parameters || {},
          strategy_config: props.strategyConfig || {},
          quantity,
          max_daily_loss: maxDailyLoss,
          confirm_live: mode === 'live' && confirmLive,
          backtest_summary: props.backtestSummary || {},
        }),
      })
      const data = await response.json()
      if (!response.ok) {
        throw new Error(data.detail || `Deployment failed (${response.status}).`)
      }
      setMessage(`${data.message} Strategy #${data.id} is now in the Strategies tab.`)
      setOpen(false)
    } catch (error) {
      setMessage(error instanceof Error ? error.message : 'Deployment failed.')
    } finally {
      setSubmitting(false)
    }
  }

  return (
    <>
      <button
        disabled={props.disabled}
        onClick={() => { setOpen(true); setMessage('') }}
        className="inline-flex items-center gap-2 rounded-lg border border-indigo-400/40 bg-indigo-500/15 px-3 py-2 text-xs font-semibold text-indigo-200 hover:bg-indigo-500/25 disabled:cursor-not-allowed disabled:opacity-40"
      >
        <Rocket size={14} />
        {props.buttonLabel || 'Deploy strategy'}
      </button>
      {message && (
        <p role="status" className="mt-2 text-xs text-amber-300">{message}</p>
      )}
      {open && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 p-4">
          <div className="w-full max-w-md space-y-4 rounded-xl border border-slate-700 bg-slate-900 p-5 shadow-2xl">
            <div className="flex items-start gap-3">
              <Rocket className="mt-0.5 text-indigo-300" size={18} />
              <div>
                <h2 className="font-semibold text-white">
                  {props.source === 'algoverse' ? 'Add Algoverse strategy to Strategies' : 'Deploy backtest strategy'}
                </h2>
                <p className="mt-1 text-xs text-slate-400">
                  {props.symbol} · {props.timeframe} · Upstox live market data
                </p>
              </div>
            </div>
            <label className="block space-y-1 text-xs text-slate-300">
              Run mode
              <select value={mode} onChange={event => setMode(event.target.value as 'paper' | 'live')} className="w-full rounded border border-slate-700 bg-slate-950 p-2 text-white">
                <option value="paper">Paper trade (no broker orders)</option>
                {props.source === 'pine' && props.executionMode !== 'options_atm' && (
                  <option value="live">Live Upstox orders</option>
                )}
              </select>
            </label>
            {props.source === 'algoverse' && (
              <p className="rounded border border-amber-500/30 bg-amber-500/5 p-3 text-xs text-amber-200">
                Paper mode only. Live Algoverse execution is not available because multi-leg options require per-contract order and fill handling that this app does not yet support.
              </p>
            )}
            <div className="grid grid-cols-2 gap-3">
              <label className="space-y-1 text-xs text-slate-300">
                {mode === 'live' ? 'Order quantity' : 'Paper quantity'}
                <input type="number" min={1} max={100000} value={quantity} onChange={event => setQuantity(Math.max(1, Number(event.target.value) || 1))} className="w-full rounded border border-slate-700 bg-slate-950 p-2 text-white" />
              </label>
              <label className="space-y-1 text-xs text-slate-300">
                Daily loss limit (₹)
                <input type="number" min={1} value={maxDailyLoss} onChange={event => setMaxDailyLoss(Math.max(1, Number(event.target.value) || 1))} className="w-full rounded border border-slate-700 bg-slate-950 p-2 text-white" />
              </label>
            </div>
            {mode === 'live' && (
              <div className="space-y-2 rounded-lg border border-rose-500/30 bg-rose-500/5 p-3 text-xs text-rose-200">
                <div className="flex gap-2 font-semibold"><AlertTriangle size={15} /> Real money orders will be sent to Upstox.</div>
                <p>Live execution is limited to supported NSE cash equities and requires backend live trading to be enabled. Test in paper mode first.</p>
                <label className="flex items-start gap-2">
                  <input type="checkbox" checked={confirmLive} onChange={event => setConfirmLive(event.target.checked)} />
                  <span>I understand this will place real broker orders.</span>
                </label>
              </div>
            )}
            {message && <p role="alert" className="text-xs text-rose-300">{message}</p>}
            <div className="flex justify-end gap-2">
              <button onClick={() => setOpen(false)} disabled={submitting} className="rounded border border-slate-700 px-3 py-2 text-xs text-slate-300">Cancel</button>
              <button onClick={deploy} disabled={submitting || (mode === 'live' && !confirmLive)} className="rounded bg-indigo-600 px-3 py-2 text-xs font-semibold text-white disabled:opacity-50">
                {submitting ? 'Deploying…' : `Deploy ${mode}`}
              </button>
            </div>
          </div>
        </div>
      )}
    </>
  )
}
