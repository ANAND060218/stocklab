const API_BASE = '/api/optimization'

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
      // Retain the HTTP status when the server does not return JSON.
    }
    throw new Error(detail)
  }
  return response.json() as Promise<T>
}

export interface OptimizationJob {
  job_id: string
  strategy_id: string | null
  strategy_version: string
  search_method: string
  status: string
  total_trials: number
  completed_trials: number
  created_at: string | null
  completed_at: string | null
  error?: string | null
}

export interface OptimizationTrialSummary {
  variant_id: string
  fingerprint: string
  data_fingerprint: string
  snapshot_fingerprint: string | null
  status: string
  overrides: Record<string, unknown>
  metrics_by_segment: Record<string, any>
  cost_basis: string
  provenance_summary: Record<string, any>
  rejection_reason?: string | null
}

export interface OptimizationTrialDetail extends OptimizationTrialSummary {
  strategy_config: Record<string, any>
  trades: Record<string, Array<Record<string, any>>>
}

export const listOptimizationJobs = () =>
  request<{ jobs: OptimizationJob[] }>('/jobs?limit=100')

export const getOptimizationJob = (jobId: string) =>
  request<Record<string, any>>(`/jobs/${encodeURIComponent(jobId)}`)

export const listOptimizationTrials = (jobId: string) =>
  request<{ trials: OptimizationTrialSummary[] }>(
    `/jobs/${encodeURIComponent(jobId)}/trials`,
  )

export const getOptimizationTrial = (jobId: string, variantId: string) =>
  request<OptimizationTrialDetail>(
    `/jobs/${encodeURIComponent(jobId)}/trials/${encodeURIComponent(variantId)}`,
  )

export const saveOptimizationCandidate = (
  jobId: string,
  variantId: string,
  name?: string,
) =>
  request<Record<string, any>>(
    `/jobs/${encodeURIComponent(jobId)}/trials/${encodeURIComponent(variantId)}/save-candidate`,
    {
      method: 'POST',
      body: JSON.stringify({ name }),
    },
  )

export async function deployOptimizationCandidate(
  strategyConfig: Record<string, any>,
  name: string,
): Promise<Record<string, any>> {
  const response = await fetch('/api/strategies/deploy', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      source: 'algoverse',
      mode: 'paper',
      strategy_config: strategyConfig,
      capital: strategyConfig.capital,
      name,
    }),
  })
  if (!response.ok) {
    let detail = `Paper deployment failed (${response.status})`
    try {
      const body = await response.json()
      detail = body.detail || detail
    } catch {
      // Retain the HTTP status when the server does not return JSON.
    }
    throw new Error(detail)
  }
  return response.json() as Promise<Record<string, any>>
}
