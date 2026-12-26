const API_ROOT = (import.meta.env.VITE_API_URL || '').replace(/\/+$/, '')
// Render's free web service can need close to a minute to wake after inactivity.
const API_TIMEOUT_MS = 65_000
const RETRY_DELAY_MS = 1_500
let desktopApiRoot: Promise<string> | undefined
let warnedRelativeApiRoot = false

export type ApiError = Error & { status?: number }

function apiRoot(): Promise<string> {
  if (API_ROOT) return Promise.resolve(API_ROOT)
  if (!window.stockwiseDesktop) {
    if (
      !warnedRelativeApiRoot &&
      typeof window !== 'undefined' &&
      !['localhost', '127.0.0.1'].includes(window.location.hostname) &&
      import.meta.env.PROD
    ) {
      warnedRelativeApiRoot = true
      console.info(
        'Stockwise API: VITE_API_URL is empty; using relative paths. Confirm your host proxies /api/* and /health to the backend.'
      )
    }
    return Promise.resolve('')
  }
  desktopApiRoot ??= window.stockwiseDesktop.getApiBaseUrl().then(url => url.replace(/\/+$/, ''))
  return desktopApiRoot
}

function waitWithSignal(ms: number, signal?: AbortSignal | null): Promise<void> {
  return new Promise((resolve, reject) => {
    if (signal?.aborted) {
      reject(signal.reason ?? new DOMException('Aborted', 'AbortError'))
      return
    }
    const timer = setTimeout(() => {
      signal?.removeEventListener('abort', onAbort)
      resolve()
    }, ms)
    const onAbort = () => {
      clearTimeout(timer)
      reject(signal?.reason ?? new DOMException('Aborted', 'AbortError'))
    }
    signal?.addEventListener('abort', onAbort, { once: true })
  })
}

function isIdempotentMethod(method?: string): boolean {
  const normalized = (method || 'GET').toUpperCase()
  return normalized === 'GET' || normalized === 'HEAD'
}

export function fallbackMessageForStatus(status: number, cleanPath: string): string {
  switch (status) {
    case 400:
    case 422:
      return 'The request could not be processed. Please check your input and try again.'
    case 401:
      return cleanPath === '/api/auth/login'
        ? 'Incorrect email or password.'
        : 'Your session has expired. Please sign in again.'
    case 403:
      return 'You do not have permission to perform this action.'
    case 404:
      return 'The requested resource was not found.'
    case 429:
      return 'Too many requests. Wait a minute, then try again.'
    case 502:
      return 'The gateway could not reach the backend service. Please try again in a moment.'
    case 503:
      return 'Service or database is temporarily unavailable. Please retry momentarily.'
    case 504:
      return 'The backend took too long to wake up or respond. Please try again in a moment.'
    case 500:
      return 'An unexpected server error occurred. Please try again in a moment.'
    default:
      return `The request failed (${status}). Please try again.`
  }
}

let inMemoryToken: string | null = null
let sessionGeneration = 0
let refreshRequest: Promise<string | null | false> | null = null

export const getToken = (): string | null => {
  return inMemoryToken
}

export const setSession = (access: string) => {
  sessionGeneration += 1
  inMemoryToken = access
}

export const clearSession = () => {
  sessionGeneration += 1
  inMemoryToken = null
  refreshRequest = null
}

function createCombinedSignal(callerSignal?: AbortSignal | null, timeoutMs = API_TIMEOUT_MS) {
  const controller = new AbortController()
  let timedOut = false
  const onCallerAbort = () => controller.abort(callerSignal?.reason)
  if (callerSignal) {
    if (callerSignal.aborted) {
      controller.abort(callerSignal.reason)
    } else {
      callerSignal.addEventListener('abort', onCallerAbort, { once: true })
    }
  }
  const timeout = setTimeout(() => {
    timedOut = true
    controller.abort()
  }, timeoutMs)
  return {
    signal: controller.signal,
    didTimeout: () => timedOut,
    cleanup: () => {
      clearTimeout(timeout)
      callerSignal?.removeEventListener('abort', onCallerAbort)
    }
  }
}

