import { useEffect, useState, type ReactNode } from 'react'
import {
  ArrowDownRight,
  ArrowUpRight,
  BarChart3,
  Bookmark,
  Building2,
  ChevronLeft,
  ChevronRight,
  Clock3,
  DollarSign,
  ExternalLink,
  Factory,
  Globe2,
  Landmark,
  Layers,
  Newspaper,
  PieChart,
  RefreshCw,
  Search,
  Sparkles,
  TrendingDown,
  TrendingUp,
  Users,
} from 'lucide-react'

/* ------------------------------------------------------------------ */
/*  Type definitions                                                   */
/* ------------------------------------------------------------------ */

interface Instrument {
  name: string
  short_name: string | null
  trading_symbol: string | null
  instrument_key: string
  isin: string | null
  exchange: string | null
  segment: string | null
  instrument_type: string | null
  category: string
  expiry: string | number | null
  strike_price: number | null
  lot_size: number | null
  last_price: number | null
  last_price_date: string | null
  scheme_type: string | null
  plan: string | null
}

interface Article {
  heading: string
  summary: string | null
  thumbnail: string | null
  article_link: string | null
  published_time: number | null
  instrument_key: string
}

interface ApiSection {
  data: unknown
  error: string | null
}

interface InstrumentDetails {
  instrument: Instrument
  quote: ApiSection
  fundamentals: Record<string, ApiSection>
  news: ApiSection
  fundamentals_supported: boolean
  fundamentals_notice: string | null
  retrieved_at: string
}

interface InstrumentPage {
  items: Instrument[]
  total: number
  page: number
  page_size: number
  page_count: number
  catalog_updated_at: string | null
}

type Category = 'stocks' | 'indices' | 'commodities' | 'derivatives' | 'currencies' | 'mutual_funds' | 'all'
type DetailTab = 'overview' | 'financials' | 'ownership' | 'events' | 'peers'
type NewsTab = 'market' | 'instrument'

const CATEGORIES: { id: Category; label: string; icon: ReactNode }[] = [
  { id: 'stocks', label: 'Stocks', icon: <TrendingUp size={13} /> },
  { id: 'indices', label: 'Indices', icon: <BarChart3 size={13} /> },
  { id: 'commodities', label: 'Commodities', icon: <Layers size={13} /> },
  { id: 'derivatives', label: 'F&O', icon: <Bookmark size={13} /> },
  { id: 'currencies', label: 'Currencies', icon: <DollarSign size={13} /> },
  { id: 'mutual_funds', label: 'Mutual Funds', icon: <PieChart size={13} /> },
  { id: 'all', label: 'All', icon: <Globe2 size={13} /> },
]

const DETAIL_TABS: { id: DetailTab; label: string; icon: ReactNode }[] = [
  { id: 'overview', label: 'Overview', icon: <Building2 size={14} /> },
  { id: 'financials', label: 'Financials', icon: <BarChart3 size={14} /> },
  { id: 'ownership', label: 'Shareholding', icon: <Users size={14} /> },
  { id: 'events', label: 'Corp. Actions', icon: <Bookmark size={14} /> },
  { id: 'peers', label: 'Competitors', icon: <Factory size={14} /> },
]

const API_BASE = '/api/fundamentals'

/* ------------------------------------------------------------------ */
/*  Utility helpers                                                    */
/* ------------------------------------------------------------------ */

function formatLabel(value: string) {
  return value
    .replace(/_/g, ' ')
    .replace(/\b\w/g, (letter) => letter.toUpperCase())
}

function formatDate(value: number | null | undefined) {
  if (!value) return 'Date unavailable'
  const date = new Date(value)
  return Number.isNaN(date.getTime())
    ? 'Date unavailable'
    : date.toLocaleString('en-IN', { dateStyle: 'medium', timeStyle: 'short' })
}

function timeAgo(value: number | null | undefined) {
  if (!value) return ''
  const diff = Date.now() - value
  const minutes = Math.floor(diff / 60_000)
  if (minutes < 1) return 'Just now'
  if (minutes < 60) return `${minutes}m ago`
  const hours = Math.floor(minutes / 60)
  if (hours < 24) return `${hours}h ago`
  const days = Math.floor(hours / 24)
  return `${days}d ago`
}

function displayNumber(value: unknown) {
  if (typeof value !== 'number' || !Number.isFinite(value)) return String(value)
  return value.toLocaleString('en-IN', { maximumFractionDigits: 2 })
}

function numericValue(value: unknown): number | null {
  if (typeof value === 'number' && Number.isFinite(value)) return value
  if (typeof value !== 'string') return null
  const parsed = Number(value.replace(/,/g, '').replace(/%$/, '').trim())
  return Number.isFinite(parsed) ? parsed : null
}

function compactValue(value: number, unit = '') {
  return `${new Intl.NumberFormat('en-IN', { notation: 'compact', maximumFractionDigits: 1 }).format(value)}${unit}`
}

/* ------------------------------------------------------------------ */
/*  Chart data types and helpers                                       */
/* ------------------------------------------------------------------ */

interface ChartPoint {
  period: string
  value: number
}

interface ChartSeries {
  name: string
  color: string
  points: ChartPoint[]
}

function recordsFrom(data: unknown, key: string): Record<string, unknown>[] {
  if (!data || typeof data !== 'object') return []
  const records = (data as Record<string, unknown>)[key]
  return Array.isArray(records)
    ? records.filter((record): record is Record<string, unknown> => typeof record === 'object' && record !== null)
    : []
}

function seriesFromHistory(
  name: string,
  source: unknown,
  color: string,
  valueKey = 'value',
): ChartSeries {
  if (!source || typeof source !== 'object') return { name, color, points: [] }
  const history = (source as Record<string, unknown>).history
  const points = Array.isArray(history)
    ? history.flatMap((record): ChartPoint[] => {
      if (!record || typeof record !== 'object') return []
      const item = record as Record<string, unknown>
      const value = numericValue(item[valueKey])
      return value !== null && item.period
        ? [{ period: String(item.period), value }]
        : []
    }).reverse()
    : []
  return { name, color, points }
}

function categorySeries(
  section: ApiSection | undefined,
  key: string,
  colors: string[],
  labels?: Record<string, string>,
): ChartSeries[] {
  return recordsFrom(section?.data, key).map((record, index) => {
    const category = String(record.category || record.particular || `Series ${index + 1}`)
    return seriesFromHistory(
      labels?.[category] || formatLabel(category),
      record,
      colors[index % colors.length],
    )
  }).filter((series) => series.points.length > 0)
}

function formatFinancialValue(value: number, unit: string) {
  return `${compactValue(value)} ${unit}`.trim()
}

function incomeStatementSeries(section: ApiSection | undefined): ChartSeries[] {
  const labels: Record<string, string> = {
    revenue: 'Revenue',
    operating_profit: 'Operating profit',
    net_profit: 'Net profit',
  }
  const colors: Record<string, string> = {
    revenue: '#818cf8',
    operating_profit: '#38bdf8',
    net_profit: '#34d399',
  }
  return recordsFrom(section?.data, 'income_statement').flatMap((record) => {
    const category = String(record.category || '')
    if (!labels[category]) return []
    const series = seriesFromHistory(labels[category], record, colors[category])
    return series.points.length ? [series] : []
  })
}

function balanceSheetSeries(section: ApiSection | undefined): ChartSeries[] {
  if (!section?.data || typeof section.data !== 'object') return []
  const history = (section.data as Record<string, unknown>).history
  if (!Array.isArray(history)) return []
  const points = history.filter((record): record is Record<string, unknown> => (
    typeof record === 'object' && record !== null
  )).reverse()
  const toPoints = (name: string, valueAt: (record: Record<string, unknown>) => number | null, color: string): ChartSeries => ({
    name,
    color,
    points: points.flatMap((record) => {
      const value = valueAt(record)
      return value !== null && record.period ? [{ period: String(record.period), value }] : []
    }),
  })
  return [
    toPoints('Total assets', (item) => numericValue(item.total_asset), '#818cf8'),
    toPoints('Total liabilities', (item) => numericValue(item.total_liability), '#fb7185'),
    toPoints('Equity', (item) => {
      const assets = numericValue(item.total_asset)
      const liabilities = numericValue(item.total_liability)
      return assets !== null && liabilities !== null ? assets - liabilities : null
    }, '#34d399'),
  ].filter((series) => series.points.length > 0)
}

/* ------------------------------------------------------------------ */
/*  Shared tiny components                                             */
/* ------------------------------------------------------------------ */

