import { expect, test } from '@playwright/test'
import type { Page } from '@playwright/test'

const bootstrapUrl = '**/api/platform/v1/bootstrap'
const appPath = (path: string) => `/app${path}`

async function stubBootstrap(page: Page, authEnabled: boolean) {
  await page.route(bootstrapUrl, async (route) => {
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({
        auth: { enabled: authEnabled },
        version: 'e2e',
        capabilities: [],
      }),
    })
  })
}

async function fillInitializationForm(page: Page) {
  await page.getByLabel('租户 ID').fill('acme')
  await page.getByLabel('租户名称').fill('Acme')
  await page.getByLabel('管理员邮箱').fill('owner@acme.test')
  await page.getByLabel('管理员姓名').fill('Owner')
  await page
    .getByLabel('管理员密码（至少 12 位）')
    .fill('correct-horse-battery')
  await page.getByLabel('确认密码').fill('correct-horse-battery')
}

test.describe('Issue #809 identity entry and #752 cutover gate', () => {
  test('auth=false never exposes login or administrator initialization', async ({
    page,
  }) => {
    await stubBootstrap(page, false)
    await page.goto(appPath('/auth/login'))
    await expect(page).toHaveURL(/\/app\/workspace\/quickstart$/)
    await expect(
      page.getByRole('heading', { level: 1, name: '今天要做什么？' }),
    ).toBeVisible()

    await page.goto(appPath('/auth/initialize'))
    await expect(page).toHaveURL(/\/app\/workspace\/quickstart$/)
    await expect(
      page.getByRole('heading', { level: 1, name: '今天要做什么？' }),
    ).toBeVisible()
    await expect(
      page.getByRole('heading', { name: '管理员初始化' }),
    ).toHaveCount(0)
  })

  test('auth=true initializes the first administrator, then establishes a session', async ({
    page,
  }) => {
    await stubBootstrap(page, true)
    let authenticated = false
    let initializePayload: Record<string, unknown> | undefined

    await page.route('**/api/auth/initialize', async (route) => {
      initializePayload = route.request().postDataJSON() as Record<
        string,
        unknown
      >
      await route.fulfill({
        status: 201,
        contentType: 'application/json',
        body: JSON.stringify({
          initialized: true,
          tenant_id: 'acme',
          user_id: 'owner-1',
        }),
      })
    })
    await page.route('**/api/auth/login', async (route) => {
      authenticated = true
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({
          authenticated: true,
          tenant_id: 'acme',
          expires_at: '2030-01-01T00:00:00Z',
          csrf_header: 'X-CSRF-Token',
        }),
      })
    })
    await page.route('**/api/auth/me', async (route) => {
      if (!authenticated) {
        await route.fulfill({
          status: 401,
          contentType: 'application/json',
          body: '{}',
        })
        return
      }
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({
          tenant_id: 'acme',
          principal_type: 'user',
          user: {
            user_id: 'owner-1',
            email: 'owner@acme.test',
            display_name: 'Owner',
          },
        }),
      })
    })

    await page.goto(appPath('/auth/initialize'))
    await expect(
      page.getByRole('heading', { level: 1, name: '管理员初始化' }),
    ).toBeVisible()
    await fillInitializationForm(page)
    await page.getByRole('button', { name: '创建首位管理员' }).click()

    await expect(
      page.getByRole('status').filter({ hasText: '管理员初始化成功' }),
    ).toBeVisible()
    await expect(page.getByText('租户 acme 已创建')).toBeVisible()
    expect(initializePayload).toMatchObject({
      tenant_id: 'acme',
      tenant_name: 'Acme',
      email: 'owner@acme.test',
      display_name: 'Owner',
    })
    expect(String(initializePayload?.password)).toBe('correct-horse-battery')

    await page.getByRole('link', { name: '前往登录' }).click()
    await expect(page).toHaveURL(/\/app\/auth\/login$/)
    await page.getByLabel('工作邮箱').fill('owner@acme.test')
    await page.getByLabel('租户 ID').fill('acme')
    await page.getByLabel('密码').fill('correct-horse-battery')
    await page.getByRole('button', { name: '登录', exact: true }).click()
    await expect(page).toHaveURL(/\/app\/workspace\/overview$/)
    await expect(
      page.getByRole('heading', { level: 1, name: '欢迎回来！' }),
    ).toBeVisible()
  })

  test('auth=true rejects a repeated first-admin initialization with 409', async ({
    page,
  }) => {
    await stubBootstrap(page, true)
    await page.route('**/api/auth/me', async (route) => {
      await route.fulfill({
        status: 401,
        contentType: 'application/json',
        body: '{}',
      })
    })
    await page.route('**/api/auth/initialize', async (route) => {
      await route.fulfill({
        status: 409,
        contentType: 'application/json',
        body: JSON.stringify({
          message: 'platform is already initialized',
        }),
      })
    })

    await page.goto(appPath('/auth/initialize'))
    await fillInitializationForm(page)
    await page.getByRole('button', { name: '创建首位管理员' }).click()

    await expect(page.getByRole('alert')).toContainText(
      '平台已完成初始化，不能重复创建首位管理员',
    )
    await expect(page).toHaveURL(/\/app\/auth\/initialize$/)
  })

  test('login rejects invalid credentials and lands on the workspace overview after success', async ({
    page,
  }) => {
    await stubBootstrap(page, true)
    await page.route('**/api/auth/me', async (route) => {
      await route.fulfill({
        status: 401,
        contentType: 'application/json',
        body: '{}',
      })
    })
    await page.route('**/api/auth/login', async (route) => {
      const body = route.request().postDataJSON() as { password?: string }
      if (body.password !== 'valid-password') {
        await route.fulfill({
          status: 401,
          contentType: 'application/json',
          body: JSON.stringify({ message: 'invalid credentials' }),
        })
        return
      }
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({ authenticated: true }),
      })
    })

    await page.goto(appPath('/auth/login'))
    await page.getByLabel('租户 ID').fill('acme')
    await page.getByLabel('工作邮箱').fill('user@acme.test')
    await page.getByLabel('密码').fill('wrong-password')
    await page.getByRole('button', { name: '登录', exact: true }).click()
    await expect(page.getByRole('alert')).toContainText(
      '邮箱、密码或租户信息不正确',
    )
    await expect(page).toHaveURL(/\/app\/auth\/login$/)

    await page.getByLabel('密码').fill('valid-password')
    await page.getByRole('button', { name: '登录', exact: true }).click()
    await expect(page).toHaveURL(/\/app\/workspace\/overview$/)
    await expect(
      page.getByRole('heading', { level: 1, name: '欢迎回来！' }),
    ).toBeVisible()
  })
})
