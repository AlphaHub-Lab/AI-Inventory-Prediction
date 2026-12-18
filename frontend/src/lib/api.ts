const API_ROOT = import.meta.env.VITE_API_URL || ''
// Render's free web service can need close to a minute to wake after inactivity.
const API_TIMEOUT_MS = 65_000
let desktopApiRoot: Promise<string> | undefined

function apiRoot(): Promise<string> {
  if (API_ROOT) return Promise.resolve(API_ROOT)
  if (!window.stockwiseDesktop) return Promise.resolve('')
  desktopApiRoot ??= window.stockwiseDesktop.getApiBaseUrl()
  return desktopApiRoot
}

let inMemoryToken: string | null = null
let refreshRequest: Promise<string | null | false> | null = null

export const getToken = (): string | null => {
  return inMemoryToken
}

export const setSession = (access: string) => {
  inMemoryToken = access
}

export const clearSession = () => {
  inMemoryToken = null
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

  try {
    const root = await apiRoot()
    const controller = new AbortController()
    const timeout = setTimeout(() => controller.abort(), API_TIMEOUT_MS)
    try {
      return await fetch(`${root}${path}`, {
        ...init,
        signal: controller.signal,
        headers,
        credentials: 'include' // Always transmit HTTP cookies in real time (Zero localStorage)
      })
    } finally {
      clearTimeout(timeout)
    }
  } catch (error) {
    if (error instanceof DOMException && error.name === 'AbortError') {
      throw new Error('The server took too long to respond. Please try again.')
    }
    throw new Error('Unable to reach the server. Please check that the backend is running and try again.')
  }
}

async function refreshAccessToken(): Promise<string | null | false> {
  if (!refreshRequest) {
    refreshRequest = (async () => {
      let response: Response
      try {
        const root = await apiRoot()
        const controller = new AbortController()
        const timeout = setTimeout(() => controller.abort(), API_TIMEOUT_MS)
        try {
          response = await fetch(`${root}/api/auth/refresh`, {
            method: 'POST', credentials: 'include', signal: controller.signal,
          })
        } finally {
          clearTimeout(timeout)
        }
      } catch {
        return false
      }
      if (!response.ok) return response.status === 401 ? null : false
      const payload = await response.json().catch(() => null)
      if (typeof payload?.access_token !== 'string') return null
      setSession(payload.access_token)
      return payload.access_token
    })().finally(() => { refreshRequest = null })
  }
  return refreshRequest
}

export async function apiResponse(path: string, init: RequestInit = {}): Promise<Response> {
  let response = await send(path, init)
  const authRoute = ['/api/auth/login', '/api/auth/refresh', '/api/auth/logout'].includes(path)
  if (response.status === 401 && !authRoute) {
    const refreshedToken = await refreshAccessToken()
    if (typeof refreshedToken === 'string') {
      response = await send(path, init, refreshedToken)
    } else if (refreshedToken === null) {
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
        message = 'The backend failed to start. Please check the Render service logs and environment variables.'
      } else if (!text.includes('<html') && text.length < 250) {
        message = text
      }
    }

    const fallback =
      response.status === 429
        ? 'Too many sign-in attempts. Wait a minute, then try again.'
        : response.status === 401
        ? 'Incorrect email or password.'
        : response.status === 500 || response.status === 503
        ? 'Database connection error. Please check the Render service DATABASE_URL configuration.'
        : `The request failed (${response.status}). Please try again.`

    throw new Error(message || fallback)
  }
  return response
}

export async function api<T>(path: string, init: RequestInit = {}): Promise<T> {
  const response = await apiResponse(path, init)
  if (response.status === 204) return undefined as T
  const payload = await response.json().catch(() => null)
  return payload as T
}
