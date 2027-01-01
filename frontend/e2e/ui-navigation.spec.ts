import { expect, test, type Page } from '@playwright/test'

async function signIn(page: Page, email: string, password = 'test-password') {
  await page.goto('/')
  await page.getByLabel('Work email').fill(email)
  await page.getByLabel('Password', { exact: true }).fill(password)
  await page.getByRole('button', { name: 'Sign in securely' }).click()
  await expect(page.getByRole('button', { name: 'Overview' })).toBeVisible()
}

async function waitForScreen(page: Page) {
  await expect(page.locator('.page-loading')).toHaveCount(0, { timeout: 10_000 })
}

test('business owner can open every role-visible feature from the UI', async ({ page }) => {
  await signIn(page, 'owner@stockwise-e2e.com')

  const sections = [
    'Overview', 'Products & Master Catalog', 'Receipt Intake', 'Reorder Replenishment',
    'Inventory & Batches', 'POS Checkout', 'Sales Activity', 'Purchase Orders', 'Suppliers',
    'Data Input Studio', 'Demand Forecasting', 'Waste & Expiry Risk', 'What-If Simulation',
    'AI Copilot Chat', 'Knowledge Base (RAG)', 'User Enroll',
  ]

  await expect(page.getByRole('button', { name: 'Model Evaluation', exact: true })).toHaveCount(0)
  await expect(page.getByRole('button', { name: 'System Settings', exact: true })).toHaveCount(0)

  for (const section of sections) {
    await page.getByRole('button', { name: section, exact: true }).click()
    await waitForScreen(page)
    await expect(page.getByRole('main')).toBeVisible()
  }
})

test('administrator portal sections open and render without a stuck loader', async ({ page }) => {
  await signIn(page, 'admin@stockwise-e2e.com')
  await expect(page.getByRole('heading', { name: 'Cross-business overview' })).toBeVisible()
  await waitForScreen(page)

  await page.getByRole('button', { name: 'Administrator Portal' }).click()
  await waitForScreen(page)

  const tabs: Array<[string, string]> = [
    ['Overview', 'Cross-business overview'],
    ['Businesses', 'Business workspaces'],
    ['Accounts & access', 'Accounts & access'],
    ['Alerts', 'Central alerts'],
    ['Audit log', 'Audit log'],
  ]
  for (const [tab, heading] of tabs) {
    await page.getByRole('tab', { name: new RegExp(`^${tab}`) }).click()
    await expect(page.getByRole('heading', { name: heading })).toBeVisible()
  }

  await page.getByRole('button', { name: 'System Settings' }).click()
  await waitForScreen(page)
  await expect(page.getByRole('heading', { name: 'System Architecture & Configuration' })).toBeVisible()
})

test('administrator hides stale delete controls when account and business refreshes fail', async ({ page }) => {
  await signIn(page, 'admin@stockwise-e2e.com')
  await page.route('**/api/admin/accounts', route => route.fulfill({ status: 503, json: { detail: 'Database temporarily unavailable' } }))
  await page.route('**/api/admin/businesses', route => route.fulfill({ status: 503, json: { detail: 'Database temporarily unavailable' } }))

  await page.getByRole('button', { name: 'Administrator Portal' }).click()
  await expect(page.getByRole('alert')).toContainText('accounts')
  await expect(page.getByRole('alert')).toContainText('business workspaces')
  await page.getByRole('tab', { name: /Businesses/ }).click()
  await expect(page.getByRole('button', { name: /^Delete business / })).toHaveCount(0)
  await page.getByRole('tab', { name: /Accounts & access/ }).click()
  await expect(page.getByRole('button', { name: /^Delete account / })).toHaveCount(0)
})
