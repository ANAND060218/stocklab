import { Outlet, NavLink } from 'react-router-dom'
import { 
  LayoutDashboard, LineChart, GitBranch, Brain, 
  Briefcase, FlaskConical, Landmark, Bot,
  Menu, X, Activity, Sliders, Search
} from 'lucide-react'
import { useState, useEffect } from 'react'
import { useMarketStore } from '../stores/marketStore'
import { subscribeMarket } from '../services/marketSocket'
import { formatMarketPrice } from '../utils/marketPrice'

const navItems = [
  { to: '/', icon: LayoutDashboard, label: 'Dashboard' },
  { to: '/market', icon: LineChart, label: 'Market Terminal' },
  { to: '/indicators', icon: Sliders, label: 'Indicator Studio' },
  { to: '/options', icon: GitBranch, label: 'Option Chain' },
  { to: '/fundamentals', icon: Landmark, label: 'Fundamentals & News' },
  { to: '/strategies', icon: Brain, label: 'Strategies' },
  { to: '/portfolio', icon: Briefcase, label: 'Portfolio' },
  { to: '/backtest', icon: FlaskConical, label: 'Backtest Lab' },
  { to: '/optimization', icon: Search, label: 'Optimizer Results' },
  { to: '/ai', icon: Bot, label: 'Algoverse AI' },
]

