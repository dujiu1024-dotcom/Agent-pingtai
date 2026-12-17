/**
 * P0-5 统一账本接口客户端。
 *
 * 契约要点（前端只按这些口径调用）：
 * - GET /api/platform/v1/ledger/entries?book=&from=&to=&limit=&cursor=
 * - GET /api/platform/v1/ledger/summary?book=&from=&to=
 * - book 仅 company / cost / all；limit 1..200，默认 50；翻页只用 cursor，禁止 offset。
 * - cost 的 cost_usd 是 Decimal 字符串，不能按 JSON number 判断或格式化。
 * - 权限 finance.read 由服务端裁决；前端只负责把 403 显示清楚。
 */
import { apiClient } from '@/lib/api/api-client'

export const LEDGER_API = '/platform/v1/ledger'

export type LedgerBook = 'company' | 'cost' | 'all'
export type EntryBook = Exclude<LedgerBook, 'all'>

export const LEDGER_BOOKS: { id: LedgerBook; label: string }[] = [
  { id: 'company', label: '公司账' },
  { id: 'cost', label: '成本账' },
  { id: 'all', label: '全部' },
]

export const LEDGER_LIMIT_OPTIONS = [50, 100, 200] as const
export const DEFAULT_LEDGER_LIMIT = 50

type DecimalValue = string | number | null | undefined

export interface LedgerEntry {
  entry_id: string
  /** 后端若返回 book，则以它为准；否则按字段推断。 */
  book?: string | null
  entry_date?: string | null
  occurred_at?: string | null
  created_at?: string | null
  type?: string | null
  amount?: DecimalValue
  tokens?: number | string | null
  cost_usd?: DecimalValue
  category?: string | null
  description?: string | null
  model?: string | null
  agent_id?: string | null
  run_id?: string | null
  [key: string]: unknown
}

export interface LedgerEntryPage {
  items: LedgerEntry[]
  next_cursor: string | null
}

export interface LedgerSummary {
  book: LedgerBook
  range: { from: string; to: string }
  company: { income: string; expense: string; net: string }
  cost: { tokens: number; cost_usd: string }
}

export interface LedgerEntryQuery {
  book: LedgerBook
  from?: string
  to?: string
  limit?: number
  cursor?: string | null
}

export interface LedgerSummaryQuery {
  book: LedgerBook
  from?: string
  to?: string
}

export const ledgerKeys = {
  entries: (query: LedgerEntryQuery) =>
    [
      'ledger',
      'entries',
      query.book,
      query.from ?? '',
      query.to ?? '',
      normalizeLimit(query.limit),
    ] as const,
  summary: (query: LedgerSummaryQuery) =>
    [
      'ledger',
      'summary',
      query.book,
      query.from ?? '',
      query.to ?? '',
    ] as const,
}

/** limit 只允许 1..200；非法值回落到默认 50。 */
export function normalizeLimit(value: unknown): number {
  const numeric = Number(value)
  if (!Number.isFinite(numeric)) return DEFAULT_LEDGER_LIMIT
  const integer = Math.trunc(numeric)
  if (integer < 1) return 1
  if (integer > 200) return 200
  return integer
}

function ledgerEntriesPath(query: LedgerEntryQuery): string {
  const params = new URLSearchParams()
  params.set('book', query.book)
  if (query.from) params.set('from', query.from)
  if (query.to) params.set('to', query.to)
  params.set('limit', String(normalizeLimit(query.limit)))
  if (query.cursor) params.set('cursor', query.cursor)
  // 契约明确禁用 offset：这里不读取、不发送任何 offset/page 参数。
  return `${LEDGER_API}/entries?${params.toString()}`
}

function ledgerSummaryPath(query: LedgerSummaryQuery): string {
  const params = new URLSearchParams()
  params.set('book', query.book)
  if (query.from) params.set('from', query.from)
  if (query.to) params.set('to', query.to)
  return `${LEDGER_API}/summary?${params.toString()}`
}

function asRecord(value: unknown): Record<string, unknown> | null {
  return value && typeof value === 'object' && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : null
}

/** 兼容 { data: ... } / { summary: ... } 两种常见包裹，业务字段不变。 */
function unwrapPayload(value: unknown): Record<string, unknown> {
  const root = asRecord(value)
  if (!root) return {}
  const data = asRecord(root.data)
  if (data) return unwrapPayload(data)
  const summary = asRecord(root.summary)
  if (summary) return summary
  return root
}

function pickDecimal(
  source: Record<string, unknown>,
  keys: string[],
): string | null {
  for (const key of keys) {
    const value = source[key]
    if (value === null || value === undefined || value === '') continue
    if (typeof value === 'string') return value.trim()
    if (typeof value === 'number' && Number.isFinite(value))
      return String(value)
  }
  return null
}

function pickInteger(
  source: Record<string, unknown>,
  keys: string[],
): number | null {
  for (const key of keys) {
    const value = source[key]
    if (value === null || value === undefined || value === '') continue
    const numeric = Number(value)
    if (Number.isFinite(numeric)) return Math.trunc(numeric)
  }
  return null
}

/** 统一成前端展示用的 Decimal 字符串；缺失时保留空串而不是伪造 0。 */
function decimalOrEmpty(value: string | null): string {
  return value ?? ''
}

