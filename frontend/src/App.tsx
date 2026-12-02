import { lazy, Suspense } from 'react'
import { BrowserRouter, Routes, Route } from 'react-router-dom'
import Layout from './components/Layout'

const Dashboard = lazy(() => import('./pages/Dashboard'))
const MarketTerminal = lazy(() => import('./pages/MarketTerminal'))
const OptionChain = lazy(() => import('./pages/OptionChain'))
const Fundamentals = lazy(() => import('./pages/Fundamentals'))
const Strategies = lazy(() => import('./pages/Strategies'))
const Portfolio = lazy(() => import('./pages/Portfolio'))
const Backtest = lazy(() => import('./pages/Backtest'))
const IndicatorStudio = lazy(() => import('./pages/IndicatorStudio'))
const AlgoverseAI = lazy(() => import('./pages/AlgoverseAI'))
const AlgoverseAISettings = lazy(() => import('./pages/AlgoverseAISettings'))
const Optimization = lazy(() => import('./pages/Optimization'))

export default function App() {
  return (
    <BrowserRouter>
      <Suspense fallback={<div className="p-8 text-sm text-slate-400">Loading page…</div>}>
        <Routes>
          <Route path="/" element={<Layout />}>
            <Route index element={<Dashboard />} />
            <Route path="market" element={<MarketTerminal />} />
            <Route path="options" element={<OptionChain />} />
            <Route path="fundamentals" element={<Fundamentals />} />
            <Route path="strategies" element={<Strategies />} />
            <Route path="portfolio" element={<Portfolio />} />
            <Route path="backtest" element={<Backtest />} />
            <Route path="indicators" element={<IndicatorStudio />} />
            <Route path="ai" element={<AlgoverseAI />} />
            <Route path="ai/settings" element={<AlgoverseAISettings />} />
            <Route path="optimization" element={<Optimization />} />
          </Route>
        </Routes>
      </Suspense>
    </BrowserRouter>
  )
}
