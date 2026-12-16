/**
 * Single place that reads and writes the auth tokens.
 *
 * Tokens live in localStorage so a page reload keeps the session. This is the
 * usual SPA trade-off: any XSS could read them, which is why the app ships a
 * strict Content-Security-Policy (see nginx.conf) and never renders raw HTML.
 */

const ACCESS_KEY = 'access_token'
const REFRESH_KEY = 'refresh_token'

export const tokenStorage = {
  getAccess: (): string | null => localStorage.getItem(ACCESS_KEY),
  getRefresh: (): string | null => localStorage.getItem(REFRESH_KEY),

  set(access: string, refresh?: string | null): void {
    localStorage.setItem(ACCESS_KEY, access)
    if (refresh) localStorage.setItem(REFRESH_KEY, refresh)
  },

  clear(): void {
    localStorage.removeItem(ACCESS_KEY)
    localStorage.removeItem(REFRESH_KEY)
  },
}
