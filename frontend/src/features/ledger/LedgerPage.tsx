import { useMemo, useState } from 'react'
import { useInfiniteQuery, useQuery } from '@tanstack/react-query'
import { ReceiptText, RefreshCw } from 'lucide-react'

import { EmptyState, ErrorState, LoadingState } from '@/components/States'
import { ApiError } from '@/lib/api/api-client'
import {
  DEFAULT_LEDGER_LIMIT,
  LEDGER_BOOKS,
  LEDGER_LIMIT_OPTIONS,
  entryBook,
  entryDate,
  fetchLedgerEntries,
  fetchLedgerSummary,
  formatCny,
  formatTokens,
  formatUsd,
  ledgerKeys,
} from './ledger-api'
import type { LedgerBook, LedgerEntry, LedgerSummary } from './ledger-api'
import './ledger.css'

function isoDate(date: Date): string {
  const offset = date.getTimezoneOffset() * 60_000
  return new Date(date.getTime() - offset).toISOString().slice(0, 10)
}

function currentMonthRange(now: Date = new Date()): {
  from: string
  to: string
} {
  const start = new Date(now.getFullYear(), now.getMonth(), 1)
  return { from: isoDate(start), to: isoDate(now) }
}

function entryTypeLabel(entry: LedgerEntry): string {
  const book = entryBook(entry)
  if (book === 'cost') return entry.model || entry.agent_id || '模型用量'
  if (entry.type === 'income') return '收入'
  if (entry.type === 'expense') return '支出'
  return entry.type || '—'
}

function entrySummaryText(entry: LedgerEntry): string {
  if (entryBook(entry) === 'cost') {
    const parts = [entry.description, entry.agent_id, entry.run_id].filter(
      (value): value is string => Boolean(value && String(value).trim()),
    )
    return parts.join(' · ') || '—'
  }
  return (
    [entry.category, entry.description]
      .filter((value): value is string =>
        Boolean(value && String(value).trim()),
      )
      .join(' · ') || '—'
  )
}

function entryAmountText(entry: LedgerEntry): string {
  if (entryBook(entry) === 'cost') {
    return `${formatTokens(entry.tokens)} tokens · ${formatUsd(entry.cost_usd)}`
  }
  const amount = formatCny(entry.amount)
  if (amount === '—') return amount
  return entry.type === 'expense' ? `-${amount}` : `+${amount}`
}

function ledgerErrorMessage(error: unknown): string {
  if (error instanceof ApiError) {
    switch (error.status) {
      case 0:
      case 502:
      case 503:
        return `账本接口尚未就绪（${error.status || '网络'}），请确认 P0-5 后端已部署。`
      case 401:
        return '登录状态已失效（401），请重新登录后再查看账本。'
      case 403:
        return '当前账号没有账本读取权限（403，需要 finance.read）。'
      case 404:
        return '账本接口路径不存在（404），请确认后端版本。'
      case 422:
        return `账本查询参数不符合契约（422）：${error.message}`
      default:
        return error.message || '账本读取失败，请稍后重试。'
    }
  }
  return error instanceof Error ? error.message : '账本读取失败，请稍后重试。'
}

function isForbidden(error: unknown): boolean {
  return error instanceof ApiError && error.status === 403
}

function PermissionDenied() {
  return (
    <section className="state-panel state-panel--error" role="alert">
      <strong className="state-code">403</strong>
      <h2>没有账本读取权限</h2>
      <p>
        当前账号缺少 <code>finance.read</code>{' '}
        权限。请联系管理员授权后再查看公司账与成本账。
      </p>
    </section>
  )
}

