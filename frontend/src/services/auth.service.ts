import api from './api'
import { tokenStorage } from '@/lib/token-storage'

export interface LoginRequest {
  email: string
  password: string
}

/** Self-registration. The server assigns the role; clients cannot choose one. */
export interface RegisterRequest {
  full_name: string
  email: string
  password: string
}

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

export interface Token {
  access_token: string
  refresh_token: string
  token_type: string
}

const authService = {
  async login(data: LoginRequest): Promise<Token> {
    const response = await api.post<Token>('/auth/login', data)
    return response.data
  },

  async register(data: RegisterRequest): Promise<User> {
    const response = await api.post<User>('/auth/register', data)
    return response.data
  },

  /** Revoke the refresh token on the server, then forget both tokens locally. */
  async logout(): Promise<void> {
    const refreshToken = tokenStorage.getRefresh()
    try {
      if (refreshToken) {
        await api.post('/auth/logout', { refresh_token: refreshToken })
      }
    } finally {
      tokenStorage.clear()
    }
  },

  async getCurrentUser(): Promise<User> {
    const response = await api.get<User>('/auth/me')
    return response.data
  },

  async forgotPassword(email: string): Promise<void> {
    await api.post('/auth/forgot-password', { email })
  },

  async resetPassword(token: string, password: string): Promise<void> {
    await api.post('/auth/reset-password', { token, new_password: password })
  },

  async verifyEmail(token: string): Promise<void> {
    await api.post('/auth/verify-email', { token })
  },

  async resendVerification(): Promise<{ message: string }> {
    const response = await api.post<{ message: string }>('/auth/resend-verification')
    return response.data
  },
}

export default authService
