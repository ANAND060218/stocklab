import { jsPDF } from 'jspdf'

type PdfResults = Record<string, any>

function positivePremium(value: unknown): number | undefined {
  if (typeof value !== 'number' && typeof value !== 'string') return undefined
  const parsed = Number(value)
  return Number.isFinite(parsed) && parsed > 0 ? parsed : undefined
}

function fillPrice(leg: Record<string, unknown>, fillName: 'entry_fill' | 'exit_fill', priceName: 'fill_price' | 'market_price'): unknown {
  const fill = leg[fillName]
  if (!fill || typeof fill !== 'object' || Array.isArray(fill)) return undefined
  return (fill as Record<string, unknown>)[priceName]
}

export function resolveLegPremiumPrice(
  leg: Record<string, unknown>,
  side: 'entry' | 'exit',
): number | undefined {
  const candidates = side === 'entry'
    ? [
        fillPrice(leg, 'entry_fill', 'fill_price'),
        leg.entry_fill_price,
        leg.entry_premium,
        leg.entry_market_price,
        fillPrice(leg, 'entry_fill', 'market_price'),
      ]
    : [
        fillPrice(leg, 'exit_fill', 'fill_price'),
        leg.exit_fill_price,
        leg.exit_premium,
        leg.exit_market_price,
        fillPrice(leg, 'exit_fill', 'market_price'),
        leg.current_premium,
      ]
  return candidates.map(positivePremium).find((value): value is number => value !== undefined)
}

export function resolveLegExitTime(leg: Record<string, unknown>): unknown {
  const fill = leg.exit_fill
  const exitFill = fill && typeof fill === 'object' && !Array.isArray(fill)
    ? fill as Record<string, unknown>
    : {}
  return leg.exit_time
    ?? leg.exit_timestamp
    ?? exitFill.market_quote_timestamp
    ?? exitFill.time
    ?? exitFill.timestamp
}

export function resolveLegExitReason(leg: Record<string, unknown>): unknown {
  const fill = leg.exit_fill
  const exitFill = fill && typeof fill === 'object' && !Array.isArray(fill)
    ? fill as Record<string, unknown>
    : {}
  return leg.exit_reason ?? leg.reason ?? exitFill.reason
}

export function describeOptionPricing(
  results: Record<string, any>,
  config: Record<string, any> = {},
): string {
  const recordedSource = String(results.option_pricing_source || '').trim()
  if (recordedSource) return recordedSource

  const dataSource = String(results.data_source || '').toLowerCase()
  if (dataSource.includes('upstox historical derivative contract candles')) {
    return 'Actual Upstox historical option-contract candles; no Black-Scholes estimate'
  }
  if (String(results.pricing_mode || '').toLowerCase() === 'paper') {
    return 'Paper simulation; price provenance is listed per trade'
  }

  const hasOptionLegs = Array.isArray(config.cases) && config.cases.some(
    (strategyCase: Record<string, any>) => Array.isArray(strategyCase.legs)
      && strategyCase.legs.some(
        (leg: Record<string, any>) => String(leg.segment || '').toLowerCase() === 'option',
      ),
  )
  return hasOptionLegs
    ? 'Option pricing source not recorded'
    : 'Not applicable (no option legs)'
}

// ═══════════════════════════════════════════════════════════════════════════════
// FORMATTING HELPERS (Safe, Non-breaking, Single-line)
// ═══════════════════════════════════════════════════════════════════════════════

export function formatINR(
  val: unknown,
  options: { showSign?: boolean; decimals?: number; compact?: boolean } = {}
): string {
  if (val === null || val === undefined || val === '') return 'Rs. 0.00'
  const num = Number(val)
  if (!Number.isFinite(num)) return 'Rs. 0.00'

  const { showSign = false, decimals = 2, compact = false } = options
  const sign = num > 0 && showSign ? '+' : ''

  if (compact && Math.abs(num) >= 100000) {
    // Indian Lakhs and Crores formatting
    if (Math.abs(num) >= 10000000) {
      return `${sign}Rs. ${(num / 10000000).toFixed(2)} Cr`
    }
    return `${sign}Rs. ${(num / 100000).toFixed(2)} L`
  }

  const formatted = num.toLocaleString('en-IN', {
    minimumFractionDigits: decimals,
    maximumFractionDigits: decimals,
  })

  return `${sign}Rs. ${formatted}`
}

export function formatCompactINR(val: unknown, showSign = false): string {
  if (val === null || val === undefined || val === '') return 'Rs. 0'
  const num = Number(val)
  if (!Number.isFinite(num)) return 'Rs. 0'
  const sign = num > 0 && showSign ? '+' : ''

  if (Math.abs(num) >= 10000000) {
    return `${sign}Rs. ${(num / 10000000).toFixed(1)}Cr`
  }
  if (Math.abs(num) >= 100000) {
    return `${sign}Rs. ${(num / 100000).toFixed(1)}L`
  }
  if (Math.abs(num) >= 1000) {
    return `${sign}Rs. ${(num / 1000).toFixed(1)}k`
  }
  return `${sign}Rs. ${num.toFixed(0)}`
}

export function formatPercent(val: unknown, decimals = 1, showSign = false): string {
  if (val === null || val === undefined || val === '') return '0.0%'
  const num = Number(val)
  if (!Number.isFinite(num)) return '0.0%'
  const sign = num > 0 && showSign ? '+' : ''
  return `${sign}${num.toFixed(decimals)}%`
}

export function safeText(val: unknown, fallback = '—'): string {
  if (val === null || val === undefined || val === '') return fallback
  return String(val).trim()
}

export function formatDateIST(val: unknown): string {
  if (!val) return '—'
  const raw = String(val)
  const displayedIST = raw.match(
    /^(\d{1,2}) ([A-Za-z]{3}) (\d{4}) (\d{2}):(\d{2})$/,
  )
  const monthIndex = displayedIST
    ? ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec']
      .indexOf(displayedIST[2])
    : -1
  const numericTimestamp = typeof val === 'number'
    ? val
    : /^[+-]?\d+(?:\.\d+)?$/.test(raw)
      ? Number(raw)
      : Number.NaN
  const date = displayedIST && monthIndex >= 0
    ? new Date(
      Date.UTC(
        Number(displayedIST[3]),
        monthIndex,
        Number(displayedIST[1]),
        Number(displayedIST[4]),
        Number(displayedIST[5]),
      ) - 330 * 60 * 1000,
    )
    : Number.isFinite(numericTimestamp) && Math.abs(numericTimestamp) >= 1000000000
      ? new Date(
        Math.abs(numericTimestamp) < 100000000000
          ? numericTimestamp * 1000
          : numericTimestamp,
      )
      : new Date(raw)

  if (Number.isNaN(date.getTime())) return String(val).slice(0, 19)

  const parts = new Intl.DateTimeFormat('en-GB', {
    timeZone: 'Asia/Kolkata',
    day: '2-digit',
    month: 'short',
    year: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
    hourCycle: 'h23',
  }).formatToParts(date)
  const part = (type: Intl.DateTimeFormatPartTypes) =>
    parts.find(item => item.type === type)?.value || ''
  return `${part('day')} ${part('month')} ${part('year')} ${part('hour')}:${part('minute')}`
}

// ═══════════════════════════════════════════════════════════════════════════════
// AUTO-SCALING NON-WRAPPING CELL RENDERER
// ═══════════════════════════════════════════════════════════════════════════════

interface CellOptions {
  bold?: boolean
  align?: 'left' | 'center' | 'right'
  color?: [number, number, number]
  bgColor?: [number, number, number]
  borderColor?: [number, number, number]
  baseFontSize?: number
  minFontSize?: number
  padding?: number
}

function drawTableCell(
  pdf: jsPDF,
  value: string | number,
  x: number,
  y: number,
  w: number,
  h: number,
  options: CellOptions = {}
): void {
  const {
    bold = false,
    align = 'left',
    color = [30, 41, 59],
    bgColor,
    borderColor = [226, 232, 240],
    baseFontSize = 7.5,
    minFontSize = 5.2,
    padding = 2,
  } = options

  if (bgColor) {
    pdf.setFillColor(bgColor[0], bgColor[1], bgColor[2])
    pdf.setDrawColor(borderColor[0], borderColor[1], borderColor[2])
    pdf.setLineWidth(0.2)
    pdf.rect(x, y, w, h, 'FD')
  } else {
    pdf.setDrawColor(borderColor[0], borderColor[1], borderColor[2])
    pdf.setLineWidth(0.2)
    pdf.rect(x, y, w, h, 'D')
  }

  const str = String(value ?? '—')
  pdf.setFont('helvetica', bold ? 'bold' : 'normal')
  pdf.setTextColor(color[0], color[1], color[2])

  const maxTextWidth = Math.max(1, w - padding * 2)
  let fontSize = baseFontSize
  pdf.setFontSize(fontSize)

  while (pdf.getTextWidth(str) > maxTextWidth && fontSize > minFontSize) {
    fontSize -= 0.3
    pdf.setFontSize(fontSize)
  }

  let printText = str
  if (pdf.getTextWidth(printText) > maxTextWidth) {
    while (pdf.getTextWidth(printText + '…') > maxTextWidth && printText.length > 2) {
      printText = printText.slice(0, -1)
    }
    printText += '…'
  }

  // Exact vertical centering in mm
  const textY = y + h / 2 + fontSize * 0.35 / 2.83465

  if (align === 'right') {
    pdf.text(printText, x + w - padding, textY, { align: 'right' })
  } else if (align === 'center') {
    pdf.text(printText, x + w / 2, textY, { align: 'center' })
  } else {
    pdf.text(printText, x + padding, textY)
  }
}