function SectionHeader({ icon, title, subtitle, badge, children }: {
  icon: ReactNode
  title: string
  subtitle?: string
  badge?: string
  children?: ReactNode
}) {
  return (
    <div className="flex flex-wrap items-start justify-between gap-3 mb-4">
      <div className="flex items-start gap-3">
        <div className="rounded-lg bg-indigo-500/10 p-2 text-indigo-300 shrink-0 mt-0.5">{icon}</div>
        <div>
          <h3 className="text-sm font-bold text-white">{title}</h3>
          {subtitle && <p className="mt-0.5 text-[11px] text-slate-500">{subtitle}</p>}
        </div>
      </div>
      <div className="flex items-center gap-2">
        {badge && (
          <span className="rounded-full border border-slate-700 bg-slate-950 px-2.5 py-1 text-[10px] text-slate-400">
            {badge}
          </span>
        )}
        {children}
      </div>
    </div>
  )
}

function EmptyState({ icon, message }: { icon: ReactNode; message: string }) {
  return (
    <div className="flex flex-col items-center justify-center rounded-xl border border-dashed border-slate-700 bg-slate-950/30 p-8 text-center">
      <div className="mb-3 text-slate-600">{icon}</div>
      <p className="text-xs text-slate-500">{message}</p>
    </div>
  )
}

function ErrorBanner({ message }: { message: string }) {
  return (
    <div className="rounded-lg border border-amber-500/20 bg-amber-500/5 p-3">
      <p className="text-xs text-amber-300">{message}</p>
    </div>
  )
}

function StatCard({ label, value, change, color = 'indigo' }: {
  label: string
  value: string
  change?: string | null
  color?: 'indigo' | 'emerald' | 'rose' | 'amber' | 'sky'
}) {
  const bgColors: Record<string, string> = {
    indigo: 'bg-indigo-500/5 border-indigo-500/20',
    emerald: 'bg-emerald-500/5 border-emerald-500/20',
    rose: 'bg-rose-500/5 border-rose-500/20',
    amber: 'bg-amber-500/5 border-amber-500/20',
    sky: 'bg-sky-500/5 border-sky-500/20',
  }
  return (
    <div className={`rounded-xl border p-3 ${bgColors[color]}`}>
      <p className="text-[10px] font-medium uppercase tracking-wider text-slate-500">{label}</p>
      <p className="mt-1 text-lg font-bold tabular-nums text-white">{value}</p>
      {change && (
        <p className={`mt-0.5 text-[10px] font-medium ${change.startsWith('+') || change.startsWith('↑') ? 'text-emerald-400' : change.startsWith('-') || change.startsWith('↓') ? 'text-rose-400' : 'text-slate-400'}`}>
          {change}
        </p>
      )}
    </div>
  )
}

/* ------------------------------------------------------------------ */
/*  Financial statement table (scrollable columns)                     */
/* ------------------------------------------------------------------ */

function FinancialTable({ section, tableKey }: { section?: ApiSection; tableKey: string }) {
  const data = section?.data
  if (!data || typeof data !== 'object') return null
  const dataObj = data as Record<string, unknown>

  // Try full_statement first, then fall back to the main array
  let records: Record<string, unknown>[] = []
  if (Array.isArray(dataObj.full_statement)) {
    records = dataObj.full_statement.filter(
      (r): r is Record<string, unknown> => typeof r === 'object' && r !== null
    )
  } else {
    const arr = dataObj[tableKey]
    if (Array.isArray(arr)) {
      records = arr.filter((r): r is Record<string, unknown> => typeof r === 'object' && r !== null)
    }
  }
  if (records.length === 0) return null

  // Extract all periods from history entries
  const allPeriods = new Set<string>()
  for (const record of records) {
    const history = Array.isArray(record.history) ? record.history : []
    for (const entry of history) {
      if (entry && typeof entry === 'object' && 'period' in entry) {
        allPeriods.add(String((entry as Record<string, unknown>).period))
      }
    }
  }
  const periods = Array.from(allPeriods)
  if (periods.length === 0) return null

  const unit = typeof dataObj.units_in === 'string' ? `₹ ${dataObj.units_in.charAt(0).toUpperCase() + dataObj.units_in.slice(1)}` : '₹ Cr'

  return (
    <div className="overflow-hidden rounded-xl border border-slate-800 bg-slate-900">
      <div className="flex items-center justify-between border-b border-slate-800 px-4 py-3">
        <h4 className="text-xs font-bold text-white">{formatLabel(tableKey)} breakdown</h4>
        <span className="text-[10px] text-slate-500">{unit}</span>
      </div>
      <div className="overflow-x-auto">
        <table className="w-full min-w-[500px] text-[11px]">
          <thead>
            <tr className="border-b border-slate-800">
              <th className="sticky left-0 z-10 bg-slate-900 px-4 py-2.5 text-left font-semibold text-slate-400">Particular</th>
              {periods.map((period) => (
                <th key={period} className="px-4 py-2.5 text-right font-semibold text-slate-400 whitespace-nowrap">{period}</th>
              ))}
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-800/60">
            {records.map((record, idx) => {
              const label = String(record.particular || record.category || `Row ${idx + 1}`)
              const history = Array.isArray(record.history) ? record.history : []
              const valueMap = new Map<string, { value: unknown; change?: string }>()
              for (const entry of history) {
                if (entry && typeof entry === 'object') {
                  const e = entry as Record<string, unknown>
                  valueMap.set(String(e.period), { value: e.value, change: typeof e.change === 'string' ? e.change : undefined })
                }
              }
              const isTotal = /^total|^net |^profit after|^equity capital/i.test(label)
              return (
                <tr key={`${label}-${idx}`} className={`hover:bg-slate-800/40 ${isTotal ? 'bg-slate-950/40 font-semibold' : ''}`}>
                  <td className={`sticky left-0 z-10 ${isTotal ? 'bg-slate-950/80' : 'bg-slate-900'} px-4 py-2 text-slate-300 whitespace-nowrap`}>
                    {formatLabel(label)}
                  </td>
                  {periods.map((period) => {
                    const entry = valueMap.get(period)
                    const val = entry ? numericValue(entry.value) : null
                    return (
                      <td key={period} className="px-4 py-2 text-right tabular-nums text-slate-200 whitespace-nowrap">
                        {val !== null ? (
                          <div>
                            <span>{displayNumber(val)}</span>
                            {entry?.change && (
                              <span className={`ml-1.5 text-[9px] ${entry.change.startsWith('+') ? 'text-emerald-400' : entry.change.startsWith('-') ? 'text-rose-400' : 'text-slate-500'}`}>
                                {entry.change}
                              </span>
                            )}
                          </div>
                        ) : (
                          <span className="text-slate-600">—</span>
                        )}
                      </td>
                    )
                  })}
                </tr>
              )
            })}
          </tbody>
        </table>
      </div>
    </div>
  )
}

/* ------------------------------------------------------------------ */
/*  Trend chart (SVG line chart)                                       */
/* ------------------------------------------------------------------ */

