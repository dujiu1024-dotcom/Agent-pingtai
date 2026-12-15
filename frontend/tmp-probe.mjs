/* global document */
import { chromium } from '@playwright/test'
const routes = [
  '/workspace/quickstart',
  '/workspace/status',
  '/workspace/overview',
  '/admin/workflows',
  '/admin/prompts',
  '/admin/agents',
  '/admin/scheduler/jobs',
  '/admin/scheduler/subscriptions',
  '/admin/audit',
  '/admin/ops',
  '/admin/tools',
  '/admin/skills',
  '/admin/models/providers',
  '/admin/organization',
  '/admin/rbac',
  '/admin/settings',
  '/operations/sessions',
  '/operations/conversations',
  '/operations/files',
  '/operations/knowledge-bases',
  '/operations/approvals',
  '/operations/tasks',
  '/operations/agents',
  '/operations/memories',
  '/operations/evaluation/datasets',
  '/operations/evaluation/runs',
  '/workspace/quality-cost',
  '/workspace/collaboration',
  '/workspace/tasks',
  '/workspace/office',
  '/notifications',
  '/search',
]
const browser = await chromium.launch({ headless: true })
for (const p of routes) {
  const ctx = await browser.newContext({
    ignoreHTTPSErrors: true,
    viewport: { width: 1400, height: 900 },
  })
  const page = await ctx.newPage()
  await page.goto(`https://127.0.0.1:8000/app${p}`, {
    waitUntil: 'networkidle',
  })
  await page.waitForTimeout(800)
  const out = await page.evaluate(() => ({
    title: document.querySelector('h1')?.textContent?.trim() ?? '-',
    placeholder: document.body.innerText.includes('业务页面待模块接入'),
    err: document.body.innerText.includes('页面发生异常'),
    tabs: Array.from(document.querySelectorAll('.section-tab'))
      .map((e) => e.textContent.trim())
      .join(' | '),
  }))
  console.log(
    p,
    '|',
    out.title,
    '|',
    out.placeholder ? '占位' : out.err ? '崩溃' : 'OK',
    out.tabs ? '| tabs: ' + out.tabs.slice(0, 80) : '',
  )
  await ctx.close()
}
await browser.close()