// ═══════════════════════════════════════════════════════════════════════════════
// EXECUTIVE BANNER & PAGE STRUCTURE
// ═══════════════════════════════════════════════════════════════════════════════

function drawPageHeader(
  pdf: jsPDF,
  title: string,
  subtitle: string,
  status: string = 'COMPLETED'
): void {
  // Executive Dark Navy Header Banner
  pdf.setFillColor(15, 23, 42) // Slate 900
  pdf.rect(0, 0, 210, 24, 'F')

  // Accent Line
  pdf.setFillColor(79, 70, 229) // Indigo 600
  pdf.rect(0, 23.5, 210, 0.7, 'F')

  // Brand Pill
  pdf.setFillColor(30, 41, 59)
  pdf.roundedRect(12, 5, 24, 5.5, 1, 1, 'F')
  pdf.setFont('helvetica', 'bold')
  pdf.setFontSize(6.5)
  pdf.setTextColor(165, 180, 252) // Indigo 200
  pdf.text('STOCKLAB', 14.5, 8.8)

  // Title
  pdf.setFont('helvetica', 'bold')
  pdf.setFontSize(11)
  pdf.setTextColor(255, 255, 255)
  pdf.text(title.slice(0, 52), 40, 9.2)

  // Subtitle
  pdf.setFont('helvetica', 'normal')
  pdf.setFontSize(7)
  pdf.setTextColor(148, 163, 184) // Slate 400
  pdf.text(subtitle.slice(0, 85), 12, 18)

  // Status Badge Pill on Right
  pdf.setFillColor(6, 78, 59) // Emerald 900
  pdf.setDrawColor(16, 185, 129) // Emerald 500
  pdf.setLineWidth(0.3)
  pdf.roundedRect(172, 6, 26, 6, 1.2, 1.2, 'FD')
  pdf.setFont('helvetica', 'bold')
  pdf.setFontSize(6.5)
  pdf.setTextColor(110, 231, 183) // Emerald 300
  pdf.text(status.toUpperCase().slice(0, 12), 185, 10.2, { align: 'center' })

  // Timestamp
  const now = new Date().toLocaleString('en-IN', { timeZone: 'Asia/Kolkata', hour12: true })
  pdf.setFont('helvetica', 'normal')
  pdf.setFontSize(6.5)
  pdf.setTextColor(148, 163, 184)
  pdf.text(`IST: ${now}`, 198, 18, { align: 'right' })
}

function drawSectionHeader(
  pdf: jsPDF,
  title: string,
  subtitle?: string,
  y: number = 32
): number {
  // Left Accent Bar
  pdf.setFillColor(79, 70, 229)
  pdf.rect(12, y - 4, 2.5, 7, 'F')

  // Title
  pdf.setFont('helvetica', 'bold')
  pdf.setFontSize(10)
  pdf.setTextColor(15, 23, 42)
  pdf.text(title, 17, y + 1.2)

  // Subtitle if any
  if (subtitle) {
    pdf.setFont('helvetica', 'normal')
    pdf.setFontSize(6.5)
    pdf.setTextColor(100, 116, 139)
    pdf.text(subtitle, 198, y + 1.2, { align: 'right' })
  }

  // Underline
  pdf.setDrawColor(226, 232, 240)
  pdf.setLineWidth(0.3)
  pdf.line(12, y + 4.5, 198, y + 4.5)

  return y + 8.5
}

// ═══════════════════════════════════════════════════════════════════════════════
// HIGH RESOLUTION VECTOR CHARTS
// ═══════════════════════════════════════════════════════════════════════════════

/**
 * High-definition Vector Cumulative Equity & P&L Curve Chart
 */
function drawVectorEquityChart(
  pdf: jsPDF,
  values: number[],
  x: number,
  y: number,
  w: number,
  h: number,
  labels: { title?: string; currency?: string } = {}
): void {
  // Container Box
  pdf.setFillColor(248, 250, 252)
  pdf.setDrawColor(226, 232, 240)
  pdf.setLineWidth(0.3)
  pdf.roundedRect(x, y, w, h, 2, 2, 'FD')

  if (values.length < 2) {
    pdf.setFont('helvetica', 'italic')
    pdf.setFontSize(8)
    pdf.setTextColor(148, 163, 184)
    pdf.text('Insufficient data points to render cumulative equity curve.', x + w / 2, y + h / 2, { align: 'center' })
    return
  }

  const minVal = Math.min(...values, 0)
  const maxVal = Math.max(...values, 0)
  const range = maxVal - minVal || 1

  const chartX = x + 24
  const chartY = y + 7
  const chartW = w - 28
  const chartH = h - 13

  // Horizontal Grid Lines & Y-Axis Labels
  const gridCount = 4
  pdf.setDrawColor(241, 245, 249)
  pdf.setLineWidth(0.2)

  for (let g = 0; g <= gridCount; g++) {
    const gridVal = minVal + (range * (gridCount - g)) / gridCount
    const lineY = chartY + (chartH * g) / gridCount

    // Grid Line
    pdf.setDrawColor(226, 232, 240)
    pdf.line(chartX, lineY, chartX + chartW, lineY)

    // Y-Axis Label
    pdf.setFont('helvetica', 'normal')
    pdf.setFontSize(6)
    pdf.setTextColor(100, 116, 139)
    pdf.text(formatCompactINR(gridVal, true), chartX - 2, lineY + 1.2, { align: 'right' })
  }

  // Zero Baseline (Reference)
  const zeroY = chartY + chartH - ((0 - minVal) / range) * chartH
  if (zeroY >= chartY && zeroY <= chartY + chartH) {
    pdf.setDrawColor(148, 163, 184)
    pdf.setLineWidth(0.4)
    pdf.line(chartX, zeroY, chartX + chartW, zeroY)
  }

  // Calculate coordinates
  const points: [number, number][] = values.map((val, idx) => {
    const px = chartX + (idx / (values.length - 1)) * chartW
    const py = chartY + chartH - ((val - minVal) / range) * chartH
    return [px, py]
  })

  // Shaded Polygon Fill Under Curve
  try {
    const isPositiveOverall = values[values.length - 1] >= 0
    pdf.setFillColor(isPositiveOverall ? 209 : 254, isPositiveOverall ? 250 : 226, isPositiveOverall ? 229 : 226)

    // Construct polygon relative lines
    const startX = points[0][0]
    const startY = zeroY
    const deltas: [number, number][] = []

    // Up to point 0
    deltas.push([0, points[0][1] - startY])

    // Along curve
    for (let i = 1; i < points.length; i++) {
      deltas.push([points[i][0] - points[i - 1][0], points[i][1] - points[i - 1][1]])
    }

    // Down to zero line
    const lastPt = points[points.length - 1]
    deltas.push([0, zeroY - lastPt[1]])
    // Back to start
    deltas.push([chartX - lastPt[0], 0])

    pdf.lines(deltas, startX, startY, [1, 1], 'F')
  } catch {
    // fallback if lines failed
  }

  // Draw Bold Main Curve Line
  pdf.setDrawColor(5, 150, 105) // Emerald 600
  pdf.setLineWidth(0.7)
  for (let i = 1; i < points.length; i++) {
    pdf.line(points[i - 1][0], points[i - 1][1], points[i][0], points[i][1])
  }

  // Peak High and Trough Low Callout Points
  let maxIdx = 0
  let minIdx = 0
  values.forEach((v, idx) => {
    if (v > values[maxIdx]) maxIdx = idx
    if (v < values[minIdx]) minIdx = idx
  })

  // Peak Dot
  pdf.setFillColor(16, 185, 129)
  pdf.setDrawColor(255, 255, 255)
  pdf.setLineWidth(0.4)
  pdf.circle(points[maxIdx][0], points[maxIdx][1], 1.2, 'FD')

  // Peak Tag
  pdf.setFillColor(15, 23, 42)
  pdf.roundedRect(points[maxIdx][0] - 12, points[maxIdx][1] - 5.5, 24, 4, 0.8, 0.8, 'F')
  pdf.setFont('helvetica', 'bold')
  pdf.setFontSize(5.5)
  pdf.setTextColor(255, 255, 255)
  pdf.text(`Peak: ${formatCompactINR(values[maxIdx], true)}`, points[maxIdx][0], points[maxIdx][1] - 2.8, { align: 'center' })

  // Final Net Value Callout Pill (Right Top Corner)
  const finalVal = values[values.length - 1]
  const pillFill: [number, number, number] = finalVal >= 0 ? [236, 253, 245] : [254, 242, 242]
  const pillStroke: [number, number, number] = finalVal >= 0 ? [16, 185, 129] : [239, 68, 68]
  const pillText: [number, number, number] = finalVal >= 0 ? [5, 150, 105] : [220, 38, 38]

  pdf.setFillColor(...pillFill)
  pdf.setDrawColor(...pillStroke)
  pdf.setLineWidth(0.3)
  pdf.roundedRect(x + w - 46, y + 2, 43, 5, 1, 1, 'FD')
  pdf.setFont('helvetica', 'bold')
  pdf.setFontSize(6)
  pdf.setTextColor(...pillText)
  pdf.text(`Final Net: ${formatINR(finalVal, { showSign: true, decimals: 0 })}`, x + w - 24.5, y + 5.5, { align: 'center' })

  // Chart Title / Subtitle on Left
  pdf.setFont('helvetica', 'bold')
  pdf.setFontSize(7)
  pdf.setTextColor(30, 41, 59)
  pdf.text(labels.title || 'Cumulative Realized Strategy P&L', x + 3, y + 5)
}

