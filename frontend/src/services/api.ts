import axios, { AxiosError, InternalAxiosRequestConfig } from 'axios'
import { tokenStorage } from '@/lib/token-storage'

/**
 * API base URL. Defaults to a same-origin path so the app works behind the
 * reverse proxy (nginx forwards /api to the backend) and under the Vite dev
 * server (which proxies /api too). Set VITE_API_URL to call another origin.
 */
export const API_BASE_URL: string = import.meta.env.VITE_API_URL || '/api/v1'

const api = axios.create({
  baseURL: API_BASE_URL,
  headers: { 'Content-Type': 'application/json' },
  timeout: 30000,
})

/** Called when the session can no longer be refreshed (set by the auth store). */
let onSessionExpired: () => void = () => {}
export function setSessionExpiredHandler(handler: () => void): void {
  onSessionExpired = handler
}

api.interceptors.request.use((config: InternalAxiosRequestConfig) => {
  const token = tokenStorage.getAccess()
  if (token && config.headers) {
    config.headers.Authorization = `Bearer ${token}`
  }
  return config
})

/**
 * One refresh at a time.
 *
 * Refresh tokens are single-use: the server rotates them and treats a replayed
 * token as theft (revoking every session). When several requests fail with 401
 * together they must therefore share one refresh call instead of each sending
 * the same refresh token.
 */
let refreshInFlight: Promise<string> | null = null

async function refreshAccessToken(): Promise<string> {
  const refreshToken = tokenStorage.getRefresh()
  if (!refreshToken) throw new Error('No refresh token')

  // Plain axios (not `api`) so this call skips the interceptors below.
  const response = await axios.post(
    `${API_BASE_URL}/auth/refresh`,
    { refresh_token: refreshToken },
    { headers: { 'Content-Type': 'application/json' }, timeout: 30000 },
  )
  const { access_token, refresh_token } = response.data as {
    access_token: string
    refresh_token?: string
  }
  tokenStorage.set(access_token, refresh_token)
  return access_token
}

function getSharedRefresh(): Promise<string> {
  if (!refreshInFlight) {
    refreshInFlight = refreshAccessToken().finally(() => {
      refreshInFlight = null
    })
  }
  return refreshInFlight
}

type RetriableConfig = InternalAxiosRequestConfig & { _retry?: boolean }

const AUTH_ENDPOINTS = ['/auth/login', '/auth/register', '/auth/refresh', '/auth/forgot-password', '/auth/reset-password']

function isAuthEndpoint(url?: string): boolean {
  return !!url && AUTH_ENDPOINTS.some((path) => url.includes(path))
}

function messageFrom(error: AxiosError): string {
  const data = error.response?.data as { error?: string; message?: string; detail?: unknown } | undefined
  if (data?.error) return data.error
  if (data?.message) return data.message
  if (typeof data?.detail === 'string') return data.detail
  if (error.code === 'ECONNABORTED') return 'The request timed out. Please try again.'
  if (!error.response) return 'Cannot reach the server. Check your connection.'
  return error.message || 'An error occurred'
}

api.interceptors.response.use(
  (response) => response,
  async (error: AxiosError) => {
    const original = error.config as RetriableConfig | undefined

    // A 401 on an auth endpoint means bad credentials, not an expired session.
    if (error.response?.status === 401 && original && !original._retry && !isAuthEndpoint(original.url)) {
      original._retry = true
      try {
        const accessToken = await getSharedRefresh()
        if (original.headers) original.headers.Authorization = `Bearer ${accessToken}`
        return api(original)
      } catch {
        tokenStorage.clear()
        onSessionExpired()
        if (!window.location.pathname.startsWith('/login')) {
          window.location.assign('/login')
        }
        return Promise.reject(new Error('Your session has expired. Please sign in again.'))
      }
    }

    return Promise.reject(new Error(messageFrom(error)))
  },
)

export default api
