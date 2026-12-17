import { expect, test } from '@playwright/test'
import type { Page } from '@playwright/test'

const appPath = (path: string) => `/app${path}`
const bootstrapPattern = /\/api\/platform\/v1\/bootstrap$/

async function stubBootstrap(page: Page) {
  await page.route(bootstrapPattern, (route) =>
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

const ledgerSummary = {
  book: 'all',
  range: { from: '2026-12-01', to: '2026-12-17' },
  company: { income: '20000.00', expense: '11280.00', net: '8720.00' },
  cost: { tokens: 1234, cost_usd: '0.012345' },
}

const companyEntry = {
  entry_id: 'f-1',
  book: 'company',
  entry_date: '2026-12-15',
  type: 'expense',
  amount: '1280.00',
  category: '办公费',
  description: '显示器',
}

const costEntry = {
  entry_id: 'c-1',
  book: 'cost',
  occurred_at: '2026-12-16T02:00:00Z',
  tokens: 500,
  cost_usd: '0.004321',
  model: 'gpt-4.1',
}

async function stubLedger(page: Page) {
  await page.route(/\/api\/platform\/v1\/ledger\/summary/, (route) => {
    const book = new URL(route.request().url()).searchParams.get('book')
    route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({
        ...ledgerSummary,
        book,
        company: book === 'cost' ? undefined : ledgerSummary.company,
        cost: book === 'company' ? undefined : ledgerSummary.cost,
      }),
    })
  })
  await page.route(/\/api\/platform\/v1\/ledger\/entries/, (route) => {
    const book = new URL(route.request().url()).searchParams.get('book')
    const items =
      book === 'company'
        ? [companyEntry]
        : book === 'cost'
          ? [costEntry]
          : [companyEntry, costEntry]
    route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({ items, next_cursor: null }),
    })
  })
}

test.describe('P0-5 / P0-6 acceptance', () => {
  test('ledger totals match /summary and book switch changes the list', async ({
    page,
  }) => {
    await stubBootstrap(page)
    await stubLedger(page)

    await page.goto(appPath('/workspace/finance-ledger'))
    await expect(
      page.getByRole('heading', { name: '账本', exact: true }),
    ).toBeVisible()

    await expect(page.getByText(/20,000\.00/).first()).toBeVisible()
    await expect(page.getByText(/11,280\.00/).first()).toBeVisible()
    await expect(page.getByText(/8,720\.00/).first()).toBeVisible()
    await expect(page.getByText(/1,234/).first()).toBeVisible()
    await expect(page.getByText(/0\.012345/).first()).toBeVisible()
    await expect(page.getByText(/显示器/).first()).toBeVisible()
    await expect(page.getByText(/gpt-4\.1/).first()).toBeVisible()

    await page.getByRole('tab', { name: '公司账' }).click()
    await expect(page.getByText(/显示器/).first()).toBeVisible()
    await expect(page.getByText(/gpt-4\.1/)).toHaveCount(0)

    await page.getByRole('tab', { name: '成本账' }).click()
    await expect(page.getByText(/gpt-4\.1/).first()).toBeVisible()
    await expect(page.getByText(/办公费/)).toHaveCount(0)
  })

  test('today/overdue/unscheduled filters work and due_at survives reload', async ({
    page,
  }) => {
    await stubBootstrap(page)
    let dueAt = '2026-12-17T18:00:00+08:00'
    let patchedBody: Record<string, unknown> | null = null
    const todayTask = {
      task_id: 't-today',
      run_id: 'r-today',
      agent_id: 'finance',
      status: 'running',
      input: { title: '整理本周账单' },
      planned_date: '2026-12-17',
    }
    const overdueTask = {
      task_id: 't-overdue',
      run_id: 'r-overdue',
      agent_id: 'finance',
      status: 'running',
      input: { title: '补开发票' },
      due_at: '2026-12-16T10:00:00+08:00',
      planned_date: '2026-12-16',
    }

    await page.route(
      /\/api\/platform\/v1\/workbench\/tasks\/[^/]+\/schedule$/,
      (route) => {
        patchedBody = route.request().postDataJSON() as Record<string, unknown>
        dueAt = String(patchedBody?.due_at ?? dueAt)
        route.fulfill({
          status: 200,
          contentType: 'application/json',
          body: JSON.stringify({ ...todayTask, due_at: dueAt }),
        })
      },
    )
    await page.route(
      /\/api\/platform\/v1\/workbench\/tasks(\?.*)?$/,
      (route) => {
        const due = new URL(route.request().url()).searchParams.get('due')
        const all = [{ ...todayTask, due_at: dueAt }, overdueTask]
        const items =
          due === 'today'
            ? [{ ...todayTask, due_at: dueAt }]
            : due === 'overdue'
              ? [overdueTask]
              : all
        route.fulfill({
          status: 200,
          contentType: 'application/json',
          body: JSON.stringify({
            items,
            matched_by: due,
            unscheduled_count: 4,
          }),
        })
      },
    )

    await page.goto(appPath('/workspace/tasks?view=schedule'))
    await expect(
      page.getByRole('heading', { name: '今天该做什么' }),
    ).toBeVisible()
    await expect(page.getByText('整理本周账单')).toBeVisible()
    await expect(page.getByText('补开发票')).toBeVisible()
    await expect(page.getByText(/未排期任务共 4 条/)).toBeVisible()

    const input = page.getByLabel('修改任务 t-today 的截止时间')
    await input.fill('2026-12-17T20:30')
    await page
      .locator('.task-schedule-row', { has: input })
      .getByRole('button', { name: '保存改期' })
      .click()

    await expect(page.getByText(/改期会写入审计留痕，不可撤销/)).toBeVisible()
    expect(patchedBody).toEqual({ due_at: '2026-12-17T20:30:00+08:00' })

    await page.reload()
    await expect(page.getByText('整理本周账单')).toBeVisible()
    await expect(page.getByText(/截止 2026-12-17 20:30/).first()).toBeVisible()
  })
})
