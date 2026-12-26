import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { User } from '../types'
import CheckoutPage from './CheckoutPage'

const user: User = {
  id: 'u1',
  email: 'owner@store.test',
  full_name: 'Owner',
  role: 'business_owner',
  is_active: true,
  business_type: 'grocery'
}

const sampleWeightProduct = {
  id: 10,
  name: 'Loose Basmati Rice',
  sku: 'RICE-KG',
  price: 120,
  stock: 0,
  expiry_date: null,
  batch_number: null,
  category_is_grocery: true,
  is_weight_based: true,
  weight_unit: 'kg' as const,
  default_weight_g: 1000,
  weight_increment_g: 500,
  minimum_weight_g: 500,
  maximum_weight_g: 10000,
  weight_stock_g: 5000
}

afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
  sessionStorage.clear()
})

describe('CheckoutPage', () => {
  it('labels flat tax as Tax (₹) and handles blank/decimal drafts cleanly', async () => {
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(
      new Response(JSON.stringify([]), { status: 200 })
    )
    render(<CheckoutPage currentUser={user} />)

    const taxInput = screen.getByLabelText('Tax (₹)')
    expect(taxInput).toHaveValue(0)
    fireEvent.change(taxInput, { target: { value: '' } })
    expect(taxInput).toHaveValue(null)
    fireEvent.change(taxInput, { target: { value: '12.5' } })
    expect(taxInput).toHaveValue(12.5)
  })

  it('drops invalid restored sessionStorage cart entries and retains valid ones', async () => {
    sessionStorage.setItem(
      'inventory_checkout_cart',
      JSON.stringify([
        { product: { id: 1, name: 'Bad Zero Qty', price: 50, stock: 5 }, quantity: 0, sellingPrice: 50 },
        { product: { id: 2, name: 'Bad Negative Price', price: -10, stock: 5 }, quantity: 1, sellingPrice: -10 },
        { product: { id: 3, name: 'Good Item', sku: 'OK-3', price: 40, stock: 5, is_weight_based: false }, quantity: 2, sellingPrice: 40 }
      ])
    )
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(
      new Response(JSON.stringify([]), { status: 200 })
    )

    render(<CheckoutPage currentUser={user} />)
    await waitFor(() => expect(screen.getByText('Good Item')).toBeInTheDocument())
    expect(screen.queryByText('Bad Zero Qty')).not.toBeInTheDocument()
    expect(screen.queryByText('Bad Negative Price')).not.toBeInTheDocument()
  })

  it('displays em-dash for line total when a weight item has a validation error', async () => {
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(
      new Response(JSON.stringify([sampleWeightProduct]), { status: 200 })
    )
    render(<CheckoutPage currentUser={user} />)

    const addBtn = await screen.findByRole('button', { name: /add/i })
    fireEvent.click(addBtn)

    const weightInput = screen.getByLabelText(/Custom weight for Loose Basmati Rice/i)
    fireEvent.change(weightInput, { target: { value: '0.1' } })

    expect(await screen.findByRole('alert')).toHaveTextContent(/Minimum is 500 g/i)
    expect(document.querySelector('.cart-line-total')?.textContent).toBe('—')
  })

  it('shows a refinement hint when 20 products are returned', async () => {
    const twentyProducts = Array.from({ length: 20 }, (_, i) => ({
      ...sampleWeightProduct,
      id: i + 1,
      name: `Item ${i + 1}`,
      sku: `SKU-${i + 1}`,
      is_weight_based: false,
      stock: 10
    }))
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(
      new Response(JSON.stringify(twentyProducts), { status: 200 })
    )

    render(<CheckoutPage currentUser={user} />)
    expect(await screen.findByText(/Showing first 20 matches/i)).toBeInTheDocument()
  })
})
