import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useNavigate } from 'react-router-dom'
import authService from '@/services/auth.service'
import { useAuthStore } from '@/stores/auth-store'
import { useNotificationStore } from '@/stores/notification-store'

export function useLogin() {
  const navigate = useNavigate()
  const { setUser, setTokens, clearAuth } = useAuthStore()
  const { addNotification } = useNotificationStore()
  const queryClient = useQueryClient()

  return useMutation({
    mutationFn: authService.login,
    onSuccess: async (data) => {
      setTokens(data.access_token, data.refresh_token)

      try {
        const user = await authService.getCurrentUser()
        setUser(user)
        queryClient.setQueryData(['currentUser'], user)
        addNotification({
          type: 'success',
          title: 'Welcome back!',
          description: 'You have successfully logged in.',
        })
        navigate('/dashboard')
      } catch {
        clearAuth()
        addNotification({
          type: 'error',
          title: 'Login failed',
          description: 'Could not load your account. Please try again.',
        })
      }
    },
    onError: (error: Error) => {
      addNotification({
        type: 'error',
        title: 'Login failed',
        description: error.message || 'Invalid email or password.',
      })
    },
  })
}

export function useRegister() {
  const navigate = useNavigate()
  const { addNotification } = useNotificationStore()

  return useMutation({
    mutationFn: authService.register,
    onSuccess: () => {
      addNotification({
        type: 'success',
        title: 'Account created',
        description: 'We sent a verification link to your email. You can sign in now.',
      })
      navigate('/login')
    },
    onError: (error: Error) => {
      addNotification({
        type: 'error',
        title: 'Registration failed',
        description: error.message || 'Failed to create account.',
      })
    },
  })
}

export function useLogout() {
  const navigate = useNavigate()
  const { clearAuth } = useAuthStore()
  const { addNotification } = useNotificationStore()
  const queryClient = useQueryClient()

  return useMutation({
    mutationFn: authService.logout,
    onSettled: () => {
      clearAuth()
      queryClient.clear()
      navigate('/login')
      addNotification({
        type: 'info',
        title: 'Logged out',
        description: 'You have been logged out successfully.',
      })
    },
  })
}

export function useCurrentUser() {
  const { isAuthenticated, user } = useAuthStore()

  return useQuery({
    queryKey: ['currentUser'],
    queryFn: authService.getCurrentUser,
    enabled: isAuthenticated && !user,
    staleTime: 5 * 60 * 1000,
    retry: 1,
  })
}

export function useForgotPassword() {
  const { addNotification } = useNotificationStore()

  return useMutation({
    mutationFn: authService.forgotPassword,
    onSuccess: () => {
      addNotification({
        type: 'success',
        title: 'Check your email',
        description: 'If an account exists for that address, a reset link is on its way.',
      })
    },
    onError: (error: Error) => {
      addNotification({
        type: 'error',
        title: 'Could not send the email',
        description: error.message,
      })
    },
  })
}

export function useResetPassword() {
  const navigate = useNavigate()
  const { addNotification } = useNotificationStore()

  return useMutation({
    mutationFn: ({ token, password }: { token: string; password: string }) =>
      authService.resetPassword(token, password),
    onSuccess: () => {
      addNotification({
        type: 'success',
        title: 'Password updated',
        description: 'Your password has been reset. Please sign in.',
      })
      navigate('/login')
    },
    onError: (error: Error) => {
      addNotification({
        type: 'error',
        title: 'Password reset failed',
        description: error.message,
      })
    },
  })
}

export function useVerifyEmail() {
  const queryClient = useQueryClient()
  const { setUser, user } = useAuthStore()

  return useMutation({
    mutationFn: authService.verifyEmail,
    onSuccess: () => {
      if (user) setUser({ ...user, is_verified: true })
      queryClient.invalidateQueries({ queryKey: ['currentUser'] })
    },
  })
}

export function useResendVerification() {
  const { addNotification } = useNotificationStore()

  return useMutation({
    mutationFn: authService.resendVerification,
    onSuccess: (data) => {
      addNotification({ type: 'success', title: 'Verification email', description: data.message })
    },
    onError: (error: Error) => {
      addNotification({ type: 'error', title: 'Could not send the email', description: error.message })
    },
  })
}