function SummaryCards({
  book,
  summary,
  pending,
}: {
  book: LedgerBook
  summary: LedgerSummary | undefined
  pending: boolean
}) {
  const data = summary
  const showCompany = book === 'company' || book === 'all'
  const showCost = book === 'cost' || book === 'all'
  return (
    <section className="ledger-summary" aria-label="账本合计">
      {showCompany && (
        <div className="ledger-summary-group" data-book="company">
          <header>
            <span>公司账 · CNY</span>
            <small>来自资金流水 /summary</small>
          </header>
          <dl>
            <div>
              <dt>收入</dt>
              <dd className="ledger-income">
                {pending ? '—' : formatCny(data?.company.income)}
              </dd>
            </div>
            <div>
              <dt>支出</dt>
              <dd className="ledger-expense">
                {pending ? '—' : formatCny(data?.company.expense)}
              </dd>
            </div>
            <div>
              <dt>净额</dt>
              <dd>{pending ? '—' : formatCny(data?.company.net)}</dd>
            </div>
          </dl>
        </div>
      )}
      {showCost && (
        <div className="ledger-summary-group" data-book="cost">
          <header>
            <span>成本账 · 模型用量</span>
            <small>tokens / USD，cost_usd 为 Decimal 字符串</small>
          </header>
          <dl>
            <div>
              <dt>Tokens</dt>
              <dd>{pending ? '—' : formatTokens(data?.cost.tokens)}</dd>
            </div>
            <div>
              <dt>费用（USD）</dt>
              <dd>{pending ? '—' : formatUsd(data?.cost.cost_usd)}</dd>
            </div>
          </dl>
        </div>
      )}
    </section>
  )
}

export function LedgerPage() {
  const defaultRange = useMemo(() => currentMonthRange(), [])
  const [book, setBook] = useState<LedgerBook>('all')
  const [from, setFrom] = useState(defaultRange.from)
  const [to, setTo] = useState(defaultRange.to)
  const [limit, setLimit] = useState<number>(DEFAULT_LEDGER_LIMIT)

  const summaryQuery = useQuery({
    queryKey: ledgerKeys.summary({ book, from, to }),
    queryFn: () => fetchLedgerSummary({ book, from, to }),
    retry: false,
  })
  const entriesQuery = useInfiniteQuery({
    queryKey: ledgerKeys.entries({ book, from, to, limit }),
    queryFn: ({ pageParam }) =>
      fetchLedgerEntries({ book, from, to, limit, cursor: pageParam }),
    initialPageParam: null as string | null,
    getNextPageParam: (lastPage) => lastPage.next_cursor ?? undefined,
    retry: false,
  })

  const entries = useMemo(
    () => entriesQuery.data?.pages.flatMap((page) => page.items) ?? [],
    [entriesQuery.data],
  )
  const forbiddenError = [summaryQuery.error, entriesQuery.error].find(
    isForbidden,
  )
  // 流水是页面的主内容：只有流水失败才阻断；合计失败降级为提示，不吞掉列表。
  const entriesError =
    entriesQuery.error && !isForbidden(entriesQuery.error)
      ? entriesQuery.error
      : null
  const summary = summaryQuery.data

  if (forbiddenError) {
    return (
      <section className="page-content ledger-page">
        <LedgerHeading
          book={book}
          onBookChange={setBook}
          from={from}
          to={to}
          onFromChange={setFrom}
          onToChange={setTo}
          limit={limit}
          onLimitChange={setLimit}
        />
        <PermissionDenied />
      </section>
    )
  }

  return (
    <section className="page-content ledger-page">
      <LedgerHeading
        book={book}
        onBookChange={setBook}
        from={from}
        to={to}
        onFromChange={setFrom}
        onToChange={setTo}
        limit={limit}
        onLimitChange={setLimit}
      />

      {entriesError ? (
        <ErrorState
          title="账本读取失败"
          description={ledgerErrorMessage(entriesError)}
          onRetry={() => {
            void summaryQuery.refetch()
            void entriesQuery.refetch()
          }}
        />
      ) : (
        <>
          <SummaryCards
            book={book}
            summary={summary}
            pending={summaryQuery.isPending}
          />
          {summaryQuery.isError && (
            <div className="ledger-note ledger-note--warn" role="status">
              合计暂不可用：{ledgerErrorMessage(summaryQuery.error)}
            </div>
          )}

          <section className="ledger-entries" aria-label="账本流水">
            <header className="ledger-entries-head">
              <div>
                <h2>流水</h2>
                <p>
                  {from || '不限'} 至 {to || '不限'} · 游标翻页（不使用 offset）
                  · 每页 {limit} 条
                </p>
              </div>
              <button
                className="button-secondary"
                type="button"
                onClick={() => {
                  void summaryQuery.refetch()
                  void entriesQuery.refetch()
                }}
                disabled={entriesQuery.isFetching || summaryQuery.isFetching}
              >
                <RefreshCw size={14} aria-hidden="true" />
                刷新
              </button>
            </header>

            {entriesQuery.isPending ? (
              <LoadingState label="正在读取账本流水" />
            ) : entriesQuery.isError ? (
              <ErrorState
                title="流水读取失败"
                description={ledgerErrorMessage(entriesQuery.error)}
                onRetry={() => void entriesQuery.refetch()}
              />
            ) : entries.length === 0 ? (
              <EmptyState
                title="当前范围没有流水"
                description={
                  book === 'company'
                    ? '公司账在该时间范围内没有收入或支出记录。'
                    : book === 'cost'
                      ? '成本账在该时间范围内没有模型用量记录。'
                      : '公司账与成本账在该时间范围内都没有记录。'
                }
              />
            ) : (
              <>
                <div className="ledger-table-wrap">
                  <table className="ledger-table">
                    <thead>
                      <tr>
                        <th>日期</th>
                        <th>账本</th>
                        <th>类型 / 对象</th>
                        <th>分类 / 说明</th>
                        <th className="ledger-amount-cell">金额 / 用量</th>
                      </tr>
                    </thead>
                    <tbody>
                      {entries.map((entry) => {
                        const entryBookValue = entryBook(entry)
                        return (
                          <tr key={entry.entry_id}>
                            <td className="ledger-nowrap">
                              {entryDate(entry)}
                            </td>
                            <td>
                              <span
                                className={`ledger-book-badge ledger-book-badge--${entryBookValue}`}
                              >
                                {entryBookValue === 'cost' ? '成本' : '公司'}
                              </span>
                            </td>
                            <td>{entryTypeLabel(entry)}</td>
                            <td>{entrySummaryText(entry)}</td>
                            <td className="ledger-amount-cell">
                              {entryAmountText(entry)}
                            </td>
                          </tr>
                        )
                      })}
                    </tbody>
                  </table>
                </div>
                <div className="ledger-pager">
                  <span>
                    已加载 {entries.length} 条
                    {entriesQuery.hasNextPage ? ' · 还有更多' : ' · 已到末尾'}
                  </span>
                  {entriesQuery.hasNextPage && (
                    <button
                      className="button-secondary"
                      type="button"
                      disabled={entriesQuery.isFetchingNextPage}
                      onClick={() => void entriesQuery.fetchNextPage()}
                    >
                      {entriesQuery.isFetchingNextPage ? '加载中…' : '加载更多'}
                    </button>
                  )}
                </div>
              </>
            )}
          </section>

          <p className="ledger-footnote">
            公司账记录真实资金流水（CNY）；成本账记录模型用量（tokens /
            USD）。两本账数据源不同，不合并、不互相折算。
          </p>
        </>
      )}
    </section>
  )
}

