import type { CaseDef, ConditionDef, StrategyConfig } from '../components/AlgoverseStudio'
import type { IndicatorSetting } from '../indicators'

export function conditionDescription(condition: ConditionDef): string {
  const nested = condition.children || condition.conditions
  if (nested) {
    const joiner = condition.join === 'OR' ? ' OR ' : ' AND '
    return `(${nested.map(conditionDescription).join(joiner)})`
  }
  const lhs = condition.lhs || 'value'
  const rhs = condition.rhs_type === 'indicator'
    ? condition.rhs_indicator || 'indicator'
    : String(condition.rhs_value ?? 'value')
  const operator: Record<string, string> = {
    'Crosses Above': 'crosses above',
    'Crosses Below': 'crosses below',
    '>': 'is above',
    '<': 'is below',
    '>=': 'is at least',
    '<=': 'is at most',
    '==': 'equals',
    '!=': 'does not equal',
    BETWEEN: 'is between',
    OUTSIDE: 'is outside',
    RISING: 'is rising',
    FALLING: 'is falling',
  }
  const suffix = ['BETWEEN', 'OUTSIDE'].includes(condition.op)
    ? ` and ${condition.rhs_upper_value ?? 'upper value'}`
    : ''
  return `${lhs} ${operator[condition.op] || condition.op.toLowerCase()} ${rhs}${suffix}`
}

function groupDescription(conditions: ConditionDef[], fallback: string): string {
  if (!conditions.length) return fallback
  return conditions.map(conditionDescription).join(' AND ')
}

export function explainStrategy(strategy: StrategyConfig): string {
  const firstCase: CaseDef | undefined = strategy.cases?.[0]
  if (!firstCase) return 'Configure at least one strategy case.'
  const instrument = strategy.instrument || 'the selected instrument'
  const timeframe = strategy.timeframe || 'configured'
  const entry = groupDescription(firstCase.entry_when || [], 'the entry rules are met')
  const exits = groupDescription(firstCase.exit_when || [], 'the configured risk controls trigger')
  const legs = (firstCase.legs || []).map((leg) => {
    const side = leg.action === 'Sell' ? 'short' : 'long'
    const contract = leg.segment === 'Option'
      ? `${leg.expiry || 'selected-expiry'} ${leg.strike_selection || 'selected-strike'} ${leg.option_type || 'option'}`
      : leg.segment.toLowerCase()
    return `${side} ${leg.lots} lot ${contract}`
  }).join(', ')
  return `Enter ${instrument} on the ${timeframe} timeframe when ${entry}; trade ${legs || 'the configured legs'}, then exit when ${exits}.`
}

export function canonicalBuilderConfig(strategy: StrategyConfig, indicators: unknown): StrategyConfig {
  const settingsList = Array.isArray(indicators) ? (indicators as IndicatorSetting[]) : []
  const strategyList = Array.isArray(strategy.indicator_config) ? (strategy.indicator_config as IndicatorSetting[]) : []
  const combined = [...settingsList]
  for (const item of strategyList) {
    const isPresent = combined.some(
      (s) => s.type === item.type && (s.period === item.period || s.id === item.id)
    )
    if (!isPresent) {
      combined.push(item)
    }
  }
  return {
    ...strategy,
    schema_version: strategy.schema_version || 2,
    reentry_policy: {
      ...strategy.reentry_policy,
      enabled: Boolean(strategy.features?.re_entry),
      max_reentries: strategy.features?.max_re_entries ?? strategy.reentry_policy?.max_reentries ?? 0,
    },
    indicator_config: combined.length ? combined : strategy.indicator_config,
  }
}

export function createConditionGroup(
  children: ConditionDef[],
  join: 'AND' | 'OR' = 'AND',
): ConditionDef {
  return {
    id: `group_${Date.now()}`,
    lhs: '',
    op: '==',
    rhs_type: 'value',
    join,
    children,
  }
}
