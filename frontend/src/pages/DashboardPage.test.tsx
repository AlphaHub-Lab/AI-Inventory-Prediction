import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { invalidateApiCache } from '../lib/api'
import DashboardPage from './DashboardPage'

afterEach(() => {
  vi.restoreAllMocks()
  invalidateApiCache()
})

function mockDashboardPayload(revenue = 1234.5) {
  return {
    last_updated: '2026-12-26T08:00:00Z',
    range: { start: '2026-11-26', end: '2026-12-26' },
    kpis: {
      total_products: 10,
      low_stock_products: 2,
      expiring_soon_products: 1,
      predicted_waste_value: 50,
      expected_demand: 40,
      recommended_orders: 3,
      revenue,
      inventory_value: 9000,
    },
    sales_trend: [{ date: '2026-12-25', revenue, units: 5 }],
    category_sales: [{ name: 'General', value: revenue }],
  }
}

describe('DashboardPage', () => {
  it('updates the revenue KPI label dynamically when date range changes', async () => {
    vi.spyOn(globalThis, 'fetch').mockImplementation((input) => {
      const url = String(input)
      if (url.includes('/api/categories')) {
        return Promise.resolve(new Response(JSON.stringify([{ id: 1, name: 'General' }]), { status: 200 }))
      }
      return Promise.resolve(new Response(JSON.stringify(mockDashboardPayload()), { status: 200 }))
    })

    render(<DashboardPage />)
    expect(await screen.findByText('Revenue, Last 30 Days')).toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: 'Last 7d' }))
    expect(await screen.findByText('Revenue, Last 7 Days')).toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: 'Last 90d' }))
    expect(await screen.findByText('Revenue, Last 90 Days')).toBeInTheDocument()
  })

  it('shows a category error warning with a working Retry button', async () => {
    let categoryCalls = 0
    vi.spyOn(globalThis, 'fetch').mockImplementation((input) => {
      const url = String(input)
      if (url.includes('/api/categories')) {
        categoryCalls += 1
        if (categoryCalls === 1) {
          return Promise.resolve(
            new Response(JSON.stringify({ error: { message: 'Category service temporarily down', status: 503 } }), { status: 503 })
          )
        }
        return Promise.resolve(new Response(JSON.stringify([{ id: 2, name: 'Medicines' }]), { status: 200 }))
      }
      return Promise.resolve(new Response(JSON.stringify(mockDashboardPayload()), { status: 200 }))
    })

    render(<DashboardPage />)
    expect(await screen.findByText(/Category service temporarily down/i)).toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: /Retry categories/i }))
    await waitFor(() => {
      expect(screen.queryByText(/Category service temporarily down/i)).not.toBeInTheDocument()
    })
    expect(screen.getByRole('option', { name: 'Medicines' })).toBeInTheDocument()
    expect(categoryCalls).toBe(2)
  })
})