function TrendChart({
  title,
  description,
  series,
  unit = '₹ Cr',
}: {
  title: string
  description: string
  series: ChartSeries[]
  unit?: string
}) {
  const visibleSeries = series.filter((item) => item.points.length > 0)
  if (visibleSeries.length === 0) {
    return (
      <section className="rounded-xl border border-slate-800 bg-slate-900 p-4">
        <SectionHeader icon={<BarChart3 size={16} />} title={title} subtitle={description} />
        <EmptyState icon={<BarChart3 size={22} />} message="Upstox did not return historical values for this chart." />
      </section>
    )
  }

  const periods = [...new Set(visibleSeries.flatMap((item) => item.points.map((point) => point.period)))]
  const values = visibleSeries.flatMap((item) => item.points.map((point) => point.value))
  const rawMin = Math.min(0, ...values)
  const rawMax = Math.max(0, ...values)
  const span = rawMax - rawMin || 1
  const min = rawMin - span * 0.06
  const max = rawMax + span * 0.08
  const left = 54
  const right = 700
  const top = 20
  const bottom = 164
  const x = (index: number) => periods.length <= 1
    ? (left + right) / 2
    : left + (index / (periods.length - 1)) * (right - left)
  const y = (value: number) => bottom - ((value - min) / (max - min)) * (bottom - top)
  const gridValues = Array.from({ length: 4 }, (_, index) => max - (index / 3) * (max - min))
  const summary = visibleSeries.map((item) => ({
    ...item,
    first: item.points[0],
    latest: item.points[item.points.length - 1],
    change: item.points.length > 1
      ? item.points[item.points.length - 1].value - item.points[0].value
      : null,
    growthPercent: item.points.length > 1 && item.points[0].value !== 0
      ? ((item.points[item.points.length - 1].value - item.points[0].value) / Math.abs(item.points[0].value)) * 100
      : null,
  }))

  return (
    <section className="rounded-xl border border-slate-800 bg-slate-900 p-4 md:p-5">
      <SectionHeader icon={<TrendingUp size={16} />} title={title} subtitle={description} badge={`${unit}`} />

      {/* Summary cards */}
      <div className="mt-1 grid gap-2 sm:grid-cols-2 xl:grid-cols-3">
        {summary.map((item) => (
          <div key={item.name} className="rounded-lg border border-slate-800 bg-slate-950/60 px-3 py-2.5">
            <p className="flex items-center gap-2 text-[10px] font-medium text-slate-400">
              <span className="h-2 w-2 rounded-full" style={{ backgroundColor: item.color }} />
              {item.name}
            </p>
            <p className="mt-1 text-sm font-bold tabular-nums text-white">{formatFinancialValue(item.latest.value, unit)}</p>
            <p className={`mt-0.5 text-[10px] ${item.growthPercent === null ? 'text-slate-500' : item.growthPercent >= 0 ? 'text-emerald-400' : 'text-rose-400'}`}>
              {item.change === null
                ? `Latest: ${item.latest.period}`
                : item.growthPercent === null
                  ? `${item.change >= 0 ? '+' : ''}${formatFinancialValue(item.change, unit)} since ${item.first.period}`
                  : `${item.growthPercent >= 0 ? '↑' : '↓'} ${Math.abs(item.growthPercent).toFixed(1)}% across reported history`}
            </p>
          </div>
        ))}
      </div>

      {/* SVG Chart */}
      <div className="mt-3 overflow-hidden rounded-lg border border-slate-800 bg-slate-950/70">
        <svg
          viewBox="0 0 720 208"
          role="img"
          aria-label={`${title} over reported periods`}
          className="h-52 w-full"
          preserveAspectRatio="none"
        >
          {/* Area fill */}
          {visibleSeries.map((item) => {
            const indexedPoints = item.points.flatMap((point) => {
              const index = periods.indexOf(point.period)
              return index < 0 ? [] : [{ ...point, index }]
            })
            if (indexedPoints.length < 2) return null
            const path = indexedPoints.map((point, i) => `${i === 0 ? 'M' : 'L'} ${x(point.index)} ${y(point.value)}`).join(' ')
            const areaPath = `${path} L ${x(indexedPoints[indexedPoints.length - 1].index)} ${bottom} L ${x(indexedPoints[0].index)} ${bottom} Z`
            return (
              <path key={`area-${item.name}`} d={areaPath} fill={item.color} opacity="0.06" />
            )
          })}
          {/* Grid */}
          {gridValues.map((value, index) => {
            const gridY = top + (index / 3) * (bottom - top)
            return (
              <g key={index}>
                <line x1={left} x2={right} y1={gridY} y2={gridY} stroke="#1e293b" strokeDasharray="3 5" />
                <text x={left - 8} y={gridY + 3} textAnchor="end" fill="#64748b" fontSize="9">
                  {compactValue(value)}
                </text>
              </g>
            )
          })}
          {/* Lines */}
          {visibleSeries.map((item) => {
            const indexedPoints = item.points.flatMap((point) => {
              const index = periods.indexOf(point.period)
              return index < 0 ? [] : [{ ...point, index }]
            })
            const path = indexedPoints.map((point, index) => `${index === 0 ? 'M' : 'L'} ${x(point.index)} ${y(point.value)}`).join(' ')
            return (
              <g key={item.name}>
                <path d={path} fill="none" stroke={item.color} strokeWidth="2.5" strokeLinejoin="round" strokeLinecap="round" />
                {indexedPoints.map((point) => (
                  <circle key={`${point.period}-${item.name}`} cx={x(point.index)} cy={y(point.value)} r="4" fill={item.color} stroke="#020617" strokeWidth="2">
                    <title>{`${item.name}: ${formatFinancialValue(point.value, unit)} · ${point.period}`}</title>
                  </circle>
                ))}
              </g>
            )
          })}
          {/* X-axis labels */}
          {periods.filter((_, index) => (
            index === 0 || index === periods.length - 1 || index === Math.floor((periods.length - 1) / 2)
          )).map((period) => {
            const index = periods.indexOf(period)
            return (
              <text key={period} x={x(index)} y="190" textAnchor={index === 0 ? 'start' : index === periods.length - 1 ? 'end' : 'middle'} fill="#94a3b8" fontSize="10">
                {period}
              </text>
            )
          })}
        </svg>
      </div>

      {/* Legend */}
      <div className="mt-3 flex flex-wrap gap-x-4 gap-y-2">
        {visibleSeries.map((item) => (
          <span key={item.name} className="inline-flex items-center gap-2 text-[10px] text-slate-400">
            <span className="h-2 w-2 rounded-full" style={{ backgroundColor: item.color }} />
            {item.name}
          </span>
        ))}
      </div>
    </section>
  )
}

/* ------------------------------------------------------------------ */
/*  Ratio cards with visual comparison bars                            */
/* ------------------------------------------------------------------ */

const RATIO_GUIDANCE: Record<string, string> = {
  'P/E': 'Price investors pay for each rupee of earnings. Compare with peers and growth.',
  'P/B': 'Market value compared with book value. Often used for financial companies.',
  'ROA': 'How effectively assets generate profit. Higher can indicate better asset use.',
  'ROE': 'Profit generated for shareholder equity. Compare with sector peers.',
  'ROCE': 'Return generated by long-term capital used in the business.',
  'EV/EBITDA': 'Enterprise value compared with operating earnings. Lower is not always better.',
}

const RATIO_ICONS: Record<string, string> = {
  'P/E': '📊', 'P/B': '📕', 'ROA': '💰', 'ROE': '📈', 'ROCE': '🏭', 'EV/EBITDA': '⚖️',
}

function RatioCards({ section }: { section?: ApiSection }) {
  const ratios = Array.isArray(section?.data)
    ? section.data.filter((ratio): ratio is Record<string, unknown> => typeof ratio === 'object' && ratio !== null)
    : []
  if (section?.error) return <ErrorBanner message={section.error} />
  if (ratios.length === 0) {
    return <EmptyState icon={<BarChart3 size={22} />} message="Upstox has not returned comparable ratio data for this company." />
  }

  return (
    <section className="rounded-xl border border-slate-800 bg-slate-900 p-4 md:p-5">
      <SectionHeader
        icon={<BarChart3 size={16} />}
        title="Valuation & quality ratios"
        subtitle="Compare company ratio with sector benchmark. These are comparison points, not buy/sell signals."
      />
      <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
        {ratios.map((ratio, index) => {
          const name = String(ratio.name || `Ratio ${index + 1}`)
          const company = numericValue(ratio.company_value)
          const sector = numericValue(ratio.sector_value)
          const max = Math.max(Math.abs(company || 0), Math.abs(sector || 0), 1)
          const companyWidth = Math.min(100, Math.abs(company || 0) / max * 100)
          const sectorWidth = Math.min(100, Math.abs(sector || 0) / max * 100)
          const isReturnMetric = ['ROA', 'ROE', 'ROCE'].includes(name.toUpperCase())
          const comparison = company === null || sector === null
            ? null
            : Math.abs(company - sector) < 0.0001
              ? 'at-par'
              : (isReturnMetric ? company > sector : company < sector)
                ? 'above'
                : 'below'
          const comparisonStyles: Record<string, string> = {
            'at-par': 'bg-slate-800 text-slate-300',
            'above': 'bg-emerald-500/10 text-emerald-300',
            'below': 'bg-amber-500/10 text-amber-300',
          }
          const comparisonLabels: Record<string, string> = {
            'at-par': 'At par',
            'above': 'Above sector',
            'below': 'Below sector',
          }
          return (
            <article key={name} title={RATIO_GUIDANCE[name]} className="rounded-xl border border-slate-800 bg-slate-950/60 p-3.5 transition hover:border-slate-700">
              <div className="flex items-start justify-between gap-2">
                <div className="flex items-start gap-2">
                  <span className="text-base">{RATIO_ICONS[name] || '📐'}</span>
                  <div>
                    <h4 className="text-xs font-bold text-white">{name}</h4>
                    <p className="mt-0.5 text-[10px] leading-relaxed text-slate-500 line-clamp-2">
                      {RATIO_GUIDANCE[name] || 'Company value vs sector benchmark.'}
                    </p>
                  </div>
                </div>
                {comparison && (
                  <span className={`shrink-0 rounded-full px-2 py-1 text-[9px] font-semibold ${comparisonStyles[comparison]}`}>
                    {comparisonLabels[comparison]}
                  </span>
                )}
              </div>
              <div className="mt-3 space-y-2.5">
                {[
                  { label: 'Company', raw: ratio.company_value, value: company, color: '#818cf8', width: companyWidth },
                  { label: 'Sector', raw: ratio.sector_value, value: sector, color: '#475569', width: sectorWidth },
                ].map((item) => (
                  <div key={item.label}>
                    <div className="mb-1 flex justify-between text-[10px]">
                      <span className="text-slate-500">{item.label}</span>
                      <span className="font-semibold tabular-nums text-slate-200">
                        {item.raw == null ? '—' : String(item.raw)}
                      </span>
                    </div>
                    <div className="h-2 overflow-hidden rounded-full bg-slate-800">
                      <div className="h-full rounded-full transition-all duration-500" style={{ width: `${item.value === null ? 0 : Math.max(4, item.width)}%`, backgroundColor: item.color }} />
                    </div>
                  </div>
                ))}
              </div>
            </article>
          )
        })}
      </div>
    </section>
  )
}

