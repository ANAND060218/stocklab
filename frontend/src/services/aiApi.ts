const API_BASE = '/api/ai'

export interface AISettings {
  provider_base_url: string
  model: string
  api_key_configured: boolean
  api_key_encryption_ready: boolean
  temperature: number
  max_tokens: number
  timeout_seconds: number
  streaming_enabled: boolean
  tool_calling_enabled: boolean
  tool_probe_passed: boolean
  custom_instructions: string
  permissions: Record<'read' | 'draft' | 'backtest' | 'optimization', boolean>
}

export interface AIConversation {
  id: string
  title: string
  created_at?: string | null
  updated_at?: string | null
}

export interface AIMessage {
  id: number
  role: 'user' | 'assistant' | 'tool' | 'system'
  content: string
  payload: Record<string, unknown>
  created_at?: string | null
}

export interface AIEvent {
  event: string
  data: Record<string, any>
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`${API_BASE}${path}`, {
    ...init,
    headers: {
      'Content-Type': 'application/json',
      ...init?.headers,
    },
  })
  if (!response.ok) {
    let detail = `Request failed (${response.status})`
    try {
      const body = await response.json()
      detail = body.detail || detail
    } catch {
      // Keep the HTTP status when the server did not return JSON.
    }
    throw new Error(detail)
  }
  if (response.status === 204) return undefined as T
  return response.json() as Promise<T>
}

export const getAISettings = () => request<AISettings>('/settings')
export const saveAISettings = (settings: Record<string, unknown>) =>
  request<AISettings>('/settings', { method: 'PUT', body: JSON.stringify(settings) })
export const getAIModels = (provider: { provider_base_url: string; api_key?: string; timeout_seconds: number }) =>
  request<{ models: string[] }>('/models', { method: 'POST', body: JSON.stringify(provider) })
export const testAIConnection = () => request<{ connected: boolean; model_available: boolean; models: string[] }>('/test-connection', { method: 'POST' })
export const probeAITools = () => request<{ supported: boolean; message: string }>('/probe-tools', { method: 'POST' })
export const cancelAIJob = (id: string) =>
  request<{ job_id: string; status: string; cancellation_requested: boolean }>(`/jobs/${id}`, { method: 'DELETE' })
export const listAIConversations = () => request<AIConversation[]>('/conversations')
export const createAIConversation = (context: Record<string, unknown> = {}) =>
  request<AIConversation & { context: Record<string, unknown> }>('/conversations', {
    method: 'POST',
    body: JSON.stringify({ context }),
  })
export const getAIConversation = (id: string) =>
  request<{ id: string; title: string; messages: AIMessage[] }>(`/conversations/${id}`)
export const deleteAIConversation = (id: string) =>
  request<void>(`/conversations/${id}`, { method: 'DELETE' })
export const approveOptimizationProposal = (conversationId: string, approvalId: string) =>
  request<Record<string, unknown>>(
    `/conversations/${encodeURIComponent(conversationId)}/optimization-approvals/${encodeURIComponent(approvalId)}/approve`,
    { method: 'POST', body: JSON.stringify({ confirm: true }) },
  )
export const rejectOptimizationProposal = (conversationId: string, approvalId: string) =>
  request<Record<string, unknown>>(
    `/conversations/${encodeURIComponent(conversationId)}/optimization-approvals/${encodeURIComponent(approvalId)}/reject`,
    { method: 'POST' },
  )

export async function streamAIChat(
  conversationId: string,
  content: string,
  context: Record<string, unknown>,
  signal: AbortSignal,
  onEvent: (event: AIEvent) => void,
): Promise<void> {
  const response = await fetch(`${API_BASE}/conversations/${conversationId}/chat`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', Accept: 'text/event-stream' },
    body: JSON.stringify({ content, context }),
    signal,
  })
  if (!response.ok) {
    let message = `Request failed (${response.status})`
    try {
      const body = await response.json()
      message = body.detail || message
    } catch {
      // Keep the HTTP status when the server did not return JSON.
    }
    throw new Error(message)
  }
  if (!response.body) throw new Error('The browser does not support streamed responses.')

  const reader = response.body.getReader()
  const decoder = new TextDecoder()
  let pending = ''
  while (true) {
    const { done, value } = await reader.read()
    pending += decoder.decode(value, { stream: !done })
    const frames = pending.split(/\r?\n\r?\n/)
    pending = frames.pop() || ''
    for (const frame of frames) {
      const lines = frame.split(/\r?\n/)
      const event = lines.find((line) => line.startsWith('event:'))?.slice(6).trim()
      const data = lines.filter((line) => line.startsWith('data:')).map((line) => line.slice(5).trim()).join('\n')
      if (event && data) onEvent({ event, data: JSON.parse(data) })
    }
    if (done) break
  }
}
