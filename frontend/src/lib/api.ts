const API_ROOT = (import.meta.env.VITE_API_URL || '').replace(/\/+$/, '')
const DEFAULT_API_TIMEOUT_MS = 35_000
const HEAVY_API_TIMEOUT_MS = 120_000
const RETRY_DELAY_MS = 1_500
let desktopApiRoot: Promise<string> | undefined
let warnedRelativeApiRoot = false

export type ApiError = Error & { status?: number }
export type ApiRequestInit = RequestInit & { timeoutMs?: number }

type CacheEntry = { value: unknown; expiresAt: number; generation: number }
type InFlightEntry = { promise: Promise<unknown>; generation: number }
const responseCache = new Map<string, CacheEntry>()
const inFlightGets = new Map<string, InFlightEntry>()

function cleanEndpointPath(path: string): string {
  return path.split('?')[0].replace(/\/+$/, '')
}

function isHeavyRoute(path: string): boolean {
  const clean = cleanEndpointPath(path)
  return (
    clean.includes('/upload') ||
    clean.includes('/import') ||
    clean.includes('/forecasts/generate') ||
    clean.includes('/insights/refresh')
  )
}

function resolveTimeoutMs(path: string, explicitTimeoutMs?: number): number {
  if (typeof explicitTimeoutMs === 'number' && Number.isFinite(explicitTimeoutMs) && explicitTimeoutMs > 0) {
    return explicitTimeoutMs
  }
  return isHeavyRoute(path) ? HEAVY_API_TIMEOUT_MS : DEFAULT_API_TIMEOUT_MS
}

function isOffline(): boolean {
  return typeof navigator !== 'undefined' && navigator.onLine === false
}

function isRawBody(body: BodyInit): boolean {
  return (
    body instanceof FormData ||
    body instanceof URLSearchParams ||
    body instanceof Blob ||
    body instanceof ArrayBuffer ||
    ArrayBuffer.isView(body)
  )
}

function abortReason(signal?: AbortSignal | null): unknown {
  return signal?.reason ?? new DOMException('Aborted', 'AbortError')
}

function raceWithSignal<T>(promise: Promise<T>, signal?: AbortSignal | null): Promise<T> {
  if (!signal) return promise
  if (signal.aborted) return Promise.reject(abortReason(signal))
  return new Promise<T>((resolve, reject) => {
    const onAbort = () => reject(abortReason(signal))
    signal.addEventListener('abort', onAbort, { once: true })
    promise.then(
      value => {
        signal.removeEventListener('abort', onAbort)
        resolve(value)
      },
      err => {
        signal.removeEventListener('abort', onAbort)
        reject(err)
      }
    )
  })
}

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

export const invalidateApiCache = (prefix?: string) => {
  if (!prefix) {
    responseCache.clear()
    inFlightGets.clear()
    return
  }
  for (const key of Array.from(responseCache.keys())) {
    if (key.startsWith(prefix)) responseCache.delete(key)
  }
  for (const key of Array.from(inFlightGets.keys())) {
    if (key.startsWith(prefix)) inFlightGets.delete(key)
  }
}

export const setSession = (access: string) => {
  sessionGeneration += 1
  inMemoryToken = access
  invalidateApiCache()
}

export const clearSession = () => {
  sessionGeneration += 1
  inMemoryToken = null
  refreshRequest = null
  invalidateApiCache()
}

