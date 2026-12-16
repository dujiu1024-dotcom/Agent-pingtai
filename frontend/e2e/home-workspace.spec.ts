import { expect, test } from '@playwright/test'
import type { Page } from '@playwright/test'

const bootstrapUrl = '**/api/platform/v1/bootstrap'

async function stubBootstrap(page: Page) {
  await page.route(bootstrapUrl, (route) =>
    route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({
        auth: { enabled: false },
        version: 'e2e',
        capabilities: [],
      }),
    }),
  )
}

async function stubWorkbench(page: Page) {
  await page.route('**/api/platform/v1/workbench/tasks', (route) =>
    route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({
        items: [
          {
            task_id: 'task-running',
            title: '正在运行的任务',
            status: 'running',
            agent_id: 'agent-coder',
            updated_at: '2026-11-22T10:00:00Z',
          },
          {
            task_id: 'task-approval',
            title: '等待审批的任务',
            status: 'waiting_approval',
            agent_id: 'agent-analyst',
            updated_at: '2026-11-22T09:00:00Z',
          },
          {
            task_id: 'task-done',
            title: '已完成的任务',
            status: 'succeeded',
            agent_id: 'agent-coder',
            updated_at: '2026-11-22T08:00:00Z',
          },
        ],
      }),
    }),
  )
  await page.route('**/api/platform/v1/registry/agent', (route) =>
    route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({
        items: [
          { item_id: 'agent-coder', status: 'active' },
          { item_id: 'agent-analyst', status: 'registered' },
        ],
      }),
    }),
  )
  await page.route('**/api/platform/v1/quotas/usage/summary?**', (route) =>
    route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({
        events: 2,
        input_tokens: 80,
        output_tokens: 40,
        total_tokens: 120,
        runtime_ms: 4000,
        estimated_cost_usd: '0.1200',
        provider_reported_cost_usd: '0.1000',
        reconciled_event_cost_usd: '0.1100',
        by_model: {
          'e2e-model': {
            events: 2,
            input_tokens: 80,
            output_tokens: 40,
            cost_usd: '0.1200',
          },
        },
        by_agent: {
          'agent-analyst': {
            events: 3,
            runtime_ms: 9000,
            input_tokens: 60,
            output_tokens: 30,
            cost_usd: '0.0800',
          },
          'agent-coder': {
            events: 1,
            runtime_ms: 2000,
            input_tokens: 20,
            output_tokens: 10,
            cost_usd: '0.0400',
          },
        },
      }),
    }),
  )
  await page.route('**/api/platform/v1/quotas/usage?**', (route) =>
    route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({
        items: [
          {
            event_id: 'usage-1',
            run_id: 'run-1',
            model_key: 'e2e-model',
            input_tokens: 60,
            output_tokens: 60,
            total_tokens: 120,
            cost_usd: '0.1200',
            agent_id: 'agent-coder',
            runtime_ms: 2000,
            source: 'e2e',
            occurred_at: new Date().toISOString(),
          },
        ],
      }),
    }),
  )
}

test('Home workspace renders API-backed task, popular Agent and activity panels', async ({
  page,
}) => {
  await stubBootstrap(page)
  await stubWorkbench(page)

  // 默认落地已改为指令中心；工作台面板仍保留在 /workspace/overview（C7 直访可达）。
  await page.goto('/app/workspace/overview')
  await expect(
    page.getByRole('heading', { level: 1, name: '欢迎回来！' }),
  ).toBeVisible()
  await expect(page.getByText(/2 个 Agent 在册/)).toBeVisible()
  // 3D 快捷入口热区在 900px 以下隐藏，此时入口回落到全局导航。
  const navigation = page.getByRole('navigation', { name: '全局导航' })
  if ((page.viewportSize()?.width ?? 0) > 900) {
    await expect(page.getByRole('link', { name: 'Agent 助手' })).toBeVisible()
  } else {
    await expect(navigation.getByRole('link', { name: '我的事' })).toBeVisible()
  }
  await expect(page.getByRole('button', { name: '主题' })).toBeVisible()

  await expect(page.getByRole('heading', { name: '我的工作台' })).toBeVisible()
  await expect(page.getByRole('tab', { name: /进行中/ })).toBeVisible()
  await expect(page.getByText('正在运行的任务')).toBeVisible()
  await expect(page.getByText('已完成的任务')).toHaveCount(0)

  await expect(page.getByRole('heading', { name: '系统概览' })).toBeVisible()
  await expect(page.getByText('Token 用量')).toBeVisible()

  await expect(page.getByRole('heading', { name: '热门 Agent' })).toBeVisible()
  await expect(page.getByText('agent-analyst')).toBeVisible()
  await expect(page.getByText('agent-coder')).toBeVisible()

  await expect(page.getByRole('heading', { name: '最近动态' })).toBeVisible()
  await expect(page.getByText('e2e-model · 120 tokens')).toBeVisible()

  await page.getByRole('tab', { name: /待审批/ }).click()
  await expect(page.getByText('等待审批的任务')).toBeVisible()
  await expect(page.getByText('正在运行的任务')).toHaveCount(0)

  // C7：Workflow 等旧入口从主导航隐藏，但路由仍可直接访问。
  await page.goto('/app/admin/workflows')
  await expect(page).toHaveURL(/\/app\/admin\/workflows$/)
  await expect(page.locator('h1')).toBeVisible()
})
