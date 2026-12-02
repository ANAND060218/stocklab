import { useMarketStore } from '../stores/marketStore'

export interface MarketTick {
  type: 'market_tick'
  channel?: string
  symbol?: string
  instrument_key?: string
  price: number
  change?: number | null
  change_pct?: number | null
  quote_timestamp: string
  source: string
  candles?: Record<string, {
    time: number
    open: number
    high: number
    low: number
    close: number
    volume: number
    is_complete: boolean
    completed_candle?: {
      time: number
      open: number
      high: number
      low: number
      close: number
      volume: number
      is_complete: boolean
    } | null
  }>
}

export type MarketStreamMessage = MarketTick | {
  type: string
  channel?: string
  strategy_id?: number
  [key: string]: any
}
type MarketStreamListener = (message: MarketStreamMessage) => void

const listeners = new Map<string, Set<MarketStreamListener>>()
let socket: WebSocket | null = null
let reconnectTimer = 0
let reconnectDelay = 1000
let stopped = false

function sendSubscription(action: 'subscribe' | 'unsubscribe', channel: string) {
  if (socket?.readyState === WebSocket.OPEN) {
    socket.send(JSON.stringify({ action, channels: [channel] }))
  }
}

function connect() {
  if (stopped || socket || listeners.size === 0) return
  const protocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:'
  const clientId = `market-ui-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`
  const ws = new WebSocket(`${protocol}//${window.location.host}/ws/${clientId}`)
  socket = ws

  ws.onopen = () => {
    if (socket !== ws) return
    reconnectDelay = 1000
    useMarketStore.getState().setConnected(true)
    const channels = [...listeners.keys()]
    if (channels.length) ws.send(JSON.stringify({ action: 'subscribe', channels }))
  }

  ws.onmessage = event => {
    try {
      const message = JSON.parse(event.data) as MarketStreamMessage
      if (message.type === 'market_tick') {
        if (!Number.isFinite(message.price)) return
        useMarketStore.getState().setLastTickAt(Date.now())
        const symbol = typeof message.symbol === 'string' ? message.symbol.trim().toUpperCase() : ''
        if (symbol === 'NIFTY 50' || symbol === 'NIFTY') {
          useMarketStore.getState().setNiftyPrice(message.price)
        } else if (symbol === 'BANK NIFTY' || symbol === 'BANKNIFTY') {
          useMarketStore.getState().setBankNiftyPrice(message.price)
        }
      }
      const channel = message.channel
      if (channel) listeners.get(channel)?.forEach(listener => listener(message))
    } catch (reason) {
      console.error('Could not process market WebSocket message:', reason)
    }
  }

  ws.onerror = () => ws.close()
  ws.onclose = () => {
    if (socket !== ws) return
    socket = null
    useMarketStore.getState().setConnected(false)
    if (listeners.size && !stopped) {
      reconnectTimer = window.setTimeout(connect, reconnectDelay)
      reconnectDelay = Math.min(reconnectDelay * 2, 30000)
    }
  }
}

export function subscribeChannel(channel: string, listener: MarketStreamListener): () => void {
  const channelListeners = listeners.get(channel) ?? new Set<MarketStreamListener>()
  const isNewChannel = channelListeners.size === 0
  channelListeners.add(listener)
  listeners.set(channel, channelListeners)
  stopped = false
  if (isNewChannel) sendSubscription('subscribe', channel)
  connect()

  return () => {
    const currentListeners = listeners.get(channel)
    currentListeners?.delete(listener)
    if (!currentListeners?.size) {
      listeners.delete(channel)
      sendSubscription('unsubscribe', channel)
    }
    if (!listeners.size) {
      stopped = true
      window.clearTimeout(reconnectTimer)
      socket?.close()
      socket = null
      useMarketStore.getState().setConnected(false)
    }
  }
}

export function subscribeMarket(symbol: string, listener: MarketStreamListener): () => void {
  return subscribeChannel(`market:${symbol.trim().toUpperCase()}`, listener)
}

export function subscribeStrategy(strategyId: number, listener: MarketStreamListener): () => void {
  return subscribeChannel(`strategy:${strategyId}`, listener)
}

export function subscribeInstrument(instrumentKey: string, listener: MarketStreamListener): () => void {
  return subscribeChannel(`instrument:${instrumentKey}`, listener)
}
