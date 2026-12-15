// @vitest-environment jsdom
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { ApiError } from '@/lib/api/api-client'

const getMock = vi.hoisted(() => vi.fn())
const postMock = vi.hoisted(() => vi.fn())

vi.mock('@/lib/api/api-client', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/api/api-client')>()
  return {
    ...actual,
    apiClient: { get: getMock, post: postMock },
  }
})

import { ApprovalCenterPage } from './ApprovalCenterPage'

const pendingRecord = {
  approval_id: 'ap-pending',
  action: 'deploy.release',
  resource: 'project:demo',
  risk_level: 2,
  status: 'pending',
  requested_by: 'user-1',
  expires_at: new Date(Date.now() + 10 * 60_000).toISOString(),
}

const expiredRecord = {
  approval_id: 'ap-expired',
  action: 'finance.refund',
  resource: 'order:42',
  risk_level: 3,
  status: 'pending',
  requested_by: 'user-2',
  expires_at: new Date(Date.now() - 60_000).toISOString(),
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
          <ApprovalCenterPage />
        </MemoryRouter>
      </QueryClientProvider>,
    ),
  }
}

describe('ApprovalCenterPage', () => {
  let client: QueryClient | undefined

  beforeEach(() => {
    getMock.mockReset()
    postMock.mockReset()
    getMock.mockResolvedValue({ items: [pendingRecord, expiredRecord] })
  })

  afterEach(() => {
    cleanup()
    client?.clear()
    client = undefined
  })

  it('shows pending and expired approvals with the right affordances', async () => {
    const rendered = renderPage()
    client = rendered.client

    expect(await screen.findByText('ap-pending')).toBeTruthy()
    expect(screen.getByText('ap-expired')).toBeTruthy()
    expect(screen.getByLabelText('通过审批 ap-pending')).toBeTruthy()
    expect(screen.getByLabelText('拒绝审批 ap-pending')).toBeTruthy()
    expect(screen.queryByLabelText('通过审批 ap-expired')).toBeNull()
    expect(screen.getByText('已过期，不能再决策')).toBeTruthy()
    expect(getMock).toHaveBeenCalledWith('/platform/v1/approvals')
  })

  it('approves a pending record through the existing decision API and shows the new status', async () => {
    postMock.mockResolvedValue({
      approval_id: 'ap-pending',
      status: 'approved',
    })
    const rendered = renderPage()
    client = rendered.client

    fireEvent.click(await screen.findByLabelText('通过审批 ap-pending'))

    await waitFor(() =>
      expect(postMock).toHaveBeenCalledWith(
        '/platform/v1/approvals/ap-pending/decision',
        { approved: true },
      ),
    )
    expect(await screen.findByText('本次处理结果')).toBeTruthy()
    expect(screen.getByText('已通过')).toBeTruthy()
    await waitFor(() => expect(getMock.mock.calls.length).toBeGreaterThan(1))
  })

  it('rejects a pending record and refreshes away from the pending list', async () => {
    postMock.mockResolvedValue({
      approval_id: 'ap-pending',
      status: 'rejected',
    })
    const rendered = renderPage()
    client = rendered.client

    fireEvent.click(await screen.findByLabelText('拒绝审批 ap-pending'))

    await waitFor(() =>
      expect(postMock).toHaveBeenCalledWith(
        '/platform/v1/approvals/ap-pending/decision',
        { approved: false },
      ),
    )
    expect(await screen.findByText('已拒绝')).toBeTruthy()
  })

  it('explains a 409 conflict when the approval expired or was already decided', async () => {
    postMock.mockRejectedValue(
      new ApiError('approval is expired, already decided, or unavailable', {
        status: 409,
        code: 'conflict',
      }),
    )
    const rendered = renderPage()
    client = rendered.client

    fireEvent.click(await screen.findByLabelText('通过审批 ap-pending'))

    const alert = await screen.findByRole('alert')
    expect(alert.textContent).toContain('已过期或已被处理')
  })

  it('keeps an expired approval visible after the server stops returning it', async () => {
    let listCalls = 0
    getMock.mockImplementation((path: string) => {
      if (path === '/platform/v1/approvals') {
        listCalls += 1
        return Promise.resolve({
          items: listCalls === 1 ? [pendingRecord] : [],
        })
      }
      return Promise.resolve({ ...pendingRecord, status: 'expired' })
    })
    const rendered = renderPage()
    client = rendered.client

    expect(await screen.findByText('ap-pending')).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: '刷新' }))

    expect(await screen.findByText('已过期，不能再决策')).toBeTruthy()
    expect(screen.getByText('ap-pending')).toBeTruthy()
    expect(screen.queryByLabelText('通过审批 ap-pending')).toBeNull()
    expect(getMock).toHaveBeenCalledWith('/platform/v1/approvals/ap-pending')
  })

  it('filters the list to expired approvals', async () => {
    const rendered = renderPage()
    client = rendered.client

    fireEvent.click(await screen.findByRole('button', { name: /已过期/ }))

    await waitFor(() => expect(screen.queryByText('ap-pending')).toBeNull())
    expect(screen.getByText('ap-expired')).toBeTruthy()
  })
})
