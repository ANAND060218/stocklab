import { create } from 'zustand'

interface MarketState {
  connected: boolean
  lastTickAt: number | null
  niftyPrice: number | null
  bankNiftyPrice: number | null
  setConnected: (connected: boolean) => void
  setLastTickAt: (timestamp: number) => void
  setNiftyPrice: (price: number) => void
  setBankNiftyPrice: (price: number) => void
}

export const useMarketStore = create<MarketState>((set) => ({
  connected: false,
  lastTickAt: null,
  niftyPrice: null,
  bankNiftyPrice: null,
  setConnected: (connected) => set({ connected }),
  setLastTickAt: (lastTickAt) => set({ lastTickAt }),
  setNiftyPrice: (niftyPrice) => set({ niftyPrice }),
  setBankNiftyPrice: (bankNiftyPrice) => set({ bankNiftyPrice }),
}))
