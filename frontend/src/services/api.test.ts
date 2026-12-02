import { afterEach, describe, expect, it, vi } from 'vitest'
import { clearApiResponseCache, getCachedJson } from './api'

afterEach(() => {
  vi.unstubAllGlobals()
  clearApiResponseCache()
})

describe('GET request cache and deduplication', () => {
  it('shares an in-flight request and caches successful JSON responses', async () => {
    let resolveResponse!: (response: Response) => void
    const responsePromise = new Promise<Response>(resolve => {
      resolveResponse = resolve
    })
    const fetchMock = vi.fn(() => responsePromise)
    vi.stubGlobal('fetch', fetchMock)

    const first = getCachedJson<{ value: number }>('/api/test', { ttlMs: 1000 })
    const second = getCachedJson<{ value: number }>('/api/test', { ttlMs: 1000 })
    expect(fetchMock).toHaveBeenCalledTimes(1)

    resolveResponse(new Response('{"value":7}', { status: 200 }))
    await expect(Promise.all([first, second])).resolves.toEqual([
      { value: 7 },
      { value: 7 },
    ])
    await expect(getCachedJson('/api/test', { ttlMs: 1000 })).resolves.toEqual({
      value: 7,
    })
    expect(fetchMock).toHaveBeenCalledTimes(1)
  })

  it('aborts only after every consumer has cancelled', async () => {
    let resolveResponse!: (response: Response) => void
    let requestSignal: AbortSignal | undefined
    const responsePromise = new Promise<Response>(resolve => {
      resolveResponse = resolve
    })
    const fetchMock = vi.fn((_url: string, options?: RequestInit) => {
      requestSignal = options?.signal as AbortSignal
      return responsePromise
    })
    vi.stubGlobal('fetch', fetchMock)

    const firstController = new AbortController()
    const secondController = new AbortController()
    const first = getCachedJson('/api/shared', { signal: firstController.signal })
    const second = getCachedJson('/api/shared', { signal: secondController.signal })

    firstController.abort()
    await expect(first).rejects.toMatchObject({ name: 'AbortError' })
    expect(requestSignal?.aborted).toBe(false)

    resolveResponse(new Response('{"ok":true}', { status: 200 }))
    await expect(second).resolves.toEqual({ ok: true })
  })

  it('starts a new request when the previous shared request was aborted', async () => {
    const requestResolvers: Array<(response: Response) => void> = []
    const requestSignals: AbortSignal[] = []
    const fetchMock = vi.fn((_url: string, options?: RequestInit) =>
      new Promise<Response>((resolve, reject) => {
        const requestSignal = options?.signal as AbortSignal
        requestSignals.push(requestSignal)
        requestResolvers.push(resolve)
        requestSignal.addEventListener(
          'abort',
          () => reject(new DOMException('Aborted', 'AbortError')),
          { once: true },
        )
      }),
    )
    vi.stubGlobal('fetch', fetchMock)

    const firstController = new AbortController()
    const first = getCachedJson('/api/retry', { signal: firstController.signal })
    const firstResult = expect(first).rejects.toMatchObject({ name: 'AbortError' })
    firstController.abort()

    const second = getCachedJson('/api/retry')
    expect(fetchMock).toHaveBeenCalledTimes(2)
    expect(requestSignals[1].aborted).toBe(false)

    requestResolvers[1](new Response('{"ok":true}', { status: 200 }))
    await firstResult
    await expect(second).resolves.toEqual({ ok: true })
  })
})
