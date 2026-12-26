import { cleanup, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it } from 'vitest'
import LoginPage from './LoginPage'

afterEach(() => cleanup())

describe('LoginPage', () => {
  it('shows an empty sign-in form without prefilled credentials', () => {
    render(<LoginPage onLogin={() => undefined} />)
    expect(screen.getByRole('button', { name: /sign in securely/i })).toBeInTheDocument()
    expect(screen.getByLabelText(/work email/i)).toHaveValue('')
  })

  it('shows honest persistent session copy instead of claiming tab-close expiry', () => {
    render(<LoginPage onLogin={() => undefined} />)
    expect(screen.getByText(/stays active across reloads until you sign out or it expires/i)).toBeInTheDocument()
    expect(screen.queryByText(/ends when this tab closes/i)).not.toBeInTheDocument()
  })
})
