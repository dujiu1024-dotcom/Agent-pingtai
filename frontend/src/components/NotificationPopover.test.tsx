// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const getMock = vi.hoisted(() => vi.fn())

vi.mock('@/lib/api/api-client', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/api/api-client')>()
  return {
    ...actual,
    apiClient: { get: getMock },
  }
})

import { NotificationPopover } from './NotificationPopover'

const items = [
  {
    id: 'ap-1',
    kind: 'approval',
    level: 'warning',
    title: '待审批：ledger_add_entry',
    detail: '资源 ledger:main · 风险 3',
    at: '2026-12-16T08:00:00+00:00',
    path: '/operations/approvals/ap-1',
  },
  {
    id: 'run-9',
    kind: 'dead_letter',
    level: 'error',
    title: 'Run 进入死信',
    detail: 'worker crashed',
    at: '2026-12-16T09:00:00+00:00',
    path: '/operations/runs/run-9',
  },
]

function renderPopover(onClose = vi.fn()) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  })
  return {
    client,
    onClose,
    ...render(
      <QueryClientProvider client={client}>
        <MemoryRouter>
          <NotificationPopover onClose={onClose} />
        </MemoryRouter>
      </QueryClientProvider>,
    ),
  }
}

describe('NotificationPopover', () => {
  let client: QueryClient | undefined

  beforeEach(() => {
    getMock.mockReset()
    getMock.mockResolvedValue({ items, count: items.length })
  })

  afterEach(() => {
    cleanup()
    client?.clear()
    client = undefined
  })

  it('shows pending approvals and dead-letter runs with deep links', async () => {
    const rendered = renderPopover()
    client = rendered.client

    expect(await screen.findByText('待审批：ledger_add_entry')).toBeTruthy()
    expect(screen.getByText('Run 进入死信')).toBeTruthy()
    expect(
      screen
        .getByText('待审批：ledger_add_entry')
        .closest('a')
        ?.getAttribute('href'),
    ).toBe('/operations/approvals/ap-1')
    expect(
      screen.getByText('Run 进入死信').closest('a')?.getAttribute('href'),
    ).toBe('/operations/runs/run-9')
    expect(getMock).toHaveBeenCalledWith('/platform/v1/notifications')
  })

  it('closes on Escape', async () => {
    const rendered = renderPopover()
    client = rendered.client

    await screen.findByText('Run 进入死信')
    fireEvent.keyDown(window, { key: 'Escape' })
    expect(rendered.onClose).toHaveBeenCalled()
  })
})
