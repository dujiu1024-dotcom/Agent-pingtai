import { createElement } from 'react'
import type { ReactElement } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { describe, expect, it } from 'vitest'
import { MemoryRouter } from 'react-router-dom'

import { AuthProvider } from '@/providers/AuthProvider'

import { AgentCollaborationCenter } from './AgentCollaborationCenter'

// Regression guard: this page calls useAuth(), so it must always render inside
// AuthProvider (mounted by BootstrapGate with the server-declared auth mode).
function renderCollaborationPage(element?: ReactElement) {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  })
  return renderToStaticMarkup(
    createElement(
      QueryClientProvider,
      { client: queryClient },
      createElement(
        AuthProvider,
        { enabled: false },
        createElement(
          MemoryRouter,
          { initialEntries: ['/workspace/collaboration'] },
          element ?? createElement(AgentCollaborationCenter),
        ),
      ),
    ),
  )
}

describe('AgentCollaborationCenter rendering', () => {
  it('renders the collaboration workspace without an authenticated session', () => {
    const markup = renderCollaborationPage()

    expect(markup).toContain('智能体协作中心')
    expect(markup).toContain('智能体团队')
  })

  it('renders the run-scoped deep link route', () => {
    const markup = renderCollaborationPage(
      <AgentCollaborationCenter initialRunId="run-1" />,
    )

    expect(markup).toContain('智能体协作中心')
    expect(markup).toContain('运行执行时间线')
  })
})
