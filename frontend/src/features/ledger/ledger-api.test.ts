import { beforeEach, describe, expect, it, vi } from 'vitest'

const getMock = vi.hoisted(() => vi.fn())

vi.mock('@/lib/api/api-client', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/api/api-client')>()
  return { ...actual, apiClient: { get: getMock } }
})

import {
  entryBook,
  fetchLedgerEntries,
  fetchLedgerSummary,
  formatUsd,
  normalizeEntries,
  normalizeLimit,
  normalizeSummary,
} from './ledger-api'

describe('P0-5 ledger API client', () => {
  beforeEach(() => {
    getMock.mockReset()
  })

  it('clamps limit to 1..200 with a default of 50', () => {
    expect(normalizeLimit(undefined)).toBe(50)
    expect(normalizeLimit(0)).toBe(1)
    expect(normalizeLimit(999)).toBe(200)
    expect(normalizeLimit('100')).toBe(100)
    expect(normalizeLimit('bad')).toBe(50)
  })

  it('uses cursor pagination and never sends offset', async () => {
    getMock.mockResolvedValue({ items: [], next_cursor: null })
    await fetchLedgerEntries({
      book: 'all',
      from: '2026-12-01',
      to: '2026-12-17',
      limit: 50,
      cursor: 'cursor-1',
    })
    const path = getMock.mock.calls[0][0] as string
    expect(path).toBe(
      '/platform/v1/ledger/entries?book=all&from=2026-12-01&to=2026-12-17&limit=50&cursor=cursor-1',
    )
    expect(path).not.toContain('offset')
    expect(path).not.toContain('page=')
  })

  it('normalizes entries and keeps cost_usd as a decimal string', () => {
    const page = normalizeEntries({
      items: [
        {
          entry_id: 'c-1',
          book: 'cost',
          occurred_at: '2026-12-17T01:00:00Z',
          tokens: '1234',
          cost_usd: '0.012345',
          model: 'gpt-4.1',
        },
        {
          entry_id: 'f-1',
          entry_date: '2026-12-16',
          type: 'expense',
          amount: '1280.00',
          category: '办公费',
        },
      ],
      next_cursor: 'next-1',
    })
    expect(page.next_cursor).toBe('next-1')
    expect(page.items).toHaveLength(2)
    expect(page.items[0].cost_usd).toBe('0.012345')
    expect(entryBook(page.items[0])).toBe('cost')
    expect(entryBook(page.items[1])).toBe('company')
  })

  it('normalizes nested summary shapes and flat legacy shapes', () => {
    const nested = normalizeSummary(
      {
        book: 'all',
        range: { from: '2026-12-01', to: '2026-12-17' },
        company: { income: '20000.00', expense: '11280.00', net: '8720.00' },
        cost: { tokens: 1234, cost_usd: '0.012345' },
      },
      { book: 'all', from: '2026-12-01', to: '2026-12-17' },
    )
    expect(nested.company.net).toBe('8720.00')
    expect(nested.cost.cost_usd).toBe('0.012345')
    expect(nested.range).toEqual({ from: '2026-12-01', to: '2026-12-17' })

    const flat = normalizeSummary(
      {
        income: '10.00',
        expense: '2.00',
        net: '8.00',
        total_tokens: '99',
        total_cost_usd: '0.50',
      },
      { book: 'all' },
    )
    expect(flat.company).toEqual({
      income: '10.00',
      expense: '2.00',
      net: '8.00',
    })
    expect(flat.cost).toEqual({ tokens: 99, cost_usd: '0.50' })
  })

  it('requests summary with book and range only', async () => {
    getMock.mockResolvedValue({ company: {}, cost: {} })
    await fetchLedgerSummary({
      book: 'company',
      from: '2026-12-01',
      to: '2026-12-17',
    })
    expect(getMock).toHaveBeenCalledWith(
      '/platform/v1/ledger/summary?book=company&from=2026-12-01&to=2026-12-17',
    )
  })

  it('formats cost_usd without requiring a JSON number', () => {
    expect(formatUsd('0.012345')).toContain('0.012345')
    expect(formatUsd('')).toBe('—')
  })
})
