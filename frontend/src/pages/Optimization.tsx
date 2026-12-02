import { useCallback, useEffect, useMemo, useState } from 'react'
import { useNavigate, useSearchParams } from 'react-router-dom'
import { Activity, Bot, RefreshCw, Rocket, Save, ShieldCheck } from 'lucide-react'
import {
  deployOptimizationCandidate,
  getOptimizationJob,
  getOptimizationTrial,
  listOptimizationJobs,
  listOptimizationTrials,
  OptimizationJob,
  OptimizationTrialDetail,
  OptimizationTrialSummary,
  saveOptimizationCandidate,
} from '../services/optimizationApi'

function metric(value: unknown, digits = 2): string {
  return typeof value === 'number' && Number.isFinite(value)
    ? value.toFixed(digits)
    : '—'
}

function candidateAssessment(trial: OptimizationTrialSummary) {
  const assessments = trial.metrics_by_segment?.candidate_assessments || {}
  return Object.values(assessments)[0] as Record<string, any> | undefined
}

export default function Optimization() {
  const navigate = useNavigate()
  const [searchParams] = useSearchParams()
  const requestedJobId = searchParams.get('job') || ''
  const [jobs, setJobs] = useState<OptimizationJob[]>([])
  const [selectedJobId, setSelectedJobId] = useState('')
  const [jobDetails, setJobDetails] = useState<Record<string, any> | null>(null)
  const [trials, setTrials] = useState<OptimizationTrialSummary[]>([])
  const [selectedTrialId, setSelectedTrialId] = useState('')
  const [trialDetails, setTrialDetails] = useState<OptimizationTrialDetail | null>(null)
  const [savedVersions, setSavedVersions] = useState<Record<string, any>>({})
  const [deployResults, setDeployResults] = useState<Record<string, any>>({})
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [busyAction, setBusyAction] = useState('')

  const refreshJobs = useCallback(async () => {
    const response = await listOptimizationJobs()
    setJobs(response.jobs)
    setSelectedJobId((current) =>
      current && response.jobs.some((job) => job.job_id === current)
        ? current
        : response.jobs[0]?.job_id || '',
    )
  }, [])

  const refreshSelectedJob = useCallback(async (jobId: string) => {
    if (!jobId) {
      setJobDetails(null)
      setTrials([])
      setSelectedTrialId('')
      setTrialDetails(null)
      return
    }
    const [details, trialResponse] = await Promise.all([
      getOptimizationJob(jobId),
      listOptimizationTrials(jobId),
    ])
    setJobDetails(details)
    setTrials(trialResponse.trials)
    setSelectedTrialId((current) =>
      current && trialResponse.trials.some((trial) => trial.variant_id === current)
        ? current
        : trialResponse.trials[0]?.variant_id || '',
    )
  }, [])

  useEffect(() => {
    let active = true
    void listOptimizationJobs()
      .then((response) => {
        if (!active) return
        setJobs(response.jobs)
        setSelectedJobId(
          response.jobs.some((job) => job.job_id === requestedJobId)
            ? requestedJobId
            : response.jobs[0]?.job_id || '',
        )
      })
      .catch((reason: unknown) => {
        if (active) setError(reason instanceof Error ? reason.message : 'Could not load optimization jobs.')
      })
      .finally(() => {
        if (active) setLoading(false)
      })
    return () => {
      active = false
    }
  }, [requestedJobId])

  useEffect(() => {
    let active = true
    if (!selectedJobId) {
      setJobDetails(null)
      setTrials([])
      setSelectedTrialId('')
      setTrialDetails(null)
      return
    }
    void refreshSelectedJob(selectedJobId).catch((reason: unknown) => {
      if (active) setError(reason instanceof Error ? reason.message : 'Could not load the selected job.')
    })
    return () => {
      active = false
    }
  }, [refreshSelectedJob, selectedJobId])

  useEffect(() => {
    let active = true
    if (!selectedJobId || !selectedTrialId) {
      setTrialDetails(null)
      return
    }
    void getOptimizationTrial(selectedJobId, selectedTrialId)
      .then((detail) => {
        if (active) setTrialDetails(detail)
      })
      .catch((reason: unknown) => {
        if (active) setError(reason instanceof Error ? reason.message : 'Could not load trial details.')
      })
    return () => {
      active = false
    }
  }, [selectedJobId, selectedTrialId])

  useEffect(() => {
    if (!selectedJobId || !['queued', 'running'].includes(jobDetails?.status)) return
    const timer = window.setInterval(() => {
      void refreshJobs()
        .then(() => refreshSelectedJob(selectedJobId))
        .catch((reason: unknown) => {
          setError(reason instanceof Error ? reason.message : 'Could not refresh job progress.')
        })
    }, 2500)
    return () => window.clearInterval(timer)
  }, [jobDetails?.status, refreshJobs, refreshSelectedJob, selectedJobId])

  const selectedSummary = useMemo(
    () => trials.find((trial) => trial.variant_id === selectedTrialId) || null,
    [selectedTrialId, trials],
  )
  const baselineTrial = trials.find(
    (trial) => Object.keys(trial.overrides || {}).length === 0,
  )
  const assessment = selectedSummary ? candidateAssessment(selectedSummary) : undefined
  const segmentMetrics = trialDetails?.metrics_by_segment || {}
  const savedVersion = selectedSummary ? savedVersions[selectedSummary.variant_id] : null
  const deployed = selectedSummary ? deployResults[selectedSummary.variant_id] : null

  const saveCandidate = async () => {
    if (!selectedSummary || !selectedJobId) return
    setBusyAction('save')
    setError('')
    setNotice('')
    try {
      const result = await saveOptimizationCandidate(
        selectedJobId,
        selectedSummary.variant_id,
      )
      setSavedVersions((current) => ({
        ...current,
        [selectedSummary.variant_id]: result,
      }))
      setNotice(`Saved immutable strategy version ${result.version_number}.`)
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Could not save this candidate.')
    } finally {
      setBusyAction('')
    }
  }

  const paperDeploy = async () => {
    if (!trialDetails || !selectedSummary || !savedVersion) return
    setBusyAction('deploy')
    setError('')
    setNotice('')
    try {
      const result = await deployOptimizationCandidate(
        trialDetails.strategy_config,
        savedVersion.name,
      )
      setDeployResults((current) => ({
        ...current,
        [selectedSummary.variant_id]: result,
      }))
      setNotice(`Paper strategy deployed (strategy ${result.id}, instance ${result.instance_id}).`)
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Could not deploy the paper strategy.')
    } finally {
      setBusyAction('')
    }
  }

  if (loading) {
    return <div className="flex items-center gap-2 text-slate-400"><RefreshCw className="animate-spin" size={16} /> Loading optimizer jobs…</div>
  }

  return (
    <div className="mx-auto max-w-7xl space-y-5">
      <header className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="flex items-center gap-2 text-2xl font-bold text-white"><Activity className="text-indigo-400" /> Optimization Results</h1>
          <p className="mt-1 text-sm text-slate-400">Persisted engine results, train/validation selection, held-out finalist results, and provenance.</p>
        </div>
        <div className="flex flex-wrap gap-2">
          <button
            type="button"
            onClick={() => navigate('/ai?intent=optimize')}
            className="flex items-center gap-2 rounded-lg bg-indigo-600 px-3 py-2 text-sm font-semibold text-white hover:bg-indigo-500"
          >
            <Bot size={15} /> Optimize a strategy
          </button>
          <button
            type="button"
            onClick={() => {
              setError('')
              void refreshJobs().then(() => {
                if (selectedJobId) return refreshSelectedJob(selectedJobId)
                return undefined
              }).catch((reason: unknown) => setError(reason instanceof Error ? reason.message : 'Refresh failed.'))
            }}
            className="flex items-center gap-2 rounded-lg border border-slate-700 px-3 py-2 text-sm text-slate-200 hover:bg-slate-800"
          >
            <RefreshCw size={15} /> Refresh
          </button>
        </div>
      </header>

      <div className="rounded-xl border border-indigo-500/25 bg-indigo-500/5 px-4 py-3 text-sm text-slate-300">
        Start from <strong className="text-indigo-200">Optimize a strategy</strong> to have Algoverse inspect saved strategies and archive coverage. Review the proposed experiment in AI chat and explicitly approve it before any job is submitted. Approved jobs appear here.
      </div>

      {error && <div role="alert" className="rounded-lg border border-red-500/30 bg-red-500/10 px-4 py-3 text-sm text-red-200">{error}</div>}
      {notice && <div role="status" className="rounded-lg border border-emerald-500/30 bg-emerald-500/10 px-4 py-3 text-sm text-emerald-200">{notice}</div>}

      <div className="grid gap-4 xl:grid-cols-[300px_minmax(0,1fr)]">
        <aside className="space-y-2 rounded-xl border border-slate-800 bg-slate-900/60 p-3">
          <h2 className="px-2 text-xs font-semibold uppercase tracking-wider text-slate-500">Optimization jobs</h2>
          {jobs.length === 0 && <p className="px-2 py-4 text-sm text-slate-500">No optimizer jobs have been submitted.</p>}
          {jobs.map((job) => (
            <button
              type="button"
              key={job.job_id}
              onClick={() => setSelectedJobId(job.job_id)}
              className={`w-full rounded-lg border p-3 text-left ${job.job_id === selectedJobId ? 'border-indigo-500/50 bg-indigo-500/10' : 'border-transparent bg-slate-950/50 hover:border-slate-700'}`}
            >
              <div className="flex justify-between gap-2 text-sm font-medium text-slate-100">
                <span className="truncate">{job.strategy_id || job.job_id.slice(0, 12)}</span>
                <span className="text-xs uppercase text-indigo-300">{job.status}</span>
              </div>
              <div className="mt-1 text-xs text-slate-500">{job.search_method} · {job.completed_trials}/{job.total_trials} persisted trials</div>
              <div className="mt-2 h-1.5 overflow-hidden rounded-full bg-slate-800">
                <div className="h-full bg-indigo-500" style={{ width: `${job.total_trials ? Math.min(100, job.completed_trials * 100 / job.total_trials) : 0}%` }} />
              </div>
            </button>
          ))}
        </aside>

        <main className="min-w-0 space-y-4">
          {!jobDetails ? (
            <div className="rounded-xl border border-slate-800 bg-slate-900/50 p-8 text-center text-sm text-slate-400">Select a job to inspect persisted trial results.</div>
          ) : (
            <>
              <section className="rounded-xl border border-slate-800 bg-slate-900/60 p-4">
                <div className="flex flex-wrap items-start justify-between gap-3">
                  <div>
                    <h2 className="font-semibold text-white">Job {jobDetails.job_id}</h2>
                    <p className="mt-1 text-xs text-slate-400">Strategy version {jobDetails.strategy_version} · {jobDetails.search_method} · {jobDetails.total_trials} variants tried</p>
                  </div>
                  <span className="rounded-full bg-slate-800 px-3 py-1 text-xs uppercase text-indigo-300">{jobDetails.status}</span>
                </div>
                {jobDetails.error && <p className="mt-3 text-sm text-red-300">{jobDetails.error}</p>}
                <div className="mt-4 grid gap-2 text-xs text-slate-400 sm:grid-cols-3">
                  <div>Persisted completion: {jobDetails.completed_trials}/{jobDetails.total_trials}</div>
                  <div>Created: {jobDetails.created_at ? new Date(jobDetails.created_at).toLocaleString() : '—'}</div>
                  <div>Completed: {jobDetails.completed_at ? new Date(jobDetails.completed_at).toLocaleString() : '—'}</div>
                </div>
                <details className="mt-3">
                  <summary className="cursor-pointer text-xs text-indigo-300">Split boundaries, test-touch record, and Pareto front</summary>
                  <pre className="mt-2 max-h-60 overflow-auto rounded bg-slate-950 p-3 text-[11px] text-slate-400">{JSON.stringify({
                    segments: jobDetails.split_config?.segments,
                    test_evaluations: jobDetails.split_config?.test_evaluations,
                    pareto_frontiers: jobDetails.split_config?.pareto_frontiers,
                    archive_coverage: jobDetails.split_config?.archive_coverage,
                    data_fingerprint: jobDetails.split_config?.data_fingerprint,
                  }, null, 2)}</pre>
                </details>
              </section>

              <section className="grid gap-4 lg:grid-cols-[280px_minmax(0,1fr)]">
                <div className="max-h-[70vh] space-y-2 overflow-auto rounded-xl border border-slate-800 bg-slate-900/60 p-3">
                  <h3 className="px-2 text-xs font-semibold uppercase tracking-wider text-slate-500">Trials and candidates</h3>
                  {trials.map((trial) => {
                    const candidate = candidateAssessment(trial)
                    return (
                      <button
                        type="button"
                        key={trial.variant_id}
                        onClick={() => setSelectedTrialId(trial.variant_id)}
                        className={`w-full rounded-lg border p-3 text-left ${selectedTrialId === trial.variant_id ? 'border-indigo-500/50 bg-indigo-500/10' : 'border-transparent bg-slate-950/50 hover:border-slate-700'}`}
                      >
                        <div className="flex justify-between gap-2 text-xs">
                          <span className="truncate font-mono text-slate-300">{trial.variant_id.slice(0, 14)}</span>
                          <span className={candidate?.status === 'RECOMMENDED' ? 'text-emerald-300' : candidate?.status === 'INSUFFICIENT_EVIDENCE' ? 'text-amber-300' : 'text-slate-500'}>{candidate?.status || trial.status}</span>
                        </div>
                        <div className="mt-1 text-[11px] text-slate-500">{trial.cost_basis} · {trial.provenance_summary?.price_provenance || 'provenance unavailable'}</div>
                        {trial.rejection_reason && <div className="mt-1 line-clamp-2 text-[11px] text-red-300">{trial.rejection_reason}</div>}
                      </button>
                    )
                  })}
                </div>

                <div className="min-w-0 space-y-4">
                  {!trialDetails ? (
                    <div className="rounded-xl border border-slate-800 bg-slate-900/50 p-6 text-sm text-slate-500">Select a trial.</div>
                  ) : (
                    <>
                      <section className="rounded-xl border border-slate-800 bg-slate-900/60 p-4">
                        <div className="flex flex-wrap items-start justify-between gap-3">
                          <div>
                            <h3 className="font-semibold text-white">Candidate: {assessment?.status || trialDetails.status}</h3>
                            <p className="mt-1 text-xs text-slate-400">Cost basis: {trialDetails.cost_basis} · Prices: {trialDetails.provenance_summary?.price_provenance || 'unknown'} · Variants tried: {jobDetails.total_trials}</p>
                          </div>
                          {assessment?.status === 'RECOMMENDED' && (
                            <div className="flex flex-wrap gap-2">
                              {!savedVersion ? (
                                <button type="button" disabled={busyAction !== ''} onClick={() => void saveCandidate()} className="flex items-center gap-2 rounded-lg bg-indigo-600 px-3 py-2 text-xs font-semibold text-white disabled:opacity-50"><Save size={14} /> Save new version</button>
                              ) : (
                                <button type="button" disabled={busyAction !== '' || Boolean(deployed)} onClick={() => void paperDeploy()} className="flex items-center gap-2 rounded-lg bg-emerald-700 px-3 py-2 text-xs font-semibold text-white disabled:opacity-50"><Rocket size={14} /> {deployed ? 'Paper deployed' : 'Send to paper deploy'}</button>
                              )}
                            </div>
                          )}
                        </div>
                        {assessment && (
                          <div className="mt-3 rounded-lg bg-slate-950/70 p-3">
                            {assessment.status === 'INSUFFICIENT_EVIDENCE' && <p className="mb-2 flex items-center gap-2 text-sm font-semibold text-amber-300"><ShieldCheck size={15} /> INSUFFICIENT_EVIDENCE</p>}
                            <ul className="list-disc space-y-1 pl-5 text-xs text-slate-300">
                              {(assessment.reasons || []).map((reason: string) => <li key={reason}>{reason}</li>)}
                              {(assessment.evidence_by_segment || []).map((item: any) => <li key={item.segment}>{item.segment}: {item.status}, {item.session_count} sessions / {item.trade_count} trades</li>)}
                            </ul>
                          </div>
                        )}
                        <div className="mt-4 rounded-lg border border-slate-800 bg-slate-950/60 p-3">
                          <h4 className="text-xs font-semibold uppercase tracking-wide text-slate-400">Baseline versus selected candidate</h4>
                          {baselineTrial ? (
                            <div className="mt-2 grid gap-2 text-xs sm:grid-cols-2">
                              <div className="rounded bg-slate-900 p-3 text-slate-300">
                                Baseline · {baselineTrial.variant_id.slice(0, 14)}
                                {['train', 'validation', 'test'].map((segment) => {
                                  const data = baselineTrial.metrics_by_segment?.[segment]?.metrics
                                  return <div key={segment} className="mt-1 text-slate-400">{segment}: net {metric(data?.net_profit)} · drawdown {metric(data?.max_drawdown, 4)}</div>
                                })}
                              </div>
                              <div className="rounded bg-slate-900 p-3 text-slate-300">
                                Selected · {selectedSummary?.variant_id.slice(0, 14)}
                                {['train', 'validation', 'test'].map((segment) => {
                                  const data = segmentMetrics[segment]?.metrics
                                  return <div key={segment} className="mt-1 text-slate-400">{segment}: net {metric(data?.net_profit)} · drawdown {metric(data?.max_drawdown, 4)}</div>
                                })}
                              </div>
                            </div>
                          ) : (
                            <p className="mt-2 text-xs text-slate-500">This search did not include a separate base-strategy trial; no baseline comparison is claimed.</p>
                          )}
                        </div>
                        <div className="mt-4 overflow-x-auto">
                          <table className="min-w-full text-left text-xs">
                            <thead className="text-slate-500"><tr><th className="px-2 py-2">Segment</th><th className="px-2 py-2">Status</th><th className="px-2 py-2">Net P&amp;L</th><th className="px-2 py-2">Drawdown</th><th className="px-2 py-2">Sharpe</th><th className="px-2 py-2">Trades</th></tr></thead>
                            <tbody>
                              {Object.entries(segmentMetrics)
                                .filter(([name]) => ['train', 'validation', 'test'].includes(name) || /_(train|validation|test)$/.test(name))
                                .map(([name, segment]: [string, any]) => (
                                  <tr key={name} className="border-t border-slate-800 text-slate-300">
                                    <td className="px-2 py-2">{name}</td><td className="px-2 py-2">{segment.status}</td>
                                    <td className="px-2 py-2">{metric(segment.metrics?.net_profit)}</td><td className="px-2 py-2">{metric(segment.metrics?.max_drawdown, 4)}</td>
                                    <td className="px-2 py-2">{metric(segment.metrics?.sharpe_ratio)}</td><td className="px-2 py-2">{segment.evidence?.trade_count ?? segment.metrics?.total_trades ?? '—'}</td>
                                  </tr>
                                ))}
                            </tbody>
                          </table>
                        </div>
                      </section>

                      {segmentMetrics.robustness && (
                        <section className="rounded-xl border border-slate-800 bg-slate-900/60 p-4">
                          <h3 className="mb-3 font-semibold text-white">Validation robustness</h3>
                          {Object.entries(segmentMetrics.robustness).map(([window, report]: [string, any]) => (
                            <div key={window} className="mb-4 last:mb-0">
                              <div className="mb-2 text-xs text-slate-400">{window} · {report.status} · source: {(report.source_segments || []).join(', ')} · total variants: {report.total_variants_tried}</div>
                              <div className="grid gap-2 text-xs sm:grid-cols-2">
                                <div className="rounded bg-slate-950 p-3 text-slate-300">Neighbor stability: {report.neighbor_stability?.status}<br />{(report.neighbor_stability?.neighbors || []).map((item: any) => `${item.dimension}: ${item.status || 'NOT_RUN'}`).join(' · ') || 'No comparable neighbor probes'}</div>
                                <div className="rounded bg-slate-950 p-3 text-slate-300">Slippage sensitivity (fee profile fixed)<br />{(report.slippage_sensitivity?.results || []).map((item: any) => `${item.factor}×: ${item.status}`).join(' · ') || report.slippage_sensitivity?.reason || 'NOT_RUN'}</div>
                                <div className="rounded bg-slate-950 p-3 text-slate-300">Top-three positive profit share: {metric(report.profit_concentration?.share, 4)}<br />Minimum trade evidence: {report.minimum_trade_count?.met ? 'met' : 'not met'}</div>
                                <div className="rounded bg-slate-950 p-3 text-slate-300">Multiple-testing-adjusted Sharpe (approximation): {metric(report.multiple_testing_adjustment?.adjusted_sharpe)}<br />{report.expiry_breakdown_status === 'NOT_RUN' ? 'Expiry breakdown NOT_RUN: actual expiry data unavailable.' : `Expiry breakdown: ${report.expiry_breakdown_status}`}</div>
                              </div>
                              <details className="mt-2">
                                <summary className="cursor-pointer text-xs text-indigo-300">Weekday, time, expiry, and full robustness evidence</summary>
                                <pre className="mt-2 max-h-72 overflow-auto rounded bg-slate-950 p-3 text-[10px] text-slate-400">{JSON.stringify({
                                  performance_breakdowns: report.performance_breakdowns,
                                  cross_timeframe: report.cross_timeframe,
                                  cross_instrument: report.cross_instrument,
                                  multiple_testing_adjustment: report.multiple_testing_adjustment,
                                }, null, 2)}</pre>
                              </details>
                            </div>
                          ))}
                        </section>
                      )}

                      <details className="rounded-xl border border-slate-800 bg-slate-900/60 p-4">
                        <summary className="cursor-pointer text-sm font-semibold text-slate-200">Exact settings, overrides, and provenance</summary>
                        <pre className="mt-3 max-h-96 overflow-auto rounded bg-slate-950 p-3 text-[10px] text-slate-400">{JSON.stringify({
                          overrides: trialDetails.overrides,
                          strategy_config: trialDetails.strategy_config,
                          provenance: trialDetails.provenance_summary,
                          data_fingerprint: trialDetails.data_fingerprint,
                          snapshot_fingerprint: trialDetails.snapshot_fingerprint,
                        }, null, 2)}</pre>
                      </details>
                    </>
                  )}
                </div>
              </section>
            </>
          )}
        </main>
      </div>
    </div>
  )
}
