import { expect, test, type Page } from '@playwright/test'

async function signIn(page: Page, email = 'owner@stockwise-e2e.com') {
  await page.goto('/')
  await page.getByLabel('Work email').fill(email)
  await page.getByLabel('Password', { exact: true }).fill('test-password')
  const loginResponse = page.waitForResponse(response =>
    response.url().endsWith('/api/auth/login') && response.request().method() === 'POST',
  )
  await page.getByRole('button', { name: 'Sign in securely' }).click()
  const response = await loginResponse
  expect(response.status(), await response.text()).toBe(200)
  await expect(page.getByRole('button', { name: 'Overview' })).toBeVisible()
}

test('real API: a POS checkout records dated sales and deducts stock', async ({ page }) => {
  await signIn(page)
  await page.getByRole('button', { name: 'POS Checkout' }).click()
  const milk = page.locator('.checkout-product').filter({ hasText: 'Milk' })
  await expect(milk).toBeVisible()
  await milk.getByRole('button', { name: 'Add' }).click()
  await page.getByRole('button', { name: /^Pay/ }).click()

  const saleResponse = page.waitForResponse(response =>
    response.url().endsWith('/api/checkout/sales') && response.request().method() === 'POST',
  )
  await page.getByRole('button', { name: 'Confirm cash payment' }).click()
  const sale = await saleResponse
  expect(sale.status()).toBe(201)
  const invoice = await sale.json()
  expect(invoice.total).toBe(50)
  expect(invoice.items).toEqual(expect.arrayContaining([
    expect.objectContaining({ product_id: 1, quantity: 1, unit_price: 50, total: 50 }),
  ]))
  await expect(page.getByRole('heading', { name: 'Payment successful' })).toBeVisible()

  const [productsResponse, salesResponse] = await Promise.all([
    page.request.get('http://127.0.0.1:8765/api/checkout/products?q=Milk'),
    page.request.get('http://127.0.0.1:8765/api/sales?product_id=1&page_size=10'),
  ])
  expect(productsResponse.status()).toBe(200)
  expect(salesResponse.status()).toBe(200)
  expect((await productsResponse.json())[0].stock).toBe(3)
  const recordedSales = await salesResponse.json()
  expect(recordedSales.total).toBe(1)
  expect(recordedSales.items[0]).toMatchObject({ product_id: 1, quantity_sold: 1, unit_price: 50, revenue: 50 })
})

test('real API: seven days of imported sales populate a fourteen-day forecast', async ({ page }) => {
  await signIn(page)
  await page.getByRole('button', { name: 'Sales Activity' }).click()
  await page.getByRole('button', { name: 'Import CSV' }).click()
  await expect(page.getByRole('heading', { name: 'Import Sales CSV' })).toBeVisible()

  const dates = await page.evaluate(() => Array.from({ length: 7 }, (_, index) => {
    const day = new Date()
    day.setDate(day.getDate() - (6 - index))
    return day.toISOString().slice(0, 10)
  }))
  const csv = [
    'date,product_id,quantity_sold,unit_price,discount,promotion,holiday,channel,location',
    ...dates.map(day => `${day},1,2,50,0,false,false,store,Main Store`),
  ].join('\n')
  await page.locator('input[type="file"]').setInputFiles({
    name: 'seven-days-of-sales.csv',
    mimeType: 'text/csv',
    buffer: Buffer.from(csv),
  })

  const importResponse = page.waitForResponse(response =>
    response.url().endsWith('/api/sales/import') && response.request().method() === 'POST',
  )
  await page.getByRole('button', { name: 'Upload & Import' }).click()
  const imported = await importResponse
  expect(imported.status()).toBe(200)
  expect(await imported.json()).toEqual({ inserted: 7, errors: [] })
  await expect(page.getByText('CSV imported successfully: 7 sales rows inserted.')).toBeVisible()

  const dailyResponse = await page.request.get(
    `http://127.0.0.1:8765/api/sales/daily?product_id=1&start=${dates[0]}&end=${dates[6]}&page_size=100`,
  )
  const dailyPanel = await dailyResponse.json()
  expect(dailyPanel.items.filter((row: { data_source: string }) => row.data_source === 'csv_import')).toHaveLength(7)
  expect(dailyPanel.items.filter((row: { data_source: string }) => row.data_source === 'csv_import')
    .reduce((sum: number, row: { quantity_sold: number }) => sum + row.quantity_sold, 0)).toBe(14)

  const forecastResponse = await page.request.post('http://127.0.0.1:8765/api/forecasts/generate', {
    data: { product_id: 1, horizon_days: 14 },
  })
  expect(forecastResponse.status()).toBe(200)
  expect(await forecastResponse.json()).toMatchObject({ generated: 14, horizon_days: 14 })
  const forecastsResponse = await page.request.get('http://127.0.0.1:8765/api/forecasts?product_id=1&horizon_days=14')
  const forecasts = await forecastsResponse.json()
  expect(forecasts).toHaveLength(14)
  expect(forecasts.every((forecast: { model_name: string }) => forecast.model_name === 'seasonal_baseline')).toBe(true)

  await page.getByRole('button', { name: 'Model Evaluation' }).click()
  await expect(page.getByRole('heading', { name: 'Live forecast monitoring' })).toBeVisible()
  await expect(page.getByText('No completed forecasts in this window yet. Metrics appear after forecast dates pass and actual sales are recorded.')).toBeVisible()
})