export function normalizeSummary(
  raw: unknown,
  query: LedgerSummaryQuery,
): LedgerSummary {
  const payload = unwrapPayload(raw)
  const companyRaw = asRecord(payload.company) ?? payload
  const costRaw = asRecord(payload.cost) ?? payload
  const rangeRaw = asRecord(payload.range)
  return {
    book: query.book,
    range: {
      from:
        typeof rangeRaw?.from === 'string' ? rangeRaw.from : (query.from ?? ''),
      to: typeof rangeRaw?.to === 'string' ? rangeRaw.to : (query.to ?? ''),
    },
    company: {
      income: decimalOrEmpty(
        pickDecimal(companyRaw, ['income', 'total_income', 'company_income']),
      ),
      expense: decimalOrEmpty(
        pickDecimal(companyRaw, [
          'expense',
          'total_expense',
          'company_expense',
        ]),
      ),
      net: decimalOrEmpty(
        pickDecimal(companyRaw, ['net', 'total_net', 'company_net']),
      ),
    },
    cost: {
      tokens:
        pickInteger(costRaw, ['tokens', 'total_tokens', 'token_count']) ?? 0,
      cost_usd: decimalOrEmpty(
        pickDecimal(costRaw, [
          'cost_usd',
          'total_cost_usd',
          'cost',
          'total_cost',
        ]),
      ),
    },
  }
}

export function normalizeEntries(raw: unknown): LedgerEntryPage {
  const root = asRecord(raw)
  const payload = root ? unwrapPayload(root) : null
  const list = Array.isArray(raw)
    ? raw
    : Array.isArray(payload?.items)
      ? payload.items
      : Array.isArray(payload?.data)
        ? payload.data
        : []
  const nextCursorValue = payload
    ? (payload.next_cursor ?? payload.nextCursor ?? payload.cursor)
    : undefined
  return {
    items: list
      .filter((item): item is Record<string, unknown> =>
        Boolean(asRecord(item)),
      )
      .map((item, index) => normalizeEntry(item, index)),
    next_cursor:
      typeof nextCursorValue === 'string' && nextCursorValue
        ? nextCursorValue
        : null,
  }
}

function normalizeEntry(
  item: Record<string, unknown>,
  index: number,
): LedgerEntry {
  const entryId =
    typeof item.entry_id === 'string' && item.entry_id
      ? item.entry_id
      : typeof item.id === 'string' && item.id
        ? item.id
        : `entry-${index}`
  return {
    ...item,
    entry_id: entryId,
    book: typeof item.book === 'string' ? item.book : null,
    entry_date: typeof item.entry_date === 'string' ? item.entry_date : null,
    occurred_at: typeof item.occurred_at === 'string' ? item.occurred_at : null,
    created_at: typeof item.created_at === 'string' ? item.created_at : null,
    type: typeof item.type === 'string' ? item.type : null,
    amount:
      typeof item.amount === 'string' || typeof item.amount === 'number'
        ? item.amount
        : null,
    tokens:
      typeof item.tokens === 'number' || typeof item.tokens === 'string'
        ? item.tokens
        : null,
    cost_usd:
      typeof item.cost_usd === 'string' || typeof item.cost_usd === 'number'
        ? item.cost_usd
        : null,
    category: typeof item.category === 'string' ? item.category : null,
    description: typeof item.description === 'string' ? item.description : null,
    model: typeof item.model === 'string' ? item.model : null,
    agent_id: typeof item.agent_id === 'string' ? item.agent_id : null,
    run_id: typeof item.run_id === 'string' ? item.run_id : null,
  }
}

export function entryBook(entry: LedgerEntry): EntryBook {
  if (entry.book === 'company' || entry.book === 'cost') return entry.book
  if (
    entry.cost_usd !== null &&
    entry.cost_usd !== undefined &&
    entry.cost_usd !== ''
  )
    return 'cost'
  if (entry.tokens !== null && entry.tokens !== undefined) return 'cost'
  if (entry.model) return 'cost'
  return 'company'
}

export function fetchLedgerEntries(
  query: LedgerEntryQuery,
): Promise<LedgerEntryPage> {
  return apiClient
    .get<unknown>(ledgerEntriesPath(query))
    .then((payload) => normalizeEntries(payload))
}

export function fetchLedgerSummary(
  query: LedgerSummaryQuery,
): Promise<LedgerSummary> {
  return apiClient
    .get<unknown>(ledgerSummaryPath(query))
    .then((payload) => normalizeSummary(payload, query))
}

/** 公司账金额：CNY。 */
export function formatCny(value: DecimalValue): string {
  if (value === null || value === undefined || value === '') return '—'
  const numeric = Number(value)
  if (!Number.isFinite(numeric)) return '—'
  return new Intl.NumberFormat('zh-CN', {
    style: 'currency',
    currency: 'CNY',
    minimumFractionDigits: 2,
  }).format(numeric)
}

/** 成本金额：USD；允许到 6 位小数，避免小额成本被四舍五入成 0。 */
export function formatUsd(value: DecimalValue): string {
  if (value === null || value === undefined || value === '') return '—'
  const numeric = Number(value)
  if (!Number.isFinite(numeric)) return '—'
  return new Intl.NumberFormat('zh-CN', {
    style: 'currency',
    currency: 'USD',
    minimumFractionDigits: 2,
    maximumFractionDigits: 6,
  }).format(numeric)
}

export function formatTokens(
  value: number | string | null | undefined,
): string {
  if (value === null || value === undefined || value === '') return '—'
  const numeric = Number(value)
  if (!Number.isFinite(numeric)) return '—'
  return new Intl.NumberFormat('zh-CN').format(numeric)
}

export function entryDate(entry: LedgerEntry): string {
  const raw = entry.entry_date ?? entry.occurred_at ?? entry.created_at
  if (!raw) return '—'
  const date = new Date(raw)
  if (Number.isNaN(date.getTime())) return String(raw).slice(0, 10)
  return new Intl.DateTimeFormat('zh-CN', {
    timeZone: 'Asia/Shanghai',
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
  }).format(date)
}
