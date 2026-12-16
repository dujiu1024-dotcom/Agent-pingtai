import { beforeEach, describe, expect, it, vi } from 'vitest'

const getMock = vi.hoisted(() => vi.fn())
const postMock = vi.hoisted(() => vi.fn())

vi.mock('@/lib/api/api-client', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/api/api-client')>()
  return {
    ...actual,
    apiClient: { get: getMock, post: postMock },
  }
})

import {
  createEntry,
  createMainLedger,
  currentMonthRange,
  financeErrorMessage,
  formatCny,
  getSummary,
  isFinanceApproval,
  listEntries,
  listLedgers,
  validateAmount,
} from './finance-api'
import { ApiError } from '@/lib/api/api-client'

describe('finance ledger contract helpers', () => {
  beforeEach(() => {
    getMock.mockReset()
    postMock.mockReset()
  })

  it('validates amounts as positive strings with at most two decimals', () => {
    expect(validateAmount('')).toBe('请填写金额')
    expect(validateAmount('0')).toBe('金额必须大于 0')
    expect(validateAmount('-12')).toBe('金额需为正数，最多两位小数')
    expect(validateAmount('12.345')).toBe('金额需为正数，最多两位小数')
    expect(validateAmount('1,000')).toBe('金额需为正数，最多两位小数')
    expect(validateAmount('1280.00')).toBeNull()
    expect(validateAmount('20')).toBeNull()
  })

  it('formats CNY and builds the current month range', () => {
    expect(formatCny('1280.00')).toContain('1,280.00')
    expect(formatCny(null)).toBe('—')
    const now = new Date(2026, 11, 16, 9, 0, 0)
    expect(currentMonthRange(now)).toEqual({
      from: '2026-12-01',
      to: '2026-12-16',
    })
  })

  it('recognizes finance approvals from manual and Agent entry points', () => {
    expect(isFinanceApproval({ action: 'finance.entry.create' })).toBe(true)
    expect(isFinanceApproval({ action: 'ledger_add_entry' })).toBe(true)
    expect(
      isFinanceApproval({ action: 'deploy.release', resource: 'ledger:main' }),
    ).toBe(true)
    expect(
      isFinanceApproval({ action: 'deploy.release', resource: 'project:demo' }),
    ).toBe(false)
  })

  it('unwraps ledger lists from the three tolerated envelope shapes', async () => {
    const ledger = {
      ledger_id: 'main',
      ledger_name: '工作室主账',
      currency: 'CNY',
      opening_date: '2026-12-01',
      opening_balance: '0.00',
      current_balance: '8720.00',
    }
    getMock.mockResolvedValueOnce({ items: [ledger] })
    expect(await listLedgers()).toEqual([ledger])
    getMock.mockResolvedValueOnce([ledger])
    expect(await listLedgers()).toEqual([ledger])
    getMock.mockResolvedValueOnce({ data: [ledger] })
    expect(await listLedgers()).toEqual([ledger])
    expect(getMock).toHaveBeenCalledWith('/platform/v1/finance/ledgers')
  })

  it('creates the main CNY ledger with string opening balance', async () => {
    postMock.mockResolvedValue({ ledger_id: 'main' })
    await createMainLedger('工作室主账')
    expect(postMock).toHaveBeenCalledWith(
      '/platform/v1/finance/ledgers',
      expect.objectContaining({
        ledger_id: 'main',
        currency: 'CNY',
        opening_balance: '0.00',
      }),
    )
  })

  it('posts an entry without proof so 无凭证先录 stays possible', async () => {
    postMock.mockResolvedValue({ entry_id: 'e-1', balance_after: '8720.00' })
    await createEntry('main', {
      entry_date: '2026-12-15',
      type: 'expense',
      amount: '1280.00',
      category: ' 办公费 ',
      description: ' ',
      proof_file_id: '',
    })
    expect(postMock).toHaveBeenCalledWith(
      '/platform/v1/finance/ledgers/main/entries',
      {
        entry_date: '2026-12-15',
        type: 'expense',
        amount: '1280.00',
        category: '办公费',
      },
    )
  })

  it('passes proof_file_id when one is supplied', async () => {
    postMock.mockResolvedValue({ entry_id: 'e-2' })
    await createEntry('main', {
      entry_date: '2026-12-15',
      type: 'expense',
      amount: '99.00',
      category: '办公费',
      proof_file_id: 'file-1',
    })
    expect(postMock).toHaveBeenCalledWith(
      '/platform/v1/finance/ledgers/main/entries',
      expect.objectContaining({ proof_file_id: 'file-1' }),
    )
  })

  it('lists entries and reads the summary with cursor-based query params', async () => {
    getMock.mockResolvedValueOnce({ items: [], next_cursor: null })
    await listEntries('main', { limit: 50, type: 'expense' })
    expect(getMock).toHaveBeenCalledWith(
      '/platform/v1/finance/ledgers/main/entries?limit=50&type=expense',
    )
    getMock.mockResolvedValueOnce({})
    await getSummary('main', '2026-12-01', '2026-12-16')
    expect(getMock).toHaveBeenCalledWith(
      '/platform/v1/finance/summary?from=2026-12-01&to=2026-12-16&ledger_id=main',
    )
  })

  it('explains an unavailable finance backend and permission failures', () => {
    expect(
      financeErrorMessage(
        new ApiError('not ready', { status: 503, code: 'unavailable' }),
      ),
    ).toContain('B2-05')
    expect(
      financeErrorMessage(
        new ApiError('denied', { status: 403, code: 'forbidden' }),
      ),
    ).toContain('finance.read')
  })
})
