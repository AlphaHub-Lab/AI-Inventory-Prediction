import { expect, test, type Page } from '@playwright/test'

const products = [
  { id: 1, name: 'Milk', sku: 'MILK-1', category_name: 'Dairy', supplier_name: 'Fresh Farms', unit: 'unit', price: 50, current_stock: 4, reorder_point: 8, status: 'active', is_weight_based: false },
  { id: 2, name: 'Bread', sku: 'BREAD-1', category_name: 'Bakery', supplier_name: 'Daily Bakery', unit: 'unit', price: 30, current_stock: 3, reorder_point: 6, status: 'active', is_weight_based: false },
]

async function signInAsOwner(page: Page) {
  await page.goto('/')
  await page.getByLabel('Work email').fill('owner@example.test')
  await page.getByLabel('Password', { exact: true }).fill('test-password')
  await page.getByRole('button', { name: 'Sign in securely' }).click()
  await expect(page.getByRole('heading', { name: 'Good morning, inventory team' })).toBeVisible()
}

async function mockOwnerSession(page: Page) {
  await page.route('**/api/**', async route => {
    const request = route.request()
    const path = new URL(request.url()).pathname
    if (path === '/api/auth/me' || path === '/api/auth/refresh') {
      await route.fulfill({ status: 401, json: { detail: 'Sign in required' } })
      return
    }
    if (path === '/api/auth/login') {
      await route.fulfill({
        status: 200,
        json: {
          access_token: 'browser-test-token',
          token_type: 'bearer',
          user: {
            id: 'owner-1', email: 'owner@example.test', full_name: 'Test Owner', role: 'business_owner',
            is_active: true, business_id: 'business-1', business_name: 'Test Grocery',
            business_type: 'grocery', permissions: [],
          },
        },
      })
      return
    }
    if (path === '/api/dashboard') {
      await route.fulfill({ status: 200, json: { last_updated: new Date().toISOString(), kpis: { total_products: 2, low_stock_products: 0, revenue: 0, recommended_orders: 0, expected_demand: 0, predicted_waste_value: 0, inventory_value: 0 }, sales_trend: [], category_sales: [] } })
      return
    }
    if (path === '/api/categories') {
      await route.fulfill({ status: 200, json: [] })
      return
    }
    if (path === '/api/suppliers') {
      await route.fulfill({ status: 200, json: [{ id: 1, name: 'Fresh Farms' }, { id: 2, name: 'Daily Bakery' }] })
      return
    }
    if (path === '/api/products' && request.method() === 'GET') {
      await route.fulfill({ status: 200, json: { items: products } })
      return
    }
    await route.fulfill({ status: 200, json: {} })
  })
}

test('owner records multiple product lots in one batch receipt', async ({ page }) => {
  await mockOwnerSession(page)
  const submitted: Array<{ batches: Array<{ product_id: number; lot_number: string; quantity: number; received_date: string; expiry_date: string | null }> }> = []
  await page.route('**/api/inventory/batches', async route => {
    submitted.push(route.request().postDataJSON())
    await route.fulfill({ status: 201, json: [] })
  })

  await signInAsOwner(page)
  await page.getByRole('button', { name: 'Products & Master Catalog' }).click()
  await page.getByRole('button', { name: 'Receive Batch' }).click()
  await expect(page.getByRole('heading', { name: 'Receive Inventory Batches' })).toBeVisible()

  await page.locator('[name="product_id_0"]').selectOption('1')
  await page.locator('[name="lot_number_0"]').fill('MILK-LOT-APR')
  await page.locator('[name="quantity_0"]').fill('12')
  await page.locator('[name="expiry_date_0"]').fill('2027-04-30')
  await page.getByRole('button', { name: 'Add another batch' }).click()
  await page.locator('[name="product_id_1"]').selectOption('2')
  await page.locator('[name="lot_number_1"]').fill('BREAD-LOT-APR')
  await page.locator('[name="quantity_1"]').fill('8')

  await page.getByRole('button', { name: 'Record 2 batches' }).click()
  await expect(page.getByText('2 inventory batch(es) received successfully. Stock and batch history updated.')).toBeVisible()
  expect(submitted).toHaveLength(1)
  expect(submitted[0].batches).toEqual([
    { product_id: 1, lot_number: 'MILK-LOT-APR', quantity: 12, received_date: expect.any(String), expiry_date: '2027-04-30' },
    { product_id: 2, lot_number: 'BREAD-LOT-APR', quantity: 8, received_date: expect.any(String), expiry_date: null },
  ])
})

