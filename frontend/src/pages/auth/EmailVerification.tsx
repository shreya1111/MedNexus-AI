import { useEffect, useRef } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { Button } from '@/components/ui/button'
import { Card, CardHeader, CardTitle, CardDescription, CardContent } from '@/components/ui/card'
import { useResendVerification, useVerifyEmail } from '@/hooks/useAuth'
import { useAuthStore } from '@/stores/auth-store'

/**
 * Landing page for the link in the verification email (/verify-email?token=...).
 * Without a token it explains the next step and lets a signed-in user request a
 * new email.
 */
export default function EmailVerification() {
  const [params] = useSearchParams()
  const token = params.get('token')
  const isAuthenticated = useAuthStore((s) => s.isAuthenticated)
  const verify = useVerifyEmail()
  const resend = useResendVerification()
  const started = useRef(false)

  useEffect(() => {
    // StrictMode runs effects twice in development; a token is single-purpose, so verify once.
    if (token && !started.current) {
      started.current = true
      verify.mutate(token)
    }
  }, [token, verify])

  return (
    <div className="animate-fade-in">
      <Card>
        <CardHeader className="text-center">
          <CardTitle className="text-headline-md">Verify your email</CardTitle>
          <CardDescription>
            {!token && 'Open the link we emailed you to confirm your address.'}
            {token && verify.isPending && 'Verifying your email address...'}
            {token && verify.isSuccess && 'Your email address is verified.'}
            {token && verify.isError && 'This verification link is invalid or has expired.'}
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-3">
          {verify.isSuccess && (
            <Button asChild className="w-full">
              <Link to={isAuthenticated ? '/dashboard' : '/login'}>
                {isAuthenticated ? 'Go to dashboard' : 'Sign in'}
              </Link>
            </Button>
          )}

          {(!token || verify.isError) &&
            (isAuthenticated ? (
              <Button className="w-full" onClick={() => resend.mutate()} disabled={resend.isPending}>
                {resend.isPending ? 'Sending...' : 'Send a new verification email'}
              </Button>
            ) : (
              <Button asChild variant="ghost" className="w-full">
                <Link to="/login">Sign in to request a new email</Link>
              </Button>
            ))}
        </CardContent>
      </Card>
    </div>
  )
}
