import { expect, test } from '@playwright/test'

test('administrator creates a business in the UI and its owner can sign in', async ({ page }) => {
  await page.goto('/')
  await page.getByLabel('Work email').fill('admin@stockwise-e2e.com')
  await page.getByLabel('Password', { exact: true }).fill('test-password')
  const loginResponse = page.waitForResponse(response =>
    response.url().endsWith('/api/auth/login') && response.request().method() === 'POST',
  )
  await page.getByRole('button', { name: 'Sign in securely' }).click()
  expect((await loginResponse).status()).toBe(200)
  await expect(page.getByRole('heading', { name: 'Cross-business overview' })).toBeVisible()

  await page.getByRole('button', { name: 'Administrator Portal' }).click()
  await page.getByRole('tab', { name: 'Businesses' }).click()
  await page.getByRole('button', { name: 'Add business' }).click()

  await page.getByLabel('Business name').fill('UI Test Grocery')
  await page.locator('form').filter({ has: page.locator('input[name="business_name"]') })
    .locator('select[name="business_type"]').selectOption('grocery')
  await page.getByLabel('Business mobile').fill('+91 90000 12345')
  await page.getByLabel('Business address').fill('12 Test Market Road')
  await page.getByLabel('Owner name').fill('UI Test Owner')
  await page.getByLabel('Owner mobile number').fill('+91 90000 54321')
  await page.getByLabel('Account email').fill('ui-owner@stockwise-e2e.com')
  await page.getByLabel('Owner personal email').fill('ui-personal@stockwise-e2e.com')
  await page.getByRole('button', { name: 'Send verification code' }).click()
  await expect(page.getByLabel('Six-digit email code')).toHaveValue(/^\d{6}$/)
  await page.getByRole('button', { name: 'Verify code' }).click()
  await expect(page.getByRole('button', { name: 'Email verified' })).toBeVisible()
  await page.getByLabel('Temporary password').fill('TestOwnerPass123')

  const createResponse = page.waitForResponse(response =>
    response.url().endsWith('/api/admin/businesses') && response.request().method() === 'POST',
  )
  await page.getByRole('button', { name: 'Create workspace' }).click()
  expect((await createResponse).status()).toBe(201)
  await expect(page.getByText('Business workspace and owner account created.')).toBeVisible()
  await expect(page.getByRole('row').filter({ hasText: 'UI Test Grocery' })).toBeVisible()

  await page.getByRole('button', { name: 'Log out' }).click()
  await page.getByLabel('Work email').fill('ui-owner@stockwise-e2e.com')
  await page.getByLabel('Password', { exact: true }).fill('TestOwnerPass123')
  const ownerLogin = page.waitForResponse(response =>
    response.url().endsWith('/api/auth/login') && response.request().method() === 'POST',
  )
  await page.getByRole('button', { name: 'Sign in securely' }).click()
  expect((await ownerLogin).status()).toBe(200)
  await expect(page.getByRole('heading', { name: 'Good morning, inventory team' })).toBeVisible()
  await expect(page.getByText('UI Test Grocery')).toBeVisible()

  await page.getByRole('button', { name: 'Log out' }).click()
  await page.getByLabel('Work email').fill('admin@stockwise-e2e.com')
  await page.getByLabel('Password', { exact: true }).fill('test-password')
  await page.getByRole('button', { name: 'Sign in securely' }).click()
  await expect(page.getByRole('heading', { name: 'Cross-business overview' })).toBeVisible()
  await page.getByRole('button', { name: 'Administrator Portal' }).click()
  await expect(page.locator('.page-loading')).toHaveCount(0, { timeout: 10_000 })
  await page.getByRole('tab', { name: 'Accounts & access' }).click()

  const testOwnerRow = page.getByRole('row').filter({ hasText: 'ui-owner@stockwise-e2e.com' })
  await expect(testOwnerRow).toBeVisible()
  const deleteDialog = page.waitForEvent('dialog')
  page.once('dialog', async dialog => {
    expect(dialog.message()).toContain('Permanently delete UI Test Owner (ui-owner@stockwise-e2e.com)')
    await dialog.accept()
  })
  await testOwnerRow.getByRole('button', { name: 'Delete account ui-owner@stockwise-e2e.com' }).click()
  await deleteDialog
  await expect(testOwnerRow).toHaveCount(0)
})
