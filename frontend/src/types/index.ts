export interface Instrument {
  id: number
  symbol: string
  name: string
  instrument_type: string
  exchange: string
  lot_size: number
  strike?: number
  expiry?: string
  option_type?: string
}

export interface Candle {
  timestamp: string
  open: number
  high: number
  low: number
  close: number
  volume: number
  oi?: number
}

export interface Quote {
  token: string
  symbol: string
  ltp: number
  change: number
  change_pct: number
  volume: number
  timestamp: string
}

export interface Strategy {
  id: string
  name: string
  status: 'running' | 'paused' | 'stopped'
  unrealized_pnl: number
  realized_pnl: number
  trades_count: number
}

export interface Position {
  id: string
  strategy_id: string
  instrument_id: number
  side: string
  quantity: number
  entry_price: number
  current_price: number
  unrealized_pnl: number
  stop_loss: number
  target: number
}

export interface Order {
  id: string
  instrument_id: number
  side: 'BUY' | 'SELL'
  order_type: string
  quantity: number
  price: number
  status: string
  created_at: string
}