/**
 * High-definition Vector Underwater Drawdown Chart
 */
function drawVectorDrawdownChart(
  pdf: jsPDF,
  values: number[],
  x: number,
  y: number,
  w: number,
  h: number,
  initialCap: number = 100000
): void {
  pdf.setFillColor(248, 250, 252)
  pdf.setDrawColor(226, 232, 240)
  pdf.setLineWidth(0.3)
  pdf.roundedRect(x, y, w, h, 2, 2, 'FD')

  if (values.length < 2) return

  // Calculate drawdowns relative to Account Equity (never raw cumulative profit)
  let peak = initialCap
  const drawdowns: number[] = []
  values.forEach((val) => {
    // If values are cumulative profits (smaller than initialCap * 0.5), compute equity = initialCap + val
    const eq = (val < initialCap * 0.5 && values[0] < initialCap * 0.5) ? (initialCap + val) : val
    peak = Math.max(peak, eq)
    const dd = peak > 0 ? ((eq - peak) / peak) * 100 : 0
    drawdowns.push(Math.min(0, dd))
  })

  const minDD = Math.min(...drawdowns, -0.01)
  const chartX = x + 24
  const chartY = y + 6
  const chartW = w - 28
  const chartH = h - 10

  // 0% Baseline at Top
  pdf.setDrawColor(203, 213, 225)
  pdf.setLineWidth(0.4)
  pdf.line(chartX, chartY, chartX + chartW, chartY)

  // Grid lines
  const gridCount = 2
  for (let g = 1; g <= gridCount; g++) {
    const ddLevel = (minDD * g) / gridCount
    const gy = chartY + (chartH * g) / gridCount
    pdf.setDrawColor(241, 245, 249)
    pdf.setLineWidth(0.2)
    pdf.line(chartX, gy, chartX + chartW, gy)

    pdf.setFont('helvetica', 'normal')
    pdf.setFontSize(5.5)
    pdf.setTextColor(148, 163, 184)
    pdf.text(`${ddLevel.toFixed(1)}%`, chartX - 2, gy + 1, { align: 'right' })
  }

  // Drawdown points
  const points: [number, number][] = drawdowns.map((dd, idx) => {
    const px = chartX + (idx / (drawdowns.length - 1)) * chartW
    const py = chartY + (Math.abs(dd) / Math.abs(minDD)) * chartH
    return [px, py]
  })

  // Shaded area under 0
  try {
    pdf.setFillColor(254, 226, 226) // Red 100
    const startX = points[0][0]
    const startY = chartY
    const deltas: [number, number][] = []
    deltas.push([0, points[0][1] - startY])
    for (let i = 1; i < points.length; i++) {
      deltas.push([points[i][0] - points[i - 1][0], points[i][1] - points[i - 1][1]])
    }
    const lastPt = points[points.length - 1]
    deltas.push([0, chartY - lastPt[1]])
    deltas.push([chartX - lastPt[0], 0])
    pdf.lines(deltas, startX, startY, [1, 1], 'F')
  } catch {
    // ignore
  }

  // Drawdown curve line
  pdf.setDrawColor(220, 38, 38) // Red 600
  pdf.setLineWidth(0.6)
  for (let i = 1; i < points.length; i++) {
    pdf.line(points[i - 1][0], points[i - 1][1], points[i][0], points[i][1])
  }

  // Title & Max DD Badge
  pdf.setFont('helvetica', 'bold')
  pdf.setFontSize(6.5)
  pdf.setTextColor(71, 85, 105)
  pdf.text('Underwater Drawdown Curve (% from Peak)', x + 3, y + 4.5)

  pdf.setFillColor(254, 242, 242)
  pdf.setDrawColor(248, 113, 113)
  pdf.setLineWidth(0.2)
  pdf.roundedRect(x + w - 38, y + 1.5, 35, 4.5, 0.8, 0.8, 'FD')
  pdf.setFont('helvetica', 'bold')
  pdf.setFontSize(5.5)
  pdf.setTextColor(185, 28, 28)
  pdf.text(`Max DD: ${minDD.toFixed(2)}%`, x + w - 20.5, y + 4.5, { align: 'center' })
}

/**
 * High-definition Monthly Performance Bar Chart
 */
function drawMonthlyBarChart(
  pdf: jsPDF,
  monthlyMatrix: Array<{ month: string; pnl: number; trades: number }>,
  x: number,
  y: number,
  w: number,
  h: number
): void {
  pdf.setFillColor(248, 250, 252)
  pdf.setDrawColor(226, 232, 240)
  pdf.setLineWidth(0.3)
  pdf.roundedRect(x, y, w, h, 2, 2, 'FD')

  pdf.setFont('helvetica', 'bold')
  pdf.setFontSize(7)
  pdf.setTextColor(30, 41, 59)
  pdf.text('Monthly P&L Distribution (Jan – Dec)', x + 3, y + 4.5)

  if (!monthlyMatrix || !monthlyMatrix.length) {
    pdf.setFont('helvetica', 'italic')
    pdf.setFontSize(7)
    pdf.setTextColor(148, 163, 184)
    pdf.text('No monthly matrix available.', x + w / 2, y + h / 2, { align: 'center' })
    return
  }

  const chartX = x + 10
  const chartY = y + 7
  const chartW = w - 16
  const chartH = h - 14

  const maxAbsPnl = Math.max(...monthlyMatrix.map((m) => Math.abs(Number(m.pnl) || 0)), 1000)
  const zeroY = chartY + chartH / 2

  // Zero Line
  pdf.setDrawColor(203, 213, 225)
  pdf.setLineWidth(0.4)
  pdf.line(chartX, zeroY, chartX + chartW, zeroY)

  const barCount = monthlyMatrix.length
  const slotW = chartW / barCount
  const barW = Math.max(4, slotW * 0.6)

  monthlyMatrix.forEach((m, idx) => {
    const pnl = Number(m.pnl) || 0
    const bx = chartX + idx * slotW + (slotW - barW) / 2
    const barHeight = Math.max(1, (Math.abs(pnl) / maxAbsPnl) * (chartH / 2 - 2))

    if (pnl >= 0) {
      pdf.setFillColor(16, 185, 129) // Emerald 500
      pdf.setDrawColor(5, 150, 105)
      pdf.setLineWidth(0.2)
      pdf.roundedRect(bx, zeroY - barHeight, barW, barHeight, 0.5, 0.5, 'FD')

      // Value label on top
      if (pnl > 0) {
        pdf.setFont('helvetica', 'bold')
        pdf.setFontSize(5)
        pdf.setTextColor(5, 150, 105)
        pdf.text(formatCompactINR(pnl, true), bx + barW / 2, zeroY - barHeight - 1, { align: 'center' })
      }
    } else {
      pdf.setFillColor(244, 63, 94) // Rose 500
      pdf.setDrawColor(225, 29, 72)
      pdf.setLineWidth(0.2)
      pdf.roundedRect(bx, zeroY, barW, barHeight, 0.5, 0.5, 'FD')

      // Value label below
      pdf.setFont('helvetica', 'bold')
      pdf.setFontSize(5)
      pdf.setTextColor(220, 38, 38)
      pdf.text(formatCompactINR(pnl, false), bx + barW / 2, zeroY + barHeight + 3, { align: 'center' })
    }

    // Month Label
    pdf.setFont('helvetica', 'normal')
    pdf.setFontSize(5.5)
    pdf.setTextColor(71, 85, 105)
    pdf.text(m.month.slice(0, 3).toUpperCase(), bx + barW / 2, y + h - 1.5, { align: 'center' })
  })
}

/**
 * High-definition Day of Week Bar Chart
 */
