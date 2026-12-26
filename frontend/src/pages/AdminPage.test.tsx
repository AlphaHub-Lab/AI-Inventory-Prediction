import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { invalidateApiCache } from '../lib/api'
import type { User } from '../types'
import AdminPage from './AdminPage'

const adminUser: User = {
  id: 'admin-1',
  email: 'admin@stockwise.test',
  full_name: 'Super Admin',
  role: 'admin',
  is_active: true
}

afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
  invalidateApiCache()
})

describe('AdminPage', () => {
  it('handles partial overview counts safely, lazy-loads tab slices, and hides Seed demo data in production', async () => {
    const calls: string[] = []
    vi.spyOn(globalThis, 'fetch').mockImplementation((input) => {
      const url = String(input)
      calls.push(url)
      if (url.endsWith('/api/system/info')) {
        return Promise.resolve(new Response(JSON.stringify({ is_production: true }), { status: 200 }))
      }
      if (url.endsWith('/api/admin/overview')) {
        return Promise.resolve(
          new Response(JSON.stringify({ counts: { businesses: 2 }, active_accounts: 3 }), { status: 200 })
        )
      }
      if (url.endsWith('/api/admin/accounts')) {
        return Promise.resolve(new Response(JSON.stringify([]), { status: 200 }))
      }
      if (url.endsWith('/api/admin/businesses')) {
        return Promise.resolve(new Response(JSON.stringify([]), { status: 200 }))
      }
      return Promise.resolve(new Response(JSON.stringify([]), { status: 200 }))
    })

    render(<AdminPage currentUser={adminUser} />)

    expect(await screen.findByText('Recorded sales value')).toBeInTheDocument()
    expect(screen.getByText('₹0')).toBeInTheDocument()
    expect(screen.getByText('0 transactions')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /Seed demo data/i })).not.toBeInTheDocument()

    // Initial mount only fetches overview + system/info, not all 5 endpoints
    expect(calls.some((u) => u.endsWith('/api/admin/overview'))).toBe(true)
    expect(calls.some((u) => u.endsWith('/api/admin/accounts'))).toBe(false)
    expect(calls.some((u) => u.endsWith('/api/admin/businesses'))).toBe(false)
    expect(calls.some((u) => u.includes('/api/admin/activity'))).toBe(false)
    expect(calls.some((u) => u.endsWith('/api/admin/notifications'))).toBe(false)

    // Switching to Accounts lazy-loads accounts + businesses
    fireEvent.click(screen.getByRole('tab', { name: /Accounts & access/i }))
    await waitFor(() => {
      expect(calls.some((u) => u.endsWith('/api/admin/accounts'))).toBe(true)
      expect(calls.some((u) => u.endsWith('/api/admin/businesses'))).toBe(true)
    })
  })

  it('shows Seed demo data only when is_production is explicitly false', async () => {
    vi.spyOn(globalThis, 'fetch').mockImplementation((input) => {
      const url = String(input)
      if (url.endsWith('/api/system/info')) {
        return Promise.resolve(new Response(JSON.stringify({ is_production: false }), { status: 200 }))
      }
      return Promise.resolve(
        new Response(JSON.stringify({ counts: {}, active_accounts: 0, sales_revenue: 0, database_engine: 'sqlite', database_bytes: null }), { status: 200 })
      )
    })

    render(<AdminPage currentUser={adminUser} />)
    expect(await screen.findByRole('button', { name: /Seed demo data/i })).toBeInTheDocument()
  })

  it('hides Seed demo data when is_production is omitted/unknown', async () => {
    vi.spyOn(globalThis, 'fetch').mockImplementation((input) => {
      const url = String(input)
      if (url.endsWith('/api/system/info')) {
        return Promise.resolve(new Response(JSON.stringify({ environment: 'production' }), { status: 200 }))
      }
      return Promise.resolve(
        new Response(JSON.stringify({ counts: {}, active_accounts: 0, sales_revenue: 0, database_engine: 'postgresql', database_bytes: 1024 }), { status: 200 })
      )
    })

    render(<AdminPage currentUser={adminUser} />)
    await screen.findByText('Database footprint')
    expect(screen.queryByRole('button', { name: /Seed demo data/i })).not.toBeInTheDocument()
  })
})
