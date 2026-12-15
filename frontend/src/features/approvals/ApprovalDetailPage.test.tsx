// @vitest-environment jsdom
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { ApiError } from '@/lib/api/api-client'
import { ApprovalDetailPage } from './ApprovalDetailPage'

const getMock = vi.hoisted(() => vi.fn())
const postMock = vi.hoisted(() => vi.fn())

vi.mock('@/lib/api/api-client', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/api/api-client')>()
  return {
    ...actual,
    apiClient: { get: getMock, post: postMock },
  }
})

const pendingDetail = {
  approval_id: 'ap-1',
  action: 'deploy.release',
  resource: 'project:demo',
  risk_level: 2,
  status: 'pending',
  requested_by: 'user-1',
  decided_by: null,
  run_id: 'run-9',
  expires_at: new Date(Date.now() + 10 * 60_000).toISOString(),
  policy_version: '1',
}

function renderDetail() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  })
  return {
    client,
    ...render(
      <QueryClientProvider client={client}>
        <MemoryRouter initialEntries={['/operations/approvals/ap-1']}>
          <Routes>
            <Route
              path="/operations/approvals/:approvalId"
              element={<ApprovalDetailPage />}
            />
          </Routes>
        </MemoryRouter>
      </QueryClientProvider>,
    ),
  }
}

describe('ApprovalDetailPage', () => {
  let client: QueryClient | undefined

  beforeEach(() => {
    getMock.mockReset()
    postMock.mockReset()
  })

  afterEach(() => {
    cleanup()
    client?.clear()
    client = undefined
  })

  it('lets an authorized user approve a pending approval', async () => {
    getMock.mockResolvedValue(pendingDetail)
    postMock.mockResolvedValue({ approval_id: 'ap-1', status: 'approved' })
    const rendered = renderDetail()
    client = rendered.client

    expect(await screen.findByRole('button', { name: '通过' })).toBeTruthy()
    expect(screen.getByRole('button', { name: '拒绝' })).toBeTruthy()
    expect(getMock).toHaveBeenCalledWith('/platform/v1/approvals/ap-1')

    fireEvent.click(screen.getByRole('button', { name: '通过' }))

    await waitFor(() =>
      expect(postMock).toHaveBeenCalledWith(
        '/platform/v1/approvals/ap-1/decision',
        { approved: true },
      ),
    )
    expect(await screen.findByText(/审批已更新为「已通过」/)).toBeTruthy()
    expect(screen.queryByRole('button', { name: '通过' })).toBeNull()
  })

  it('submits a rejection decision', async () => {
    getMock.mockResolvedValue(pendingDetail)
    postMock.mockResolvedValue({ approval_id: 'ap-1', status: 'rejected' })
    const rendered = renderDetail()
    client = rendered.client

    fireEvent.click(await screen.findByRole('button', { name: '拒绝' }))

    await waitFor(() =>
      expect(postMock).toHaveBeenCalledWith(
        '/platform/v1/approvals/ap-1/decision',
        { approved: false },
      ),
    )
    expect(await screen.findByText(/审批已更新为「已拒绝」/)).toBeTruthy()
  })

  it('shows an expired approval as read-only', async () => {
    getMock.mockResolvedValue({
      ...pendingDetail,
      expires_at: new Date(Date.now() - 60_000).toISOString(),
    })
    const rendered = renderDetail()
    client = rendered.client

    expect(await screen.findByText(/该审批已过期/)).toBeTruthy()
    expect(screen.queryByRole('button', { name: '通过' })).toBeNull()
    expect(screen.queryByRole('button', { name: '拒绝' })).toBeNull()
  })

  it('surfaces a 409 conflict without pretending the decision succeeded', async () => {
    getMock.mockResolvedValue(pendingDetail)
    postMock.mockRejectedValue(
      new ApiError('approval is expired, already decided, or unavailable', {
        status: 409,
        code: 'conflict',
      }),
    )
    const rendered = renderDetail()
    client = rendered.client

    fireEvent.click(await screen.findByRole('button', { name: '通过' }))

    const alert = await screen.findByRole('alert')
    expect(alert.textContent).toContain('已过期或已被处理')
    expect(screen.queryByText(/审批已更新为/)).toBeNull()
  })
})