test('owner records a partial PO delivery, then completes the remaining receipt', async ({ page }) => {
  await mockOwnerSession(page)
  const order = {
    id: 101, supplier_id: 1, supplier_name: 'Fresh Farms', status: 'ordered',
    expected_delivery: '2027-04-12', created_at: '2027-04-01T10:00:00',
    items: [
      { id: 11, product_id: 1, product_name: 'Milk', quantity: 10, received_quantity: 0, unit_price: 40 },
      { id: 12, product_id: 2, product_name: 'Bread', quantity: 5, received_quantity: 0, unit_price: 20 },
    ],
  }
  const receipts: Array<{ items: Array<{ item_id: string; received_quantity: number; lot_number: string; expiry_date: string | null }> }> = []

  await page.route('**/api/purchase-orders', async route => {
    if (route.request().method() === 'POST') {
      await route.fulfill({ status: 201, json: { id: 101 } })
      return
    }
    await route.fulfill({ status: 200, json: [order] })
  })
  await page.route('**/api/purchase-orders/101/receive', async route => {
    const body = route.request().postDataJSON() as typeof receipts[number]
    receipts.push(body)
    for (const line of body.items) {
      const item = order.items.find(candidate => String(candidate.id) === line.item_id)
      if (item) item.received_quantity += line.received_quantity
    }
    order.status = order.items.every(item => item.received_quantity >= item.quantity) ? 'received' : 'partially_received'
    await route.fulfill({ status: 200, json: { id: order.id, status: order.status, items_received: body.items } })
  })

  await signInAsOwner(page)
  await page.getByRole('button', { name: 'Purchase Orders' }).click()
  const poRow = page.locator('tbody tr').filter({ hasText: 'PO #101' })
  await poRow.getByRole('button', { name: 'Receive Goods' }).click()
  await expect(page.getByRole('heading', { name: 'Receive PO #101' })).toBeVisible()
  await page.locator('[name="quantity-11"]').fill('3')
  await page.locator('[name="quantity-12"]').fill('0')
  await page.getByRole('button', { name: 'Record receipt' }).click()
  await expect(page.getByText('Enter a supplier lot number for every received item.')).toBeVisible()
  expect(receipts).toHaveLength(0)

  await page.locator('[name="lot-11"]').fill('MILK-SUPPLIER-LOT-1')
  await page.locator('[name="expiry-11"]').fill('2027-05-30')
  await page.getByRole('button', { name: 'Record receipt' }).click()
  await expect(poRow.getByText('partially received')).toBeVisible()
  expect(receipts[0].items).toEqual([
    { item_id: '11', received_quantity: 3, lot_number: 'MILK-SUPPLIER-LOT-1', expiry_date: '2027-05-30' },
  ])

  await poRow.getByRole('button', { name: 'Receive Goods' }).click()
  await page.locator('[name="quantity-11"]').fill('7')
  await page.locator('[name="lot-11"]').fill('MILK-SUPPLIER-LOT-2')
  await page.locator('[name="quantity-12"]').fill('5')
  await page.locator('[name="lot-12"]').fill('BREAD-SUPPLIER-LOT-1')
  await page.getByRole('button', { name: 'Record receipt' }).click()
  await expect(poRow.getByText('Fulfilled')).toBeVisible()
  expect(receipts).toHaveLength(2)
  expect(receipts[1].items).toEqual([
    { item_id: '11', received_quantity: 7, lot_number: 'MILK-SUPPLIER-LOT-2', expiry_date: null },
    { item_id: '12', received_quantity: 5, lot_number: 'BREAD-SUPPLIER-LOT-1', expiry_date: null },
  ])
})