function createCombinedSignal(callerSignal?: AbortSignal | null, timeoutMs = DEFAULT_API_TIMEOUT_MS) {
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

async function send(path: string, init: ApiRequestInit, token = getToken()): Promise<Response> {
  const { timeoutMs, ...fetchInit } = init
  const headers = new Headers(fetchInit.headers)
  if (token) {
    headers.set('Authorization', `Bearer ${token}`)
  }
  if (fetchInit.body && !headers.has('Content-Type') && !isRawBody(fetchInit.body)) {
    headers.set('Content-Type', 'application/json')
  }

  if (fetchInit.signal?.aborted) {
    throw abortReason(fetchInit.signal)
  }
  if (isOffline()) {
    throw new Error('You appear to be offline. Please check your internet connection and try again.')
  }

  const combined = createCombinedSignal(fetchInit.signal, resolveTimeoutMs(path, timeoutMs))
  try {
    const root = await apiRoot()
    return await fetch(`${root}${path}`, {
      ...fetchInit,
      signal: combined.signal,
      headers,
      credentials: 'include' // Always transmit HTTP cookies in real time (Zero localStorage)
    })
  } catch (error) {
    if (fetchInit.signal?.aborted) {
      throw error
    }
    if (combined.didTimeout() || (error instanceof DOMException && error.name === 'AbortError')) {
      throw new Error('The request timed out while waiting for the server. Please try again.')
    }
    if (isOffline()) {
      throw new Error('You appear to be offline. Please check your internet connection and try again.')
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
      if (isOffline()) return false
      let response: Response
      const combined = createCombinedSignal(undefined, DEFAULT_API_TIMEOUT_MS)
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
      if (!response.ok) return (response.status === 401 || response.status === 403) ? null : false
      const payload: unknown = await response.json().catch(() => null)
      if (generation !== sessionGeneration) return false
      const token =
        payload && typeof payload === 'object' && 'access_token' in payload
          ? (payload as Record<string, unknown>).access_token
          : null
      if (typeof token !== 'string') return null
      setSession(token)
      return token
    })().finally(() => {
      if (refreshRequest === currentRefresh) refreshRequest = null
    })
    refreshRequest = currentRefresh
  }
  return refreshRequest
}

export async function apiResponse(path: string, init: ApiRequestInit = {}): Promise<Response> {
  const genAtStart = sessionGeneration
  const cleanPath = cleanEndpointPath(path)
  let response = await send(path, init)
  if ((response.status === 502 || response.status === 504) && isIdempotentMethod(init.method)) {
    if (typeof window !== 'undefined' && typeof CustomEvent !== 'undefined') {
      window.dispatchEvent(
        new CustomEvent('api-retry', {
          detail: { path: cleanPath, status: response.status, attempt: 1 }
        })
      )
    }
    await waitWithSignal(RETRY_DELAY_MS, init.signal)
    response = await send(path, init)
  }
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
    let payload: unknown = null
    try {
      payload = JSON.parse(text) as unknown
    } catch {
      payload = null
    }
    const payloadRecord = payload && typeof payload === 'object' ? (payload as Record<string, unknown>) : null
    let message =
      readableError(payloadRecord?.error) ||
      readableError(payloadRecord?.detail) ||
      readableError(payloadRecord?.message)

    if (!message && text) {
      if (text.includes('FUNCTION_INVOCATION_FAILED')) {
        message = 'The backend failed to start. Please check the backend service logs and environment variables.'
      } else if (!text.toLowerCase().includes('<html') && text.length < 250) {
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

export async function api<T>(path: string, init: ApiRequestInit = {}): Promise<T> {
  const response = await apiResponse(path, init)
  if (response.status === 204) return undefined as T
  const text = await response.text()
  if (!text.trim()) return null as T
  try {
    return JSON.parse(text) as T
  } catch {
    throw new Error('Received an invalid response from the server. Please try again.')
  }
}

export async function cachedGet<T>(path: string, ttlMs = 30_000, signal?: AbortSignal): Promise<T> {
  if (signal?.aborted) throw abortReason(signal)
  const generation = sessionGeneration
  const now = Date.now()
  const cached = responseCache.get(path)
  if (cached && cached.generation === generation && cached.expiresAt > now) {
    return cached.value as T
  }
  const existing = inFlightGets.get(path)
  if (existing && existing.generation === generation) {
    return raceWithSignal(existing.promise as Promise<T>, signal)
  }
  const entry: InFlightEntry = {
    generation,
    promise: api<T>(path)
      .then(value => {
        if (generation === sessionGeneration && ttlMs > 0) {
          responseCache.set(path, { value, expiresAt: Date.now() + ttlMs, generation })
        }
        return value
      })
      .finally(() => {
        if (inFlightGets.get(path) === entry) {
          inFlightGets.delete(path)
        }
      })
  }
  inFlightGets.set(path, entry)
  return raceWithSignal(entry.promise as Promise<T>, signal)
}