test('real API: owner records multiple batches and sees updated stock', async ({ page }) => {
  await signIn(page)
  await page.getByRole('button', { name: 'Products & Master Catalog' }).click()
  await page.getByRole('button', { name: 'Receive Batch' }).click()
  await expect(page.getByRole('heading', { name: 'Receive Inventory Batches' })).toBeVisible()

  await page.locator('[name="product_id_0"]').selectOption('1')
  await page.locator('[name="lot_number_0"]').fill('MILK-E2E-LOT')
  await page.locator('[name="quantity_0"]').fill('12')
  await page.locator('[name="expiry_date_0"]').fill('2027-04-30')
  await page.getByRole('button', { name: 'Add another batch' }).click()
  await page.locator('[name="product_id_1"]').selectOption('2')
  await page.locator('[name="lot_number_1"]').fill('BREAD-E2E-LOT')
  await page.locator('[name="quantity_1"]').fill('8')

  const receiptResponse = page.waitForResponse(response =>
    response.url().endsWith('/api/inventory/batches') && response.request().method() === 'POST',
  )
  await page.getByRole('button', { name: 'Record 2 batches' }).click()
  const response = await receiptResponse
  expect(response.status()).toBe(201)
  const batches = await response.json()
  expect(batches.map((batch: { current_stock: number }) => batch.current_stock)).toEqual([15, 11])
  await expect(page.getByText('2 inventory batch(es) received successfully. Stock and batch history updated.')).toBeVisible()
})

test('real workflow: low stock recommendation becomes an ordered PO and received stock', async ({ page }) => {
  await signIn(page)
  const refresh = await page.request.post('http://127.0.0.1:8765/api/insights/refresh')
  expect(refresh.status()).toBe(200)

  const recommendationsResponse = await page.request.get('http://127.0.0.1:8765/api/reorders?status_filter=draft')
  expect(recommendationsResponse.status()).toBe(200)
  const recommendations = await recommendationsResponse.json()
  const teaRecommendation = recommendations.find((item: { product_id: number }) => item.product_id === 3)
  expect(teaRecommendation).toBeTruthy()
  expect(teaRecommendation.recommended_quantity).toBeGreaterThan(0)

  const approval = await page.request.post(`http://127.0.0.1:8765/api/reorders/${teaRecommendation.id}/action`, {
    data: { status: 'approved' },
  })
  expect(approval.status()).toBe(200)
  const conversion = await page.request.post('http://127.0.0.1:8765/api/purchase-orders/from-reorders', {
    data: { recommendation_ids: [teaRecommendation.id] },
  })
  expect(conversion.status()).toBe(201)
  const purchaseOrderId = (await conversion.json()).created_pos[0]

  await page.getByRole('button', { name: 'Purchase Orders' }).click()
  const poRow = page.locator('tbody tr').filter({ hasText: `PO #${purchaseOrderId}` })
  await expect(poRow).toBeVisible()
  await poRow.getByRole('button', { name: 'Approve PO' }).click()
  await expect(poRow.getByText('approved', { exact: true })).toBeVisible()
  await poRow.getByRole('button', { name: 'Mark Ordered' }).click()
  await expect(poRow.getByText('ordered', { exact: true })).toBeVisible()

  const orderResponse = await page.request.get('http://127.0.0.1:8765/api/purchase-orders')
  const createdOrder = (await orderResponse.json()).find((order: { id: number }) => order.id === purchaseOrderId)
  expect(createdOrder.items).toHaveLength(1)
  const line = createdOrder.items[0]
  await poRow.getByRole('button', { name: 'Receive Goods' }).click()
  await page.locator(`[name="quantity-${line.id}"]`).fill(String(line.quantity))
  await page.locator(`[name="lot-${line.id}"]`).fill('REORDER-WORKFLOW-LOT')
  const receiptResponse = page.waitForResponse(response =>
    response.url().endsWith(`/api/purchase-orders/${purchaseOrderId}/receive`) && response.request().method() === 'POST',
  )
  await page.getByRole('button', { name: 'Record receipt' }).click()
  const receipt = await receiptResponse
  expect(receipt.status()).toBe(200)
  expect((await receipt.json()).status).toBe('received')
  await expect(poRow.getByText('Fulfilled')).toBeVisible()

  const productResponse = await page.request.get('http://127.0.0.1:8765/api/products/3')
  const product = await productResponse.json()
  expect(product.current_stock).toBe(1 + line.quantity)
  expect(product.batches).toEqual(expect.arrayContaining([
    expect.objectContaining({ lot_number: 'REORDER-WORKFLOW-LOT', quantity: line.quantity }),
  ]))
})

