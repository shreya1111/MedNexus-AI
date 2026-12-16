import { beforeEach, describe, expect, it, vi } from 'vitest'
import axios, { AxiosAdapter, AxiosResponse, InternalAxiosRequestConfig } from 'axios'
import api, { setSessionExpiredHandler } from './api'
import { tokenStorage } from '@/lib/token-storage'

type Handler = (config: InternalAxiosRequestConfig) => { status: number; data?: unknown }

/** Route every request (api instance and the bare axios used for refresh) to `handler`. */
function mockServer(handler: Handler) {
  const calls: InternalAxiosRequestConfig[] = []
  const adapter: AxiosAdapter = async (config) => {
    calls.push(config)
    const { status, data } = handler(config)
    const response = { data, status, statusText: '', headers: {}, config } as AxiosResponse
    if (status >= 400) {
      const error = Object.assign(new Error(`HTTP ${status}`), { isAxiosError: true, config, response })
      throw error
    }
    return response
  }
  api.defaults.adapter = adapter
  axios.defaults.adapter = adapter
  return calls
}

const urlOf = (c: InternalAxiosRequestConfig) => c.url ?? ''

describe('api client', () => {
  beforeEach(() => {
    localStorage.clear()
    setSessionExpiredHandler(() => {})
  })

  it('attaches the bearer token', async () => {
    tokenStorage.set('access-1', 'refresh-1')
    const calls = mockServer(() => ({ status: 200, data: {} }))

    await api.get('/profile')

    expect(calls[0].headers.Authorization).toBe('Bearer access-1')
  })

  it('refreshes once when several requests fail with 401 at the same time', async () => {
    tokenStorage.set('old-access', 'refresh-1')
    let refreshes = 0
    const calls = mockServer((config) => {
      if (urlOf(config).includes('/auth/refresh')) {
        refreshes += 1
        return { status: 200, data: { access_token: 'new-access', refresh_token: 'refresh-2' } }
      }
      return config.headers.Authorization === 'Bearer new-access'
        ? { status: 200, data: { ok: true } }
        : { status: 401, data: { error: 'expired' } }
    })

    const results = await Promise.all([api.get('/a'), api.get('/b'), api.get('/c')])

    expect(results.map((r) => r.data)).toEqual([{ ok: true }, { ok: true }, { ok: true }])
    // Refresh tokens are single-use: a second refresh with the same token would revoke the session.
    expect(refreshes).toBe(1)
    expect(calls.filter((c) => urlOf(c).includes('/auth/refresh'))).toHaveLength(1)
    expect(tokenStorage.getAccess()).toBe('new-access')
    expect(tokenStorage.getRefresh()).toBe('refresh-2')
  })

  it('does not try to refresh when login itself returns 401', async () => {
    tokenStorage.set('a', 'r')
    const calls = mockServer(() => ({ status: 401, data: { error: 'Invalid email or password' } }))

    await expect(api.post('/auth/login', { email: 'x@y.z', password: 'p' })).rejects.toThrow(
      'Invalid email or password',
    )
    expect(calls).toHaveLength(1)
    expect(tokenStorage.getAccess()).toBe('a') // untouched
  })

  it('clears the session and notifies when the refresh fails', async () => {
    tokenStorage.set('old', 'bad-refresh')
    const expired = vi.fn()
    setSessionExpiredHandler(expired)
    // jsdom cannot navigate; make the redirect observable.
    const assign = vi.fn()
    Object.defineProperty(window, 'location', {
      value: { ...window.location, pathname: '/dashboard', assign },
      writable: true,
    })
    mockServer((config) =>
      urlOf(config).includes('/auth/refresh') ? { status: 401, data: {} } : { status: 401, data: {} },
    )

    await expect(api.get('/profile')).rejects.toThrow('session has expired')

    expect(tokenStorage.getAccess()).toBeNull()
    expect(tokenStorage.getRefresh()).toBeNull()
    expect(expired).toHaveBeenCalledOnce()
    expect(assign).toHaveBeenCalledWith('/login')
  })

  it('surfaces the server error message', async () => {
    mockServer(() => ({ status: 422, data: { error: 'Email already registered', details: null } }))
    await expect(api.post('/auth/register', {})).rejects.toThrow('Email already registered')
  })

  it('gives a readable message when the server is unreachable', async () => {
    api.defaults.adapter = async (config) => {
      throw Object.assign(new Error('Network Error'), { isAxiosError: true, config, response: undefined })
    }
    await expect(api.get('/x')).rejects.toThrow('Cannot reach the server')
  })
})