export default function Layout() {
  const [sidebarOpen, setSidebarOpen] = useState(() => (
    typeof window !== 'undefined' ? window.innerWidth >= 768 : true
  ))
  const { niftyPrice, bankNiftyPrice, connected, lastTickAt, setNiftyPrice, setBankNiftyPrice } = useMarketStore()
  const feedStatus = lastTickAt
    ? `Last tick ${new Date(lastTickAt).toLocaleTimeString()}`
    : connected ? 'Waiting for tick' : 'Socket offline'

  useEffect(() => {
    const unsubscribeNifty = subscribeMarket('NIFTY 50', tick => setNiftyPrice(tick.price))
    const unsubscribeBankNifty = subscribeMarket('BANK NIFTY', tick => setBankNiftyPrice(tick.price))
    return () => {
      unsubscribeNifty()
      unsubscribeBankNifty()
    }
  }, [setNiftyPrice, setBankNiftyPrice])

  const closeSidebarOnMobile = () => {
    if (typeof window !== 'undefined' && window.innerWidth < 768) {
      setSidebarOpen(false)
    }
  }

  return (
    <div className="min-h-screen flex flex-col bg-slate-950 text-slate-100 font-sans overflow-x-hidden">
      {/* Top Bar */}
      <header className="h-14 bg-slate-900 border-b border-slate-800 flex items-center px-3 sm:px-4 justify-between gap-2 sticky top-0 z-50">
        <div className="flex items-center gap-2 sm:gap-3 min-w-0">
          <button
            onClick={() => setSidebarOpen(!sidebarOpen)}
            aria-label={sidebarOpen ? 'Close navigation menu' : 'Open navigation menu'}
            className="p-2 hover:bg-slate-800 rounded-lg text-slate-300 shrink-0"
          >
            {sidebarOpen ? <X size={18} /> : <Menu size={18} />}
          </button>
          <div className="flex items-center gap-2 min-w-0">
            <div className="w-8 h-8 rounded-lg bg-indigo-600 flex items-center justify-center text-white shadow-lg shadow-indigo-600/30 shrink-0">
              <Activity size={18} />
            </div>
            <span className="text-base sm:text-lg font-bold tracking-tight text-white truncate">
              StockLab
            </span>
            <span className="hidden sm:inline-flex px-2 py-0.5 text-[10px] font-bold bg-emerald-500/10 border border-emerald-500/30 text-emerald-400 rounded-full uppercase tracking-wider shrink-0">
              PAPER MODE
            </span>
            <span className={`px-2 py-0.5 text-[10px] font-bold rounded-full uppercase tracking-wider shrink-0 ${connected ? 'bg-emerald-500/10 border border-emerald-500/30 text-emerald-400' : 'bg-amber-500/10 border border-amber-500/30 text-amber-300'}`}>
              <span className="sm:hidden">{connected ? 'WS ON' : 'WS OFF'}</span>
              <span className="hidden sm:inline">{connected ? 'WS CONNECTED' : 'WS OFFLINE'}</span>
            </span>
          </div>
        </div>

        {/* Desktop Live Market Ticker */}
        <div className="hidden lg:flex items-center gap-3 shrink-0">
          <div className="flex items-center gap-2 px-3 py-1 bg-slate-800/80 border border-slate-700/60 rounded-lg text-xs font-mono">
            <span className="text-slate-400 font-sans font-medium">NIFTY 50:</span>
            <span className="w-24 whitespace-nowrap text-right font-bold tabular-nums text-white">
              {formatMarketPrice(niftyPrice)}
            </span>
          </div>

          <div className="flex items-center gap-2 px-3 py-1 bg-slate-800/80 border border-slate-700/60 rounded-lg text-xs font-mono">
            <span className="text-slate-400 font-sans font-medium">BANK NIFTY:</span>
            <span className="w-24 whitespace-nowrap text-right font-bold tabular-nums text-white">
              {formatMarketPrice(bankNiftyPrice)}
            </span>
          </div>

          <div className={`flex items-center gap-1.5 px-2.5 py-1 rounded-full text-xs font-medium ${lastTickAt ? 'bg-slate-800 border border-slate-700 text-slate-300' : connected ? 'bg-amber-500/10 border border-amber-500/20 text-amber-300' : 'bg-slate-800 border border-slate-700 text-slate-400'}`}>
            <div className={`w-2 h-2 rounded-full ${lastTickAt ? 'bg-slate-400' : connected ? 'bg-amber-300' : 'bg-slate-500'}`} />
            <span>{feedStatus}</span>
          </div>
        </div>
      </header>

      {/* Mobile / Tablet Compact Market Ticker Strip */}
      <div className="lg:hidden flex items-center justify-between gap-2 px-3 py-1.5 bg-slate-900/90 border-b border-slate-800 text-[11px] font-mono overflow-x-auto">
        <div className="flex items-center gap-1.5 shrink-0">
          <span className="text-slate-400 font-sans">NIFTY</span>
          <span className="font-bold tabular-nums text-white">{formatMarketPrice(niftyPrice)}</span>
        </div>
        <div className="flex items-center gap-1.5 shrink-0">
          <span className="text-slate-400 font-sans">BANKNIFTY</span>
          <span className="font-bold tabular-nums text-white">{formatMarketPrice(bankNiftyPrice)}</span>
        </div>
        <div className="flex items-center gap-1 text-slate-400 font-sans shrink-0">
          <span className={`w-1.5 h-1.5 rounded-full ${lastTickAt ? 'bg-emerald-400' : connected ? 'bg-amber-300' : 'bg-slate-500'}`} />
          <span className="truncate max-w-[130px]">{feedStatus}</span>
        </div>
      </div>

      <div className="flex flex-1 relative min-w-0">
        {/* Mobile Backdrop */}
        {sidebarOpen && (
          <div
            onClick={() => setSidebarOpen(false)}
            className="fixed inset-0 top-14 z-30 bg-black/60 backdrop-blur-xs md:hidden"
            aria-hidden="true"
          />
        )}

        {/* Sidebar (Slide-over drawer on mobile, collapsible rail on desktop) */}
        <aside
          className={`${
            sidebarOpen ? 'translate-x-0 w-60' : '-translate-x-full w-60 md:translate-x-0 md:w-0'
          } fixed md:static inset-y-0 left-0 top-14 md:top-auto z-40 bg-slate-900 border-r border-slate-800 transition-all duration-300 overflow-y-auto overflow-x-hidden flex flex-col shrink-0`}
        >
          <nav className="p-3 space-y-1">
            {navItems.map((item) => (
              <NavLink
                key={item.to}
                to={item.to}
                onClick={closeSidebarOnMobile}
                className={({ isActive }) =>
                  `flex items-center gap-3 px-3 py-2.5 md:py-2 rounded-lg text-xs font-semibold transition ${
                    isActive
                      ? 'bg-indigo-600 text-white shadow-md shadow-indigo-600/30'
                      : 'text-slate-400 hover:text-white hover:bg-slate-800/60'
                  }`
                }
              >
                <item.icon size={16} className="shrink-0" />
                <span className="whitespace-nowrap">{item.label}</span>
              </NavLink>
            ))}
          </nav>

          <div className="mt-auto p-4 border-t border-slate-800 text-[11px] text-slate-500 whitespace-nowrap">
            <div className="font-semibold text-slate-400">StockLab Pro Terminal</div>
            <div>Build v1.0.0</div>
          </div>
        </aside>

        {/* Main Content Area */}
        <main className="flex-1 min-w-0 p-3 sm:p-4 md:p-6 overflow-y-auto overflow-x-hidden bg-slate-950">
          <Outlet />
        </main>
      </div>
    </div>
  )
}
