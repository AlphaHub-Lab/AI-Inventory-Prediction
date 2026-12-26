import { afterEach, describe, expect, it, vi } from 'vitest'
import { api, clearSession, fallbackMessageForStatus, setSession } from './api'

afterEach(() => {
  vi.restoreAllMocks()
  vi.useRealTimers()
  clearSession()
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
})