/* ------------------------------------------------------------------ */
/*  Ownership donut + trend                                            */
/* ------------------------------------------------------------------ */

const OWNERSHIP_COLORS = ['#818cf8', '#38bdf8', '#34d399', '#fbbf24', '#a78bfa']

function OwnershipChart({ section }: { section?: ApiSection }) {
  const source = Array.isArray(section?.data) ? section.data : []
  const records = source.filter((item): item is Record<string, unknown> => typeof item === 'object' && item !== null)
  if (section?.error) return <ErrorBanner message={section.error} />
  if (records.length === 0) {
    return <EmptyState icon={<PieChart size={22} />} message="Upstox has not returned shareholding history for this company." />
  }

  const holdings = records.flatMap((record) => {
    const history = Array.isArray(record.history) ? record.history : []
    const latest = history[0] as Record<string, unknown> | undefined
    const value = numericValue(latest?.value)
    return value === null
      ? []
      : [{
        category: formatLabel(String(record.category || 'Other')),
        value,
        color: OWNERSHIP_COLORS[records.indexOf(record) % OWNERSHIP_COLORS.length],
        period: String(latest?.period || ''),
      }]
  })
  const total = holdings.reduce((sum, item) => sum + item.value, 0)
  let cursor = 0
  const stops = holdings.map((item) => {
    const start = cursor
    cursor += item.value / (total || 100) * 100
    return `${item.color} ${start}% ${cursor}%`
  }).join(', ')

  // Build trend series for shareholding over time
  const trendSeries = records.flatMap((record, idx) => {
    const series = seriesFromHistory(
      formatLabel(String(record.category || 'Other')),
      record,
      OWNERSHIP_COLORS[idx % OWNERSHIP_COLORS.length],
    )
    return series.points.length > 0 ? [series] : []
  })

  return (
    <div className="space-y-4">
      <section className="rounded-xl border border-slate-800 bg-slate-900 p-4 md:p-5">
        <SectionHeader
          icon={<PieChart size={16} />}
          title="Who owns the company?"
          subtitle={`Latest reported shareholding ${holdings[0]?.period ? `· ${holdings[0].period}` : ''}`}
        />
        <div className="grid gap-6 md:grid-cols-[200px_minmax(0,1fr)] md:items-center">
          <div className="relative mx-auto h-44 w-44 rounded-full" style={{ background: `conic-gradient(${stops})` }}>
            <div className="absolute inset-5 flex flex-col items-center justify-center rounded-full bg-slate-900">
              <span className="text-[10px] text-slate-500">Total</span>
              <span className="mt-1 text-xl font-bold tabular-nums text-white">{total.toFixed(1)}%</span>
            </div>
          </div>
          <div className="space-y-3">
            {holdings.map((item) => (
              <div key={item.category}>
                <div className="mb-1 flex items-center justify-between gap-3 text-[11px]">
                  <span className="inline-flex items-center gap-2 text-slate-300">
                    <span className="h-2.5 w-2.5 rounded-sm" style={{ backgroundColor: item.color }} />
                    {item.category}
                  </span>
                  <span className="font-bold tabular-nums text-white">{item.value.toFixed(2)}%</span>
                </div>
                <div className="h-2 overflow-hidden rounded-full bg-slate-800">
                  <div className="h-full rounded-full transition-all duration-500" style={{ width: `${Math.min(100, item.value)}%`, backgroundColor: item.color }} />
                </div>
              </div>
            ))}
            <p className="pt-1 text-[10px] text-slate-600">Percentages and reporting date are supplied by Upstox.</p>
          </div>
        </div>
      </section>

      {/* Shareholding trend chart */}
      {trendSeries.length > 0 && (
        <TrendChart
          title="Shareholding trend over quarters"
          description="Track how promoter, institutional and public ownership has shifted over reported quarters."
          series={trendSeries}
          unit="%"
        />
      )}
    </div>
  )
}

/* ------------------------------------------------------------------ */
/*  Company profile card                                               */
/* ------------------------------------------------------------------ */

function CompanyProfile({ section }: { section?: ApiSection }) {
  if (!section || section.error) return section?.error ? <ErrorBanner message={section.error} /> : null
  const data = section.data as Record<string, unknown> | undefined
  if (!data) return null

  const profile = typeof data.company_profile === 'string' ? data.company_profile : null
  const sector = typeof data.sector === 'string' ? data.sector : null
  const sectorMcapInr = data.sector_market_cap_inr as Record<string, unknown> | undefined
  const sectorMcapUsd = data.sector_market_cap_usd as Record<string, unknown> | undefined

  return (
    <section className="rounded-xl border border-slate-800 bg-gradient-to-br from-slate-900 to-slate-900/80 p-4 md:p-5">
      <SectionHeader icon={<Building2 size={16} />} title="Company profile" subtitle={sector || undefined} />
      {profile && (
        <p className="text-xs leading-relaxed text-slate-300 mb-4">{profile}</p>
      )}
      {(sectorMcapInr || sectorMcapUsd) && (
        <div className="grid gap-2 sm:grid-cols-2">
          {sectorMcapInr && (
            <StatCard
              label="Sector Market Cap (INR)"
              value={typeof sectorMcapInr.formatted === 'string' ? sectorMcapInr.formatted : displayNumber(sectorMcapInr.value)}
              color="indigo"
            />
          )}
          {sectorMcapUsd && (
            <StatCard
              label="Sector Market Cap (USD)"
              value={typeof sectorMcapUsd.formatted === 'string' ? sectorMcapUsd.formatted : displayNumber(sectorMcapUsd.value)}
              color="sky"
            />
          )}
        </div>
      )}
    </section>
  )
}

/* ------------------------------------------------------------------ */
/*  Corporate actions timeline                                         */
/* ------------------------------------------------------------------ */

function CorporateActionsTable({ section }: { section?: ApiSection }) {
  if (!section || section.error) return section?.error ? <ErrorBanner message={section.error} /> : null
  const actions = Array.isArray(section.data) ? section.data : []
  if (actions.length === 0) {
    return <EmptyState icon={<Bookmark size={22} />} message="No corporate actions have been reported for this company." />
  }

  const typeColors: Record<string, string> = {
    Dividend: 'bg-emerald-500/10 text-emerald-300 border-emerald-500/20',
    Bonus: 'bg-indigo-500/10 text-indigo-300 border-indigo-500/20',
    Split: 'bg-amber-500/10 text-amber-300 border-amber-500/20',
    Rights: 'bg-sky-500/10 text-sky-300 border-sky-500/20',
  }

  return (
    <section className="rounded-xl border border-slate-800 bg-slate-900">
      <SectionHeader icon={<Bookmark size={16} />} title="Corporate actions" subtitle="Dividends, bonuses, splits and rights issues" />
      <div className="overflow-x-auto">
        <table className="w-full min-w-[500px] text-[11px]">
          <thead>
            <tr className="border-b border-slate-800">
              <th className="px-4 py-2.5 text-left font-semibold text-slate-400">Type</th>
              <th className="px-4 py-2.5 text-left font-semibold text-slate-400">Date</th>
              <th className="px-4 py-2.5 text-right font-semibold text-slate-400">Amount</th>
              <th className="px-4 py-2.5 text-right font-semibold text-slate-400">Ratio</th>
              <th className="px-4 py-2.5 text-left font-semibold text-slate-400">Details</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-800/60">
            {actions.map((action: Record<string, unknown>, idx: number) => {
              const name = String(action.name || 'Unknown')
              const events = Array.isArray(action.event_details) ? action.event_details : []
              const detailsStr = events
                .filter((e: Record<string, unknown>) => e.name === 'Details')
                .map((e: Record<string, unknown>) => String(e.value || ''))
                .join(', ')
              return (
                <tr key={idx} className="hover:bg-slate-800/40">
                  <td className="px-4 py-2.5">
                    <span className={`inline-block rounded-full border px-2 py-0.5 text-[10px] font-semibold ${typeColors[name] || 'bg-slate-800 text-slate-300 border-slate-700'}`}>
                      {name}
                    </span>
                  </td>
                  <td className="px-4 py-2.5 text-slate-300 whitespace-nowrap">{String(action.expiry_date || '—')}</td>
                  <td className="px-4 py-2.5 text-right tabular-nums text-white font-semibold">
                    {action.amount != null ? `₹${displayNumber(action.amount)}` : '—'}
                  </td>
                  <td className="px-4 py-2.5 text-right tabular-nums text-slate-300">
                    {action.ratio ? String(action.ratio) : '—'}
                  </td>
                  <td className="px-4 py-2.5 text-slate-400 max-w-[200px] truncate" title={detailsStr}>
                    {detailsStr || '—'}
                  </td>
                </tr>
              )
            })}
          </tbody>
        </table>
      </div>
    </section>
  )
}

