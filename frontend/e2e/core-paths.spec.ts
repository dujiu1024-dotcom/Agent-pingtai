import { expect, test } from '@playwright/test'

async function stubBootstrap(page: import('@playwright/test').Page) {
  await page.route('**/api/platform/v1/bootstrap', async (route) => {
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({
        auth: { enabled: false },
        version: 'e2e',
        capabilities: [],
      }),
    })
  })
}

test('dashboard shell', async ({ page }) => {
  await stubBootstrap(page)
  await page.goto('/app/')
  await expect(
    page.getByRole('heading', { level: 1, name: '今天要做什么？' }),
  ).toBeVisible()
  await expect(page.getByRole('navigation', { name: '全局导航' })).toBeVisible()
})

test('deep link refresh', async ({ page }) => {
  await stubBootstrap(page)
  await page.goto('/app/operations/approvals/e2e-approval-01')
  await expect(page.locator('h1')).toContainText('审批详情')
  await page.reload()
  await expect(page.locator('h1')).toContainText('审批详情')
})

test('navigation toggle', async ({ page }) => {
  await stubBootstrap(page)
  await page.goto('/app/')
  await page.getByRole('button', { name: '收起侧边栏' }).click()
  await expect(page.getByRole('button', { name: '展开侧边栏' })).toBeVisible()
  await page.getByRole('button', { name: '展开侧边栏' }).click()
  await expect(page.getByRole('button', { name: '收起侧边栏' })).toBeVisible()
})

test('error states', async ({ page }) => {
  await stubBootstrap(page)
  await page.goto('/app/missing-route')
  await expect(page.locator('.state-code')).toHaveText('404')
  await expect(page.getByRole('heading', { name: '页面不存在' })).toBeVisible()
  // 权限模式未开启时，仅权限模式开放的页面展示受限状态而不是内容。
  await page.goto('/app/admin/organization')
  await expect(page.locator('.state-code')).toHaveText('—')
  await expect(
    page.getByRole('heading', { name: '此页面仅在权限模式开放' }),
  ).toBeVisible()
})

test('responsive width', async ({ page }) => {
  await stubBootstrap(page)
  await page.goto('/app/')
  const width = page.viewportSize()?.width ?? 0
  const documentWidth = await page.evaluate(
    () => document.documentElement.scrollWidth,
  )
  expect(documentWidth).toBeLessThanOrEqual(width)
})
