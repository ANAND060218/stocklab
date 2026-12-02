import { afterEach, describe, expect, it, vi } from 'vitest'
import { approveOptimizationProposal, rejectOptimizationProposal } from './aiApi'

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('optimizer proposal approvals', () => {
  it('submits explicit approval and safely encodes its IDs', async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response('{"status":"approved","job_id":"job-1"}', { status: 202 }),
    )
    vi.stubGlobal('fetch', fetchMock)

    await expect(approveOptimizationProposal('conversation/1', 'approval/2')).resolves.toEqual({
      status: 'approved',
      job_id: 'job-1',
    })

    expect(fetchMock.mock.calls[0][0]).toBe(
      '/api/ai/conversations/conversation%2F1/optimization-approvals/approval%2F2/approve',
    )
    expect(JSON.parse(String(fetchMock.mock.calls[0][1]?.body))).toEqual({ confirm: true })
  })

  it('uses the existing reject endpoint without submitting a job', async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response('{"status":"rejected"}', { status: 200 }),
    )
    vi.stubGlobal('fetch', fetchMock)

    await expect(rejectOptimizationProposal('conversation-1', 'approval-2')).resolves.toEqual({
      status: 'rejected',
    })
    expect(fetchMock.mock.calls[0][0]).toBe(
      '/api/ai/conversations/conversation-1/optimization-approvals/approval-2/reject',
    )
    expect(fetchMock.mock.calls[0][1]).toMatchObject({ method: 'POST' })
  })
})
