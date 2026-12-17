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

vi.mock('@/lib/api/api-client', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/api/api-client')>()
  return { ...actual, apiClient: { get: getMock } }
})

import { ApiError } from '@/lib/api/api-client'
import { LedgerPage } from './LedgerPage'

const summaryAll = {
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

function renderPage() {
  const client = new QueryClient({
    defaultOptions: {
      queries: { retry: false },
      mutations: { retry: false },
    },
  })
  return {
    client,
    ...render(
      <QueryClientProvider client={client}>
        <MemoryRouter>
          <LedgerPage />
        </MemoryRouter>
      </QueryClientProvider>,
    ),
  }
}

function bookOf(path: string): string | null {
  return new URL(path, 'http://localhost').searchParams.get('book')
}

describe('P0-5 LedgerPage', () => {
  let client: QueryClient | undefined

  beforeEach(() => {
    getMock.mockReset()
    getMock.mockImplementation((path: string) => {
      if (path.startsWith('/platform/v1/ledger/summary')) {
        if (bookOf(path) === 'cost') {
          return Promise.resolve({
            book: 'cost',
            cost: { tokens: 9876, cost_usd: '0.987654' },
          })
        }
        if (bookOf(path) === 'company') {
          return Promise.resolve({
            book: 'company',
            company: {
              income: '30000.00',
              expense: '5000.00',
              net: '25000.00',
            },
          })
        }
        return Promise.resolve(summaryAll)
      }
      if (path.startsWith('/platform/v1/ledger/entries')) {
        if (path.includes('cursor=next-page')) {
          return Promise.resolve({
            items: [costEntry],
            next_cursor: null,
          })
        }
        if (bookOf(path) === 'cost') {
          return Promise.resolve({ items: [costEntry], next_cursor: null })
        }
        if (bookOf(path) === 'company') {
          return Promise.resolve({ items: [companyEntry], next_cursor: null })
        }
        return Promise.resolve({
          items: [companyEntry],
          next_cursor: 'next-page',
        })
      }
      return Promise.reject(new Error(`unexpected path: ${path}`))
    })
  })

  afterEach(() => {
    cleanup()
    client?.clear()
    client = undefined
  })

  it('shows company and cost totals from /summary and renders both books', async () => {
    const rendered = renderPage()
    client = rendered.client

    expect(screen.getByRole('heading', { level: 1, name: '账本' })).toBeTruthy()
    expect((await screen.findAllByText(/20,000\.00/)).length).toBeGreaterThan(0)
    expect((await screen.findAllByText(/11,280\.00/)).length).toBeGreaterThan(0)
    expect((await screen.findAllByText(/8,720\.00/)).length).toBeGreaterThan(0)
    expect(await screen.findByText('1,234')).toBeTruthy()
    expect((await screen.findAllByText(/0\.012345/)).length).toBeGreaterThan(0)
    expect(await screen.findByText(/显示器/)).toBeTruthy()
    expect(
      getMock.mock.calls.some(([path]) =>
        String(path).startsWith('/platform/v1/ledger/summary?book=all'),
      ),
    ).toBe(true)
  })

  it('switches to company and cost books with the same cursor-only entry API', async () => {
    const rendered = renderPage()
    client = rendered.client

    await screen.findAllByText(/20,000\.00/)
    fireEvent.click(screen.getByRole('tab', { name: '公司账' }))
    await waitFor(() =>
      expect(
        getMock.mock.calls.some(
          ([path]) =>
            String(path).startsWith('/platform/v1/ledger/summary') &&
            bookOf(String(path)) === 'company',
        ),
      ).toBe(true),
    )
    expect((await screen.findAllByText(/30,000\.00/)).length).toBeGreaterThan(0)

    fireEvent.click(screen.getByRole('tab', { name: '成本账' }))
    await waitFor(() =>
      expect(
        getMock.mock.calls.some(
          ([path]) =>
            String(path).startsWith('/platform/v1/ledger/summary') &&
            bookOf(String(path)) === 'cost',
        ),
      ).toBe(true),
    )
    expect((await screen.findAllByText(/0\.987654/)).length).toBeGreaterThan(0)
    expect(await screen.findByText('9,876')).toBeTruthy()
    expect((await screen.findAllByText(/0\.004321/)).length).toBeGreaterThan(0)

    const entryPaths = getMock.mock.calls
      .map(([path]) => String(path))
      .filter((path) => path.startsWith('/platform/v1/ledger/entries'))
    expect(entryPaths.length).toBeGreaterThan(0)
    for (const path of entryPaths) {
      expect(path).not.toContain('offset')
      expect(path).toContain('limit=50')
    }
  })

  it('loads the next page with cursor instead of offset', async () => {
    getMock.mockImplementation((path: string) => {
      if (path.startsWith('/platform/v1/ledger/summary')) {
        return Promise.resolve(summaryAll)
      }
      if (path.includes('cursor=next-page')) {
        return Promise.resolve({ items: [companyEntry], next_cursor: null })
      }
      return Promise.resolve({
        items: [
          {
            entry_id: 'f-0',
            book: 'company',
            entry_date: '2026-12-10',
            type: 'income',
            amount: '99.00',
            category: '服务费',
          },
        ],
        next_cursor: 'next-page',
      })
    })
    const rendered = renderPage()
    client = rendered.client

    fireEvent.click(await screen.findByRole('button', { name: '加载更多' }))
    await waitFor(() =>
      expect(
        getMock.mock.calls.some(([path]) =>
          String(path).includes('cursor=next-page'),
        ),
      ).toBe(true),
    )
    expect(await screen.findByText(/显示器/)).toBeTruthy()
    expect(await screen.findByText(/已加载 2 条/)).toBeTruthy()
  })

  it('shows a clear 403 state when finance.read is missing', async () => {
    getMock.mockRejectedValue(
      new ApiError('forbidden', { status: 403, code: 'FORBIDDEN' }),
    )
    const rendered = renderPage()
    client = rendered.client

    expect(await screen.findByText('没有账本读取权限')).toBeTruthy()
    expect(
      (await screen.findAllByText(/finance\.read/)).length,
    ).toBeGreaterThan(0)
  })

  it('shows an empty state for an empty range', async () => {
    getMock.mockImplementation((path: string) => {
      if (path.startsWith('/platform/v1/ledger/summary')) {
        return Promise.resolve({
          company: { income: '0.00', expense: '0.00', net: '0.00' },
          cost: { tokens: 0, cost_usd: '0.000000' },
        })
      }
      return Promise.resolve({ items: [], next_cursor: null })
    })
    const rendered = renderPage()
    client = rendered.client

    expect(await screen.findByText('当前范围没有流水')).toBeTruthy()
  })
})
