import { useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Card, CardHeader, CardTitle, CardDescription, CardContent, CardFooter } from '@/components/ui/card'
import { Label } from '@/components/ui/label'
import { useResetPassword } from '@/hooks/useAuth'
import { validatePassword } from '@/lib/validation'

export default function ResetPassword() {
  const [params] = useSearchParams()
  const token = params.get('token') ?? ''
  const [password, setPassword] = useState('')
  const [confirmPassword, setConfirmPassword] = useState('')
  const [error, setError] = useState<string | null>(null)
  const resetPassword = useResetPassword()

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault()
    const problem = validatePassword(password)
    if (problem) return setError(problem)
    if (password !== confirmPassword) return setError('Passwords do not match')
    setError(null)
    resetPassword.mutate({ token, password })
  }

  if (!token) {
    return (
      <Card>
        <CardHeader className="text-center">
          <CardTitle className="text-headline-md">Invalid reset link</CardTitle>
          <CardDescription>This link is missing its token. Request a new one.</CardDescription>
        </CardHeader>
        <CardFooter className="justify-center">
          <Link to="/forgot-password" className="text-primary-container hover:underline">
            Request a new link
          </Link>
        </CardFooter>
      </Card>
    )
  }

  return (
    <div className="animate-fade-in">
      <Card>
        <CardHeader className="text-center">
          <CardTitle className="text-headline-md">Set new password</CardTitle>
          <CardDescription>Use at least 8 characters, with a letter and a number.</CardDescription>
        </CardHeader>
        <CardContent>
          <form onSubmit={handleSubmit} className="space-y-4">
            <div>
              <Label htmlFor="password">New Password</Label>
              <Input
                id="password"
                type="password"
                autoComplete="new-password"
                placeholder="••••••••"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                required
                className="mt-2"
                disabled={resetPassword.isPending}
              />
            </div>
            <div>
              <Label htmlFor="confirmPassword">Confirm Password</Label>
              <Input
                id="confirmPassword"
                type="password"
                autoComplete="new-password"
                placeholder="••••••••"
                value={confirmPassword}
                onChange={(e) => setConfirmPassword(e.target.value)}
                required
                className="mt-2"
                disabled={resetPassword.isPending}
              />
            </div>
            {error && (
              <p role="alert" className="text-body-sm text-destructive">
                {error}
              </p>
            )}
            <Button type="submit" className="w-full" disabled={resetPassword.isPending}>
              {resetPassword.isPending ? 'Updating...' : 'Reset Password'}
            </Button>
          </form>
        </CardContent>
      </Card>
    </div>
  )
}
