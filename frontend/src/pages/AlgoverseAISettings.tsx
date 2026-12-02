import { FormEvent, useEffect, useState } from 'react'
import { ArrowLeft, CheckCircle2, Loader2, RefreshCw, Save, ShieldCheck, Wifi } from 'lucide-react'
import { Link } from 'react-router-dom'
import {
  AISettings,
  getAIModels,
  getAISettings,
  probeAITools,
  saveAISettings,
  testAIConnection,
} from '../services/aiApi'

type SettingsForm = Omit<AISettings, 'api_key_configured' | 'tool_probe_passed'> & {
  api_key: string
  api_key_configured: boolean
  tool_probe_passed: boolean
}

const INITIAL: SettingsForm = {
  provider_base_url: 'http://localhost:11434/v1',
  model: '',
  api_key: '',
  api_key_configured: false,
  api_key_encryption_ready: false,
  temperature: 0.2,
  max_tokens: 2048,
  timeout_seconds: 120,
  streaming_enabled: true,
  tool_calling_enabled: true,
  tool_probe_passed: false,
  custom_instructions: '',
  permissions: { read: true, draft: true, backtest: true, optimization: true },
}

const PERMISSIONS: { id: keyof AISettings['permissions']; label: string; detail: string }[] = [
  { id: 'read', label: 'Read application data', detail: 'Market data, strategy templates, and saved strategy configurations.' },
  { id: 'draft', label: 'Create strategy drafts', detail: 'Validate and create isolated drafts; never overwrite saved strategies.' },
  { id: 'backtest', label: 'Run backtests', detail: 'Run historical tests through the existing Algoverse engine.' },
  { id: 'optimization', label: 'Run bounded optimization', detail: 'Run seeded parameter trials through the same backtest engine.' },
]