function LedgerHeading({
  book,
  onBookChange,
  from,
  to,
  onFromChange,
  onToChange,
  limit,
  onLimitChange,
}: {
  book: LedgerBook
  onBookChange: (book: LedgerBook) => void
  from: string
  to: string
  onFromChange: (value: string) => void
  onToChange: (value: string) => void
  limit: number
  onLimitChange: (value: number) => void
}) {
  return (
    <div className="page-heading ledger-heading">
      <div>
        <p className="eyebrow">P0-5 · 一本账</p>
        <h1>账本</h1>
        <p>
          公司账与成本账分开记账；读取需要 <code>finance.read</code>{' '}
          权限。金额与成本均按字符串展示，避免浮点误差。
        </p>
      </div>
      <div className="ledger-controls">
        <div className="ledger-book-tabs" role="tablist" aria-label="账本切换">
          {LEDGER_BOOKS.map((item) => (
            <button
              key={item.id}
              type="button"
              role="tab"
              aria-selected={book === item.id}
              className={book === item.id ? 'is-active' : ''}
              onClick={() => onBookChange(item.id)}
            >
              {item.label}
            </button>
          ))}
        </div>
        <label className="ledger-field">
          开始日期
          <input
            type="date"
            value={from}
            onChange={(event) => onFromChange(event.target.value)}
          />
        </label>
        <label className="ledger-field">
          结束日期
          <input
            type="date"
            value={to}
            onChange={(event) => onToChange(event.target.value)}
          />
        </label>
        <label className="ledger-field">
          每页条数
          <select
            value={limit}
            onChange={(event) => onLimitChange(Number(event.target.value))}
          >
            {LEDGER_LIMIT_OPTIONS.map((option) => (
              <option key={option} value={option}>
                {option} 条
              </option>
            ))}
          </select>
        </label>
        <span className="ledger-range-hint">
          <ReceiptText size={14} aria-hidden="true" />
          limit 1–200，默认 50
        </span>
      </div>
    </div>
  )
}
