import { expect, test } from '@playwright/test'
import type { Page } from '@playwright/test'

import {
  authRoutes,
  detailRoutes,
  globalRoutes,
  pageRoutes,
} from '../src/routes/route-config'

const bootstrapUrl = '**/api/platform/v1/bootstrap'
const businessRoutes = [...pageRoutes, ...detailRoutes, ...globalRoutes]
const appPath = (path: string) => `/app${path}`

/**
 * 业务页当前的一级标题（或仅权限模式开放页面的受限标题）。
 * null 表示该页面主体完全依赖真实后端数据，没有稳定的可见标题，
 * 此时只校验深链未被重定向、且没有落到 404。
 */
const anonymousHeadings: Record<string, string | null> = {
  '/workspace/overview': '欢迎回来！',
  '/workspace/quickstart': '今天要做什么？',
  '/workspace/status': '运行看板',
  '/workspace/tasks': '任务指挥中心',
  '/operations/tasks/timeline': null,
  '/workspace/collaboration': '智能体协作中心',
  '/workspace/quality-cost': '成本与质量中心',
  '/workspace/finance-ledger': '财务账本',
  '/403': '无权访问',
  '/workspace/office': '智能体工作层',
  '/operations/dashboard': '欢迎回来！',
  '/operations/agents': 'Agent 运行态',
  '/operations/agents/:agentId': null,
  '/operations/tasks/:taskId': null,
  '/operations/runs/:runId': null,
  '/operations/workflow-runs/:runId': '智能体协作中心',
  '/operations/approvals': '审批中心',
  '/operations/approvals/:approvalId': '审批详情',
  '/operations/knowledge-bases': '知识库管理',
  '/operations/documents/:documentId': null,
  '/operations/memories': '记忆治理',
  '/operations/memories/:memoryId': '记忆治理',
  '/operations/sessions': '此页面仅在权限模式开放',
  '/operations/conversations': null,
  '/operations/files': '文件资产仅在权限模式开放',
  '/admin/agents': 'Agent 定义',
  '/admin/workflows': '工作流设计',
  '/admin/models/providers': '模型供应商',
  '/admin/models/templates': '模型模板',
  '/admin/models/routing': '模型路由策略',
  '/admin/tools': '工具与 MCP Server',
  '/admin/skills': 'Skills 资源管理',
  '/admin/organization': '此页面仅在权限模式开放',
  '/admin/access-control': '此页面仅在权限模式开放',
  '/admin/rbac': '此页面仅在权限模式开放',
  '/admin/settings': '此页面仅在权限模式开放',
  '/operations/blackboard/:entryId': 'Blackboard 条目详情',
  '/admin/prompts': 'Prompt 与模板管理',
  '/operations/evaluation/datasets': '评测数据集与运行',
  '/operations/evaluation/runs': '评测数据集与运行',
  '/admin/prompts/:promptId': 'Prompt 与模板管理',
  '/operations/knowledge-bases/:collectionId': null,
  '/operations/evaluation/datasets/:datasetId': '评测数据集与运行',
  '/operations/evaluation/runs/:evaluationRunId': '评测数据集与运行',
  '/admin/models/providers/:providerId': '模型供应商',
  '/admin/models/templates/:templateId': '模型模板',
  '/admin/models/routing/:policyId': '模型路由策略详情',
  '/admin/tools/:toolId': null,
  '/admin/skills/:skillId': null,
  '/admin/agents/:agentId': null,
  '/admin/workflows/:workflowId/edit': null,
  '/admin/workflows/:workflowId': null,
  '/operations/sessions/:sessionId': '此页面仅在权限模式开放',
  '/operations/conversations/:conversationId': null,
  '/operations/files/:fileId': '文件资产仅在权限模式开放',
  '/admin/audit/:eventId': '审计事件详情',
  '/search': '全局搜索',
  '/notifications': '通知中心',
  '/admin/audit': '审计中心',
  '/admin/ops': '系统运维',
  '/admin/scheduler/jobs': '调度任务',
  '/admin/scheduler/subscriptions': '事件订阅',
}

const sessionHeadings: Record<string, string | null> = {
  ...anonymousHeadings,
  '/operations/sessions': null,
  '/operations/sessions/:sessionId': null,
  '/operations/files': '文件与产物',
  '/operations/files/:fileId': null,
  '/admin/organization': '组织与成员',
  '/admin/access-control': '角色与权限',
  '/admin/rbac': '角色与权限',
  '/admin/settings': '系统设置',
}

async function stubBootstrap(page: Page, authEnabled: boolean) {
  await page.route(bootstrapUrl, async (route) => {
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({
        auth: { enabled: authEnabled },
        version: 'e2e',
        capabilities: ['prompt_management'],
      }),
    })
  })
}

function concretePath(path: string): string {
  return path.replace(/:([A-Za-z][A-Za-z0-9_]*)/g, '$1-e2e')
}

