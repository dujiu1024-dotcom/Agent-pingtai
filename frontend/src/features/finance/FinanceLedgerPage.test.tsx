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

const getMock = vi.hoisted(() => vi.fn())
const postMock = vi.hoisted(() => vi.fn())

vi.mock('@/lib/api/api-client', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/api/api-client')>()
  return {
    ...actual,
    apiClient: { get: getMock, post: postMock },
  }
})

import { FinanceLedgerPage } from './FinanceLedgerPage'

const ledger = {
  ledger_id: 'main',
  ledger_name: '工作室主账',
  currency: 'CNY',
  opening_date: '2026-12-01',
  opening_balance: '0.00',
  current_balance: '8720.00',
}

const summary = {
  currency: 'CNY',
  opening_balance: '0.00',
  income: '20000.00',
  expense: '11280.00',
  net: '8720.00',
  current_balance: '8720.00',
  by_category: [
    { category: '服务费', type: 'income', amount: '20000.00' },
    { category: '办公费', type: 'expense', amount: '1280.00' },
  ],
}

const entry = {
  entry_id: 'e-1',
  ledger_id: 'main',
  entry_date: '2026-12-15',
  type: 'expense',
  amount: '1280.00',
  category: '办公费',
  description: '显示器',
  proof_file_id: null,
}

const approval = {
  approval_id: 'ap-fin',
  action: 'ledger_add_entry',
  resource: 'ledger:main',
  risk_level: 3,
  status: 'pending',
  requested_by: 'agent-finance',
  expires_at: new Date(Date.now() + 10 * 60_000).toISOString(),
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
          <FinanceLedgerPage />
        </MemoryRouter>
      </QueryClientProvider>,
    ),
  }
}

function stubFinance(ledgers: unknown[] = [ledger]) {
  getMock.mockImplementation((path: string) => {
    if (path.includes('/entries')) return Promise.resolve({ items: [entry] })
    if (path === '/platform/v1/finance/ledgers')
      return Promise.resolve({ items: ledgers })
    if (path.startsWith('/platform/v1/finance/summary'))
      return Promise.resolve(summary)
    if (path === '/platform/v1/approvals')
      return Promise.resolve({ items: [approval] })
    return Promise.reject(new Error(`unexpected path: ${path}`))
  })
}

describe('FinanceLedgerPage', () => {
  let client: QueryClient | undefined

  beforeEach(() => {
    getMock.mockReset()
    postMock.mockReset()
    stubFinance()
  })

  afterEach(() => {
    cleanup()
    client?.clear()
    client = undefined
  })

  it('shows the CNY balance, month summary, entries and finance approvals', async () => {
    const rendered = renderPage()
    client = rendered.client

    expect(
      screen.getByRole('heading', { level: 1, name: '财务账本' }),
    ).toBeTruthy()
    expect((await screen.findAllByText(/8,720\.00/)).length).toBeGreaterThan(0)
    expect(await screen.findByText('本月收入')).toBeTruthy()
    expect(await screen.findByText('本月支出')).toBeTruthy()
    expect((await screen.findAllByText('办公费')).length).toBeGreaterThan(0)
    expect(await screen.findByText('显示器')).toBeTruthy()
    expect(await screen.findByText('无凭证')).toBeTruthy()
    expect(await screen.findByText('ledger_add_entry')).toBeTruthy()
    expect(getMock).toHaveBeenCalledWith('/platform/v1/finance/ledgers')
    expect(getMock).toHaveBeenCalledWith(
      '/platform/v1/finance/ledgers/main/entries?limit=50',
    )
    expect(getMock).toHaveBeenCalledWith('/platform/v1/approvals')
  })

  it('records an expense without proof and reports the balance after', async () => {
    postMock.mockResolvedValue({
      entry_id: 'e-new',
      balance_after: '7440.00',
      idempotent_replay: false,
    })
    const rendered = renderPage()
    client = rendered.client

    await screen.findAllByText(/8,720\.00/)
    fireEvent.change(screen.getByLabelText('金额（CNY）'), {
      target: { value: '1280.00' },
    })
    fireEvent.change(screen.getByLabelText('分类'), {
      target: { value: '办公费' },
    })
    fireEvent.click(screen.getByRole('button', { name: '记一笔' }))
    await waitFor(() =>
      expect(postMock).toHaveBeenCalledWith(
        '/platform/v1/finance/ledgers/main/entries',
        expect.objectContaining({
          type: 'expense',
          amount: '1280.00',
          category: '办公费',
        }),
      ),
    )
    const body = postMock.mock.calls[0][1] as Record<string, unknown>
    expect(body).not.toHaveProperty('proof_file_id')
    expect((await screen.findAllByText(/无凭证先录/)).length).toBeGreaterThan(0)
    expect((await screen.findAllByText(/7,440\.00/)).length).toBeGreaterThan(0)
  })

  it('rejects an invalid amount before calling the API', async () => {
    const rendered = renderPage()
    client = rendered.client

    await screen.findAllByText(/8,720\.00/)
    fireEvent.change(screen.getByLabelText('金额（CNY）'), {
      target: { value: '12.345' },
    })
    fireEvent.change(screen.getByLabelText('分类'), {
      target: { value: '办公费' },
    })
    fireEvent.click(screen.getByRole('button', { name: '记一笔' }))

    expect(await screen.findByRole('alert')).toBeTruthy()
    expect(postMock).not.toHaveBeenCalled()
  })

  it('approves a finance approval through the existing decision API', async () => {
    postMock.mockResolvedValue({ approval_id: 'ap-fin', status: 'approved' })
    const rendered = renderPage()
    client = rendered.client

    fireEvent.click(await screen.findByLabelText('通过财务审批 ap-fin'))

    await waitFor(() =>
      expect(postMock).toHaveBeenCalledWith(
        '/platform/v1/approvals/ap-fin/decision',
        { approved: true },
      ),
    )
  })

  it('offers to initialize the main ledger when none exists', async () => {
    stubFinance([])
    postMock.mockResolvedValue(ledger)
    const rendered = renderPage()
    client = rendered.client

    expect(await screen.findByText('还没有账本')).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: '初始化主账本' }))

    await waitFor(() =>
      expect(postMock).toHaveBeenCalledWith(
        '/platform/v1/finance/ledgers',
        expect.objectContaining({
          ledger_id: 'main',
          currency: 'CNY',
          opening_balance: '0.00',
        }),
      ),
    )
  })
})
