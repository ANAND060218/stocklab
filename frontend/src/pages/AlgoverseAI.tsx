import { FormEvent, useCallback, useEffect, useRef, useState } from 'react'
import { useNavigate, useSearchParams } from 'react-router-dom'
import { Bot, Check, Loader2, MessageSquarePlus, Send, Settings2, Square, Trash2, X } from 'lucide-react'
import ReactMarkdown from 'react-markdown'
import remarkGfm from 'remark-gfm'
import {
  AIConversation,
  AIMessage,
  cancelAIJob,
  approveOptimizationProposal,
  createAIConversation,
  deleteAIConversation,
  getAIConversation,
  listAIConversations,
  rejectOptimizationProposal,
  streamAIChat,
} from '../services/aiApi'

interface Activity {
  id: string
  name: string
  jobId?: string
  status: 'running' | 'done' | 'failed'
  detail?: string
}

function messageToolResult(message: AIMessage): Record<string, unknown> | null {
  if (message.role !== 'tool') return null
  try {
    const parsed: unknown = JSON.parse(message.content)
    return typeof parsed === 'object' && parsed !== null ? parsed as Record<string, unknown> : null
  } catch {
    return null
  }
}

function prettyToolName(name: string) {
  return name.replace(/_/g, ' ').replace(/\b\w/g, (letter) => letter.toUpperCase())
}

