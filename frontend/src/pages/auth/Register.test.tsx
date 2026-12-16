import { describe, expect, it, vi } from 'vitest'
import { render, screen, fireEvent } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import Register from './Register'

const mutate = vi.fn()
vi.mock('@/hooks/useAuth', () => ({
  useRegister: () => ({ mutate, isPending: false }),
}))

function renderPage() {
  return render(
    <QueryClientProvider client={new QueryClient()}>
      <MemoryRouter>
        <Register />
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

function fill(values: { name?: string; email?: string; password: string; confirm: string }) {
  fireEvent.change(screen.getByLabelText('Full Name'), { target: { value: values.name ?? 'Ada Lovelace' } })
  fireEvent.change(screen.getByLabelText('Email'), { target: { value: values.email ?? 'ada@example.com' } })
  fireEvent.change(screen.getByLabelText('Password'), { target: { value: values.password } })
  fireEvent.change(screen.getByLabelText('Confirm Password'), { target: { value: values.confirm } })
  fireEvent.click(screen.getByRole('button', { name: 'Create Account' }))
}

describe('Register page', () => {
  it('does not let the visitor choose a role', () => {
    renderPage()
    expect(screen.queryByLabelText(/role/i)).not.toBeInTheDocument()
    expect(screen.queryByText('Administrator')).not.toBeInTheDocument()
  })

  it('submits only name, email and password', () => {
    mutate.mockClear()
    renderPage()
    fill({ password: 'Str0ngPassw0rd', confirm: 'Str0ngPassw0rd' })

    expect(mutate).toHaveBeenCalledWith({
      full_name: 'Ada Lovelace',
      email: 'ada@example.com',
      password: 'Str0ngPassw0rd',
    })
  })

  it('shows an inline error for a weak password and does not submit', () => {
    mutate.mockClear()
    renderPage()
    fill({ password: 'weakpass', confirm: 'weakpass' })

    expect(screen.getByRole('alert')).toHaveTextContent('letter and one digit')
    expect(mutate).not.toHaveBeenCalled()
  })

  it('shows an inline error when the passwords differ', () => {
    mutate.mockClear()
    renderPage()
    fill({ password: 'Str0ngPassw0rd', confirm: 'Different1234' })

    expect(screen.getByRole('alert')).toHaveTextContent('Passwords do not match')
    expect(mutate).not.toHaveBeenCalled()
  })
})
