/**
 * B2-05 财务两表接口的类型化客户端。
 *
 * 契约来源：docs/architecture/B2-05-finance-ledger-contract.md
 * - 统一前缀 /api/platform/v1，前端 apiClient 的 baseUrl 已是 /api，因此这里从 /platform/v1 开始。
 * - 金额一律字符串传输，避免 JSON number 浮点误差。
 * - 单账本、CNY；后端尚未交付时，调用方把错误显式展示为「接口未就绪」。
 */
import { ApiError, apiClient } from '@/lib/api/api-client'

export const FINANCE_API = '/platform/v1/finance'

/** 本轮只支持一个主账本。 */
export const MAIN_LEDGER_ID = 'main'
export const LEDGER_CURRENCY = 'CNY'

export type FinanceEntryType = 'income' | 'expense'

export interface FinanceLedger {
  ledger_id: string
  ledger_name: string
  currency: string
  opening_date: string
  opening_balance: string
  current_balance: string
}

export interface FinanceEntry {
  entry_id: string
  ledger_id?: string
  entry_date: string
  type: FinanceEntryType
  amount: string
  category: string
  description?: string | null
  proof_file_id?: string | null
  proof_filename?: string | null
  run_id?: string | null
  agent_id?: string | null
  reverses_entry_id?: string | null
  created_at?: string
}

export interface FinanceSummaryCategory {
  category: string
  type: FinanceEntryType
  amount: string
}

export interface FinanceSummary {
  currency: string
  opening_balance: string
  income: string
  expense: string
  net: string
  current_balance: string
  by_category: FinanceSummaryCategory[]
}

export interface FinanceEntryInput {
  entry_date: string
  type: FinanceEntryType
  amount: string
  category: string
  description?: string
  proof_file_id?: string
}

export interface FinanceEntryResult {
  entry_id: string
  ledger_id?: string
  entry_date?: string
  type?: FinanceEntryType
  amount?: string
  category?: string
  balance_after?: string
  proof_file_id?: string | null
  idempotent_replay?: boolean
}

export interface FinanceEntryQuery {
  from?: string
  to?: string
  type?: FinanceEntryType
  category?: string
  limit?: number
  cursor?: string
}

export const financeKeys = {
  ledgers: ['finance', 'ledgers'] as const,
  entries: (ledgerId: string, month: string) =>
    ['finance', 'entries', ledgerId, month] as const,
  summary: (ledgerId: string, month: string) =>
    ['finance', 'summary', ledgerId, month] as const,
  approvals: ['finance', 'approvals'] as const,
}

function unwrapItems<T>(payload: unknown): T[] {
  if (Array.isArray(payload)) return payload as T[]
  if (!payload || typeof payload !== 'object') return []
  const record = payload as Record<string, unknown>
  if (Array.isArray(record.items)) return record.items as T[]
  if (Array.isArray(record.data)) return record.data as T[]
  return []
}

function ledgerPath(ledgerId: string): string {
  return `${FINANCE_API}/ledgers/${encodeURIComponent(ledgerId)}`
}

export function isoDate(date: Date): string {
  const offset = date.getTimezoneOffset() * 60_000
  return new Date(date.getTime() - offset).toISOString().slice(0, 10)
}

/** 当前自然月：from 为 1 号，to 为今天（闭区间）。 */
export function currentMonthRange(now: Date = new Date()): {
  from: string
  to: string
} {
  const start = new Date(now.getFullYear(), now.getMonth(), 1)
  return { from: isoDate(start), to: isoDate(now) }
}

export function currentMonthKey(now: Date = new Date()): string {
  return isoDate(now).slice(0, 7)
}

/** 金额校验：正数、最多两位小数、禁止科学计数法与千分位。 */
export function validateAmount(value: string): string | null {
  const amount = value.trim()
  if (!amount) return '请填写金额'
  if (!/^\d+(\.\d{1,2})?$/.test(amount)) return '金额需为正数，最多两位小数'
  if (Number(amount) <= 0) return '金额必须大于 0'
  return null
}