/* ------------------------------------------------------------------ */
/*  Competitors grid                                                   */
/* ------------------------------------------------------------------ */

function CompetitorsGrid({ section }: { section?: ApiSection }) {
  if (!section || section.error) return section?.error ? <ErrorBanner message={section.error} /> : null
  const competitors = Array.isArray(section.data) ? section.data : []
  if (competitors.length === 0) {
    return <EmptyState icon={<Factory size={22} />} message="No competitor data returned by Upstox." />
  }

  return (
    <section className="rounded-xl border border-slate-800 bg-slate-900 p-4 md:p-5">
      <SectionHeader icon={<Factory size={16} />} title="Competitors" subtitle="Companies in the same sector listed on Upstox" />
      <div className="grid gap-3 sm:grid-cols-2">
        {competitors.map((comp: Record<string, unknown>, idx: number) => {
          const mcapInr = comp.sector_market_cap_inr as Record<string, unknown> | undefined
          const mcapUsd = comp.sector_market_cap_usd as Record<string, unknown> | undefined
          return (
            <article key={idx} className="rounded-xl border border-slate-800 bg-slate-950/60 p-4 hover:border-slate-700 transition">
              <div className="flex items-start justify-between gap-3">
                <div className="min-w-0">
                  <p className="text-[9px] font-mono text-slate-500 truncate">{String(comp.instrument_key || '')}</p>
                  <p className="mt-0.5 text-[10px] font-semibold text-indigo-300">{String(comp.sector || '')}</p>
                </div>
                {mcapInr && (
                  <span className="shrink-0 rounded-lg border border-slate-700 bg-slate-900 px-2 py-1 text-[10px] font-bold tabular-nums text-white">
                    {typeof mcapInr.formatted === 'string' ? mcapInr.formatted : ''}
                  </span>
                )}
              </div>
              {typeof comp.company_profile === 'string' && (
                <p className="mt-2 text-[10px] leading-relaxed text-slate-400 line-clamp-3">{comp.company_profile}</p>
              )}
              {mcapUsd && typeof mcapUsd.formatted === 'string' && (
                <p className="mt-2 text-[9px] text-slate-500">USD: {mcapUsd.formatted}</p>
              )}
            </article>
          )
        })}
      </div>
    </section>
  )
}

/* ------------------------------------------------------------------ */
/*  Raw data tree (for collapsible raw view)                           */
/* ------------------------------------------------------------------ */

function DataTree({ value, depth = 0 }: { value: unknown; depth?: number }): ReactNode {
  if (value === null || value === undefined || value === '') {
    return <span className="text-slate-500">Not available</span>
  }
  if (typeof value === 'string') {
    if (/^https?:\/\//i.test(value)) {
      return (
        <a href={value} target="_blank" rel="noreferrer" className="break-all text-indigo-300 hover:text-indigo-200">
          {value}
        </a>
      )
    }
    return <span className="break-words text-slate-200">{value}</span>
  }
  if (typeof value === 'number') return <span className="text-slate-100">{displayNumber(value)}</span>
  if (typeof value === 'boolean') return <span className="text-slate-200">{value ? 'Yes' : 'No'}</span>
  if (Array.isArray(value)) {
    if (value.length === 0) return <span className="text-slate-500">No records returned</span>
    return (
      <div className="space-y-2">
        {value.map((item, index) => (
          <div key={index} className="rounded-lg border border-slate-800 bg-slate-950/60 p-3">
            <DataTree value={item} depth={depth + 1} />
          </div>
        ))}
      </div>
    )
  }
  if (typeof value === 'object') {
    const entries = Object.entries(value as Record<string, unknown>)
      .filter(([, item]) => item !== undefined && item !== null && item !== '')
    if (entries.length === 0) return <span className="text-slate-500">No records returned</span>
    return (
      <dl className={`grid gap-3 ${depth === 0 ? 'sm:grid-cols-2' : 'grid-cols-1'}`}>
        {entries.map(([key, item]) => (
          <div key={key} className="min-w-0">
            <dt className="mb-1 text-[10px] font-semibold uppercase tracking-wide text-slate-500">
              {formatLabel(key)}
            </dt>
            <dd className="text-xs leading-relaxed">
              <DataTree value={item} depth={depth + 1} />
            </dd>
          </div>
        ))}
      </dl>
    )
  }
  return <span className="text-slate-500">Not available</span>
}

function RawDataDetails({ title, section }: { title: string; section?: ApiSection }) {
  if (!section) return null
  return (
    <details className="rounded-xl border border-slate-800 bg-slate-900">
      <summary className="cursor-pointer px-4 py-3 text-xs font-semibold text-slate-300 hover:text-white">
        View raw {title.toLowerCase()} data
      </summary>
      <div className="border-t border-slate-800 p-4">
        {section.error
          ? <p className="text-xs text-amber-300">{section.error}</p>
          : <DataTree value={section.data} />}
      </div>
    </details>
  )
}

function DataPanel({ title, section }: { title: string; section?: ApiSection }) {
  if (!section) return null
  return (
    <section className="rounded-xl border border-slate-800 bg-slate-900 p-4">
      <h3 className="mb-3 text-xs font-bold uppercase tracking-wider text-slate-300">{title}</h3>
      {section.error
        ? <p role="status" className="text-xs leading-relaxed text-amber-300">{section.error}</p>
        : <DataTree value={section.data} />}
    </section>
  )
}

/* ------------------------------------------------------------------ */
/*  News helpers                                                       */
/* ------------------------------------------------------------------ */

function normalizeArticles(value: unknown): Article[] {
  return Array.isArray(value) ? value.filter((item): item is Article => (
    typeof item === 'object' && item !== null && 'heading' in item
  )) : []
}

function getQuote(details: InstrumentDetails | null) {
  const data = details?.quote.data
  if (!data || typeof data !== 'object') return null
  const firstQuote = Object.values(data as Record<string, unknown>)[0]
  return firstQuote && typeof firstQuote === 'object'
    ? firstQuote as Record<string, unknown>
    : null
}

/* ------------------------------------------------------------------ */
/*  News card components                                               */
/* ------------------------------------------------------------------ */

function FeaturedNewsCard({ article }: { article: Article }) {
  return (
    <article className="group relative overflow-hidden rounded-xl border border-slate-800 bg-gradient-to-br from-slate-900 to-slate-950 transition hover:border-indigo-500/30">
      <div className="flex gap-4 p-4">
        {article.thumbnail && (
          <img src={article.thumbnail} alt="" loading="lazy" className="h-28 w-36 shrink-0 rounded-lg bg-slate-800 object-cover" />
        )}
        <div className="min-w-0 flex-1">
          <div className="flex items-center gap-2 mb-2">
            <span className="rounded-full bg-indigo-500/10 border border-indigo-500/20 px-2 py-0.5 text-[9px] font-bold uppercase tracking-wider text-indigo-300">
              Featured
            </span>
            <span className="text-[10px] text-slate-500">{timeAgo(article.published_time)}</span>
          </div>
          <h3 className="text-sm font-bold leading-snug text-white group-hover:text-indigo-200 transition line-clamp-2">
            {article.heading}
          </h3>
          {article.summary && (
            <p className="mt-1.5 text-[11px] leading-relaxed text-slate-400 line-clamp-2">{article.summary}</p>
          )}
          <div className="mt-3 flex flex-wrap items-center gap-3 text-[10px] text-slate-500">
            <span className="inline-flex items-center gap-1"><Clock3 size={10} />{formatDate(article.published_time)}</span>
            {article.instrument_key && <span className="font-mono">{article.instrument_key.split('|')[0]}</span>}
            {article.article_link && (
              <a href={article.article_link} target="_blank" rel="noreferrer" className="inline-flex items-center gap-1 text-indigo-300 hover:text-indigo-200 font-semibold">
                Read full story <ExternalLink size={10} />
              </a>
            )}
          </div>
        </div>
      </div>
    </article>
  )
}