test('real API: a PO delivery can be received in partial deliveries', async ({ page }) => {
  await signIn(page)
  await page.getByRole('button', { name: 'Purchase Orders' }).click()
  const poRow = page.locator('tbody tr').filter({ hasText: 'PO #101' })
  await expect(poRow).toBeVisible()
  await poRow.getByRole('button', { name: 'Receive Goods' }).click()
  await expect(page.getByRole('heading', { name: 'Receive PO #101' })).toBeVisible()
  await page.locator('[name="quantity-11"]').fill('3')
  await page.locator('[name="quantity-12"]').fill('0')
  await page.locator('[name="lot-11"]').fill('MILK-PO-LOT-1')

  const partialResponse = page.waitForResponse(response =>
    response.url().endsWith('/api/purchase-orders/101/receive') && response.request().method() === 'POST',
  )
  await page.getByRole('button', { name: 'Record receipt' }).click()
  const partial = await partialResponse
  expect(partial.status()).toBe(200)
  expect((await partial.json()).status).toBe('partially_received')
  await expect(poRow.getByText('partially received')).toBeVisible()

  await poRow.getByRole('button', { name: 'Receive Goods' }).click()
  await page.locator('[name="quantity-11"]').fill('7')
  await page.locator('[name="lot-11"]').fill('MILK-PO-LOT-2')
  await page.locator('[name="quantity-12"]').fill('5')
  await page.locator('[name="lot-12"]').fill('BREAD-PO-LOT-1')
  const completionResponse = page.waitForResponse(response =>
    response.url().endsWith('/api/purchase-orders/101/receive') && response.request().method() === 'POST',
  )
  await page.getByRole('button', { name: 'Record receipt' }).click()
  const completed = await completionResponse
  expect(completed.status()).toBe(200)
  expect((await completed.json()).status).toBe('received')
  await expect(poRow.getByText('Fulfilled')).toBeVisible()
})

test('real API: associate cannot access forecast monitoring directly', async ({ page }) => {
  await signIn(page, 'associate@stockwise-e2e.com')
  await expect(page.getByRole('button', { name: 'Model Evaluation' })).toHaveCount(0)

  const response = await page.request.get('http://127.0.0.1:8765/api/models/monitoring?days=30&min_samples=20')
  expect(response.status()).toBe(403)
})

test('real API: one business cannot read or sell another business product', async ({ page }) => {
  await signIn(page, 'owner@other-e2e.com')
  const catalogResponse = await page.request.get('http://127.0.0.1:8765/api/products?page_size=100')
  expect(catalogResponse.status()).toBe(200)
  const catalog = await catalogResponse.json()
  expect(catalog.items.map((product: { id: number }) => product.id)).toEqual([99])

  const foreignProduct = await page.request.get('http://127.0.0.1:8765/api/products/1')
  expect(foreignProduct.status()).toBe(404)
  const crossTenantSale = await page.request.post('http://127.0.0.1:8765/api/checkout/sales', {
    data: { items: [{ product_id: 1, quantity: 1 }], payment_method: 'upi' },
  })
  expect(crossTenantSale.status()).toBe(422)

  const ownProduct = await page.request.get('http://127.0.0.1:8765/api/products/99')
  expect(ownProduct.status()).toBe(200)
  expect((await ownProduct.json()).current_stock).toBe(9)
})

test('real RAG: chatbot only cites knowledge belonging to the signed-in business', async ({ page }) => {
  await signIn(page, 'owner@other-e2e.com')

  const knowledgeResponse = await page.request.get('http://127.0.0.1:8765/api/knowledge')
  expect(knowledgeResponse.status()).toBe(200)
  const knowledge = await knowledgeResponse.json()
  expect(knowledge.map((document: { title: string }) => document.title)).toEqual(['Stationery Return Policy'])

  const answerResponse = await page.request.post('http://127.0.0.1:8765/api/chat', {
    data: { message: 'What is our return policy?' },
  })
  expect(answerResponse.status()).toBe(200)
  const answer = await answerResponse.json()
  expect(answer.citations).toEqual([
    expect.objectContaining({ title: 'Stationery Return Policy', section: 'Returns' }),
  ])
  expect(answer.response).toContain('unopened notebooks')
  expect(answer.response).not.toContain('temperature log')
  expect(JSON.stringify(answer)).not.toContain('Grocery Return Policy')
})

test('real API: chatbot declines unrelated questions with its inventory scope', async ({ page }) => {
  await signIn(page)

  const response = await page.request.post('http://127.0.0.1:8765/api/chat', {
    data: { message: 'Tell me a joke' },
  })
  expect(response.status()).toBe(200)
  const answer = await response.json()
  expect(answer.intent).toBe('general_inventory_help')
  expect(answer.citations).toEqual([])
  expect(answer.response).toContain('I’m Stockwise, an inventory assistant.')
  expect(answer.response).toContain('I can’t answer general questions outside those topics.')
})