function readableError(value: unknown): string | null {
  if (typeof value === 'string' && value.trim()) return value.trim()
  if (Array.isArray(value)) {
    const messages = value.map(readableError).filter((message): message is string => Boolean(message))
    return messages.length ? messages.join(' ') : null
  }
  if (value && typeof value === 'object') {
    const record = value as Record<string, unknown>
    for (const key of ['message', 'msg', 'detail', 'error']) {
      const message = readableError(record[key])
      if (message) return message
    }
  }
  return null
}

async function send(path: string, init: RequestInit, token = getToken()): Promise<Response> {
  const headers = new Headers(init.headers)
  if (token) {
    headers.set('Authorization', `Bearer ${token}`)
  }
  if (init.body && !(init.body instanceof FormData)) {
    headers.set('Content-Type', 'application/json')
  }

  const combined = createCombinedSignal(init.signal)
  try {
    const root = await apiRoot()
    return await fetch(`${root}${path}`, {
      ...init,
      signal: combined.signal,
      headers,
      credentials: 'include' // Always transmit HTTP cookies in real time (Zero localStorage)
    })
  } catch (error) {
    if (init.signal?.aborted) {
      throw error
    }
    if (combined.didTimeout() || (error instanceof DOMException && error.name === 'AbortError')) {
      throw new Error('The server took too long to respond. Please try again.')
    }
    throw new Error('Unable to reach the server. Please check that the backend is running and try again.')
  } finally {
    combined.cleanup()
  }
}

async function refreshAccessToken(): Promise<string | null | false> {
  if (!refreshRequest) {
    const generation = sessionGeneration
    const currentRefresh = (async () => {
      let response: Response
      const combined = createCombinedSignal(undefined)
      try {
        const root = await apiRoot()
        response = await fetch(`${root}/api/auth/refresh`, {
          method: 'POST', credentials: 'include', signal: combined.signal,
        })
      } catch {
        return false
      } finally {
        combined.cleanup()
      }
      if (generation !== sessionGeneration) return false
      if (!response.ok) return response.status === 401 ? null : false
      const payload = await response.json().catch(() => null)
      if (generation !== sessionGeneration) return false
      if (typeof payload?.access_token !== 'string') return null
      setSession(payload.access_token)
      return payload.access_token
    })().finally(() => {
      if (refreshRequest === currentRefresh) refreshRequest = null
    })
    refreshRequest = currentRefresh
  }
  return refreshRequest
}

export async function apiResponse(path: string, init: RequestInit = {}): Promise<Response> {
  const genAtStart = sessionGeneration
  let response = await send(path, init)
  if ((response.status === 502 || response.status === 504) && isIdempotentMethod(init.method)) {
    await waitWithSignal(RETRY_DELAY_MS, init.signal)
    response = await send(path, init)
  }
  const cleanPath = path.split('?')[0].replace(/\/+$/, '')
  const authRoute = ['/api/auth/login', '/api/auth/refresh', '/api/auth/logout'].includes(cleanPath)
  if (response.status === 401 && !authRoute && genAtStart === sessionGeneration) {
    const genBeforeRefresh = sessionGeneration
    const refreshedToken = await refreshAccessToken()
    if (typeof refreshedToken === 'string' && genBeforeRefresh + 1 === sessionGeneration && inMemoryToken === refreshedToken) {
      response = await send(path, init, refreshedToken)
    } else if (refreshedToken === null && genBeforeRefresh === sessionGeneration) {
      clearSession()
      window.dispatchEvent(new Event('session-expired'))
    }
  }

  if (!response.ok) {
    const text = await response.text().catch(() => '')
    let payload: any = null
    try {
      payload = JSON.parse(text)
    } catch {
      payload = null
    }
    let message = readableError(payload?.error) || readableError(payload?.detail) || readableError(payload?.message)

    if (!message && text) {
      if (text.includes('FUNCTION_INVOCATION_FAILED')) {
        message = 'The backend failed to start. Please check the backend service logs and environment variables.'
      } else if (!text.includes('<html') && text.length < 250) {
        message = text
      }
    }

    const fallback = fallbackMessageForStatus(response.status, cleanPath)

    const err = new Error(message || fallback) as ApiError
    err.status = response.status
    throw err
  }
  return response
}

export async function api<T>(path: string, init: RequestInit = {}): Promise<T> {
  const response = await apiResponse(path, init)
  if (response.status === 204) return undefined as T
  const payload = await response.json().catch(() => null)
  return payload as T
}
