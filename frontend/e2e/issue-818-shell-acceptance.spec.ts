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
  test('renders the four primary navigation entries and keeps active state in sync with routes', async ({
    page,
  }) => {
    await stubBootstrap(page)
    await page.goto('/app/workspace/tasks')

    const shell = page.locator('.app-shell')
    await expect(shell).toHaveAttribute('data-v', 'home')

    const navigation = page.getByRole('navigation', { name: '全局导航' })
    for (const label of ['我的事', '日程', '账', '成本']) {
      await expect(navigation.getByRole('link', { name: label })).toBeVisible()
    }
    await expect(navigation.getByRole('link')).toHaveCount(4)
    // C7：旧入口不再出现在主导航，但路由保留可达（见下方直访断言）。
    for (const legacy of [
      '工作台',
      '3D 办公室',
      '任务中心',
      'Agent 协作',
      'Workflow',
      '成本分摊',
      '系统管理',
    ]) {
      await expect(navigation.getByRole('link', { name: legacy })).toHaveCount(
        0,
      )
    }
    const myWorkLink = navigation.getByRole('link', { name: '我的事' })
    await expect(myWorkLink).toHaveAttribute('aria-current', 'page')

    const costLink = navigation.getByRole('link', { name: '成本' })
    const restColor = await costLink.evaluate(
      (el) => getComputedStyle(el).color,
    )
    await costLink.hover()
    await expect(costLink).not.toHaveCSS('color', restColor)

    await costLink.click()
    await expect(page).toHaveURL(/\/app\/workspace\/quality-cost$/)
    await expect(costLink).toHaveAttribute('aria-current', 'page')

    // 旧入口保留可达：直访 3D 办公室仍切换外壳版本。
    await page.goto('/app/workspace/office')
    await expect(page).toHaveURL(/\/app\/workspace\/office$/)
    await expect(shell).toHaveAttribute('data-v', 'office')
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
    await expect(page.getByRole('button', { name: '通知' })).toBeVisible()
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
    await expect(page).toHaveURL(/\/app\/workspace\/quickstart$/)
    await expect(page.locator('.app-shell')).toHaveAttribute('data-v', 'home')

    await page.goto('/app/auth/initialize')
    await expect(page).toHaveURL(/\/app\/workspace\/quickstart$/)
    await expect(
      page.getByRole('heading', { level: 1, name: '今天要做什么？' }),
    ).toBeVisible()
  })
})
