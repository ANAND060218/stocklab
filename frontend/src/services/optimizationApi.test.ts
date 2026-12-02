import { afterEach, describe, expect, it, vi } from 'vitest'
import {
  deployOptimizationCandidate,
  listOptimizationJobs,
  saveOptimizationCandidate,
} from './optimizationApi'

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('optimizer results API', () => {
  it('loads persisted jobs and exact-trial candidate save endpoint', async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(new Response('{"jobs":[]}', { status: 200 }))
      .mockResolvedValueOnce(new Response('{"version_number":2}', { status: 201 }))
    vi.stubGlobal('fetch', fetchMock)

    await expect(listOptimizationJobs()).resolves.toEqual({ jobs: [] })
    await expect(saveOptimizationCandidate('job/1', 'variant/2')).resolves.toEqual({
      version_number: 2,
    })

    expect(fetchMock.mock.calls[0][0]).toBe('/api/optimization/jobs?limit=100')
    expect(fetchMock.mock.calls[1][0]).toBe(
      '/api/optimization/jobs/job%2F1/trials/variant%2F2/save-candidate',
    )
    expect(fetchMock.mock.calls[1][1]).toMatchObject({
      method: 'POST',
      body: JSON.stringify({ name: undefined }),
    })
  })

  it('hands a saved canonical candidate only to the existing paper-deploy route', async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response('{"id":7,"instance_id":8}', { status: 201 }),
    )
    vi.stubGlobal('fetch', fetchMock)
    const strategy = { instrument: 'RELIANCE', timeframe: '5m', capital: 100000 }

    await expect(deployOptimizationCandidate(strategy, 'Candidate')).resolves.toEqual({
      id: 7,
      instance_id: 8,
    })
    expect(fetchMock.mock.calls[0][0]).toBe('/api/strategies/deploy')
    expect(JSON.parse(String(fetchMock.mock.calls[0][1]?.body))).toMatchObject({
      source: 'algoverse',
      mode: 'paper',
      strategy_config: strategy,
      name: 'Candidate',
    })
  })

  it('surfaces backend errors instead of showing a successful paper deployment', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue(
        new Response('{"detail":"Historical data token is missing"}', { status: 503 }),
      ),
    )

    await expect(
      deployOptimizationCandidate({ instrument: 'RELIANCE' }, 'Candidate'),
    ).rejects.toThrow('Historical data token is missing')
  })
})
