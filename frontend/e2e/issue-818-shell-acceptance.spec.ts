import { expect, test } from '@playwright/test'

async function stubBootstrap(page: import('@playwright/test').Page) {
  await page.route('**/api/platform/v1/bootstrap', async (route) => {
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({
        auth: { enabled: false },
        version: 'issue-818-e2e',
        capabilities: [],
      }),
    })
  })
}

test.describe('Issue #818 navigation, top bar and route guard', () => {
  test('renders seven primary navigation entries and keeps active state in sync with routes', async ({
    page,
  }) => {
    await stubBootstrap(page)
    await page.goto('/app/workspace/overview')

    const shell = page.locator('.app-shell')
    await expect(shell).toHaveAttribute('data-v', 'home')

    const navigation = page.getByRole('navigation', { name: '全局导航' })
    for (const label of [
      '工作台',
      '3D 办公室',
      '任务中心',
      'Agent 协作',
      'Workflow',
      '成本分摊',
      '系统管理',
    ]) {
      await expect(navigation.getByRole('link', { name: label })).toBeVisible()
    }
    // 七个一级入口之外还有通知中心入口。
    await expect(navigation.getByRole('link')).toHaveCount(8)
    const homeLink = navigation.getByRole('link', { name: '工作台' })
    const officeLink = navigation.getByRole('link', { name: '3D 办公室' })
    await expect(homeLink).toHaveAttribute('aria-current', 'page')
    await expect(homeLink).toHaveCSS('color', 'rgb(255, 255, 255)')
    await expect(officeLink).toHaveCSS('color', 'rgb(205, 215, 240)')
    await officeLink.hover()
    await expect(officeLink).toHaveCSS('color', 'rgb(255, 255, 255)')

    await officeLink.click()
    await expect(page).toHaveURL(/\/app\/workspace\/office$/)
    await expect(shell).toHaveAttribute('data-v', 'office')

    await navigation.getByRole('link', { name: '任务中心' }).click()
    await expect(page).toHaveURL(/\/app\/workspace\/tasks$/)
    await expect(shell).toHaveAttribute('data-v', 'home')
    await expect(
      navigation.getByRole('link', { name: '任务中心' }),
    ).toHaveAttribute('aria-current', 'page')
  })

  test('exposes top-bar search, notifications, avatar and collapsed-sidebar feedback', async ({
    page,
  }) => {
    await stubBootstrap(page)
    await page.goto('/app/workspace/overview')

    await expect(
      page.getByRole('textbox', { name: '搜索 Agent、任务、文档' }),
    ).toBeVisible()
    await expect(page.getByPlaceholder('搜索 Agent、任务、文档…')).toBeVisible()
    await expect(
      page.getByRole('link', { name: '通知', exact: true }),
    ).toBeVisible()
    await expect(page.locator('.topbar .user-avatar')).toBeVisible()

    await page.getByRole('button', { name: '收起侧边栏' }).click()
    await expect(
      page.getByRole('status').filter({ hasText: '已收起侧边栏（演示）' }),
    ).toBeVisible()
    await page.getByRole('button', { name: '展开侧边栏' }).click()
    await expect(page.getByText('已收起侧边栏（演示）')).toHaveCount(0)
    await expect(
      page.getByRole('status').filter({ hasText: '已展开侧边栏（演示）' }),
    ).toBeVisible()
  })

  test('redirects no-auth login and initialization routes to the workspace', async ({
    page,
  }) => {
    await stubBootstrap(page)

    await page.goto('/app/auth/login')
    await expect(page).toHaveURL(/\/app\/workspace\/overview$/)
    await expect(page.locator('.app-shell')).toHaveAttribute('data-v', 'home')

    await page.goto('/app/auth/initialize')
    await expect(page).toHaveURL(/\/app\/workspace\/overview$/)
    await expect(
      page.getByRole('heading', { level: 1, name: '欢迎回来！' }),
    ).toBeVisible()
  })
})