export function formatCny(value: string | number | null | undefined): string {
  if (value === null || value === undefined || value === '') return '—'
  const numeric = Number(value)
  if (!Number.isFinite(numeric)) return '—'
  return new Intl.NumberFormat('zh-CN', {
    style: 'currency',
    currency: LEDGER_CURRENCY,
    minimumFractionDigits: 2,
  }).format(numeric)
}

export async function listLedgers(): Promise<FinanceLedger[]> {
  const payload = await apiClient.get<unknown>(`${FINANCE_API}/ledgers`)
  return unwrapItems<FinanceLedger>(payload)
}

export async function createMainLedger(
  ledgerName = '工作室主账',
): Promise<FinanceLedger> {
  return apiClient.post<FinanceLedger>(`${FINANCE_API}/ledgers`, {
    ledger_id: MAIN_LEDGER_ID,
    ledger_name: ledgerName,
    currency: LEDGER_CURRENCY,
    opening_date: isoDate(new Date()),
    opening_balance: '0.00',
  })
}

export async function listEntries(
  ledgerId: string,
  query: FinanceEntryQuery = {},
): Promise<FinanceEntry[]> {
  const search = new URLSearchParams()
  for (const [key, value] of Object.entries(query)) {
    if (value === undefined || value === '' || value === null) continue
    search.set(key, String(value))
  }
  const suffix = search.size > 0 ? `?${search.toString()}` : ''
  const payload = await apiClient.get<unknown>(
    `${ledgerPath(ledgerId)}/entries${suffix}`,
  )
  return unwrapItems<FinanceEntry>(payload)
}

export async function createEntry(
  ledgerId: string,
  input: FinanceEntryInput,
): Promise<FinanceEntryResult> {
  return apiClient.post<FinanceEntryResult>(
    `${ledgerPath(ledgerId)}/entries`,
    {
      entry_date: input.entry_date,
      type: input.type,
      amount: input.amount.trim(),
      category: input.category.trim(),
      ...(input.description?.trim()
        ? { description: input.description.trim() }
        : {}),
      ...(input.proof_file_id?.trim()
        ? { proof_file_id: input.proof_file_id.trim() }
        : {}),
    },
  )
}

export async function getSummary(
  ledgerId: string,
  from: string,
  to: string,
): Promise<FinanceSummary> {
  const search = new URLSearchParams({ from, to, ledger_id: ledgerId })
  return apiClient.get<FinanceSummary>(
    `${FINANCE_API}/summary?${search.toString()}`,
  )
}

/**
 * 判定一条审批是否属于财务域。
 * 人工 HTTP 入口使用 `finance.*` 动作；Agent 记账工具走 B1-04 审批，
 * 动作是工具名 `ledger_add_entry` / `ledger_create`，资源里带 ledger。
 */
export function isFinanceApproval(record: {
  action?: string
  resource?: string
}): boolean {
  const action = (record.action ?? '').trim().toLowerCase()
  const resource = (record.resource ?? '').trim().toLowerCase()
  return (
    action.startsWith('finance.') ||
    action.startsWith('ledger_') ||
    resource.includes('finance') ||
    resource.includes('ledger')
  )
}

/** 把财务接口失败映射成可读文案；后端未交付时明确说明，而不是假装成功。 */
export function financeErrorMessage(error: unknown): string {
  if (error instanceof ApiError) {
    switch (error.status) {
      case 0:
      case 502:
      case 503:
        return `财务接口尚未就绪（${error.status || '网络'}），请确认已部署 B2-05 后端。`
      case 401:
        return '登录状态已失效（401），请重新登录后再操作账本。'
      case 403:
        return '当前账号没有财务权限（403，需要 finance.read / finance.write）。'
      case 404:
        return '账本不存在或对当前身份不可见（404）。'
      case 409:
        return '请求冲突（409）：幂等键已被使用，请刷新后重试。'
      case 422:
        return `金额、分类或日期不符合契约（422）：${error.message}`
      default:
        return error.message || '财务操作失败，请稍后重试。'
    }
  }
  return error instanceof Error ? error.message : '财务操作失败，请稍后重试。'
}