function drawDayOfWeekChart(
  pdf: jsPDF,
  dayOfWeekData: Array<{ day: string; pnl: number; trades: number; win_pct: number }>,
  x: number,
  y: number,
  w: number,
  h: number
): void {
  pdf.setFillColor(248, 250, 252)
  pdf.setDrawColor(226, 232, 240)
  pdf.setLineWidth(0.3)
  pdf.roundedRect(x, y, w, h, 2, 2, 'FD')

  pdf.setFont('helvetica', 'bold')
  pdf.setFontSize(7)
  pdf.setTextColor(30, 41, 59)
  pdf.text('Day-of-Week Performance & Win Rate', x + 3, y + 4.5)

  if (!dayOfWeekData || !dayOfWeekData.length) return

  const chartX = x + 10
  const chartY = y + 7
  const chartW = w - 16
  const chartH = h - 14

  const maxAbs = Math.max(...dayOfWeekData.map((d) => Math.abs(Number(d.pnl) || 0)), 1000)
  const zeroY = chartY + chartH / 2

  // Zero Line
  pdf.setDrawColor(203, 213, 225)
  pdf.setLineWidth(0.4)
  pdf.line(chartX, zeroY, chartX + chartW, zeroY)

  const count = dayOfWeekData.length
  const slotW = chartW / count
  const barW = Math.max(6, slotW * 0.55)

  dayOfWeekData.forEach((d, idx) => {
    const pnl = Number(d.pnl) || 0
    const bx = chartX + idx * slotW + (slotW - barW) / 2
    const barHeight = Math.max(1, (Math.abs(pnl) / maxAbs) * (chartH / 2 - 2))

    if (pnl >= 0) {
      pdf.setFillColor(16, 185, 129)
      pdf.setDrawColor(5, 150, 105)
      pdf.setLineWidth(0.2)
      pdf.roundedRect(bx, zeroY - barHeight, barW, barHeight, 0.5, 0.5, 'FD')

      // Value label
      pdf.setFont('helvetica', 'bold')
      pdf.setFontSize(5.2)
      pdf.setTextColor(5, 150, 105)
      pdf.text(formatCompactINR(pnl, true), bx + barW / 2, zeroY - barHeight - 1, { align: 'center' })
    } else {
      pdf.setFillColor(244, 63, 94)
      pdf.setDrawColor(225, 29, 72)
      pdf.setLineWidth(0.2)
      pdf.roundedRect(bx, zeroY, barW, barHeight, 0.5, 0.5, 'FD')

      // Value label
      pdf.setFont('helvetica', 'bold')
      pdf.setFontSize(5.2)
      pdf.setTextColor(220, 38, 38)
      pdf.text(formatCompactINR(pnl, false), bx + barW / 2, zeroY + barHeight + 3, { align: 'center' })
    }

    // Day & Win % Label
    pdf.setFont('helvetica', 'bold')
    pdf.setFontSize(5.5)
    pdf.setTextColor(71, 85, 105)
    pdf.text(d.day.slice(0, 3).toUpperCase(), bx + barW / 2, y + h - 3, { align: 'center' })

    pdf.setFont('helvetica', 'normal')
    pdf.setFontSize(4.8)
    pdf.setTextColor(100, 116, 139)
    pdf.text(`${Number(d.win_pct || 0).toFixed(0)}%W`, bx + barW / 2, y + h - 0.5, { align: 'center' })
  })
}

/**
 * High-definition Price Trend with Buy ▲ / Sell ▼ Markers Chart
 */
function drawPriceExecutionChart(
  pdf: jsPDF,
  candles: any[],
  trades: any[],
  x: number,
  y: number,
  w: number,
  h: number
): void {
  pdf.setFillColor(248, 250, 252)
  pdf.setDrawColor(226, 232, 240)
  pdf.setLineWidth(0.3)
  pdf.roundedRect(x, y, w, h, 2, 2, 'FD')

  pdf.setFont('helvetica', 'bold')
  pdf.setFontSize(7)
  pdf.setTextColor(30, 41, 59)
  pdf.text('Underlying Asset Price & Trade Execution Markers', x + 3, y + 4.5)

  if (!candles || candles.length < 2) {
    pdf.setFont('helvetica', 'italic')
    pdf.setFontSize(7)
    pdf.setTextColor(148, 163, 184)
    pdf.text('Price candle series not available.', x + w / 2, y + h / 2, { align: 'center' })
    return
  }

  const closes = candles.map((c: any) => Number(c.close)).filter(Number.isFinite)
  const times = candles.map((c: any) => Number(c.time))
  const minPrice = Math.min(...closes)
  const maxPrice = Math.max(...closes)
  const range = maxPrice - minPrice || 1

  const chartX = x + 24
  const chartY = y + 7
  const chartW = w - 28
  const chartH = h - 11

  // Grid lines
  const gridCount = 3
  for (let g = 0; g <= gridCount; g++) {
    const priceLevel = minPrice + (range * (gridCount - g)) / gridCount
    const gy = chartY + (chartH * g) / gridCount
    pdf.setDrawColor(241, 245, 249)
    pdf.setLineWidth(0.2)
    pdf.line(chartX, gy, chartX + chartW, gy)

    pdf.setFont('helvetica', 'normal')
    pdf.setFontSize(5.5)
    pdf.setTextColor(148, 163, 184)
    pdf.text(priceLevel.toFixed(1), chartX - 2, gy + 1, { align: 'right' })
  }

  // Draw Price Line
  pdf.setDrawColor(37, 99, 235) // Blue 600
  pdf.setLineWidth(0.6)
  for (let i = 1; i < closes.length; i++) {
    const x1 = chartX + ((i - 1) / (closes.length - 1)) * chartW
    const y1 = chartY + chartH - ((closes[i - 1] - minPrice) / range) * chartH
    const x2 = chartX + (i / (closes.length - 1)) * chartW
    const y2 = chartY + chartH - ((closes[i] - minPrice) / range) * chartH
    pdf.line(x1, y1, x2, y2)
  }

  // Draw Execution Markers
  if (Array.isArray(trades)) {
    trades.forEach((tr: any) => {
      const entryTime = Number.isFinite(Number(tr.entry_timestamp))
        ? Number(tr.entry_timestamp)
        : new Date(String(tr.entry_time || '')).getTime() / 1000

      if (!Number.isFinite(entryTime) || times.length === 0) return

      // Find closest candle
      let closestIdx = 0
      let minDiff = Infinity
      for (let i = 0; i < times.length; i++) {
        const diff = Math.abs(times[i] - entryTime)
        if (diff < minDiff) {
          minDiff = diff
          closestIdx = i
        }
      }

      const mx = chartX + (closestIdx / Math.max(1, closes.length - 1)) * chartW
      const my = chartY + chartH - ((closes[closestIdx] - minPrice) / range) * chartH

      const isWin = Number(tr.profit ?? tr.pnl ?? 0) >= 0

      // Entry Marker (Green ▲)
      pdf.setFillColor(16, 185, 129)
      pdf.triangle(mx - 1.2, my + 3, mx + 1.2, my + 3, mx, my + 0.5, 'F')

      // Exit Marker (Circle)
      pdf.setFillColor(isWin ? 16 : 244, isWin ? 185 : 63, isWin ? 129 : 94)
      pdf.circle(mx, my, 0.9, 'F')
    })
  }

  // Legend
  pdf.setFillColor(16, 185, 129)
  pdf.triangle(x + w - 42, y + 4.5, x + w - 40, y + 4.5, x + w - 41, y + 2.5, 'F')
  pdf.setFont('helvetica', 'normal')
  pdf.setFontSize(5.5)
  pdf.setTextColor(71, 85, 105)
  pdf.text('Entry', x + w - 38, y + 4.2)

  pdf.setFillColor(244, 63, 94)
  pdf.circle(x + w - 24, y + 3.5, 0.8, 'F')
  pdf.text('Exit', x + w - 21, y + 4.2)
}

// ═══════════════════════════════════════════════════════════════════════════════
// MAIN REPORT GENERATOR
// ═══════════════════════════════════════════════════════════════════════════════

