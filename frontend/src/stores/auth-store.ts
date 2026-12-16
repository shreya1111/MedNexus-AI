import { create } from 'zustand'
import { persist } from 'zustand/middleware'
import { tokenStorage } from '@/lib/token-storage'
import { setSessionExpiredHandler } from '@/services/api'

export interface User {
  id: number
  email: string
  full_name: string
  role: 'patient' | 'doctor' | 'researcher' | 'administrator'
  is_active: boolean
  is_verified: boolean
  is_superuser: boolean
  last_login: string | null
  created_at: string
  updated_at: string
}

interface AuthState {
  user: User | null
  isAuthenticated: boolean

  setUser: (user: User | null) => void
  setTokens: (accessToken: string, refreshToken: string) => void
  clearAuth: () => void
}

/**
 * Only the user profile and the "signed in" flag are persisted here. The tokens
 * themselves are kept by `tokenStorage`, the single source the API client reads,
 * so they cannot drift apart after a token rotation.
 */
export const useAuthStore = create<AuthState>()(
  persist(
    (set) => ({
      user: null,
      isAuthenticated: !!tokenStorage.getAccess(),

      setUser: (user) => set({ user, isAuthenticated: !!user || !!tokenStorage.getAccess() }),

      setTokens: (accessToken, refreshToken) => {
        tokenStorage.set(accessToken, refreshToken)
        set({ isAuthenticated: true })
      },

      clearAuth: () => {
        tokenStorage.clear()
        set({ user: null, isAuthenticated: false })
      },
    }),
    {
      name: 'auth-storage',
      partialize: (state) => ({ user: state.user, isAuthenticated: state.isAuthenticated }),
      // A persisted "signed in" flag is only valid while tokens still exist.
      onRehydrateStorage: () => (state) => {
        if (state && !tokenStorage.getAccess()) {
          state.user = null
          state.isAuthenticated = false
        }
      },
    },
  ),
)

// When the API client gives up refreshing, drop the in-memory session too.
setSessionExpiredHandler(() => useAuthStore.getState().clearAuth())
