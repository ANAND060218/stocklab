import axios from 'axios'

interface CachedResponse {
  expiresAt: number
  value: unknown
}

interface PendingResponse {
  controller: AbortController
  promise: Promise<unknown>
  consumers: number
}

const responseCache = new Map<string, CachedResponse>()
const pendingGets = new Map<string, PendingResponse>()

function cloneJson<T>(value: T): T {
  return JSON.parse(JSON.stringify(value)) as T
}

function abortError(signal: AbortSignal): Error {
  return signal.reason instanceof Error
    ? signal.reason
    : new DOMException('The request was aborted.', 'AbortError')
}

export async function getCachedJson<T>(
  url: string,
  options: { signal?: AbortSignal; ttlMs?: number } = {},
): Promise<T> {
  const { signal, ttlMs = 0 } = options
  if (signal?.aborted) throw abortError(signal)

  const cached = responseCache.get(url)
  if (cached && cached.expiresAt > Date.now()) return cloneJson(cached.value as T)
  if (cached) responseCache.delete(url)

  let pending = pendingGets.get(url)
  if (pending?.controller.signal.aborted) {
    pendingGets.delete(url)
    pending = undefined
  }
  if (!pending) {
    const controller = new AbortController()
    const request = fetch(url, { signal: controller.signal }).then(async response => {
      let payload: unknown
      try {
        payload = await response.json()
      } catch {
        throw new Error(`The API returned an invalid response (HTTP ${response.status}).`)
      }
      if (!response.ok) {
        const detail = (payload as { detail?: string })?.detail
        throw new Error(detail || `Request failed (HTTP ${response.status}).`)
      }
      if (ttlMs > 0) {
        responseCache.set(url, { expiresAt: Date.now() + ttlMs, value: payload })
        if (responseCache.size > 200) {
          responseCache.delete(responseCache.keys().next().value as string)
        }
      }
      return payload
    })
    pending = { controller, promise: request, consumers: 0 }
    pendingGets.set(url, pending)
    const entry = pending
    void request.then(
      () => {
        if (pendingGets.get(url) === entry) pendingGets.delete(url)
      },
      () => {
        if (pendingGets.get(url) === entry) pendingGets.delete(url)
      },
    )
  }

  const entry = pending
  entry.consumers += 1
  return new Promise<T>((resolve, reject) => {
    let settled = false
    const release = () => {
      entry.consumers -= 1
      if (entry.consumers === 0 && pendingGets.get(url) === entry) {
        entry.controller.abort()
      }
    }
    const cleanup = () => signal?.removeEventListener('abort', onAbort)
    const onAbort = () => {
      if (settled) return
      settled = true
      cleanup()
      release()
      reject(abortError(signal as AbortSignal))
    }
    signal?.addEventListener('abort', onAbort, { once: true })
    entry.promise.then(
      value => {
        if (settled) return
        settled = true
        cleanup()
        release()
        resolve(cloneJson(value as T))
      },
      error => {
        if (settled) return
        settled = true
        cleanup()
        release()
        reject(error)
      },
    )
  })
}

export function clearApiResponseCache(): void {
  responseCache.clear()
}

const api = axios.create({
  baseURL: '/api',
  headers: {
    'Content-Type': 'application/json',
  },
})

// Market Data
export const getInstruments = () => api.get('/market/instruments')
export const getQuotes = (tokens: string[]) => api.get('/market/quotes', { params: { tokens: tokens.join(',') } })
export const getCandles = (instrumentId: number, timeframe: string, limit: number = 100) => 
  api.get(`/market/candles/${instrumentId}`, { params: { timeframe, limit } })
export const getOptionChain = (underlying: string, expiry: string) => 
  api.get('/market/option-chain', { params: { underlying, expiry } })
export const getDerivativeExpiryChoices = (
  symbol: string,
  tradeDate: string,
  segment: string,
) => api.get('/market/derivative-expiry-choices', {
  params: { symbol, trade_date: tradeDate, segment },
})

// Strategies
export const getStrategies = () => api.get('/strategies')
export const listSavedStrategies = () => api.get('/strategies/saved')
export const createStrategy = (data: any) => api.post('/strategies', data)
export const validateStrategyDefinition = (strategy: any) => api.post('/ai/strategy/validate', { strategy })
export const saveStrategyDefinition = (name: string, description: string, strategy: any) =>
  api.post('/strategies/save', { name, description, strategy })
export const getStrategyDefinition = (id: number | string) => api.get(`/strategies/${id}/definition`)
export const updateStrategyDefinition = (id: number | string, name: string, description: string, strategy: any) =>
  api.put(`/strategies/${id}/definition`, { name, description, strategy })
export const getPaperConfiguration = (id: number) => api.get(`/strategies/${id}/paper-config`)
export const updatePaperConfiguration = (id: number, configuration: Record<string, unknown>) =>
  api.put(`/strategies/${id}/paper-config`, { configuration })
export const quotePaperStrategyMargin = (id: number) => api.get(`/strategies/${id}/margin`)
export const startStrategy = (id: string) => api.post(`/strategies/${id}/start`)
export const stopStrategy = (id: string) => api.post(`/strategies/${id}/stop`)

// Trading
export const getPositions = () => api.get('/trading/positions')
export const getPortfolio = () => api.get('/trading/portfolio')

// Backtest
export const runBacktest = (data: any) => api.post('/backtest/run', data)

export default api
