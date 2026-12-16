// @vitest-environment jsdom
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const getMock = vi.hoisted(() => vi.fn())
const postMock = vi.hoisted(() => vi.fn())

vi.mock('@/lib/api/api-client', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/api/api-client')>()
  return {
    ...actual,
    apiClient: { get: getMock, post: postMock },
  }
})

import { ApiError } from '@/lib/api/api-client'
import { QuickStartPage } from './QuickStartPage'

const CACHE_KEY = 'platform.quickstart.recent-tasks.v1'

const agent = {
  item_id: 'ag-1',
  kind: 'agent',
  version: 3,
  status: 'published',
  definition: { name: '财务助手', description: '核对账单与差异' },
}

const serverTask = {
  task_id: 't-server',
  agent_id: 'ag-1',
  status: 'succeeded',
  created_at: new Date().toISOString(),
  input: { message: '汇总昨天的流水' },
}

function renderPage() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  })
  return {
    client,
    ...render(
      <QueryClientProvider client={client}>
        <MemoryRouter>
          <QuickStartPage />
        </MemoryRouter>
      </QueryClientProvider>,
    ),
  }
}

function stubHappyPath() {
  getMock.mockImplementation((path: string) => {
    if (path === '/platform/v1/workbench/capabilities')
      return Promise.resolve({ features: { task_execution: true } })
    if (path === '/platform/v1/registry/agent?limit=100')
      return Promise.resolve({ items: [agent] })
    if (path === '/platform/v1/workbench/tasks')
      return Promise.resolve({ items: [serverTask] })
    if (path.startsWith('/platform/v1/quotas/usage/summary'))
      return Promise.resolve({
        estimated_cost_usd: '12.34',
        events: 3,
        total_tokens: 1200,
      })
    return Promise.reject(new Error(`unexpected path: ${path}`))
  })
}

describe('QuickStartPage landing flow', () => {
  let client: QueryClient | undefined

  beforeEach(() => {
    window.localStorage.clear()
    getMock.mockReset()
    postMock.mockReset()
    stubHappyPath()
  })

  afterEach(() => {
    cleanup()
    client?.clear()
    client = undefined
  })

  it('renders the one-line composer, today tasks and this month cost in the first screen', async () => {
    const rendered = renderPage()
    client = rendered.client

    expect(screen.getByText('今天要做什么？')).toBeTruthy()
    expect(screen.getByLabelText('选择 Agent')).toBeTruthy()
    expect(screen.getByLabelText('一句话任务')).toBeTruthy()
    expect(screen.getByLabelText('今天的事')).toBeTruthy()
    expect(screen.getByLabelText('本月成本')).toBeTruthy()

    expect(
      (await screen.findAllByText('汇总昨天的流水')).length,
    ).toBeGreaterThan(0)
    expect(await screen.findByText('财务助手（v3）')).toBeTruthy()
    expect(
      await screen.findByText((content) => content.includes('12.34')),
    ).toBeTruthy()

    expect(getMock).toHaveBeenCalledWith(
      '/platform/v1/registry/agent?limit=100',
    )
    expect(getMock).toHaveBeenCalledWith('/platform/v1/workbench/tasks')
  })

  it('submits one line to the tasks API and shows the created task card', async () => {
    postMock.mockResolvedValue({ task_id: 't-new', status: 'queued' })
    const rendered = renderPage()
    client = rendered.client

    await screen.findByText('财务助手（v3）')
    fireEvent.change(screen.getByLabelText('选择 Agent'), {
      target: { value: 'ag-1' },
    })
    fireEvent.change(screen.getByLabelText('一句话任务'), {
      target: { value: '核账清单并标出差异' },
    })
    fireEvent.click(screen.getByRole('button', { name: '下达' }))

    await waitFor(() =>
      expect(postMock).toHaveBeenCalledWith('/platform/v1/workbench/tasks', {
        agent_id: 'ag-1',
        input: { message: '核账清单并标出差异' },
        priority: 100,
      }),
    )

    const card = await screen.findByLabelText('刚下达的任务')
    expect(within(card).getByText('核账清单并标出差异')).toBeTruthy()
    expect(within(card).getByText(/t-new/)).toBeTruthy()
    const cached = JSON.parse(
      window.localStorage.getItem(CACHE_KEY) ?? '[]',
    ) as { task_id: string }[]
    expect(cached[0].task_id).toBe('t-new')
  })

  it('keeps a submitted task visible after refresh when the task list is unavailable', async () => {
    window.localStorage.setItem(
      CACHE_KEY,
      JSON.stringify([
        {
          task_id: 't-cached',
          agent_id: 'ag-1',
          status: 'queued',
          created_at: new Date().toISOString(),
          input: { message: '刷新后仍要看到的事' },
        },
      ]),
    )
    getMock.mockImplementation((path: string) => {
      if (path === '/platform/v1/workbench/tasks')
        return Promise.reject(
          new ApiError('task list unavailable', {
            status: 503,
            code: 'unavailable',
          }),
        )
      if (path === '/platform/v1/workbench/capabilities')
        return Promise.resolve({ features: { task_execution: true } })
      if (path === '/platform/v1/registry/agent?limit=100')
        return Promise.resolve({ items: [agent] })
      return Promise.resolve({})
    })

    const rendered = renderPage()
    client = rendered.client

    expect((await screen.findAllByText(/本地快照/)).length).toBeGreaterThan(0)
    expect(
      (await screen.findAllByText('刷新后仍要看到的事')).length,
    ).toBeGreaterThan(0)
  })
})
