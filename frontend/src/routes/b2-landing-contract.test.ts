import { describe, expect, it } from 'vitest'
import { matchRoutes } from 'react-router-dom'

import {
  DEFAULT_LANDING_PATH,
  FINANCE_LEDGER_CAPABILITY,
  authRoutes,
  detailRoutes,
  getAuthEntryRedirect,
  getPrimaryNavigation,
  getVisibleNavigation,
  globalRoutes,
  isCanonicalRouteSetValid,
  navigationSections,
  pageRoutes,
  primaryNavigation,
  resolveEffectiveCapabilities,
} from './route-config'
import { DEFAULT_ROUTE, resolveRoute } from '../routes'

const canonicalRoutes = [
  ...pageRoutes,
  ...detailRoutes,
  ...globalRoutes,
  ...authRoutes,
]
const routeObjects = canonicalRoutes.map((route) => ({ path: route.path }))

describe('B2-01 default landing page', () => {
  it('lands / and /app on quickstart in both router and legacy resolver', () => {
    expect(DEFAULT_LANDING_PATH).toBe('/workspace/quickstart')
    expect(getAuthEntryRedirect(false)).toBe(DEFAULT_LANDING_PATH)
    expect(DEFAULT_ROUTE.path).toBe(DEFAULT_LANDING_PATH)
    expect(resolveRoute('/')?.path).toBe(DEFAULT_LANDING_PATH)
    expect(resolveRoute('/workspace/quickstart')?.path).toBe(
      DEFAULT_LANDING_PATH,
    )
    expect(
      matchRoutes(routeObjects, DEFAULT_LANDING_PATH),
      'quickstart must stay a registered deep link',
    ).not.toBeNull()
  })

  it('keeps overview reachable but no longer the default', () => {
    expect(
      matchRoutes(routeObjects, '/workspace/overview'),
      'overview route must stay registered',
    ).not.toBeNull()
    expect(DEFAULT_LANDING_PATH).not.toBe('/workspace/overview')
  })

  it('keeps an unknown path a 404 instead of falling back to quickstart', () => {
    expect(matchRoutes(routeObjects, '/unknown/path')).toBeNull()
    expect(resolveRoute('/unknown/path')).toBeUndefined()
  })
})

describe('B2-08 primary navigation', () => {
  it('renders exactly four items in the signed order under both auth modes', () => {
    for (const authEnabled of [false, true]) {
      const items = getPrimaryNavigation(authEnabled)
      expect(items).toHaveLength(4)
      expect(items.map((item) => item.label)).toEqual([
        '我的事',
        '日程',
        '账',
        '成本',
      ])
      expect(items.map((item) => item.path)).toEqual([
        '/workspace/tasks',
        '/workspace/tasks?view=schedule',
        '/workspace/finance-ledger',
        '/workspace/quality-cost',
      ])
    }
  })

  it('points every primary nav item at a registered route', () => {
    const paths = new Set(canonicalRoutes.map((route) => route.path))
    for (const item of getPrimaryNavigation(false)) {
      expect(paths.has(item.path.split('?')[0]), item.path).toBe(true)
    }
  })

  it('hides overview and legacy groups from primary navigation only', () => {
    expect(getPrimaryNavigation(true).map((item) => item.path)).not.toContain(
      '/workspace/overview',
    )
    expect(
      getVisibleNavigation(true).flatMap((group) =>
        group.items.map((item) => item.path),
      ),
    ).toContain('/workspace/overview')
  })

  it('keeps the ledger and cost entries as separate destinations', () => {
    const ledger = getPrimaryNavigation(false).find(
      (item) => item.id === 'ledger',
    )
    const cost = getPrimaryNavigation(false).find((item) => item.id === 'cost')
    expect(ledger?.path).toBe('/workspace/finance-ledger')
    expect(cost?.path).toBe('/workspace/quality-cost')
  })

  it('gates the ledger entry on the B2-05 capability and treats it as delivered with this build', () => {
    const route = pageRoutes.find(
      (item) => item.path === '/workspace/finance-ledger',
    )
    expect(route?.capability).toBe(FINANCE_LEDGER_CAPABILITY)
    expect(
      primaryNavigation.find((item) => item.id === 'ledger')?.capability,
    ).toBe(FINANCE_LEDGER_CAPABILITY)
    // 服务端 bootstrap 还没有该键时，前端按「本批次已交付」展示账入口。
    expect(resolveEffectiveCapabilities(['office'])).toEqual(
      expect.arrayContaining(['office', FINANCE_LEDGER_CAPABILITY]),
    )
    expect(getPrimaryNavigation(false, [])).toHaveLength(4)
  })
})

describe('B2-01 /403 contract', () => {
  it('registers /403 as a global route rendered by ForbiddenState', () => {
    const route = globalRoutes.find((item) => item.path === '/403')
    expect(route).toMatchObject({
      pageId: 'GLOBAL-FORBIDDEN',
      owner: '#809',
    })
    expect(matchRoutes(routeObjects, '/403')).not.toBeNull()
    expect(isCanonicalRouteSetValid()).toBe(true)
  })

  it('never exposes /403 in navigation data', () => {
    const visiblePaths = getVisibleNavigation(true).flatMap((group) =>
      group.items.map((item) => item.path),
    )
    const sectionPaths = navigationSections.flatMap((section) => [
      section.path,
      ...section.subpages.map((page) => page.path),
    ])
    expect(visiblePaths).not.toContain('/403')
    expect(sectionPaths).not.toContain('/403')
    expect(getPrimaryNavigation(true).map((item) => item.path)).not.toContain(
      '/403',
    )
  })
})

describe('B2-01 / B2-05 page mounting', () => {
  it('mounts QuickStartPage and FinanceLedgerPage for their canonical routes', async () => {
    const [{ resolveLandingPage }, { QuickStartPage }, { FinanceLedgerPage }] =
      await Promise.all([
        import('../App'),
        import('../features/quickstart/QuickStartPage'),
        import('../features/finance/FinanceLedgerPage'),
      ])
    expect(resolveLandingPage('/workspace/quickstart')?.type).toBe(
      QuickStartPage,
    )
    expect(resolveLandingPage('/workspace/finance-ledger')?.type).toBe(
      FinanceLedgerPage,
    )
    expect(resolveLandingPage('/workspace/overview')).toBeNull()
  })

  it('registers the finance ledger page under the 账 entry', () => {
    expect(
      pageRoutes.find((route) => route.path === '/workspace/finance-ledger'),
    ).toMatchObject({
      pageId: 'WS-FINANCE-LEDGER',
      section: '工作空间',
    })
  })
})
