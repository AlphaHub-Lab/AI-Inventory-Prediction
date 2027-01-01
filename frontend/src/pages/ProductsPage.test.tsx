import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import ProductsPage from './ProductsPage'

afterEach(() => {
  cleanup()
})

vi.mock('../lib/api', () => {
  const mockApi = vi.fn((url: string) => {
    if (url.startsWith('/api/products')) {
      return Promise.resolve({
        items: [
          {
            id: 1,
            sku: 'SKU-001',
            barcode: '8901234567890',
            name: 'Basmati Rice 5kg',
            category_name: 'Grains',
            supplier_name: 'Agro Farms',
            price: 450,
            purchase_price: 380,
            mrp: 499,
            current_stock: 40,
            reorder_point: 20,
            unit: 'pack',
            expiry_date: '2028-05-10',
            status: 'active'
          }
        ]
      })
    }
    if (url.startsWith('/api/categories')) {
      return Promise.resolve([{ id: 1, name: 'Grains' }])
    }
    if (url.startsWith('/api/suppliers')) {
      return Promise.resolve([{ id: 1, name: 'Agro Farms' }])
    }
    return Promise.resolve([])
  })
  return {
    api: mockApi,
    cachedGet: mockApi,
    invalidateApiCache: vi.fn()
  }
})

describe('ProductsPage', () => {
  it('renders products header, batch receiving, and add product buttons', async () => {
    render(<ProductsPage />)
    expect(screen.getByRole('heading', { name: /products & inventory/i })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /receive batch/i })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /add product/i })).toBeInTheDocument()
    expect(screen.getByPlaceholderText(/search local store products by name, sku or category/i)).toBeInTheDocument()
    expect(await screen.findByText('40 pack')).toBeInTheDocument()
    expect(screen.getByText(/8901234567890/)).toBeInTheDocument()
    expect(screen.getByText(/Expiry Date/i)).toBeInTheDocument()
  })

  it('opens clarified Receive Stock Batch modal with live stock preview and auto-fill', async () => {
    render(<ProductsPage />)
    await screen.findByText('Basmati Rice 5kg')
    fireEvent.click(screen.getByRole('button', { name: /receive batch/i }))
    expect(screen.getByRole('heading', { name: /receive stock batch/i })).toBeInTheDocument()
    expect(screen.getByText(/when new stock arrives from a supplier/i)).toBeInTheDocument()
    expect(screen.getByText(/Current: 40 → After receiving: 40 pack/i)).toBeInTheDocument()
    fireEvent.change(screen.getByPlaceholderText(/e\.g\. 20 pack/i), { target: { value: '20' } })
    expect(screen.getByText(/Current: 40 → After receiving: 60 pack/i)).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: /auto-fill/i }))
    const lotInput = screen.getByPlaceholderText('LOT-2026-01') as HTMLInputElement
    expect(lotInput.value).toMatch(/^LOT-\d{8}-P1$/)
  })
})