export default function AlgoverseAISettings() {
  const [form, setForm] = useState<SettingsForm>(INITIAL)
  const [models, setModels] = useState<string[]>([])
  const [busy, setBusy] = useState(false)
  const [status, setStatus] = useState('')
  const [error, setError] = useState('')

  useEffect(() => {
    let active = true
    void getAISettings().then((settings) => {
      if (active) setForm({ ...settings, api_key: '' })
    }).catch((reason: unknown) => {
      if (active) setError(reason instanceof Error ? reason.message : 'Could not load AI settings.')
    })
    return () => { active = false }
  }, [])

  const update = <K extends keyof SettingsForm>(key: K, value: SettingsForm[K]) => {
    setForm((current) => ({ ...current, [key]: value }))
  }

  const save = async (event?: FormEvent) => {
    event?.preventDefault()
    setBusy(true)
    setError('')
    setStatus('')
    try {
      const {
        api_key,
        api_key_configured: _configured,
        api_key_encryption_ready: _encryptionReady,
        tool_probe_passed: _probe,
        ...settings
      } = form
      const saved = await saveAISettings({
        ...settings,
        ...(api_key ? { api_key } : {}),
      })
      if (saved.tool_calling_enabled && saved.model) {
        setStatus('Settings saved. Checking whether the selected model supports tool calling...')
        const probe = await probeAITools()
        const refreshed = await getAISettings()
        setForm({ ...refreshed, api_key: '' })
        if (probe.supported) {
          setStatus('Settings saved and tool calling verified. You can start chatting.')
        } else {
          setError(`Settings were saved, but this model did not pass the tool-call probe: ${probe.message}`)
        }
      } else {
        setForm({ ...saved, api_key: '' })
        setStatus('Settings saved. Select a model and enable registered tool calling to use chat.')
      }
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Could not save AI settings.')
    } finally {
      setBusy(false)
    }
  }

  const loadModels = async () => {
    setBusy(true)
    setError('')
    try {
      const result = await getAIModels({
        provider_base_url: form.provider_base_url,
        api_key: form.api_key || undefined,
        timeout_seconds: form.timeout_seconds,
      })
      setModels(result.models)
      setStatus(`${result.models.length} model(s) available from the configured provider.`)
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Could not load provider models.')
    } finally {
      setBusy(false)
    }
  }

  const testConnection = async () => {
    setBusy(true)
    setError('')
    try {
      const result = await testAIConnection()
      setModels(result.models)
      setStatus(result.model_available
        ? `Connected. Model "${form.model}" is available.`
        : `Connected, but "${form.model}" was not returned by the provider. Select an available model.`)
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Provider connection failed.')
    } finally {
      setBusy(false)
    }
  }

  const testTools = async () => {
    setBusy(true)
    setError('')
    try {
      const result = await probeAITools()
      const settings = await getAISettings()
      setForm((current) => ({ ...current, tool_probe_passed: settings.tool_probe_passed }))
      setStatus(result.supported ? 'The selected model passed the tool-call probe.' : result.message)
      if (!result.supported) setError(result.message)
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Could not test tool calling.')
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="mx-auto max-w-4xl space-y-5">
      <header className="flex items-start justify-between gap-4">
        <div>
          <Link to="/ai" className="mb-2 inline-flex items-center gap-1 text-xs text-slate-400 hover:text-white"><ArrowLeft size={14} /> Back to Algoverse AI</Link>
          <h1 className="text-2xl font-bold text-white">Algoverse AI settings</h1>
          <p className="mt-1 text-sm text-slate-400">Configure an OpenAI-compatible provider. Ollama is the default local option.</p>
        </div>
        <span className="rounded-full border border-amber-500/30 bg-amber-500/10 px-3 py-1 text-[10px] font-semibold uppercase tracking-wide text-amber-300">Shared single-operator settings</span>
      </header>

      <form onSubmit={save} className="space-y-5">
        <section className="rounded-xl border border-slate-800 bg-slate-900/70 p-5">
          <h2 className="mb-4 text-base font-semibold text-white">Provider</h2>
          <div className="grid gap-4 md:grid-cols-2">
            <label className="space-y-1.5 text-sm text-slate-300 md:col-span-2">
              <span>OpenAI-compatible base URL</span>
              <input value={form.provider_base_url} onChange={(event) => update('provider_base_url', event.target.value)} placeholder="http://localhost:11434/v1" className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-white outline-none focus:border-indigo-500" />
              <span className="block text-xs text-slate-500">Loopback HTTP is supported for local Ollama. Remote provider URLs must use HTTPS.</span>
            </label>
            <label className="space-y-1.5 text-sm text-slate-300">
              <span>Model</span>
              <input list="ai-model-list" value={form.model} onChange={(event) => update('model', event.target.value)} placeholder="e.g. qwen3:8b" className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-white outline-none focus:border-indigo-500" />
              <datalist id="ai-model-list">{models.map((model) => <option key={model} value={model} />)}</datalist>
              <span className="block text-xs text-slate-500">Click List models to fetch available models; you do not need to save or select a model first.</span>
            </label>
            <label className="space-y-1.5 text-sm text-slate-300">
              <span>Provider API key {form.api_key_configured && <span className="text-emerald-400">(saved securely)</span>}</span>
              <input type="password" autoComplete="new-password" value={form.api_key} onChange={(event) => update('api_key', event.target.value)} placeholder={form.api_key_configured ? 'Leave blank to keep the saved key' : 'Not required for local Ollama'} className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-white outline-none focus:border-indigo-500" />
              <span className="block text-xs text-slate-500">Never returned by the API or stored in browser storage. Model discovery uses this unsaved key only for its request.</span>
              {!form.api_key_encryption_ready && form.api_key && <span className="block text-xs text-amber-300">The server cannot save this key yet. Configure AI_ENCRYPTION_KEY in the StockLab root .env file and restart the backend before saving.</span>}
            </label>
            <label className="space-y-1.5 text-sm text-slate-300">
              <span>Temperature: {form.temperature}</span>
              <input type="range" min="0" max="2" step="0.1" value={form.temperature} onChange={(event) => update('temperature', Number(event.target.value))} className="w-full accent-indigo-500" />
            </label>
            <label className="space-y-1.5 text-sm text-slate-300">
              <span>Maximum response tokens</span>
              <input type="number" min={64} max={32768} value={form.max_tokens} onChange={(event) => update('max_tokens', Number(event.target.value))} className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-white outline-none focus:border-indigo-500" />
            </label>
            <label className="space-y-1.5 text-sm text-slate-300">
              <span>Provider timeout (seconds)</span>
              <input type="number" min={5} max={600} value={form.timeout_seconds} onChange={(event) => update('timeout_seconds', Number(event.target.value))} className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-white outline-none focus:border-indigo-500" />
            </label>
          </div>
          <div className="mt-4 flex flex-wrap gap-2">
            <button type="button" disabled={busy} onClick={() => void save()} className="flex items-center gap-2 rounded-lg bg-indigo-600 px-3 py-2 text-sm font-medium text-white hover:bg-indigo-500 disabled:opacity-50"><Save size={15} /> Save settings</button>
            <button type="button" disabled={busy} onClick={() => void loadModels()} className="flex items-center gap-2 rounded-lg border border-slate-700 px-3 py-2 text-sm text-slate-200 hover:bg-slate-800 disabled:opacity-50"><RefreshCw size={15} /> List models</button>
            <button type="button" disabled={busy} onClick={() => void testConnection()} className="flex items-center gap-2 rounded-lg border border-slate-700 px-3 py-2 text-sm text-slate-200 hover:bg-slate-800 disabled:opacity-50"><Wifi size={15} /> Test connection</button>
            <button type="button" disabled={busy || !form.tool_calling_enabled} onClick={() => void testTools()} className="flex items-center gap-2 rounded-lg border border-slate-700 px-3 py-2 text-sm text-slate-200 hover:bg-slate-800 disabled:opacity-50"><ShieldCheck size={15} /> Probe tool calling</button>
          </div>
        </section>

        <section className="rounded-xl border border-slate-800 bg-slate-900/70 p-5">
          <h2 className="mb-1 text-base font-semibold text-white">Agent access</h2>
          <p className="mb-4 text-xs text-slate-500">These server-enforced permissions limit which registered tools the model can call.</p>
          <div className="space-y-3">
            {PERMISSIONS.map((permission) => (
              <label key={permission.id} className="flex items-start justify-between gap-4 rounded-lg border border-slate-800 bg-slate-950/60 p-3">
                <span><span className="block text-sm font-medium text-slate-200">{permission.label}</span><span className="mt-1 block text-xs text-slate-500">{permission.detail}</span></span>
                <input type="checkbox" checked={form.permissions[permission.id]} onChange={(event) => update('permissions', { ...form.permissions, [permission.id]: event.target.checked })} className="mt-1 h-4 w-4 accent-indigo-500" />
              </label>
            ))}
          </div>
          <div className="mt-4 grid gap-3 md:grid-cols-2">
            <label className="flex items-center gap-2 text-sm text-slate-300"><input type="checkbox" checked={form.streaming_enabled} onChange={(event) => update('streaming_enabled', event.target.checked)} className="h-4 w-4 accent-indigo-500" /> Stream responses</label>
            <label className="flex items-center gap-2 text-sm text-slate-300"><input type="checkbox" checked={form.tool_calling_enabled} onChange={(event) => update('tool_calling_enabled', event.target.checked)} className="h-4 w-4 accent-indigo-500" /> Enable registered tool calling</label>
          </div>
          <label className="mt-4 block space-y-1.5 text-sm text-slate-300">
            <span>Custom operator instructions</span>
            <textarea maxLength={8000} rows={4} value={form.custom_instructions} onChange={(event) => update('custom_instructions', event.target.value)} placeholder="Optional guidance for the agent..." className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-white outline-none focus:border-indigo-500" />
          </label>
        </section>

        <section className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-amber-500/20 bg-amber-500/5 p-4 text-sm">
          <div><div className="font-semibold text-amber-200">Live actions are not available</div><div className="mt-1 text-xs text-slate-400">The agent cannot place broker orders or deploy live strategies. Drafts remain separate from saved strategies.</div></div>
          {form.tool_probe_passed && <span className="flex items-center gap-1 text-xs text-emerald-400"><CheckCircle2 size={15} /> Tool probe passed</span>}
        </section>
      </form>

      {busy && <div className="fixed bottom-5 right-5 flex items-center gap-2 rounded-lg border border-slate-700 bg-slate-900 px-4 py-2 text-sm text-slate-200 shadow-xl"><Loader2 className="animate-spin" size={16} /> Working...</div>}
      {error && <div role="alert" className="rounded-lg border border-red-500/30 bg-red-500/10 px-4 py-3 text-sm text-red-200">{error}</div>}
      {status && !error && <div role="status" className="rounded-lg border border-emerald-500/30 bg-emerald-500/10 px-4 py-3 text-sm text-emerald-200">{status}</div>}
    </div>
  )
}