function NewsCard({ article }: { article: Article }) {
  return (
    <article className="group flex gap-3 rounded-xl border border-slate-800 bg-slate-950/50 p-3 transition hover:border-slate-700 hover:bg-slate-950/80">
      {article.thumbnail && (
        <img src={article.thumbnail} alt="" loading="lazy" className="h-20 w-24 shrink-0 rounded-lg bg-slate-800 object-cover" />
      )}
      <div className="min-w-0 flex-1">
        <h3 className="text-xs font-semibold leading-relaxed text-slate-100 group-hover:text-white transition line-clamp-2">{article.heading}</h3>
        {article.summary && <p className="mt-1 line-clamp-2 text-[10px] leading-relaxed text-slate-400">{article.summary}</p>}
        <div className="mt-2 flex flex-wrap items-center gap-2 text-[9px] text-slate-500">
          <span className="inline-flex items-center gap-1"><Clock3 size={10} />{timeAgo(article.published_time) || formatDate(article.published_time)}</span>
          {article.instrument_key && <span className="font-mono">{article.instrument_key.split('|')[0]}</span>}
          {article.article_link && (
            <a href={article.article_link} target="_blank" rel="noreferrer" className="inline-flex items-center gap-1 text-indigo-300 hover:text-indigo-200">
              Read <ExternalLink size={10} />
            </a>
          )}
        </div>
      </div>
    </article>
  )
}

/* ------------------------------------------------------------------ */
/*  Main page component                                                */
/* ------------------------------------------------------------------ */

