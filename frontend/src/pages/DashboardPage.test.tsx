import { fireEvent, render, screen } from '@testing-library/react'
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
    vi.spyOn(globalThis, 'fetch').mockImplementation(() => {
      return Promise.resolve(new Response(JSON.stringify(mockDashboardPayload()), { status: 200 }))
    })

    render(<DashboardPage />)
    expect(await screen.findByText('Revenue, Last 30 Days')).toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: 'Last 7d' }))
    expect(await screen.findByText('Revenue, Last 7 Days')).toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: 'Last 90d' }))
    expect(await screen.findByText('Revenue, Last 90 Days')).toBeInTheDocument()
  })

  it('omits the category filter dropdown on the Business Owner overview', async () => {
    vi.spyOn(globalThis, 'fetch').mockImplementation(() => {
      return Promise.resolve(new Response(JSON.stringify(mockDashboardPayload()), { status: 200 }))
    })

    render(<DashboardPage />)
    expect(await screen.findByText('Revenue, Last 30 Days')).toBeInTheDocument()
    expect(screen.queryByLabelText('Filter by category')).not.toBeInTheDocument()
    expect(screen.queryByText('Category:')).not.toBeInTheDocument()
  })
})
