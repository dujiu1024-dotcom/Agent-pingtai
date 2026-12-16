import { expect, test } from '@playwright/test'
import type { Page } from '@playwright/test'

const organizationPayload = {
  items: [
    {
      section: 'tenants',
      rows: [{ tenant_id: 'acme', display_name: 'Acme', status: 'active' }],
      count: 1,
    },
    {
      section: 'users',
      rows: [{ user_id: 'u-1', email: 'owner@acme.test', status: 'active' }],
      count: 1,
    },
    {
      section: 'tenant_memberships',
      rows: [{ tenant_id: 'acme', user_id: 'u-1', status: 'active' }],
      count: 1,
    },
  ],
}

const accessPayload = {
  items: [
    {
      section: 'roles',
      rows: [{ role_id: 'owner', name: '所有者', is_system: true }],
      count: 1,
    },
    {
      section: 'role_bindings',
      rows: [{ role_id: 'owner', subject_type: 'user', subject_id: 'u-1' }],
      count: 1,
    },
    {
      section: 'role_permissions',
      rows: [{ role_id: 'owner', permission_key: 'platform.admin' }],
      count: 1,
    },
  ],
}

// 组织与成员 / 角色与权限仅在权限模式开放，需同时准备 auth.enabled=true 与会话。
async function stubAuthMode(page: Page) {
  await page.route('**/api/platform/v1/bootstrap', async (route) => {
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({
        auth: { enabled: true },
        version: 'e2e',
        capabilities: [],
      }),
    })
  })
  await page.route('**/api/auth/me', async (route) => {
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({
        tenant_id: 'acme',
        principal_type: 'user',
        user: {
          user_id: 'u-1',
          email: 'owner@acme.test',
          display_name: 'Owner',
        },
      }),
    })
  })
}

test('organization route renders live admin data', async ({ page }) => {
  await stubAuthMode(page)
  await page.route('**/api/platform/v1/admin/organization', async (route) => {
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify(organizationPayload),
    })
  })
  await page.goto('/app/admin/organization')
  await expect(
    page.getByRole('heading', { level: 1, name: '组织与成员' }),
  ).toBeVisible()

  const tabs = page.getByRole('tablist', { name: '分区切换' })
  await expect(tabs.getByRole('tab', { name: /租户/ })).toBeVisible()
  await expect(tabs.getByRole('tab', { name: /成员账号/ })).toBeVisible()
  // 每个分区同一时刻只渲染一个表格区块。
  await expect(page.locator('.admin-section')).toHaveCount(1)
  await expect(page.getByText('Acme')).toBeVisible()

  await tabs.getByRole('tab', { name: /成员账号/ }).click()
  await expect(page.getByText('owner@acme.test')).toBeVisible()
  await expect(page.locator('.admin-section')).toHaveCount(1)
})

test('RBAC route renders live access-control data', async ({ page }) => {
  await stubAuthMode(page)
  await page.route('**/api/platform/v1/admin/access-control', async (route) => {
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify(accessPayload),
    })
  })
  await page.goto('/app/admin/access-control')
  // /admin/access-control 是历史路径，当前规范路由为 /admin/rbac。
  await expect(page).toHaveURL(/\/app\/admin\/rbac$/)
  await expect(
    page.getByRole('heading', { level: 1, name: '角色与权限' }),
  ).toBeVisible()

  const tabs = page.getByRole('tablist', { name: '分区切换' })
  await expect(tabs.getByRole('tab')).toHaveCount(3)
  await expect(page.locator('.admin-section')).toHaveCount(1)
  await expect(page.getByText('所有者')).toBeVisible()

  await tabs.getByRole('tab', { name: /角色权限/ }).click()
  await expect(page.getByText('platform.admin')).toBeVisible()
  await expect(page.locator('.admin-section')).toHaveCount(1)
})