export default function Fundamentals() {
  const [category, setCategory] = useState<Category>('stocks')
  const [exchange, setExchange] = useState('')
  const [query, setQuery] = useState('')
  const [page, setPage] = useState(1)
  const [instrumentPage, setInstrumentPage] = useState<InstrumentPage | null>(null)
  const [selected, setSelected] = useState<Instrument | null>(null)
  const [details, setDetails] = useState<InstrumentDetails | null>(null)
  const [marketArticles, setMarketArticles] = useState<Article[]>([])
  const [catalogLoading, setCatalogLoading] = useState(false)
  const [detailsLoading, setDetailsLoading] = useState(false)
  const [marketNewsLoading, setMarketNewsLoading] = useState(false)
  const [catalogError, setCatalogError] = useState('')
  const [detailsError, setDetailsError] = useState('')
  const [marketNewsError, setMarketNewsError] = useState('')
  const [activeDetailTab, setActiveDetailTab] = useState<DetailTab>('overview')
  const [activeNewsTab, setActiveNewsTab] = useState<NewsTab>('market')
  const [refreshVersion, setRefreshVersion] = useState(0)

  /* Fetch instrument catalog */
  useEffect(() => {
    const controller = new AbortController()
    const timer = window.setTimeout(async () => {
      setCatalogLoading(true)
      setCatalogError('')
      const params = new URLSearchParams({
        query: query.trim(),
        category,
        page: String(page),
        page_size: '30',
      })
      if (exchange) params.set('exchange', exchange)
      try {
        const response = await fetch(`${API_BASE}/instruments?${params}`, { signal: controller.signal })
        const result = await response.json()
        if (!response.ok) throw new Error(result.detail || `Instrument search failed (${response.status}).`)
        const payload = result as InstrumentPage
        setInstrumentPage(payload)
        if (!selected && payload.items.length > 0) setSelected(payload.items[0])
        if (selected && !payload.items.some((item) => item.instrument_key === selected.instrument_key)) {
          setSelected(payload.items[0] || null)
        }
      } catch (error) {
        if (!controller.signal.aborted) {
          setCatalogError(error instanceof Error ? error.message : 'Could not load instruments.')
          setInstrumentPage(null)
        }
      } finally {
        if (!controller.signal.aborted) setCatalogLoading(false)
      }
    }, 250)
    return () => {
      window.clearTimeout(timer)
      controller.abort()
    }
  }, [category, exchange, query, page, refreshVersion])

  /* Fetch market news */
  useEffect(() => {
    const controller = new AbortController()
    setMarketNewsLoading(true)
    setMarketNewsError('')
    fetch(`${API_BASE}/market-news`, { signal: controller.signal })
      .then(async (response) => {
        const result = await response.json()
        if (!response.ok) throw new Error(result.detail || `News request failed (${response.status}).`)
        setMarketArticles(normalizeArticles(result.articles))
      })
      .catch((error: unknown) => {
        if (!controller.signal.aborted) {
          setMarketNewsError(error instanceof Error ? error.message : 'Could not load market news.')
        }
      })
      .finally(() => {
        if (!controller.signal.aborted) setMarketNewsLoading(false)
      })
    return () => controller.abort()
  }, [refreshVersion])

  /* Fetch instrument details */
  useEffect(() => {
    if (!selected) {
      setDetails(null)
      return
    }
    const controller = new AbortController()
    const params = new URLSearchParams({ instrument_key: selected.instrument_key })
    setDetailsLoading(true)
    setDetailsError('')
    setDetails(null)
    fetch(`${API_BASE}/details?${params}`, { signal: controller.signal })
      .then(async (response) => {
        const result = await response.json()
        if (!response.ok) throw new Error(result.detail || `Instrument details request failed (${response.status}).`)
        setDetails(result as InstrumentDetails)
      })
      .catch((error: unknown) => {
        if (!controller.signal.aborted) {
          setDetailsError(error instanceof Error ? error.message : 'Could not load instrument details.')
        }
      })
      .finally(() => {
        if (!controller.signal.aborted) setDetailsLoading(false)
      })
    return () => controller.abort()
  }, [selected?.instrument_key, refreshVersion])

  const quote = getQuote(details)
  const selectedArticles = normalizeArticles(details?.news.data)
  const visibleArticles = activeNewsTab === 'market' ? marketArticles : selectedArticles
  const quotePrice = typeof quote?.last_price === 'number' ? quote.last_price : selected?.last_price
  const quoteChange = typeof quote?.net_change === 'number' ? quote.net_change : null
  const isCompany = Boolean(details?.fundamentals_supported)

  const fundamentals = details?.fundamentals || {}
  const revenueSeries = incomeStatementSeries(fundamentals.income_statement)
  const assetsSeries = balanceSheetSeries(fundamentals.balance_sheet)
  const cashFlowSeries = categorySeries(
    fundamentals.cash_flow,
    'cash_flow',
    ['#34d399', '#fb7185', '#818cf8'],
    { operating: 'Operating cash flow', investing: 'Investing cash flow', financing: 'Financing cash flow' },
  )

  const chooseCategory = (nextCategory: Category) => {
    setCategory(nextCategory)
    setPage(1)
    setSelected(null)
  }

  const selectInstrument = (instrument: Instrument) => {
    setSelected(instrument)
    setActiveDetailTab('overview')
  }

  return (
    <div className="mx-auto max-w-[1600px] space-y-5">

      {/* ============================================================ */}
      {/* HEADER                                                        */}
      {/* ============================================================ */}
      <header className="relative overflow-hidden rounded-2xl border border-slate-800 bg-gradient-to-br from-slate-900 via-slate-900 to-indigo-950/50 p-5 md:p-7">
        <div className="absolute -right-10 -top-20 h-56 w-56 rounded-full bg-indigo-500/10 blur-3xl" />
        <div className="absolute -left-20 -bottom-10 h-40 w-40 rounded-full bg-sky-500/5 blur-3xl" />
        <div className="relative flex flex-wrap items-center justify-between gap-4">
          <div className="flex items-start gap-3">
            <div className="rounded-xl border border-indigo-400/20 bg-indigo-500/10 p-3 text-indigo-300">
              <Landmark size={21} />
            </div>
            <div>
              <p className="mb-1 flex items-center gap-2 text-[10px] font-bold uppercase tracking-[0.2em] text-indigo-300">
                <Sparkles size={12} /> Upstox market intelligence
              </p>
              <h1 className="text-xl font-bold tracking-tight text-white md:text-2xl">Fundamentals &amp; News</h1>
              <p className="mt-1 max-w-2xl text-xs leading-relaxed text-slate-400">
                Explore live quotes, company financials, shareholding patterns, valuation ratios, corporate actions, competitors and related headlines — all powered by Upstox.
              </p>
            </div>
          </div>
          <button
            type="button"
            onClick={() => setRefreshVersion((value) => value + 1)}
            className="inline-flex items-center gap-2 rounded-lg border border-slate-700 bg-slate-800/80 px-3.5 py-2 text-xs font-semibold text-slate-200 hover:bg-slate-700 transition"
          >
            <RefreshCw size={14} /> Refresh
          </button>
        </div>
        <div className="relative mt-5 flex flex-wrap gap-1.5">
          {CATEGORIES.map((item) => (
            <button
              key={item.id}
              type="button"
              onClick={() => chooseCategory(item.id)}
              className={`inline-flex items-center gap-1.5 rounded-full border px-3 py-1.5 text-[11px] font-semibold transition ${
                category === item.id
                  ? 'border-indigo-400/50 bg-indigo-500/20 text-indigo-100 shadow-lg shadow-indigo-500/5'
                  : 'border-slate-700 bg-slate-950/40 text-slate-400 hover:border-slate-500 hover:text-white'
              }`}
            >
              {item.icon} {item.label}
            </button>
          ))}
        </div>
      </header>

      {/* ============================================================ */}
      {/* MAIN TWO-COLUMN LAYOUT                                        */}
      {/* ============================================================ */}
      <div className="grid items-start gap-5 xl:grid-cols-[350px_minmax(0,1fr)]">

        {/* ---- Left sidebar: Instrument explorer ---- */}
        <aside className="overflow-hidden rounded-xl border border-slate-800 bg-slate-900">
          <div className="space-y-3 border-b border-slate-800 p-4">
            <div>
              <h2 className="text-sm font-bold text-white">Instrument explorer</h2>
              <p className="mt-1 text-[11px] text-slate-500">
                {instrumentPage ? `${instrumentPage.total.toLocaleString('en-IN')} matching instruments` : 'Search by company, symbol or ISIN'}
              </p>
            </div>
            <label className="relative block">
              <Search size={14} className="absolute left-3 top-2.5 text-slate-500" />
              <input
                type="search"
                value={query}
                onChange={(event) => { setQuery(event.target.value); setPage(1) }}
                placeholder="Search any instrument or company"
                className="w-full rounded-lg border border-slate-700 bg-slate-950 py-2 pl-9 pr-3 text-xs text-white outline-none placeholder:text-slate-600 focus:border-indigo-500 transition"
              />
            </label>
            <select
              value={exchange}
              onChange={(event) => { setExchange(event.target.value); setPage(1) }}
              aria-label="Filter by exchange"
              className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-slate-200 outline-none focus:border-indigo-500"
            >
              <option value="">All exchanges</option>
              <option value="NSE">NSE</option>
              <option value="BSE">BSE</option>
              <option value="MCX">MCX</option>
              <option value="GLOBAL">Global</option>
            </select>
          </div>

          <div className="max-h-[660px] min-h-48 divide-y divide-slate-800/80 overflow-y-auto overscroll-contain">
            {catalogLoading && (
              <p className="p-5 text-center text-xs text-slate-500">
                <RefreshCw size={13} className="inline-block animate-spin mr-2" />Searching…
              </p>
            )}
            {catalogError && (
              <p role="alert" className="p-4 text-xs leading-relaxed text-rose-300">{catalogError}</p>
            )}
            {!catalogLoading && !catalogError && instrumentPage?.items.map((instrument) => (
              <button
                key={instrument.instrument_key}
                type="button"
                onClick={() => selectInstrument(instrument)}
                className={`w-full px-4 py-3 text-left transition hover:bg-slate-800/70 ${
                  selected?.instrument_key === instrument.instrument_key ? 'bg-indigo-500/10 ring-1 ring-inset ring-indigo-500/30' : ''
                }`}
              >
                <div className="flex items-start justify-between gap-3">
                  <span className="min-w-0">
                    <span className="block truncate text-xs font-semibold text-slate-100">
                      {instrument.name || instrument.trading_symbol}
                    </span>
                    <span className="mt-1 block truncate font-mono text-[10px] text-slate-500">
                      {instrument.trading_symbol || instrument.instrument_key}
                    </span>
                  </span>
                  <span className="shrink-0 rounded border border-slate-700 px-1.5 py-0.5 text-[9px] font-semibold uppercase text-slate-400">
                    {instrument.exchange || instrument.category}
                  </span>
                </div>
                <div className="mt-2 flex items-center justify-between text-[10px] text-slate-500">
                  <span>{instrument.segment} · {instrument.instrument_type}</span>
                  {instrument.last_price != null && <span className="font-semibold tabular-nums text-slate-300">₹{displayNumber(instrument.last_price)}</span>}
                </div>
                {(instrument.expiry || instrument.strike_price != null || instrument.lot_size != null) && (
                  <div className="mt-1 flex flex-wrap gap-x-3 text-[9px] text-slate-600">
                    {instrument.expiry && (
                      <span>
                        Expiry {typeof instrument.expiry === 'number'
                          ? new Date(instrument.expiry).toLocaleDateString('en-IN')
                          : instrument.expiry}
                      </span>
                    )}
                    {instrument.strike_price != null && <span>Strike {displayNumber(instrument.strike_price)}</span>}
                    {instrument.lot_size != null && <span>Lot {displayNumber(instrument.lot_size)}</span>}
                  </div>
                )}
              </button>
            ))}
            {!catalogLoading && !catalogError && instrumentPage?.items.length === 0 && (
              <p className="p-5 text-center text-xs text-slate-500">No instruments match this search.</p>
            )}
          </div>
          {instrumentPage && instrumentPage.page_count > 1 && (
            <div className="flex items-center justify-between border-t border-slate-800 p-3 text-[11px] text-slate-400">
              <span>Page {page} of {instrumentPage.page_count}</span>
              <div className="flex gap-1">
                <button
                  type="button"
                  disabled={page <= 1 || catalogLoading}
                  onClick={() => setPage((value) => Math.max(1, value - 1))}
                  className="rounded border border-slate-700 p-1.5 hover:bg-slate-800 disabled:opacity-40"
                  aria-label="Previous page"
                ><ChevronLeft size={14} /></button>
                <button
                  type="button"
                  disabled={page >= instrumentPage.page_count || catalogLoading}
                  onClick={() => setPage((value) => value + 1)}
                  className="rounded border border-slate-700 p-1.5 hover:bg-slate-800 disabled:opacity-40"
                  aria-label="Next page"
                ><ChevronRight size={14} /></button>
              </div>
            </div>
          )}
        </aside>

        {/* ---- Right main content ---- */}
        <section className="min-w-0 space-y-4">
          {!selected && !detailsLoading && (
            <div className="flex min-h-64 flex-col items-center justify-center rounded-xl border border-dashed border-slate-700 bg-slate-900/50 p-8 text-center">
              <Building2 size={26} className="mb-3 text-slate-600" />
              <p className="text-sm font-semibold text-slate-300">Choose an instrument to explore</p>
              <p className="mt-1 text-xs text-slate-500">Search across Upstox stocks, indices, derivatives, commodities and more.</p>
            </div>
          )}

          {selected && (
            <>
              {/* ---- Quote header card ---- */}
              <section className="rounded-xl border border-slate-800 bg-gradient-to-r from-slate-900 to-slate-900/80 p-5">
                <div className="flex flex-wrap items-start justify-between gap-4">
                  <div className="min-w-0">
                    <div className="mb-2 flex flex-wrap items-center gap-2">
                      <span className="rounded-lg bg-indigo-500/10 border border-indigo-500/20 px-2.5 py-1 text-[9px] font-bold uppercase tracking-wider text-indigo-300">
                        {selected.category.replace(/_/g, ' ')}
                      </span>
                      <span className="text-[10px] text-slate-500">{selected.exchange} · {selected.segment}</span>
                    </div>
                    <h2 className="break-words text-lg font-bold text-white md:text-xl">
                      {selected.name || selected.trading_symbol}
                    </h2>
                    <p className="mt-1 break-all font-mono text-[11px] text-slate-500">
                      {selected.trading_symbol} · {selected.instrument_key}
                    </p>
                  </div>
                  <div className="text-right">
                    <p className="text-[10px] uppercase tracking-wider text-slate-500">Last traded price</p>
                    <p className="mt-1 text-3xl font-bold tabular-nums text-white">
                      {quotePrice == null ? '—' : `₹${displayNumber(quotePrice)}`}
                    </p>
                    {quoteChange != null && (
                      <p className={`mt-1 inline-flex items-center gap-1 rounded-full px-2.5 py-0.5 text-xs font-semibold ${quoteChange >= 0 ? 'bg-emerald-500/10 text-emerald-400' : 'bg-rose-500/10 text-rose-400'}`}>
                        {quoteChange >= 0 ? <ArrowUpRight size={13} /> : <ArrowDownRight size={13} />}
                        {quoteChange >= 0 ? '+' : ''}₹{displayNumber(quoteChange)}
                      </p>
                    )}
                  </div>
                </div>
                {selected.isin && <p className="mt-3 text-[10px] text-slate-500">ISIN: {selected.isin}</p>}
                {detailsLoading && (
                  <p className="mt-4 flex items-center gap-2 text-xs text-slate-400">
                    <RefreshCw size={13} className="animate-spin" /> Loading market and company data…
                  </p>
                )}
                {detailsError && <p role="alert" className="mt-4 text-xs text-rose-300">{detailsError}</p>}
                {details?.fundamentals_notice && (
                  <p className="mt-4 rounded-lg border border-slate-700 bg-slate-950/50 p-3 text-xs text-slate-400">
                    {details.fundamentals_notice} Quotes and instrument data remain available where supported.
                  </p>
                )}
              </section>

              {/* ---- Quote details (collapsible) ---- */}
              {details && (
                <details className="rounded-xl border border-slate-800 bg-slate-900">
                  <summary className="cursor-pointer px-4 py-3 text-xs font-semibold text-slate-300 hover:text-white">
                    View full market quote
                  </summary>
                  <div className="border-t border-slate-800 p-4">
                    {details.quote.error
                      ? <p className="text-xs text-amber-300">{details.quote.error}</p>
                      : <DataTree value={details.quote.data} />}
                  </div>
                </details>
              )}

              {/* ---- Fundamentals tabs ---- */}
              {details && isCompany && (
                <section className="overflow-hidden rounded-xl border border-slate-800 bg-slate-900">
                  {/* Tab bar */}
                  <div className="flex gap-0 overflow-x-auto border-b border-slate-800 bg-slate-950/50">
                    {DETAIL_TABS.map((tab) => (
                      <button
                        key={tab.id}
                        type="button"
                        onClick={() => setActiveDetailTab(tab.id)}
                        className={`shrink-0 inline-flex items-center gap-1.5 px-4 py-3 text-[11px] font-semibold transition border-b-2 ${
                          activeDetailTab === tab.id
                            ? 'border-indigo-500 text-indigo-200 bg-indigo-500/5'
                            : 'border-transparent text-slate-400 hover:bg-slate-800/60 hover:text-white'
                        }`}
                      >
                        {tab.icon} {tab.label}
                      </button>
                    ))}
                  </div>

                  {/* Tab content (scrollable) */}
                  <div className="h-[70vh] min-h-[400px] max-h-[800px] space-y-4 overflow-y-auto overscroll-contain p-4">
                    {activeDetailTab === 'overview' && (
                      <>
                        <CompanyProfile section={fundamentals.profile} />
                        <RatioCards section={fundamentals.key_ratios} />
                      </>
                    )}
                    {activeDetailTab === 'financials' && (
                      <>
                        {/* Charts */}
                        <TrendChart
                          title="Revenue, operating profit & net profit"
                          description="See whether sales and profit are growing together."
                          series={revenueSeries}
                          unit={`₹ ${String((fundamentals.income_statement?.data as Record<string, unknown> | undefined)?.units_in || 'Cr')}`}
                        />
                        <TrendChart
                          title="Assets, liabilities & equity"
                          description="Equity is calculated as total assets minus total liabilities."
                          series={assetsSeries}
                          unit={`₹ ${String((fundamentals.balance_sheet?.data as Record<string, unknown> | undefined)?.units_in || 'Cr')}`}
                        />
                        <TrendChart
                          title="Cash flow breakdown"
                          description="Operating cash flow shows cash generated; investing and financing may be negative."
                          series={cashFlowSeries}
                          unit={`₹ ${String((fundamentals.cash_flow?.data as Record<string, unknown> | undefined)?.units_in || 'Cr')}`}
                        />

                        {/* Financial statement tables */}
                        <FinancialTable section={fundamentals.income_statement} tableKey="income_statement" />
                        <FinancialTable section={fundamentals.balance_sheet} tableKey="balance_sheet" />
                        <FinancialTable section={fundamentals.cash_flow} tableKey="cash_flow" />

                        {/* Raw data (collapsed) */}
                        <div className="grid gap-3 md:grid-cols-3">
                          <RawDataDetails title="Income statement" section={fundamentals.income_statement} />
                          <RawDataDetails title="Balance sheet" section={fundamentals.balance_sheet} />
                          <RawDataDetails title="Cash flow" section={fundamentals.cash_flow} />
                        </div>
                      </>
                    )}
                    {activeDetailTab === 'ownership' && (
                      <OwnershipChart section={fundamentals.share_holdings} />
                    )}
                    {activeDetailTab === 'events' && (
                      <CorporateActionsTable section={fundamentals.corporate_actions} />
                    )}
                    {activeDetailTab === 'peers' && (
                      <CompetitorsGrid section={fundamentals.competitors} />
                    )}
                    {!detailsLoading && (
                      <p className="text-[10px] text-slate-600 pt-2">
                        Financial data sourced from Upstox. Reporting period, statement type and fields depend on the instrument and upstream coverage.
                      </p>
                    )}
                  </div>
                </section>
              )}
            </>
          )}
        </section>
      </div>

      {/* ============================================================ */}
      {/* NEWS SECTION                                                  */}
      {/* ============================================================ */}
      <section className="overflow-hidden rounded-xl border border-slate-800 bg-slate-900">
        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-800 p-4">
          <div className="flex items-center gap-3">
            <div className="rounded-lg bg-amber-500/10 border border-amber-500/20 p-2.5 text-amber-300"><Newspaper size={18} /></div>
            <div>
              <h2 className="text-sm font-bold text-white">Market &amp; instrument news</h2>
              <p className="mt-0.5 text-[10px] text-slate-500">
                News from the past 7 days · {visibleArticles.length} article{visibleArticles.length !== 1 ? 's' : ''} loaded
              </p>
            </div>
          </div>
          <div className="flex rounded-lg border border-slate-800 bg-slate-950 p-1">
            {([
              ['market', 'Market headlines'],
              ['instrument', 'Selected instrument'],
            ] as const).map(([id, label]) => (
              <button
                key={id}
                type="button"
                onClick={() => setActiveNewsTab(id)}
                className={`rounded-md px-3 py-1.5 text-[10px] font-semibold transition ${
                  activeNewsTab === id ? 'bg-indigo-600 text-white shadow-lg shadow-indigo-500/10' : 'text-slate-500 hover:text-slate-200'
                }`}
              >
                {label}
              </button>
            ))}
          </div>
        </div>
        <div className="h-[55vh] min-h-[300px] max-h-[650px] overflow-y-auto overscroll-contain p-4">
          {activeNewsTab === 'market' && marketNewsLoading && (
            <p className="py-8 text-center text-xs text-slate-500">
              <RefreshCw size={13} className="inline-block animate-spin mr-2" />Loading Upstox headlines…
            </p>
          )}
          {activeNewsTab === 'market' && marketNewsError && <ErrorBanner message={marketNewsError} />}
          {activeNewsTab === 'instrument' && !selected && (
            <EmptyState icon={<Newspaper size={22} />} message="Choose an instrument above to load its related headlines." />
          )}
          {activeNewsTab === 'instrument' && details?.news.error && <ErrorBanner message={details.news.error} />}
          {activeNewsTab === 'instrument' && detailsLoading && (
            <p className="py-8 text-center text-xs text-slate-500">
              <RefreshCw size={13} className="inline-block animate-spin mr-2" />Loading related news…
            </p>
          )}
          {!(activeNewsTab === 'market' && marketNewsLoading) && !(activeNewsTab === 'instrument' && detailsLoading) && visibleArticles.length > 0 && (
            <div className="space-y-4">
              {/* Featured article (first one) */}
              <FeaturedNewsCard article={visibleArticles[0]} />

              {/* Remaining articles in a responsive grid */}
              {visibleArticles.length > 1 && (
                <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-3">
                  {visibleArticles.slice(1).map((article, index) => (
                    <NewsCard key={article.article_link || `${article.heading}-${index}`} article={article} />
                  ))}
                </div>
              )}
            </div>
          )}
          {!marketNewsLoading && activeNewsTab === 'market' && !marketNewsError && visibleArticles.length === 0 && (
            <EmptyState icon={<Newspaper size={22} />} message="No recent headlines were returned for the market watchlist." />
          )}
          {!detailsLoading && activeNewsTab === 'instrument' && selected && !details?.news.error && visibleArticles.length === 0 && (
            <EmptyState icon={<Newspaper size={22} />} message="No recent headlines were returned for this instrument." />
          )}
        </div>
      </section>

      {/* Footer */}
      <p className="flex items-center gap-2 text-[10px] leading-relaxed text-slate-600">
        <Globe2 size={12} className="shrink-0" />
        Instrument listings are refreshed from Upstox BOD files. Search results are paginated; quote, company financials and news depend on Upstox access and availability for each instrument.
      </p>
    </div>
  )
}
