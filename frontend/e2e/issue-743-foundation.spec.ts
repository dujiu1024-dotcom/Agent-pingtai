import { expect, test } from '@playwright/test'
import type { Page } from '@playwright/test'

const bootstrapUrl = '**/api/platform/v1/bootstrap'
const appPath = (path = '/') => `/app${path}`

async function configureMode(page: Page, authEnabled = false) {
  let bootstrapRequests = 0
  await page.route(bootstrapUrl, async (route) => {
    bootstrapRequests += 1
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({
        auth: { enabled: authEnabled },
        version: 'issue-743-e2e',
        capabilities: [],
      }),
    })
  })
  return () => bootstrapRequests
}

test.describe('Issue #743 frontend foundation acceptance', () => {
  test('root entry resolves to the canonical dashboard using server bootstrap', async ({
    page,
  }) => {
    const bootstrapCount = await configureMode(page)
    await page.goto(appPath())

    await expect(page).toHaveURL(/\/app\/workspace\/overview$/)
    await expect(
      page.getByRole('heading', { level: 1, name: '欢迎回来！' }),
    ).toBeVisible()
    await expect(
      page.getByRole('navigation', { name: '全局导航' }),
    ).toBeVisible()
    await expect(
      page.getByRole('textbox', { name: '搜索 Agent、任务、文档' }),
    ).toBeVisible()
    await expect(
      page.getByRole('link', { name: '通知', exact: true }),
    ).toBeVisible()
    // dev 预览下 React StrictMode 会重复执行挂载副作用，bootstrap 每次挂载请求一次。
    expect(bootstrapCount()).toBe(2)
  })

  test('a no-auth deep link survives direct navigation and does not call identity APIs', async ({
    page,
  }) => {
    const identityRequests: string[] = []
    // 先注册兜底路由，再注册 bootstrap 桩，确保 bootstrap 仍由桩应答。
    await page.route('**/api/**', async (route) => {
      const pathname = new URL(route.request().url()).pathname
      if (/\/(auth|identity|session)(\/|$)/i.test(pathname)) {
        identityRequests.push(pathname)
        await route.fulfill({ status: 404, body: '{}' })
        return
      }
      await route.continue()
    })
    await configureMode(page, false)

    await page.goto(appPath('/workspace/status'))
    await expect(page).toHaveURL(/\/app\/workspace\/status$/)
    await expect(
      page.getByRole('navigation', { name: '全局导航' }),
    ).toBeVisible()
    await expect(
      page.getByRole('heading', { level: 1, name: '运行看板' }),
    ).toBeVisible()
    expect(identityRequests).toEqual([])

    await page.goto(appPath('/auth/login'))
    await expect(page).toHaveURL(/\/app\/workspace\/overview$/)
    expect(identityRequests).toEqual([])
  })

  test('an auth-enabled bootstrap keeps identity entry conditional on server mode', async ({
    page,
  }) => {
    await configureMode(page, true)
    await page.goto(appPath('/'))

    await expect(page).toHaveURL(/\/app\/workspace\/overview$/)
    // 权限模式下登录入口可用，系统设置页报告当前运行模式。
    await page.goto(appPath('/auth/login'))
    await expect(
      page.getByRole('heading', { level: 1, name: '登录工作空间' }),
    ).toBeVisible()
    await page.goto(appPath('/admin/settings'))
    await expect(page.getByText('权限模式')).toBeVisible()
    await expect(page.getByText('认证开关')).toBeVisible()
  })

  for (const viewport of [
    { name: 'desktop', width: 1440, height: 900 },
    { name: 'tablet', width: 768, height: 1024 },
  ]) {
    test(`keeps the navigation and primary actions usable at ${viewport.name} width`, async ({
      page,
    }) => {
      await page.setViewportSize({
        width: viewport.width,
        height: viewport.height,
      })
      await configureMode(page)
      await page.goto(appPath('/workspace/overview'))

      await expect(
        page.getByRole('navigation', { name: '全局导航' }),
      ).toBeVisible()
      await expect(
        page.getByRole('textbox', { name: '搜索 Agent、任务、文档' }),
      ).toBeVisible()
      await expect(
        page.getByRole('link', { name: '通知', exact: true }),
      ).toBeVisible()
      const dimensions = await page.evaluate(() => ({
        viewport: document.documentElement.clientWidth,
        content: document.documentElement.scrollWidth,
      }))
      expect(dimensions.content).toBeLessThanOrEqual(dimensions.viewport)
    })
  }
})