export default function AlgoverseAI() {
  const navigate = useNavigate()
  const [searchParams] = useSearchParams()
  const [conversations, setConversations] = useState<AIConversation[]>([])
  const [conversationId, setConversationId] = useState('')
  const [messages, setMessages] = useState<AIMessage[]>([])
  const [draft, setDraft] = useState('')
  const [instrument, setInstrument] = useState('')
  const [timeframe, setTimeframe] = useState('5m')
  const [activities, setActivities] = useState<Activity[]>([])
  const [busy, setBusy] = useState(false)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [approvalStates, setApprovalStates] = useState<Record<string, { status: string; jobId?: string }>>({})
  const [approvalBusy, setApprovalBusy] = useState('')
  const abortRef = useRef<AbortController | null>(null)
  const scrollRef = useRef<HTMLDivElement>(null)
  const optimizationIntent = searchParams.get('intent')

  useEffect(() => {
    if (optimizationIntent === 'optimize') {
      setDraft(
        'Help me optimize a saved strategy. First list the saved strategies and identify which are eligible for an immutable optimizer snapshot. Ask me to choose one by exact name or ID. Then inspect archive coverage and verified optimization dimensions, and present the proposed method, dimensions and ranges, objectives, chronological split, trial/runtime estimate, and data gaps. Do not submit a job until I explicitly approve the proposal.',
      )
    }
  }, [optimizationIntent])

  const loadConversation = useCallback(async (id: string) => {
    const conversation = await getAIConversation(id)
    setConversationId(id)
    setMessages(conversation.messages)
    setActivities([])
    setError('')
  }, [])

  const refreshConversations = useCallback(async () => {
    const items = await listAIConversations()
    setConversations(items)
    return items
  }, [])

  useEffect(() => {
    let active = true
    const initialize = async () => {
      try {
        const items = await refreshConversations()
        if (!active) return
        if (items.length) {
          await loadConversation(items[0].id)
        } else {
          const created = await createAIConversation()
          await refreshConversations()
          if (active) await loadConversation(created.id)
        }
      } catch (reason) {
        if (active) setError(reason instanceof Error ? reason.message : 'Could not load Algoverse AI.')
      } finally {
        if (active) setLoading(false)
      }
    }
    void initialize()
    return () => {
      active = false
      abortRef.current?.abort()
    }
  }, [loadConversation, refreshConversations])

  useEffect(() => {
    scrollRef.current?.scrollTo({ top: scrollRef.current.scrollHeight, behavior: 'smooth' })
  }, [messages, activities])

  const newConversation = async () => {
    setError('')
    try {
      const created = await createAIConversation()
      await refreshConversations()
      await loadConversation(created.id)
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Could not create a conversation.')
    }
  }

  const removeConversation = async () => {
    if (!conversationId || busy) return
    try {
      await deleteAIConversation(conversationId)
      const remaining = await refreshConversations()
      if (remaining.length) await loadConversation(remaining[0].id)
      else {
        const created = await createAIConversation()
        await refreshConversations()
        await loadConversation(created.id)
      }
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Could not delete the conversation.')
    }
  }

  const submit = async (event: FormEvent) => {
    event.preventDefault()
    const content = draft.trim()
    if (!content || !conversationId || busy) return
    setDraft('')
    setBusy(true)
    setError('')
    setActivities([])
    const userMessage: AIMessage = {
      id: Date.now(),
      role: 'user',
      content,
      payload: {},
    }
    const assistantMessage: AIMessage = {
      id: Date.now() + 1,
      role: 'assistant',
      content: '',
      payload: {},
    }
    setMessages((current) => [...current, userMessage, assistantMessage])
    const controller = new AbortController()
    abortRef.current = controller
    try {
      await streamAIChat(
        conversationId,
        content,
        { instrument: instrument.trim(), timeframe },
        controller.signal,
        ({ event: eventName, data }) => {
          if (eventName === 'token') {
            const text = typeof data.text === 'string' ? data.text : ''
            setMessages((current) => {
              const next = [...current]
              const last = next[next.length - 1]
              if (last?.role === 'assistant') next[next.length - 1] = { ...last, content: last.content + text }
              return next
            })
          } else if (eventName === 'tool_start') {
            setActivities((current) => [
              ...current,
              { id: String(data.id), name: String(data.name), status: 'running' },
            ])
          } else if (eventName === 'tool_result') {
            const result = data.result as Record<string, unknown> | undefined
            const detail = data.error
              ? String(data.error)
              : result?.job_id
                ? `Research job ${String(result.job_id)}`
                : result?.valid === false
                  ? 'Validation found issues'
                  : 'Result received'
            setActivities((current) => current.map((item) =>
              item.id === String(data.id)
                ? { ...item, status: data.error ? 'failed' : 'done', detail }
                : item,
            ))
          } else if (eventName === 'progress') {
            const detail = data.phase === 'optimization'
              ? `Trial ${String(data.trial)} of ${String(data.trials)} (${String(data.progress)}%)`
              : `${String(data.phase || 'Research')} ${String(data.progress)}%`
            setActivities((current) => current.map((item) =>
              item.id === String(data.id) ? { ...item, jobId: data.job_id ? String(data.job_id) : item.jobId, detail } : item,
            ))
          } else if (eventName === 'error') {
            setError(typeof data.message === 'string' ? data.message : 'The AI request failed.')
          } else if (eventName === 'done' && data.warning) {
            setError(String(data.warning))
          }
        },
      )
      const savedConversation = await getAIConversation(conversationId)
      setMessages(savedConversation.messages)
      await refreshConversations()
    } catch (reason) {
      if (!(reason instanceof DOMException && reason.name === 'AbortError')) {
        setError(reason instanceof Error ? reason.message : 'The AI request failed.')
      }
    } finally {
      abortRef.current = null
      setBusy(false)
    }
  }

  const cancel = () => {
    const activeJobIds = activities
      .filter((activity) => activity.status === 'running' && activity.jobId)
      .flatMap((activity) => activity.jobId ? [activity.jobId] : [])
    abortRef.current?.abort()
    void Promise.all(activeJobIds.map((jobId) => cancelAIJob(jobId))).catch(() => {
      setError('The stream was stopped, but a server-side job cancellation could not be confirmed.')
    })
  }

  const resolveOptimizationApproval = async (approvalId: string, approve: boolean) => {
    if (!conversationId || approvalStates[approvalId] || approvalBusy === approvalId) return
    setError('')
    setApprovalBusy(approvalId)
    try {
      const result = approve
        ? await approveOptimizationProposal(conversationId, approvalId)
        : await rejectOptimizationProposal(conversationId, approvalId)
      setApprovalStates((current) => ({
        ...current,
        [approvalId]: {
          status: String(result.status || (approve ? 'approved' : 'rejected')),
          jobId: typeof result.job_id === 'string' ? result.job_id : undefined,
        },
      }))
      if (approve && typeof result.job_id === 'string') {
        navigate(`/optimization?job=${encodeURIComponent(result.job_id)}`)
      }
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Could not resolve optimizer approval.')
    } finally {
      setApprovalBusy('')
    }
  }

  if (loading) {
    return <div className="flex items-center gap-2 text-slate-400"><Loader2 className="animate-spin" size={18} /> Loading Algoverse AI...</div>
  }

  return (
    <div className="mx-auto flex h-[calc(100vh-7rem)] max-w-7xl flex-col gap-4">
      <header className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <div className="flex items-center gap-2 text-xl font-bold text-white">
            <Bot className="text-indigo-400" /> Algoverse AI
            <span className="rounded-full border border-amber-500/30 bg-amber-500/10 px-2 py-0.5 text-[10px] font-semibold uppercase tracking-wide text-amber-300">Paper research only</span>
          </div>
          <p className="mt-1 text-sm text-slate-400">Tools use StockLab capabilities and actual market/backtest services. Live orders are unavailable.</p>
        </div>
        <div className="flex gap-2">
          <button onClick={() => navigate('/ai/settings')} className="flex items-center gap-2 rounded-lg border border-slate-700 px-3 py-2 text-sm text-slate-200 hover:bg-slate-800">
            <Settings2 size={16} /> Provider settings
          </button>
          <button onClick={() => void newConversation()} className="flex items-center gap-2 rounded-lg bg-indigo-600 px-3 py-2 text-sm font-medium text-white hover:bg-indigo-500">
            <MessageSquarePlus size={16} /> New chat
          </button>
        </div>
      </header>

      <div className="grid min-h-0 flex-1 gap-4 lg:grid-cols-[230px_minmax(0,1fr)]">
        <aside className="flex min-h-0 flex-col rounded-xl border border-slate-800 bg-slate-900/70 p-3">
          <div className="mb-2 flex items-center justify-between px-1 text-xs font-semibold uppercase tracking-wide text-slate-500">
            Conversations
            <button aria-label="Delete current conversation" onClick={() => void removeConversation()} disabled={busy} className="rounded p-1 text-slate-500 hover:bg-slate-800 hover:text-red-300 disabled:opacity-40"><Trash2 size={15} /></button>
          </div>
          <div className="space-y-1 overflow-y-auto">
            {conversations.map((conversation) => (
              <button
                key={conversation.id}
                onClick={() => void loadConversation(conversation.id)}
                disabled={busy}
                className={`w-full truncate rounded-lg px-3 py-2 text-left text-sm ${conversation.id === conversationId ? 'bg-indigo-600/20 text-indigo-200' : 'text-slate-400 hover:bg-slate-800 hover:text-white'}`}
              >
                {conversation.title}
              </button>
            ))}
          </div>
        </aside>

        <section className="flex min-h-0 flex-col overflow-hidden rounded-xl border border-slate-800 bg-slate-900/50">
          <div className="flex flex-wrap items-center gap-2 border-b border-slate-800 p-3">
            <span className="text-xs font-medium text-slate-400">Context</span>
            <input value={instrument} onChange={(event) => setInstrument(event.target.value)} placeholder="Instrument, e.g. NIFTY 50" className="min-w-40 flex-1 rounded-md border border-slate-700 bg-slate-950 px-3 py-1.5 text-sm text-white outline-none focus:border-indigo-500" />
            <select value={timeframe} onChange={(event) => setTimeframe(event.target.value)} className="rounded-md border border-slate-700 bg-slate-950 px-2 py-1.5 text-sm text-white">
              {['1m', '3m', '5m', '10m', '15m', '30m', '1h', '1d'].map((value) => <option key={value}>{value}</option>)}
            </select>
          </div>

          <div ref={scrollRef} className="min-h-0 flex-1 space-y-4 overflow-y-auto p-4">
            {!messages.length && (
              <div className="mx-auto mt-12 max-w-lg text-center">
                <Bot className="mx-auto mb-3 text-indigo-400" size={36} />
                <h2 className="text-lg font-semibold text-white">Ask Algoverse about your strategies or market</h2>
                <p className="mt-2 text-sm text-slate-400">It discovers registered capabilities, validates strategy drafts, and runs analysis with the existing backtest engine.</p>
              </div>
            )}
            {messages.map((message) => {
              const toolResult = messageToolResult(message)
              const draftResult = toolResult && typeof toolResult.draft_id === 'string' ? toolResult : null
              const approvalId = toolResult && typeof toolResult.approval_id === 'string' ? toolResult.approval_id : null
              const approvalState = approvalId ? approvalStates[approvalId] : undefined
              return (
                <div key={message.id} className={`max-w-4xl rounded-xl p-3 ${message.role === 'user' ? 'ml-auto bg-indigo-600/20 text-indigo-50' : message.role === 'tool' ? 'border border-slate-800 bg-slate-950/70 text-slate-300' : 'bg-slate-800/70 text-slate-100'}`}>
                  <div className="mb-1 text-[10px] font-semibold uppercase tracking-wider text-slate-400">
                    {message.role === 'tool' ? prettyToolName(String(message.payload.name || 'Tool result')) : message.role === 'user' ? 'You' : message.role === 'system' ? 'Status' : 'Algoverse AI'}
                  </div>
                  {message.role === 'tool'
                    ? <details><summary className="cursor-pointer text-sm">View tool result</summary><pre className="mt-2 max-h-80 overflow-auto whitespace-pre-wrap break-words text-xs">{message.content}</pre></details>
                    : message.role === 'assistant'
                      ? (
                        <div className="break-words text-sm leading-6">
                          <ReactMarkdown
                            remarkPlugins={[remarkGfm]}
                            components={{
                              h1: ({ children }) => <h1 className="mb-3 mt-4 text-xl font-bold text-white first:mt-0">{children}</h1>,
                              h2: ({ children }) => <h2 className="mb-2 mt-4 text-lg font-semibold text-white first:mt-0">{children}</h2>,
                              h3: ({ children }) => <h3 className="mb-2 mt-3 text-base font-semibold text-white">{children}</h3>,
                              p: ({ children }) => <p className="mb-3 last:mb-0">{children}</p>,
                              ul: ({ children }) => <ul className="mb-3 list-disc space-y-1 pl-5 last:mb-0">{children}</ul>,
                              ol: ({ children }) => <ol className="mb-3 list-decimal space-y-1 pl-5 last:mb-0">{children}</ol>,
                              li: ({ children }) => <li className="pl-1">{children}</li>,
                              table: ({ children }) => <div className="mb-3 overflow-x-auto"><table className="min-w-full border-collapse text-left text-xs">{children}</table></div>,
                              th: ({ children }) => <th className="border border-slate-600 bg-slate-700/70 px-2 py-1.5 font-semibold">{children}</th>,
                              td: ({ children }) => <td className="border border-slate-700 px-2 py-1.5 align-top">{children}</td>,
                              blockquote: ({ children }) => <blockquote className="mb-3 border-l-2 border-indigo-400 pl-3 text-slate-300">{children}</blockquote>,
                              code: ({ children, className }) => <code className={`${className || ''} rounded bg-slate-950/70 px-1 py-0.5 text-indigo-200`}>{children}</code>,
                              pre: ({ children }) => <pre className="mb-3 overflow-x-auto rounded-lg bg-slate-950 p-3 text-xs">{children}</pre>,
                              a: ({ children, href }) => <a className="text-indigo-300 underline hover:text-indigo-200" href={href} target="_blank" rel="noreferrer">{children}</a>,
                              hr: () => <hr className="my-4 border-slate-700" />,
                            }}
                          >
                            {message.content || (busy ? '...' : '')}
                          </ReactMarkdown>
                        </div>
                      )
                      : <div className="whitespace-pre-wrap break-words text-sm leading-6">{message.content}</div>}
                  {approvalId && (
                    <div className="mt-3 rounded-lg border border-amber-500/30 bg-amber-500/5 p-3">
                      <p className="text-xs text-amber-200">This proposal has not run. Review its trial count, archive coverage, estimate, objectives, and split in the tool result.</p>
                      {approvalState ? (
                        <p role="status" className="mt-2 text-xs text-slate-300">
                          {approvalState.status}{approvalState.jobId ? ` · job ${approvalState.jobId}` : ''}
                        </p>
                      ) : (
                        <div className="mt-2 flex gap-2">
                          <button type="button" disabled={approvalBusy === approvalId} onClick={() => void resolveOptimizationApproval(approvalId, true)} className="flex items-center gap-1 rounded bg-emerald-700 px-3 py-1.5 text-xs font-semibold text-white hover:bg-emerald-600 disabled:cursor-wait disabled:opacity-50"><Check size={13} /> {approvalBusy === approvalId ? 'Submitting…' : 'Approve and submit'}</button>
                          <button type="button" disabled={approvalBusy === approvalId} onClick={() => void resolveOptimizationApproval(approvalId, false)} className="flex items-center gap-1 rounded border border-slate-700 px-3 py-1.5 text-xs text-slate-300 hover:bg-slate-800 disabled:cursor-wait disabled:opacity-50"><X size={13} /> Reject</button>
                        </div>
                      )}
                    </div>
                  )}
                  {draftResult && (
                    <button
                      onClick={() => navigate('/backtest', { state: { aiDraft: draftResult } })}
                      className="mt-3 rounded-lg bg-indigo-600 px-3 py-2 text-xs font-semibold text-white hover:bg-indigo-500"
                    >
                      Open validated draft in Strategy Builder
                    </button>
                  )}
                </div>
              )
            })}
            {activities.length > 0 && (
              <div className="max-w-4xl space-y-2 rounded-xl border border-slate-800 bg-slate-950/60 p-3">
                <div className="text-[10px] font-semibold uppercase tracking-wider text-slate-500">Registered tool activity</div>
                {activities.map((activity) => (
                  <div key={activity.id} className="flex items-center gap-2 text-xs text-slate-300">
                    {activity.status === 'running' ? <Loader2 className="animate-spin text-indigo-400" size={14} /> : <span className={activity.status === 'failed' ? 'text-red-400' : 'text-emerald-400'}>●</span>}
                    <span>{prettyToolName(activity.name)}</span>
                    {activity.detail && <span className="text-slate-500">— {activity.detail}</span>}
                  </div>
                ))}
              </div>
            )}
          </div>

          {error && <div role="alert" className="mx-4 mb-2 rounded-lg border border-red-500/30 bg-red-500/10 px-3 py-2 text-sm text-red-200">{error}</div>}
          <form onSubmit={submit} className="border-t border-slate-800 p-3">
            <div className="flex items-end gap-2">
              <textarea value={draft} onChange={(event) => setDraft(event.target.value)} onKeyDown={(event) => {
                if (event.key === 'Enter' && !event.shiftKey) {
                  event.preventDefault()
                  event.currentTarget.form?.requestSubmit()
                }
              }} rows={2} maxLength={12000} placeholder="Ask a question, build a strategy draft, or request a backtest..." disabled={busy} className="min-h-12 flex-1 resize-y rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white outline-none placeholder:text-slate-600 focus:border-indigo-500 disabled:opacity-60" />
              {busy
                ? <button type="button" onClick={cancel} className="flex items-center gap-2 rounded-lg bg-slate-700 px-4 py-2.5 text-sm text-white hover:bg-slate-600"><Square size={16} /> Stop</button>
                : <button type="submit" disabled={!draft.trim()} className="flex items-center gap-2 rounded-lg bg-indigo-600 px-4 py-2.5 text-sm font-semibold text-white hover:bg-indigo-500 disabled:cursor-not-allowed disabled:opacity-40"><Send size={16} /> Send</button>}
            </div>
            <div className="mt-2 text-[10px] text-slate-600">AI output is informational. Backtests reflect available historical data and its reported provenance.</div>
          </form>
        </section>
      </div>
    </div>
  )
}