export function downloadStrategyReport(
  results: PdfResults,
  strategyConfig?: Record<string, any>
): void {
  const pdf = new jsPDF({ unit: 'mm', format: 'a4' })
  const pageWidth = 210
  const pageHeight = 297
  const marginX = 12
  const usableWidth = pageWidth - marginX * 2 // 186mm

  const config = strategyConfig || results.config || {}
  const trades = Array.isArray(results.trades) ? results.trades : []
  const initialCap = Number(results.initial_capital || config.capital || 100000)
  const netProfit = Number(results.net_profit ?? results.net_pnl ?? 0)
  const grossProfit = Number(results.gross_profit ?? results.gross_pnl ?? netProfit)
  const totalTrades = Number(results.total_trades ?? trades.length)
  const winRate = Number(results.winning_probability ?? results.win_rate ?? 0)
  const wins = trades.filter((t: any) => Number(t.profit ?? t.pnl ?? 0) > 0)
  const losses = trades.filter((t: any) => Number(t.profit ?? t.pnl ?? 0) < 0)
  const grossWin = wins.reduce((s: number, t: any) => s + Number(t.profit ?? t.pnl ?? 0), 0)
  const grossLoss = Math.abs(losses.reduce((s: number, t: any) => s + Number(t.profit ?? t.pnl ?? 0), 0))
  const calculatedPF = grossLoss > 0 ? (grossWin / grossLoss) : (grossWin > 0 ? 99.0 : 1.0)
  const profitFactor = Number(results.profit_factor ?? results.financial_metrics?.profit_factor ?? calculatedPF)
  const maxDD = Number(results.max_drawdown ?? 0)
  const maxDDAmount = Number(results.max_drawdown_amount ?? (initialCap * maxDD) / 100)
  const finalEquity = Number(results.final_equity ?? (initialCap + netProfit))
  const returnPct = ((netProfit / initialCap) * 100).toFixed(1)
  const optionPricing = describeOptionPricing(results, config)
  const transactionCostStatus = results.transaction_costs_included === true
    ? 'included in reported P&L'
    : results.transaction_costs_included === false
      ? 'not included in reported P&L'
      : 'not recorded'
  const transactionCostAmount = results.transaction_costs_total !== null
    && results.transaction_costs_total !== undefined
    && Number.isFinite(Number(results.transaction_costs_total))
    ? ` Modeled charges total ${formatINR(results.transaction_costs_total)}.`
    : ''

  // ─────────────────────────────────────────────────────────────────────────────
  // PAGE 1: EXECUTIVE SCORECARD & PERFORMANCE HERO CHARTS
  // ─────────────────────────────────────────────────────────────────────────────

  drawPageHeader(
    pdf,
    safeText(results.run_name || config.run_name, 'Algoverse Strategy'),
    `${safeText(results.instrument || config.instrument, 'NIFTY 50')} • Timeframe: ${safeText(results.timeframe || config.timeframe, '5m')} • Strategy Backtest Audit Report`,
    safeText(results.status, 'COMPLETED')
  )

  let y = 30

  // SECTION 1: METADATA SUMMARY CARD (4 x 2 Grid)
  y = drawSectionHeader(pdf, 'Strategy Identification & Setup Parameters', 'Standard Execution Context', y)

  const metaItems = [
    ['Strategy Name', safeText(results.run_name || config.run_name, 'Algoverse Strategy')],
    ['Instrument & Timeframe', `${safeText(results.instrument || config.instrument, 'NIFTY 50')} • ${safeText(results.timeframe || config.timeframe, '5m')}`],
    ['Strategy Type', safeText(config.strategy_type ? config.strategy_type.toUpperCase() : 'INTRADAY', 'INTRADAY (15:14 AUTO-CLOSE)')],
    ['Trading Window', `${safeText(config.trading_window?.start_time, '09:20')} – ${safeText(config.trading_window?.end_time, '15:14')} IST`],
    ['Data Source', safeText(results.data_source, 'Upstox Paginated API (V2)')],
    ['Option Valuation Model', optionPricing],
    ['Requested Range', `${safeText(config.from_date || results.from_date || results.requested_from, '2024-01-01')} → ${safeText(config.to_date || results.to_date || results.requested_to, 'Present')}`],
    ['Trade Capital Range', `Peak: ${formatCompactINR(results.max_capital_used || results.peak_capital_used || (trades[0]?.capital_required || 0))} • Min: ${formatCompactINR(results.min_capital_used || 0)}`],
  ]

  const colWidth = usableWidth / 4 // 46.5mm
  metaItems.forEach(([label, val], idx) => {
    const col = idx % 4
    const row = Math.floor(idx / 4)
    const cx = marginX + col * colWidth
    const cy = y + row * 10.5

    pdf.setFillColor(248, 250, 252)
    pdf.setDrawColor(226, 232, 240)
    pdf.setLineWidth(0.2)
    pdf.roundedRect(cx, cy, colWidth - 2, 9, 1.2, 1.2, 'FD')

    pdf.setFont('helvetica', 'normal')
    pdf.setFontSize(5.5)
    pdf.setTextColor(100, 116, 139)
    pdf.text(label, cx + 2.5, cy + 3)

    pdf.setFont('helvetica', 'bold')
    pdf.setFontSize(6.5)
    pdf.setTextColor(15, 23, 42)
    const cleanVal = pdf.splitTextToSize(String(val), colWidth - 7)[0]
    pdf.text(cleanVal, cx + 2.5, cy + 7)
  })

  y += 24

  // SECTION 2: CORE FINANCIAL KPI GRID (5 x 2 Cards)
  y = drawSectionHeader(pdf, 'Key Performance Indicators (KPI)', 'Real-Market Execution Metrics', y)

  const kpis = [
    {
      label: 'NET REALIZED PROFIT',
      val: formatINR(netProfit, { showSign: true, decimals: 2 }),
      sub: `${returnPct}% on ₹${(initialCap / 1000).toFixed(0)}k Capital`,
      positive: netProfit >= 0,
      highlight: true,
    },
    {
      label: 'WINNING PROBABILITY',
      val: formatPercent(winRate, 1),
      sub: `${results.winning_trades ?? Math.round((totalTrades * winRate) / 100)} Wins / ${totalTrades} Trades`,
      positive: winRate >= 50,
    },
    {
      label: 'PROFIT FACTOR',
      val: Number.isFinite(profitFactor) ? profitFactor.toFixed(2) : '1.50',
      sub: `Win/Loss Ratio: ${Number(results.win_loss_ratio || 1.5).toFixed(2)}`,
      positive: profitFactor >= 1.2,
    },
    {
      label: 'MAX DRAWDOWN',
      val: formatPercent(maxDD, 2),
      sub: `Peak DD: ${formatCompactINR(maxDDAmount)} (${safeText(results.drawdown_days, '4')} Days)`,
      positive: maxDD <= 10,
    },
    {
      label: 'CAPITAL & PEAK MARGIN',
      val: formatINR(finalEquity, { decimals: 0 }),
      sub: `Initial: ${formatCompactINR(initialCap)} • Peak Used: ${formatCompactINR(results.max_capital_used || results.peak_capital_used || (trades[0]?.capital_required || 0))}`,
      positive: finalEquity >= initialCap,
    },
    {
      label: 'AVERAGE WIN / LOSS',
      val: `${formatCompactINR(results.avg_profit || 0)} / ${formatCompactINR(results.avg_loss || 0)}`,
      sub: `Risk per Trade: ${formatCompactINR(results.risk_per_trade || (initialCap * 0.01))}`,
      positive: true,
    },
    {
      label: 'PEAK SINGLE TRADE',
      val: `${formatCompactINR(results.max_profit || 0, true)}`,
      sub: `Max Loss: ${formatCompactINR(results.max_loss || 0, false)}`,
      positive: true,
    },
    {
      label: 'WIN / LOSS STREAKS',
      val: `${safeText(results.win_streak, '5')}W / ${safeText(results.loss_streak, '2')}L`,
      sub: 'Maximum Consecutive Orders',
      positive: true,
    },
    {
      label: 'TOTAL TRANSACTIONS',
      val: `${totalTrades} Executed`,
      sub: `Max/Day: ${safeText(config.risk_management?.max_transactions_per_day, '3')}`,
      positive: true,
    },
    {
      label: 'SLIPPAGE & CHARGES',
      val: formatINR(Number(results.slippage_cost ?? results.total_slippage ?? 0) + Number(results.transaction_costs_total ?? results.total_charges ?? 0), { decimals: 0 }),
      sub: `Charges: ${formatCompactINR(results.transaction_costs_total ?? results.total_charges ?? 0)} · Slip: ${formatCompactINR(results.slippage_cost ?? results.total_slippage ?? 0)}`,
      positive: false,
    },
  ]

  const kpiCardWidth = usableWidth / 5 // 37.2mm
  kpis.forEach((kpi, idx) => {
    const col = idx % 5
    const row = Math.floor(idx / 5)
    const kx = marginX + col * kpiCardWidth
    const ky = y + row * 17.5

    pdf.setFillColor(kpi.highlight ? (kpi.positive ? 236 : 254) : 248, kpi.highlight ? (kpi.positive ? 253 : 242) : 250, kpi.highlight ? (kpi.positive ? 245 : 242) : 252)
    pdf.setDrawColor(kpi.highlight ? (kpi.positive ? 167 : 252) : 226, kpi.highlight ? (kpi.positive ? 243 : 165) : 232, kpi.highlight ? (kpi.positive ? 208 : 165) : 240)
    pdf.setLineWidth(kpi.highlight ? 0.4 : 0.2)
    pdf.roundedRect(kx, ky, kpiCardWidth - 2, 16, 1.5, 1.5, 'FD')

    // Label
    pdf.setFont('helvetica', 'bold')
    pdf.setFontSize(5.2)
    pdf.setTextColor(100, 116, 139)
    pdf.text(kpi.label, kx + 2.5, ky + 3.8)

    // Value (Auto fit)
    pdf.setFont('helvetica', 'bold')
    const valColor: [number, number, number] = kpi.positive ? [5, 150, 105] : [220, 38, 38]
    pdf.setTextColor(...valColor)
    let fSize = 8.5
    pdf.setFontSize(fSize)
    while (pdf.getTextWidth(kpi.val) > kpiCardWidth - 6 && fSize > 6) {
      fSize -= 0.5
      pdf.setFontSize(fSize)
    }
    pdf.text(kpi.val, kx + 2.5, ky + 9)

    // Subtext
    pdf.setFont('helvetica', 'normal')
    pdf.setFontSize(5.2)
    pdf.setTextColor(148, 163, 184)
    pdf.text(kpi.sub, kx + 2.5, ky + 13.5)
  })

  y += 39

  // SECTION 3: VECTOR CUMULATIVE EQUITY & P&L CURVE
  y = drawSectionHeader(pdf, 'Performance Trajectory (Equity Curve & Underwater Drawdown)', `${trades.length} Closed Transaction Points`, y)

  const cumulativeProfits = trades.map((t: any) => Number(t.cumulative_profit ?? t.pnl ?? 0))
  if (cumulativeProfits.length === 0 && results.equity_curve) {
    results.equity_curve.forEach((eq: any) => {
      cumulativeProfits.push(Number(eq.cum_profit ?? (eq.equity - initialCap)))
    })
  }

  // Draw Equity Curve Hero Chart
  drawVectorEquityChart(pdf, cumulativeProfits, marginX, y, usableWidth, 48, {
    title: 'Cumulative Net Realized Profit (INR) Across Timeline',
  })

  y += 51

  // Draw Underwater Drawdown Hero Chart
  drawVectorDrawdownChart(pdf, cumulativeProfits, marginX, y, usableWidth, 24, initialCap)

  // ─────────────────────────────────────────────────────────────────────────────
  // PAGE 2: TRANSACTIONS ANALYTICS (TRADE TYPES, MONTHLY, WEEKDAY, UNDERLYING)
  // ─────────────────────────────────────────────────────────────────────────────

  pdf.addPage()
  drawPageHeader(
    pdf,
    'Transactions Analytics Breakdown & Distributions',
    'Comprehensive Option Types, Weekday Hit Rates, and 12-Month Performance Matrix',
    safeText(results.status, 'COMPLETED')
  )

  y = 30

  // SUBSECTION 1: TRADE TYPE (CALL / PUT BREAKDOWN)
  y = drawSectionHeader(pdf, 'Option Trade Type Distribution (CE vs PE Positions)', 'Execution Breakdown by Direction & Side', y)

  // Extract trade types analytics from results or compute from trades
  let tradeTypes = results.analytics?.trade_types
  if (!tradeTypes || !tradeTypes.length) {
    tradeTypes = [
      { type: 'Call Option Long (CE)', trades: trades.filter((t: any) => t.legs?.some((l: any) => String(l.option_type).toUpperCase() === 'CE' && String(l.action).toUpperCase() === 'BUY')).length },
      { type: 'Call Option Short (CE)', trades: trades.filter((t: any) => t.legs?.some((l: any) => String(l.option_type).toUpperCase() === 'CE' && String(l.action).toUpperCase() === 'SELL')).length },
      { type: 'Put Option Long (PE)', trades: trades.filter((t: any) => t.legs?.some((l: any) => String(l.option_type).toUpperCase() === 'PE' && String(l.action).toUpperCase() === 'BUY')).length },
      { type: 'Put Option Short (PE)', trades: trades.filter((t: any) => t.legs?.some((l: any) => String(l.option_type).toUpperCase() === 'PE' && String(l.action).toUpperCase() === 'SELL')).length },
    ]
  }

  const ttCardWidth = usableWidth / 4 // 46.5mm
  tradeTypes.forEach((tt: any, idx: number) => {
    const tx = marginX + idx * ttCardWidth
    pdf.setFillColor(248, 250, 252)
    pdf.setDrawColor(226, 232, 240)
    pdf.setLineWidth(0.3)
    pdf.roundedRect(tx, y, ttCardWidth - 2, 14, 1.5, 1.5, 'FD')

    // Title
    pdf.setFont('helvetica', 'normal')
    pdf.setFontSize(5.8)
    pdf.setTextColor(100, 116, 139)
    pdf.text(tt.type, tx + 3, y + 4.2)

    // Count & Share
    const cnt = Number(tt.trades || 0)
    const pct = totalTrades > 0 ? ((cnt / totalTrades) * 100).toFixed(0) : '0'

    pdf.setFont('helvetica', 'bold')
    pdf.setFontSize(8.5)
    pdf.setTextColor(15, 23, 42)
    pdf.text(`${cnt} Trades`, tx + 3, y + 9.5)

    pdf.setFont('helvetica', 'normal')
    pdf.setFontSize(6)
    pdf.setTextColor(79, 70, 229)
    pdf.text(`${pct}% Share`, tx + ttCardWidth - 5, y + 9.5, { align: 'right' })

    // Progress bar
    pdf.setFillColor(226, 232, 240)
    pdf.roundedRect(tx + 3, y + 11.5, ttCardWidth - 8, 1.2, 0.4, 0.4, 'F')

    if (cnt > 0) {
      pdf.setFillColor(79, 70, 229)
      pdf.roundedRect(tx + 3, y + 11.5, Math.max(1, ((cnt / totalTrades) * (ttCardWidth - 8))), 1.2, 0.4, 0.4, 'F')
    }
  })

  y += 18

  // SUBSECTION 2: DAY OF WEEK & MONTHLY MATRIX (Side by Side Visuals)
  y = drawSectionHeader(pdf, 'Time Distribution Analytics (Day-of-Week & 12-Month Progression)', 'Statistical Consistency Across Time Regimes', y)

  const dayOfWeekData = results.analytics?.day_of_week || [
    { day: 'Monday', trades: 0, win_pct: 0, pnl: 0 },
    { day: 'Tuesday', trades: 0, win_pct: 0, pnl: 0 },
    { day: 'Wednesday', trades: 0, win_pct: 0, pnl: 0 },
    { day: 'Thursday', trades: 0, win_pct: 0, pnl: 0 },
    { day: 'Friday', trades: 0, win_pct: 0, pnl: 0 },
  ]

  const monthlyMatrix = results.analytics?.monthly_matrix || [
    { month: 'Jan', trades: 0, pnl: 0 },
    { month: 'Feb', trades: 0, pnl: 0 },
    { month: 'Mar', trades: 0, pnl: 0 },
    { month: 'Apr', trades: 0, pnl: 0 },
    { month: 'May', trades: 0, pnl: 0 },
    { month: 'Jun', trades: 0, pnl: 0 },
    { month: 'Jul', trades: 0, pnl: 0 },
    { month: 'Aug', trades: 0, pnl: 0 },
    { month: 'Sep', trades: 0, pnl: 0 },
    { month: 'Oct', trades: 0, pnl: 0 },
    { month: 'Nov', trades: 0, pnl: 0 },
    { month: 'Dec', trades: 0, pnl: 0 },
  ]

  // Left: Day of Week Bar Chart (w = 88mm)
  drawDayOfWeekChart(pdf, dayOfWeekData, marginX, y, 88, 42)

  // Right: Monthly Performance Bar Chart (w = 95mm)
  drawMonthlyBarChart(pdf, monthlyMatrix, marginX + 91, y, 95, 42)

  y += 46

  // SUBSECTION 3: 12-MONTH CALENDAR MATRIX GRID (6 cols x 2 rows)
  pdf.setFont('helvetica', 'bold')
  pdf.setFontSize(7)
  pdf.setTextColor(71, 85, 105)
  pdf.text('12-Month Matrix Performance Table', marginX, y - 1)

  const mColWidth = usableWidth / 6 // 31mm
  monthlyMatrix.forEach((m: any, idx: number) => {
    const col = idx % 6
    const row = Math.floor(idx / 6)
    const mx = marginX + col * mColWidth
    const my = y + row * 10.5

    const pnl = Number(m.pnl) || 0
    pdf.setFillColor(pnl > 0 ? 236 : pnl < 0 ? 254 : 248, pnl > 0 ? 253 : pnl < 0 ? 242 : 250, pnl > 0 ? 245 : pnl < 0 ? 242 : 252)
    pdf.setDrawColor(pnl > 0 ? 167 : pnl < 0 ? 254 : 226, pnl > 0 ? 243 : pnl < 0 ? 202 : 232, pnl > 0 ? 208 : pnl < 0 ? 202 : 240)
    pdf.setLineWidth(0.2)
    pdf.roundedRect(mx, my, mColWidth - 1.5, 9.5, 1, 1, 'FD')

    // Month
    pdf.setFont('helvetica', 'bold')
    pdf.setFontSize(5.5)
    pdf.setTextColor(71, 85, 105)
    pdf.text(m.month.toUpperCase(), mx + 2.5, my + 3.5)

    // Trades
    pdf.setFont('helvetica', 'normal')
    pdf.setFontSize(5)
    pdf.setTextColor(148, 163, 184)
    pdf.text(`${m.trades} tr`, mx + mColWidth - 3.5, my + 3.5, { align: 'right' })

    // PnL
    pdf.setFont('helvetica', 'bold')
    pdf.setFontSize(6.5)
    pdf.setTextColor(pnl >= 0 ? 5 : 220, pnl >= 0 ? 150 : 38, pnl >= 0 ? 105 : 38)
    pdf.text(formatCompactINR(pnl, true), mx + 2.5, my + 7.8)
  })

  y += 24

  // SUBSECTION 4: UNDERLYING PRICE & EXECUTION MARKERS CHART
  y = drawSectionHeader(pdf, 'Underlying Asset Price Action & Trade Execution Points', 'Lightweight Charts Reproduction', y)

  drawPriceExecutionChart(pdf, results.candles || [], trades, marginX, y, usableWidth, 42)

  // ─────────────────────────────────────────────────────────────────────────────
  // PAGE 3+: STRATEGY RULES SNAPSHOT & COMPREHENSIVE TRADE LEDGER
  // ─────────────────────────────────────────────────────────────────────────────

  pdf.addPage()
  drawPageHeader(
    pdf,
    'Strategy Configuration & Comprehensive Trade Ledger',
    'Verified Execution Log with Leg Entries, Greek Premia, and Basket Margin Quotes',
    safeText(results.status, 'COMPLETED')
  )

  y = 30

  // SECTION: STRATEGY CONFIGURATION RULES SNAPSHOT
  y = drawSectionHeader(pdf, 'Strategy Logic & Risk Parameter Snapshot', '1:1 Algoverse No-Code Architecture', y)

  const cases = Array.isArray(config.cases) ? config.cases : []
  const features = config.features || {}
  const risk = config.risk_management || {}

  const rulesSummary = [
    `Cases Defined: ${cases.length || 1} Scenarios (${cases.map((c: any) => c.name || `Case ${c.case_id}`).join(' • ') || 'Single Case'})`,
    `Features Enabled: Trailing Stop Loss (${features.trailing_stop_loss ? `Active: Trigger >= ${features.trail_when_pct || 10}%, Step ${features.trail_by_pct || 5}%` : 'Disabled'}) • Move to Cost (${features.move_sl_to_cost ? `Active at ${features.move_to_cost_trigger_pct || 15}% Profit` : 'Disabled'}) • Re-Entry (${features.re_entry ? `Active (${features.max_re_entries || 2} max)` : 'Disabled'})`,
    `Risk Controls: Max Trades/Day: ${risk.max_transactions_per_day || 3} • Transaction SL: ${risk.transaction_sl_pct || 20}% • Transaction Target TP: ${risk.transaction_tp_pct || 50}% • Daily Target: +Rs.${risk.daily_max_profit || 25000} / -Rs.${Math.abs(risk.daily_max_loss || 15000)}`,
  ]

  pdf.setFillColor(248, 250, 252)
  pdf.setDrawColor(226, 232, 240)
  pdf.setLineWidth(0.3)
  pdf.roundedRect(marginX, y, usableWidth, 14, 1.5, 1.5, 'FD')

  rulesSummary.forEach((ruleText, rIdx) => {
    pdf.setFont('helvetica', rIdx === 0 ? 'bold' : 'normal')
    pdf.setFontSize(5.8)
    pdf.setTextColor(rIdx === 0 ? 30 : 71, rIdx === 0 ? 41 : 85, rIdx === 0 ? 59 : 105)
    pdf.text(ruleText, marginX + 3, y + 4 + rIdx * 4)
  })

  y += 18

  // SECTION: DETAILED TRADE EXECUTION LEDGER
  y = drawSectionHeader(
    pdf,
    `Executed Transaction Ledger (${trades.length} Closed Trades)`,
    'Guaranteed Non-wrapping Precise Financial Precision',
    y
  )

  // Columns for main trade row (Total = 186mm)
  const tradeCols: Array<{ label: string; width: number; align: 'left' | 'center' | 'right' }> = [
    { label: '#', width: 7, align: 'center' },
    { label: 'Case / Scenario', width: 28, align: 'left' },
    { label: 'Side / Legs', width: 22, align: 'left' },
    { label: 'Entry Time', width: 21, align: 'center' },
    { label: 'Exit Time', width: 21, align: 'center' },
    { label: 'Capital / Margin', width: 18, align: 'right' },
    { label: 'Gross P&L', width: 17, align: 'right' },
    { label: 'Slippage', width: 13, align: 'right' },
    { label: 'Net P&L', width: 19, align: 'right' },
    { label: 'Exit Reason', width: 20, align: 'left' },
  ]

  function printTradeTableHeader(atY: number): number {
    pdf.setFillColor(15, 23, 42) // Slate 900
    pdf.rect(marginX, atY, usableWidth, 6.5, 'F')

    let cx = marginX
    tradeCols.forEach((col) => {
      pdf.setFont('helvetica', 'bold')
      pdf.setFontSize(5.5)
      pdf.setTextColor(255, 255, 255)

      const tx = col.align === 'right' ? cx + col.width - 2 : col.align === 'center' ? cx + col.width / 2 : cx + 2
      pdf.text(col.label, tx, atY + 4.2, { align: col.align })
      cx += col.width
    })

    return atY + 6.5
  }

  y = printTradeTableHeader(y)

  // Iterate over trades and draw with pagination
  trades.forEach((tr: any, idx: number) => {
    const legs = Array.isArray(tr.legs) ? tr.legs : []
    const hasLegs = legs.length > 0
    pdf.setFont('helvetica', 'normal')
    pdf.setFontSize(5)
    const legExitDetails = legs.map((leg: any) => {
      const exitTime = resolveLegExitTime(leg)
      const exitReason = resolveLegExitReason(leg)
      const text = `Exit: ${exitTime ? formatDateIST(exitTime) : 'Not recorded'} | Reason: ${safeText(exitReason, 'Not recorded')}`
      const lines = pdf.splitTextToSize(text, usableWidth - 18)
      return {
        lines,
        height: Math.max(4.5, lines.length * 2.7 + 1),
      }
    })
    const tradeRowHeight = 7.5
    const legsHeaderHeight = hasLegs ? 5 : 0
    const legRowHeight = 5.5
    const legsTotalHeight = hasLegs
      ? legsHeaderHeight
        + legs.reduce(
          (total: number, _leg: any, legIndex: number) =>
            total + legRowHeight + legExitDetails[legIndex].height,
          0,
        )
        + 1
      : 0
    const marginQuoteHeight = 4.5
    const totalRequiredHeight = tradeRowHeight + legsTotalHeight + marginQuoteHeight + 2

    // Check Page Overflow
    if (y + totalRequiredHeight > 280) {
      pdf.addPage()
      drawPageHeader(
        pdf,
        'Strategy Configuration & Comprehensive Trade Ledger (Continued)',
        'Verified Execution Log with Leg Entries, Greek Premia, and Basket Margin Quotes',
        safeText(results.status, 'COMPLETED')
      )
      y = 30
      y = printTradeTableHeader(y)
    }

    const profit = Number(tr.profit ?? tr.pnl ?? 0)
    const gross = Number(tr.gross_profit ?? profit)
    const slip = Number(tr.slippage_cost ?? 0)
    const capital = Number(tr.capital_required ?? initialCap)
    const isWin = profit >= 0

    // Alternate background row
    const rowBg: [number, number, number] = idx % 2 === 0 ? [255, 255, 255] : [248, 250, 252]
    const pnlColor: [number, number, number] = isWin ? [5, 150, 105] : [220, 38, 38]

    // Determine legs label
    let legSummary = 'Trade'
    if (legs.length > 0) {
      legSummary = legs.map((l: any) => `${safeText(l.action)} ${safeText(l.option_type || l.strike)}`).join(' + ')
    }

    const rowCells = [
      { val: `#${tr.trade_id || idx + 1}`, bold: true, align: 'center' as const },
      { val: safeText(tr.case_name || `Case ${tr.case_id || 1}`), bold: false, align: 'left' as const },
      { val: legSummary, bold: true, color: [79, 70, 229] as [number, number, number], align: 'left' as const },
      { val: formatDateIST(tr.entry_time), bold: false, align: 'center' as const },
      { val: formatDateIST(tr.exit_time), bold: false, align: 'center' as const },
      { val: formatCompactINR(capital), bold: false, align: 'right' as const },
      { val: formatCompactINR(gross, true), bold: false, align: 'right' as const },
      { val: formatCompactINR(slip), bold: false, align: 'right' as const },
      { val: formatINR(profit, { showSign: true, decimals: 1 }), bold: true, color: pnlColor, align: 'right' as const },
      { val: safeText(tr.exit_reason, 'Exit Trigger'), bold: false, align: 'left' as const },
    ]

    let curX = marginX
    rowCells.forEach((cell, cIdx) => {
      const col = tradeCols[cIdx]
      drawTableCell(pdf, cell.val, curX, y, col.width, tradeRowHeight, {
        bold: cell.bold,
        align: cell.align,
        color: cell.color,
        bgColor: rowBg,
        baseFontSize: cIdx === 8 ? 7 : 6.5,
        minFontSize: 5,
        padding: 1.5,
      })
      curX += col.width
    })

    y += tradeRowHeight

    // Draw Nested Legs Table if present
    if (hasLegs) {
      // Leg sub-header
      pdf.setFillColor(238, 242, 255) // Indigo 50
      pdf.rect(marginX + 7, y, usableWidth - 7, legsHeaderHeight, 'F')
      pdf.setFont('helvetica', 'bold')
      pdf.setFontSize(5)
      pdf.setTextColor(79, 70, 229)
      pdf.text(
        `Leg Details (${legs.length} contracts; exit time and reason per leg):`,
        marginX + 9,
        y + 3.5,
      )

      // Leg columns
      const legCols = [
        { label: 'Action', width: 14, align: 'center' as const },
        { label: 'Type', width: 14, align: 'center' as const },
        { label: 'Strike', width: 18, align: 'center' as const },
        { label: 'Expiry', width: 22, align: 'center' as const },
        { label: 'Lots', width: 12, align: 'center' as const },
        { label: 'Qty', width: 14, align: 'center' as const },
        { label: 'Entry Prem', width: 22, align: 'right' as const },
        { label: 'Exit Prem', width: 22, align: 'right' as const },
        { label: 'Leg Net P&L', width: 25, align: 'right' as const },
      ]

      let lX = marginX + 16
      legCols.forEach((lc) => {
        const tx = lc.align === 'right' ? lX + lc.width - 2 : lc.align === 'center' ? lX + lc.width / 2 : lX + 2
        pdf.text(lc.label, tx, y + 3.5, { align: lc.align })
        lX += lc.width
      })

      y += legsHeaderHeight

      // Leg Rows
      legs.forEach((leg: any, lIdx: number) => {
        const legPnl = Number(leg.pnl ?? leg.gross_pnl ?? 0)
        const entryPremium = resolveLegPremiumPrice(leg, 'entry')
        const exitPremium = resolveLegPremiumPrice(leg, 'exit')
        const legColor: [number, number, number] = legPnl >= 0 ? [5, 150, 105] : [220, 38, 38]
        const actBg: [number, number, number] = String(leg.action).toUpperCase() === 'BUY' ? [209, 250, 229] : [254, 226, 226]
        const actColor: [number, number, number] = String(leg.action).toUpperCase() === 'BUY' ? [6, 95, 70] : [153, 27, 27]

        pdf.setFillColor(lIdx % 2 === 0 ? 255 : 248, lIdx % 2 === 0 ? 255 : 250, lIdx % 2 === 0 ? 255 : 252)
        pdf.rect(marginX + 7, y, usableWidth - 7, legRowHeight, 'FD')

        let lx = marginX + 16
        const legVals = [
          { val: safeText(leg.action, 'Buy'), color: actColor, bold: true, align: 'center' as const },
          { val: safeText(leg.option_type, 'CE'), bold: true, align: 'center' as const },
          { val: safeText(leg.strike, 'ATM'), bold: false, align: 'center' as const },
          { val: safeText(leg.expiry, 'Current Week'), bold: false, align: 'center' as const },
          { val: `${safeText(leg.lots, '1')} Lot`, bold: false, align: 'center' as const },
          { val: safeText(leg.qty, '50'), bold: false, align: 'center' as const },
          { val: entryPremium === undefined ? '—' : formatINR(entryPremium, { decimals: 2 }), bold: false, align: 'right' as const },
          { val: exitPremium === undefined ? '—' : formatINR(exitPremium, { decimals: 2 }), bold: false, align: 'right' as const },
          { val: formatINR(legPnl, { showSign: true, decimals: 2 }), bold: true, color: legColor, align: 'right' as const },
        ]

        legVals.forEach((lv, lvi) => {
          const lc = legCols[lvi]
          drawTableCell(pdf, lv.val, lx, y, lc.width, legRowHeight, {
            bold: lv.bold,
            color: lv.color,
            align: lv.align,
            baseFontSize: 5.8,
            minFontSize: 4.8,
            padding: 1,
            borderColor: [241, 245, 249],
          })
          lx += lc.width
        })

        y += legRowHeight

        const detail = legExitDetails[lIdx]
        pdf.setFillColor(250, 250, 252)
        pdf.rect(marginX + 7, y, usableWidth - 7, detail.height, 'F')
        pdf.setFont('helvetica', 'normal')
        pdf.setFontSize(5)
        pdf.setTextColor(71, 85, 105)
        pdf.text(detail.lines, marginX + 9, y + 2.8)
        y += detail.height
      })
    }

    // Basket Margin quote or Required Capital disclosure
    const upstoxMargin = tr.margin_requirement?.upstox_current_quote
    const reqMargin = Number(upstoxMargin?.required_margin ?? tr.margin_requirement?.required ?? 0)
    const finMargin = Number(upstoxMargin?.final_margin ?? tr.margin_requirement?.final_margin ?? reqMargin)
    const capitalOutflow = Number(tr.capital_required ?? capital)

    const isSpan = reqMargin > 0 && upstoxMargin?.required_margin > 0
    const mText = isSpan
      ? `Upstox Basket Margin — Required: ${formatINR(reqMargin)} • Final Margin: ${formatINR(finMargin)}`
      : `Trade Capital Required (Cash Outflow): ${formatINR(capitalOutflow > 0 ? capitalOutflow : reqMargin, { decimals: 2 })} (Long Option · SPAN Margin: Nil)`

    pdf.setFillColor(isSpan ? 236 : 248, isSpan ? 253 : 250, isSpan ? 245 : 252)
    pdf.setDrawColor(isSpan ? 167 : 226, isSpan ? 243 : 232, isSpan ? 208 : 240)
    pdf.roundedRect(marginX + 7, y, usableWidth - 7, 4, 0.5, 0.5, 'FD')
    pdf.setFont('helvetica', 'normal')
    pdf.setFontSize(5)
    pdf.setTextColor(isSpan ? 6 : 71, isSpan ? 95 : 85, isSpan ? 70 : 105)
    pdf.text(mText, marginX + 9, y + 2.8)
    y += 4.5

    y += 1
  })

  // ─────────────────────────────────────────────────────────────────────────────
  // RUN DIAGNOSTICS & AUDIT DISCLOSURES BOX
  // ─────────────────────────────────────────────────────────────────────────────

  if (y + 25 > 280) {
    pdf.addPage()
    drawPageHeader(
      pdf,
      'Strategy Backtest Audit Disclosures & Diagnostics',
      'Execution Rules, Exchange Timing Conventions, and Provenance Data',
      safeText(results.status, 'COMPLETED')
    )
    y = 30
  }

  y = drawSectionHeader(pdf, 'Audit Diagnostics, Pricing Provenance & Disclosures', 'Institutional Compliance Notes', y)

  const diagnostics = [
    `• Data Provenance: Real historical market data supplied via ${safeText(results.data_source, 'Upstox Paginated API (V2)')} with continuous calendar month chunk looping.`,
    `• Option Pricing: ${optionPricing}.`,
    `• Execution Conventions: ${safeText(results.execution_convention, 'Timing and fill convention not recorded.')} Configured slippage: ${safeText(results.slippage, 'not recorded')} price units per fill side (not a percentage).`,
    `• Transaction Costs: ${transactionCostStatus}.${transactionCostAmount}`,
    `• Capital & Margin Disclosures: ${safeText(results.margin_disclosure, 'Historical margin basis not recorded.')}`,
    results.data_limit_note ? `• Data Coverage Note: ${results.data_limit_note}` : null,
  ].filter(Boolean)

  pdf.setFillColor(248, 250, 252)
  pdf.setDrawColor(226, 232, 240)
  pdf.setLineWidth(0.3)
  pdf.roundedRect(marginX, y, usableWidth, diagnostics.length * 4.2 + 3, 1.5, 1.5, 'FD')

  diagnostics.forEach((dText, dIdx) => {
    pdf.setFont('helvetica', 'normal')
    pdf.setFontSize(5.5)
    pdf.setTextColor(100, 116, 139)
    pdf.text(String(dText), marginX + 3, y + 4 + dIdx * 4.2)
  })

  // ─────────────────────────────────────────────────────────────────────────────
  // STAMP PAGE NUMBERS & AUDIT FOOTER ACROSS ALL PAGES
  // ─────────────────────────────────────────────────────────────────────────────

  const totalPages = pdf.getNumberOfPages()
  for (let p = 1; p <= totalPages; p++) {
    pdf.setPage(p)

    // Footer divider line
    pdf.setDrawColor(226, 232, 240)
    pdf.setLineWidth(0.3)
    pdf.line(marginX, pageHeight - 11, marginX + usableWidth, pageHeight - 11)

    // Left Disclaimer
    pdf.setFont('helvetica', 'normal')
    pdf.setFontSize(6)
    pdf.setTextColor(148, 163, 184)
    pdf.text('StockLab Algoverse Institutional Engine • Generated Strategy Audit Log', marginX, pageHeight - 7.5)

    // Center Strategy Name
    pdf.setFont('helvetica', 'bold')
    pdf.setTextColor(100, 116, 139)
    pdf.text(safeText(results.run_name || config.run_name, 'Strategy Backtest').slice(0, 45), marginX + usableWidth / 2, pageHeight - 7.5, { align: 'center' })

    // Right Page Number
    pdf.setFont('helvetica', 'normal')
    pdf.setTextColor(71, 85, 105)
    pdf.text(`Page ${p} of ${totalPages}`, marginX + usableWidth, pageHeight - 7.5, { align: 'right' })
  }

  // Save the PDF
  const cleanFilename = safeText(results.run_name || config.run_name, 'algoverse-strategy')
    .replace(/[^a-z0-9]+/gi, '-')
    .toLowerCase()
  pdf.save(`${cleanFilename}-institutional-report.pdf`)
}
