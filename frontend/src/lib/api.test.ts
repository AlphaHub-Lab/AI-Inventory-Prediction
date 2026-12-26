import { afterEach, describe, expect, it, vi } from 'vitest'
import { api, cachedGet, clearSession, fallbackMessageForStatus, invalidateApiCache, setSession } from './api'

afterEach(() => {
  vi.restoreAllMocks()
  vi.useRealTimers()
  clearSession()
  invalidateApiCache()
})

describe('api error classification and retry resilience', () => {
  it('returns distinct user-facing messages by HTTP status without blaming DATABASE_URL', () => {
    expect(fallbackMessageForStatus(400, '/api/products')).toMatch(/check your input/i)
    expect(fallbackMessageForStatus(422, '/api/products')).toMatch(/check your input/i)
    expect(fallbackMessageForStatus(401, '/api/auth/login')).toMatch(/Incorrect email or password/i)
    expect(fallbackMessageForStatus(401, '/api/products')).toMatch(/session has expired/i)
    expect(fallbackMessageForStatus(403, '/api/admin/overview')).toMatch(/permission/i)
    expect(fallbackMessageForStatus(404, '/api/products/999')).toMatch(/not found/i)
    expect(fallbackMessageForStatus(429, '/api/products')).toMatch(/Too many requests/i)
    expect(fallbackMessageForStatus(500, '/api/products')).not.toMatch(/DATABASE_URL|Database connection error/i)
    expect(fallbackMessageForStatus(502, '/api/health')).toMatch(/gateway/i)
    expect(fallbackMessageForStatus(503, '/api/health')).toMatch(/temporarily unavailable/i)
    expect(fallbackMessageForStatus(504, '/api/health')).toMatch(/wake up or respond/i)
  })

  it('retries an idempotent GET request once after 504 gateway timeout', async () => {
    vi.useFakeTimers()
    const fetchMock = vi
      .spyOn(globalThis, 'fetch')
      .mockResolvedValueOnce(new Response('', { status: 504 }))
      .mockResolvedValueOnce(new Response(JSON.stringify({ status: 'ok' }), { status: 200 }))

    const promise = api<{ status: string }>('/api/health')
    await vi.advanceTimersByTimeAsync(1_600)
    const result = await promise

    expect(result).toEqual({ status: 'ok' })
    expect(fetchMock).toHaveBeenCalledTimes(2)
  })

  it('does not retry a mutating POST request after 504', async () => {
    const fetchMock = vi
      .spyOn(globalThis, 'fetch')
      .mockResolvedValueOnce(new Response('', { status: 504 }))

    await expect(api('/api/products', { method: 'POST', body: JSON.stringify({ name: 'X' }) })).rejects.toThrow(
      /wake up or respond/i
    )
    expect(fetchMock).toHaveBeenCalledTimes(1)
  })

  it('guards against an in-flight token refresh writing a session after logout', async () => {
    setSession('initial-token')
    let resolveRefresh!: (res: Response) => void
    let markRefreshStarted!: () => void
    const refreshStarted = new Promise<void>(resolve => {
      markRefreshStarted = resolve
    })
    const refreshPromise = new Promise<Response>(resolve => {
      resolveRefresh = resolve
    })

    const fetchMock = vi.spyOn(globalThis, 'fetch').mockImplementation((input) => {
      const url = String(input)
      if (url.endsWith('/api/auth/refresh')) {
        markRefreshStarted()
        return refreshPromise
      }
      return Promise.resolve(new Response(JSON.stringify({ error: { message: 'expired' } }), { status: 401 }))
    })

    const req = api('/api/products').catch(() => null)
    await refreshStarted
    // User logs out while /api/auth/refresh is genuinely in flight
    clearSession()
    resolveRefresh(new Response(JSON.stringify({ access_token: 'stale-refreshed' }), { status: 200 }))
    await req

    // Verify stale token was NOT sent on a retry
    expect(fetchMock.mock.calls.filter(c => String(c[0]).endsWith('/api/products')).length).toBe(1)
  })

  it('dispatches api-retry before retrying idempotent 502/504 responses and respects caller abort', async () => {
    vi.useFakeTimers()
    const events: CustomEvent[] = []
    const onRetry = (event: Event) => events.push(event as CustomEvent)
    window.addEventListener('api-retry', onRetry)

    try {
      const fetchMock = vi
        .spyOn(globalThis, 'fetch')
        .mockResolvedValueOnce(new Response('', { status: 502 }))
        .mockResolvedValueOnce(new Response(JSON.stringify({ ok: true }), { status: 200 }))

      const req = api<{ ok: boolean }>('/api/health?x=1')
      await vi.advanceTimersByTimeAsync(1_600)
      await expect(req).resolves.toEqual({ ok: true })
      expect(fetchMock).toHaveBeenCalledTimes(2)
      expect(events).toHaveLength(1)
      expect(events[0].detail).toEqual({ path: '/api/health', status: 502, attempt: 1 })

      // Verify caller abort cancels waiting retry cleanly
      const controller = new AbortController()
      vi.spyOn(globalThis, 'fetch').mockResolvedValueOnce(new Response('', { status: 504 }))
      const abortReq = api('/api/health', { signal: controller.signal })
      const rejection = expect(abortReq).rejects.toThrow()
      await Promise.resolve()
      await Promise.resolve()
      controller.abort()
      await rejection
    } finally {
      window.removeEventListener('api-retry', onRetry)
    }
  })

  it('applies endpoint-specific timeouts (35s default, 120s heavy, custom override)', async () => {
    vi.useFakeTimers()
    const fetchMock = vi.spyOn(globalThis, 'fetch').mockImplementation((_url, init) => {
      return new Promise<Response>((_resolve, reject) => {
        init?.signal?.addEventListener('abort', () => {
          reject(new DOMException('Aborted', 'AbortError'))
        })
      })
    })

    // Custom 15s timeout
    const fastReq = api('/api/system/info', { timeoutMs: 15_000 })
    const fastCheck = expect(fastReq).rejects.toThrow(/timed out/i)
    await vi.advanceTimersByTimeAsync(15_001)
    await fastCheck

    // Default 35s timeout
    const defaultReq = api('/api/products')
    const defaultCheck = expect(defaultReq).rejects.toThrow(/timed out/i)
    await vi.advanceTimersByTimeAsync(35_001)
    await defaultCheck

    // Heavy route 120s timeout should still be pending at 60s and abort at 120s
    let heavySettled = false
    const heavyReq = api('/api/receipts/upload', { method: 'POST', body: new FormData() })
      .finally(() => { heavySettled = true })
    const heavyCheck = expect(heavyReq).rejects.toThrow(/timed out/i)
    await vi.advanceTimersByTimeAsync(60_000)
    expect(heavySettled).toBe(false)
    await vi.advanceTimersByTimeAsync(60_001)
    await heavyCheck
    expect(fetchMock).toHaveBeenCalledTimes(3)
  })

  it('reports offline status distinctly from unreachable network errors', async () => {
    const onLineSpy = vi.spyOn(window.navigator, 'onLine', 'get').mockReturnValue(false)
    const fetchMock = vi.spyOn(globalThis, 'fetch')

    await expect(api('/api/health')).rejects.toThrow(/offline/i)
    expect(fetchMock).not.toHaveBeenCalled()

    onLineSpy.mockReturnValue(true)
    fetchMock.mockRejectedValueOnce(new TypeError('Failed to fetch'))
    await expect(api('/api/health')).rejects.toThrow(/Unable to reach the server/i)
  })

  it('preserves caller Content-Type and does not force JSON for URLSearchParams or Blob', async () => {
    const fetchMock = vi
      .spyOn(globalThis, 'fetch')
      .mockImplementation(() => Promise.resolve(new Response(JSON.stringify({ ok: true }), { status: 200 })))

    await api('/api/custom', {
      method: 'POST',
      headers: { 'Content-Type': 'text/plain' },
      body: 'hello'
    })
    expect(new Headers(fetchMock.mock.calls[0][1]?.headers).get('Content-Type')).toBe('text/plain')

    await api('/api/form', {
      method: 'POST',
      body: new URLSearchParams({ a: '1' })
    })
    expect(new Headers(fetchMock.mock.calls[1][1]?.headers).get('Content-Type')).toBeNull()

    await api('/api/blob', {
      method: 'POST',
      body: new Blob(['abc'], { type: 'application/octet-stream' })
    })
    expect(new Headers(fetchMock.mock.calls[2][1]?.headers).get('Content-Type')).toBeNull()
  })

  it('throws a readable error on malformed non-empty 200 JSON and ignores uppercase HTML error pages', async () => {
    vi.spyOn(globalThis, 'fetch')
      .mockResolvedValueOnce(new Response('{invalid-json', { status: 200 }))
      .mockResolvedValueOnce(new Response('', { status: 200 }))
      .mockResolvedValueOnce(new Response('<HTML><body>Gateway Oops</body></HTML>', { status: 502 }))

    await expect(api('/api/products')).rejects.toThrow(/invalid response/i)
    await expect(api('/api/products')).resolves.toBeNull()
    await expect(api('/api/products', { method: 'POST' })).rejects.toThrow(/gateway/i)
  })

  it('treats 403 from /api/auth/refresh as an expired invalid session', async () => {
    setSession('token-1')
    const expiredListener = vi.fn()
    window.addEventListener('session-expired', expiredListener)
    try {
      vi.spyOn(globalThis, 'fetch').mockImplementation((input) => {
        if (String(input).endsWith('/api/auth/refresh')) {
          return Promise.resolve(new Response('', { status: 403 }))
        }
        return Promise.resolve(new Response('', { status: 401 }))
      })

      await expect(api('/api/products')).rejects.toThrow(/session has expired/i)
      expect(expiredListener).toHaveBeenCalledTimes(1)
    } finally {
      window.removeEventListener('session-expired', expiredListener)
    }
  })

  it('deduplicates in-flight cachedGet calls, serves within TTL, and invalidates by prefix', async () => {
    vi.useFakeTimers()
    let calls = 0
    vi.spyOn(globalThis, 'fetch').mockImplementation(() => {
      calls += 1
      return Promise.resolve(new Response(JSON.stringify({ n: calls }), { status: 200 }))
    })

    const [a, b] = await Promise.all([
      cachedGet<{ n: number }>('/api/categories', 30_000),
      cachedGet<{ n: number }>('/api/categories', 30_000)
    ])
    expect(a).toEqual({ n: 1 })
    expect(b).toEqual({ n: 1 })
    expect(calls).toBe(1)

    const c = await cachedGet<{ n: number }>('/api/categories', 30_000)
    expect(c).toEqual({ n: 1 })
    expect(calls).toBe(1)

    invalidateApiCache('/api/categories')
    const d = await cachedGet<{ n: number }>('/api/categories', 30_000)
    expect(d).toEqual({ n: 2 })
    expect(calls).toBe(2)

    await vi.advanceTimersByTimeAsync(31_000)
    const e = await cachedGet<{ n: number }>('/api/categories', 30_000)
    expect(e).toEqual({ n: 3 })
    expect(calls).toBe(3)
  })
})