function pathPattern(path: string): RegExp {
  const pattern = path
    .split('/')
    .map((segment) =>
      segment.startsWith(':')
        ? '[^/]+'
        : segment.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'),
    )
    .join('/')
  return new RegExp(`/app${pattern}$`)
}

async function stubSession(page: Page) {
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

async function expectRoute(
  page: Page,
  routePath: string,
  headings: Record<string, string | null>,
) {
  // 全站冒烟需要在 dev 预览下逐个加载模块，单页解析可能超过默认 5 秒。
  const timeout = 20_000
  const expected = headings[routePath]
  if (expected) {
    await expect(
      page.getByRole('heading', { name: expected, exact: true }),
      `route should render its title: ${routePath}`,
    ).toBeVisible({ timeout })
    return
  }
  const label = `route should resolve without a 404 page: ${routePath}`
  await expect(
    page.getByRole('heading', { name: '页面不存在' }),
    label,
  ).toHaveCount(0, { timeout })
  await expect(page.locator('.app-shell'), label).toBeVisible({ timeout })
  await expect(page, label).toHaveURL(pathPattern(routePath))
}

test.describe('Issue #752 dual-mode full-site browser smoke', () => {
  // 双模式全站遍历包含 60 余条业务路由。
  test.describe.configure({ timeout: 180_000 })

  test('auth=false: all business routes load and identity entry points stay closed', async ({
    page,
  }) => {
    await stubBootstrap(page, false)

    for (const route of businessRoutes) {
      await page.goto(appPath(concretePath(route.path)))
      await expectRoute(page, route.path, anonymousHeadings)
    }

    // B2-08：主导航固定四项，管理入口不再出现在导航中但仍可直接访问。
    await page.goto(appPath('/admin/agents'))
    await expect(
      page.getByRole('heading', { name: 'Agent 定义' }),
    ).toBeVisible()
    const primaryNav = page.getByRole('navigation', { name: '全局导航' })
    await expect(primaryNav.getByRole('link')).toHaveCount(4)
    await expect(
      primaryNav.getByRole('link', { name: '我的事' }),
    ).toBeVisible()
    await expect(primaryNav.getByRole('link', { name: '日程' })).toBeVisible()
    await expect(primaryNav.getByRole('link', { name: '账' })).toBeVisible()
    await expect(primaryNav.getByRole('link', { name: '成本' })).toBeVisible()
    await expect(
      primaryNav.getByRole('link', { name: '组织与成员' }),
    ).toHaveCount(0)
    await expect(
      page.getByRole('link', { name: '登录', exact: true }),
    ).toHaveCount(0)

    for (const route of authRoutes) {
      await page.goto(appPath(route.path))
      await expect(
        page.getByRole('heading', { level: 1, name: '今天要做什么？' }),
        `identity route should redirect to quickstart in auth=false: ${route.path}`,
      ).toBeVisible()
      await expect(page).toHaveURL(/\/app\/workspace\/quickstart$/)
    }
  })

  test('auth=true: business routes require a session and identity routes are exposed', async ({
    page,
  }) => {
    await stubBootstrap(page, true)
    await page.route('**/api/auth/me', async (route) => {
      await route.fulfill({ status: 401, body: '{}' })
    })

    await page.goto(appPath('/auth/login'))
    await expect(
      page.getByRole('heading', { level: 1, name: '登录工作空间' }),
    ).toBeVisible()
    await page.goto(appPath('/auth/initialize'))
    await expect(
      page.getByRole('heading', { level: 1, name: '管理员初始化' }),
    ).toBeVisible()

    await page.unroute('**/api/auth/me')
    await stubSession(page)

    for (const route of businessRoutes) {
      await page.goto(appPath(concretePath(route.path)))
      await expectRoute(page, route.path, sessionHeadings)
    }

    await page.goto(appPath('/admin/settings'))
    await expect(page.getByText('权限模式')).toBeVisible()
    await expect(page.getByText('认证开关')).toBeVisible()
    await expect(page.getByText('已启用')).toBeVisible()
  })

  test('deep links survive a hard refresh in both modes', async ({ page }) => {
    for (const authEnabled of [false, true]) {
      await stubBootstrap(page, authEnabled)
      if (authEnabled) await stubSession(page)
      await page.goto(appPath('/operations/approvals/run-752-e2e'))
      await expect(
        page.getByRole('heading', { level: 1, name: '审批详情' }),
      ).toBeVisible()
      await page.reload()
      await expect(
        page.getByRole('heading', { level: 1, name: '审批详情' }),
      ).toBeVisible()
    }
  })

  test('bootstrap failure is explicit and does not guess an auth mode', async ({
    page,
  }) => {
    await page.route(bootstrapUrl, async (route) => {
      await route.fulfill({
        status: 503,
        contentType: 'application/json',
        body: JSON.stringify({ detail: 'bootstrap unavailable' }),
      })
    })
    await page.goto(appPath('/workspace/overview'))
    await expect(
      page.getByRole('heading', { name: '无法读取服务端启动配置' }),
    ).toBeVisible()
    await expect(page.getByText(/不会自行选择权限模式/)).toBeVisible()
  })
})
