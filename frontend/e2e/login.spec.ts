import { expect, test, type Page } from '@playwright/test'

async function mockApi(page: Page, role: 'business_owner' | 'associate') {
  await page.route('**/api/**', async route => {
    const path = new URL(route.request().url()).pathname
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
            id: 'user-1',
            email: 'owner@example.test',
            full_name: 'Test Owner',
            role,
            is_active: true,
            business_id: 'business-1',
            business_name: 'Test Grocery',
            business_type: 'grocery',
            permissions: [],
          },
        },
      })
      return
    }
    if (path === '/api/categories') {
      await route.fulfill({ status: 200, json: [] })
      return
    }
    if (path === '/api/dashboard') {
      await route.fulfill({
        status: 200,
        json: {
          last_updated: new Date().toISOString(),
          kpis: {
            total_products: 3,
            low_stock_products: 1,
            revenue: 1250,
            recommended_orders: 1,
            expected_demand: 8,
            predicted_waste_value: 0,
            inventory_value: 2400,
          },
          sales_trend: [],
          category_sales: [],
        },
      })
      return
    }
    await route.fulfill({ status: 200, json: {} })
  })
}

test('owner can sign in and open the inventory workspace', async ({ page }) => {
  await mockApi(page, 'business_owner')
  await page.goto('/')

  await page.getByLabel('Work email').fill('owner@example.test')
  await page.getByLabel('Password', { exact: true }).fill('test-password')
  await page.getByRole('button', { name: 'Sign in securely' }).click()

  await expect(page.getByRole('heading', { name: 'Good morning, inventory team' })).toBeVisible()
  await expect(page.getByRole('button', { name: 'Products' })).toBeVisible()
  await expect(page.getByRole('button', { name: 'Chat' })).toBeVisible()
})

test('associate can sign in without general AI navigation', async ({ page }) => {
  await mockApi(page, 'associate')
  await page.goto('/')

  await page.getByLabel('Work email').fill('owner@example.test')
  await page.getByLabel('Password', { exact: true }).fill('test-password')
  await page.getByRole('button', { name: 'Sign in securely' }).click()

  await expect(page.getByRole('heading', { name: 'Good morning, inventory team' })).toBeVisible()
  await expect(page.getByRole('button', { name: 'Products' })).toBeVisible()
  await expect(page.getByRole('button', { name: 'Chat' })).toHaveCount(0)
})
