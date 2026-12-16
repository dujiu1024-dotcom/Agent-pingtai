import { useMemo, useState } from 'react'
import type { FormEvent } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Link } from 'react-router-dom'
import { CheckCircle2, ReceiptText } from 'lucide-react'

import { EmptyState, ErrorState, LoadingState } from '@/components/States'
import { apiClient } from '@/lib/api/api-client'
import {
  approvalErrorMessage,
  approvalStatusLabel,
  canDecideApproval,
} from '@/features/approvals/approval-status'
import type { ApprovalRecord } from '@/features/approvals/approval-status'
import {
  FINANCE_API,
  LEDGER_CURRENCY,
  MAIN_LEDGER_ID,
  createEntry,
  createMainLedger,
  currentMonthKey,
  currentMonthRange,
  financeErrorMessage,
  financeKeys,
  formatCny,
  getSummary,
  isFinanceApproval,
  isoDate,
  listEntries,
  listLedgers,
  validateAmount,
} from './finance-api'
import type {
  FinanceEntry,
  FinanceEntryInput,
  FinanceEntryType,
  FinanceLedger,
} from './finance-api'
import './finance-ledger.css'

const APPROVALS_API = '/platform/v1/approvals'

const entryTypeLabels: Record<FinanceEntryType, string> = {
  income: '收入',
  expense: '支出',
}

function typeLabel(type: FinanceEntryType | undefined): string {
  return type ? (entryTypeLabels[type] ?? type) : '—'
}

function signedAmount(entry: FinanceEntry): string {
  const prefix = entry.type === 'expense' ? '-' : '+'
  return `${prefix}${formatCny(entry.amount)}`
}

export function FinanceLedgerPage() {
  const queryClient = useQueryClient()
  const [entryDate, setEntryDate] = useState(() => isoDate(new Date()))
  const [entryType, setEntryType] = useState<FinanceEntryType>('expense')
  const [amount, setAmount] = useState('')
  const [category, setCategory] = useState('')
  const [description, setDescription] = useState('')
  const [proofFileId, setProofFileId] = useState('')
  const [formError, setFormError] = useState('')
  const [formMessage, setFormMessage] = useState('')
  const [decidingId, setDecidingId] = useState('')
  const [decisionError, setDecisionError] = useState('')

  const range = useMemo(() => currentMonthRange(), [])
  const monthKey = currentMonthKey()
  const now = Date.now()

  const ledgersQuery = useQuery({
    queryKey: financeKeys.ledgers,
    queryFn: listLedgers,
    retry: false,
  })
  const ledgers = useMemo(() => ledgersQuery.data ?? [], [ledgersQuery.data])
  const ledger: FinanceLedger | undefined = useMemo(
    () =>
      ledgers.find((item) => item.ledger_id === MAIN_LEDGER_ID) ?? ledgers[0],
    [ledgers],
  )
  const ledgerId = ledger?.ledger_id ?? ''

  const summaryQuery = useQuery({
    queryKey: financeKeys.summary(ledgerId, monthKey),
    queryFn: () => getSummary(ledgerId, range.from, range.to),
    enabled: Boolean(ledgerId),
    retry: false,
  })
  const entriesQuery = useQuery({
    queryKey: financeKeys.entries(ledgerId, monthKey),
    queryFn: () => listEntries(ledgerId, { limit: 50 }),
    enabled: Boolean(ledgerId),
    retry: false,
  })
  const approvalsQuery = useQuery({
    queryKey: financeKeys.approvals,
    queryFn: () =>
      apiClient.get<{ items?: ApprovalRecord[] }>(APPROVALS_API),
    retry: false,
    refetchInterval: 15_000,
  })

  const financeApprovals = useMemo(
    () => (approvalsQuery.data?.items ?? []).filter(isFinanceApproval),
    [approvalsQuery.data],
  )

  const createLedgerMutation = useMutation({
    mutationFn: () => createMainLedger(),
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: financeKeys.ledgers })
    },
  })

  const createEntryMutation = useMutation({
    mutationFn: (input: FinanceEntryInput) => createEntry(ledgerId, input),
    onSuccess: async (result) => {
      const noProof = entryType === 'expense' && !proofFileId.trim()
      setFormMessage(
        [
          '已记账',
          result.balance_after ? `余额 ${formatCny(result.balance_after)}` : '',
          noProof ? '本次无凭证先录，请后续补齐凭证。' : '',
        ]
          .filter(Boolean)
          .join(' · '),
      )
      setAmount('')
      setCategory('')
      setDescription('')
      setProofFileId('')
      await Promise.all([
        queryClient.invalidateQueries({
          queryKey: financeKeys.entries(ledgerId, monthKey),
        }),
        queryClient.invalidateQueries({
          queryKey: financeKeys.summary(ledgerId, monthKey),
        }),
        queryClient.invalidateQueries({ queryKey: financeKeys.ledgers }),
      ])
    },
    onError: (error) => setFormError(financeErrorMessage(error)),
  })

  const decision = useMutation({
    mutationFn: ({
      record,
      approved,
    }: {
      record: ApprovalRecord
      approved: boolean
    }) =>
      apiClient.post<{ approval_id: string; status: string }>(
        `${APPROVALS_API}/${encodeURIComponent(record.approval_id)}/decision`,
        { approved },
      ),
    onMutate: ({ record }) => {
      setDecisionError('')
      setDecidingId(record.approval_id)
    },
    onError: (error) => setDecisionError(approvalErrorMessage(error)),
    onSettled: async () => {
      setDecidingId('')
      await queryClient.invalidateQueries({ queryKey: financeKeys.approvals })
    },
  })

  function submitEntry(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!ledger) return
    setFormError('')
    setFormMessage('')
    const amountError = validateAmount(amount)
    if (amountError) {
      setFormError(amountError)
      return
    }
    if (!category.trim()) {
      setFormError('请填写分类，例如 办公费 / 服务费')
      return
    }
    createEntryMutation.mutate({
      entry_date: entryDate,
      type: entryType,
      amount: amount.trim(),
      category,
      description,
      proof_file_id: proofFileId,
    })
  }

  const summary = summaryQuery.data
  const entries = entriesQuery.data ?? []
  const balance =
    ledger?.current_balance ?? summary?.current_balance ?? undefined

  return (
    <section className="page-content finance-ledger">
      <div className="page-heading">
        <p className="eyebrow">B2-05 · 单账本</p>
        <h1>财务账本</h1>
        <p>
          公司真实资金流水，币种固定 {LEDGER_CURRENCY}；与「成本」（模型用量账本）分开记账。
          手工录入即记账，支出可先不传凭证，后续补齐。
        </p>
      </div>

      {ledgersQuery.isPending && <LoadingState label="正在读取账本" />}
      {ledgersQuery.isError && (
        <ErrorState
          title="财务接口尚未就绪"
          description={`${financeErrorMessage(ledgersQuery.error)}（API: ${FINANCE_API}/ledgers）`}
          onRetry={() => void ledgersQuery.refetch()}
        />
      )}

      {ledgersQuery.isSuccess && !ledger && (
        <section className="fl-card fl-onboarding">
          <ReceiptText size={20} strokeWidth={1.9} aria-hidden="true" />
          <div>
            <h2>还没有账本</h2>
            <p>
              本轮只支持一个主账本（{MAIN_LEDGER_ID}）。初始化后即可手工记账，
              余额 = 期初余额 + 收入 - 支出。
            </p>
          </div>
          <button
            className="qs-submit"
            type="button"
            disabled={createLedgerMutation.isPending}
            onClick={() => createLedgerMutation.mutate()}
          >
            {createLedgerMutation.isPending ? '初始化中…' : '初始化主账本'}
          </button>
          {createLedgerMutation.isError && (
            <div className="fl-note fl-note--error" role="alert">
              {financeErrorMessage(createLedgerMutation.error)}
            </div>
          )}
        </section>
      )}

      {ledger && (
        <>
          <section className="fl-balance" aria-label="账本余额与本月汇总">
            <div className="fl-balance-main">
              <small>
                {ledger.ledger_name} · {ledger.currency || LEDGER_CURRENCY} ·{' '}
                {currentMonthKey()} 月
              </small>
              <strong>{formatCny(balance)}</strong>
              <span>当前余额</span>
            </div>
            <dl className="fl-balance-grid">
              <div>
                <dt>本月收入</dt>
                <dd className="fl-income">
                  {summary ? formatCny(summary.income) : '—'}
                </dd>
              </div>
              <div>
                <dt>本月支出</dt>
                <dd className="fl-expense">
                  {summary ? formatCny(summary.expense) : '—'}
                </dd>
              </div>
              <div>
                <dt>本月净额</dt>
                <dd>{summary ? formatCny(summary.net) : '—'}</dd>
              </div>
              <div>
                <dt>期初余额</dt>
                <dd>{formatCny(ledger.opening_balance)}</dd>
              </div>
            </dl>
          </section>

          {summaryQuery.isError && (
            <div className="fl-note fl-note--error" role="alert">
              月度汇总不可用：{financeErrorMessage(summaryQuery.error)}
            </div>
          )}

          <div className="fl-columns">
            <section className="fl-card" aria-label="手工记账">
              <header className="fl-card-head">
                <div>
                  <h2>记一笔</h2>
                  <p>金额按字符串提交，最多两位小数；支出可无凭证先录。</p>
                </div>
              </header>
              <form className="fl-form" onSubmit={submitEntry}>
                <label className="fl-field">
                  业务日期
                  <input
                    type="date"
                    value={entryDate}
                    onChange={(event) => setEntryDate(event.target.value)}
                    required
                  />
                </label>
                <label className="fl-field">
                  类型
                  <select
                    value={entryType}
                    onChange={(event) => {
                      setEntryType(event.target.value as FinanceEntryType)
                      setFormError('')
                    }}
                  >
                    <option value="expense">支出</option>
                    <option value="income">收入</option>
                  </select>
                </label>
                <label className="fl-field">
                  金额（CNY）
                  <input
                    inputMode="decimal"
                    placeholder="1280.00"
                    value={amount}
                    onChange={(event) => setAmount(event.target.value)}
                    required
                  />
                </label>
                <label className="fl-field">
                  分类
                  <input
                    placeholder="办公费 / 服务费"
                    value={category}
                    onChange={(event) => setCategory(event.target.value)}
                    required
                  />
                </label>
                <label className="fl-field fl-field--wide">
                  说明（可选）
                  <input
                    placeholder="显示器"
                    value={description}
                    onChange={(event) => setDescription(event.target.value)}
                  />
                </label>
                <label className="fl-field fl-field--wide">
                  凭证文件 ID（可选）
                  <input
                    placeholder="无凭证可先留空，后续补凭证"
                    value={proofFileId}
                    onChange={(event) => setProofFileId(event.target.value)}
                  />
                </label>
                <div className="fl-form-actions">
                  <span className="fl-hint">
                    {entryType === 'expense' && !proofFileId.trim()
                      ? '本次将按「无凭证先录」记账。'
                      : '提交后会写入审计事件并更新余额。'}
                  </span>
                  <button
                    className="qs-submit"
                    type="submit"
                    disabled={createEntryMutation.isPending}
                  >
                    {createEntryMutation.isPending ? '记账中…' : '记一笔'}
                  </button>
                </div>
                {formError && (
                  <div className="fl-note fl-note--error" role="alert">
                    {formError}
                  </div>
                )}
                {formMessage && (
                  <div className="fl-note fl-note--ok" role="status">
                    <CheckCircle2 size={15} aria-hidden="true" />
                    {formMessage}
                  </div>
                )}
              </form>
            </section>

            <section className="fl-card" aria-label="财务审批">
              <header className="fl-card-head">
                <div>
                  <h2>财务审批</h2>
                  <p>人工记账与 Agent 记账共用 B1-04 审批入口，每 15 秒刷新。</p>
                </div>
                <button
                  className="button-secondary"
                  type="button"
                  onClick={() => void approvalsQuery.refetch()}
                  disabled={approvalsQuery.isFetching}
                >
                  刷新
                </button>
              </header>
              {approvalsQuery.isError && (
                <div className="fl-note">
                  审批接口暂不可用：{approvalErrorMessage(approvalsQuery.error)}
                </div>
              )}
              {decisionError && (
                <div className="fl-note fl-note--error" role="alert">
                  {decisionError}
                </div>
              )}
              {approvalsQuery.isPending ? (
                <LoadingState label="正在读取财务审批" />
              ) : financeApprovals.length === 0 ? (
                <p className="fl-hint">当前没有待处理的财务审批。</p>
              ) : (
                <ul className="fl-approvals">
                  {financeApprovals.map((record) => {
                    const decidable = canDecideApproval(record, now)
                    return (
                      <li key={record.approval_id}>
                        <div>
                          <strong>{record.action || '财务动作'}</strong>
                          <small>
                            {record.resource || '—'} ·{' '}
                            {approvalStatusLabel(
                              record.status ?? 'pending',
                            )}
                          </small>
                          <code>{record.approval_id}</code>
                        </div>
                        {decidable ? (
                          <div className="fl-approval-actions">
                            <button
                              className="text-link"
                              type="button"
                              disabled={decision.isPending}
                              aria-label={`通过财务审批 ${record.approval_id}`}
                              onClick={() =>
                                decision.mutate({ record, approved: true })
                              }
                            >
                              {decidingId === record.approval_id &&
                              decision.isPending
                                ? '提交中…'
                                : '通过'}
                            </button>
                            <button
                              className="text-link text-link--danger"
                              type="button"
                              disabled={decision.isPending}
                              aria-label={`拒绝财务审批 ${record.approval_id}`}
                              onClick={() =>
                                decision.mutate({ record, approved: false })
                              }
                            >
                              拒绝
                            </button>
                          </div>
                        ) : (
                          <span className="fl-hint">已结束，不能再决策</span>
                        )}
                      </li>
                    )
                  })}
                </ul>
              )}
            </section>
          </div>

          <section className="fl-card" aria-label="本月分类汇总">
            <header className="fl-card-head">
              <div>
                <h2>本月分类汇总</h2>
                <p>
                  {range.from} 至 {range.to} · 与流水逐笔可核对
                </p>
              </div>
            </header>
            {summaryQuery.isPending ? (
              <LoadingState label="正在汇总本账" />
            ) : !summary || summary.by_category.length === 0 ? (
              <EmptyState
                title="本月还没有流水"
                description="记下第一笔收入或支出后，这里会按分类汇总。"
              />
            ) : (
              <table className="fl-table" aria-label="本月分类汇总">
                <thead>
                  <tr>
                    <th>分类</th>
                    <th>方向</th>
                    <th>金额</th>
                  </tr>
                </thead>
                <tbody>
                  {summary.by_category.map((item) => (
                    <tr key={`${item.type}-${item.category}`}>
                      <td>{item.category}</td>
                      <td>{typeLabel(item.type)}</td>
                      <td className={`fl-${item.type}`}>
                        {formatCny(item.amount)}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </section>

          <section className="fl-card" aria-label="流水">
            <header className="fl-card-head">
              <div>
                <h2>流水</h2>
                <p>只追加不修改；冲正通过新增反向流水实现。</p>
              </div>
              <Link className="text-link" to="/workspace/quality-cost">
                成本（模型用量）→
              </Link>
            </header>
            {entriesQuery.isPending ? (
              <LoadingState label="正在读取流水" />
            ) : entriesQuery.isError ? (
              <div className="fl-note fl-note--error" role="alert">
                流水读取失败：{financeErrorMessage(entriesQuery.error)}
              </div>
            ) : entries.length === 0 ? (
              <EmptyState
                title="还没有流水"
                description="用左侧「记一笔」录入第一条收入或支出。"
              />
            ) : (
              <table className="fl-table" aria-label="流水列表">
                <thead>
                  <tr>
                    <th>业务日期</th>
                    <th>类型</th>
                    <th>分类</th>
                    <th>说明</th>
                    <th>金额</th>
                    <th>凭证</th>
                  </tr>
                </thead>
                <tbody>
                  {entries.map((entry) => (
                    <tr key={entry.entry_id} data-type={entry.type}>
                      <td className="cell-nowrap">{entry.entry_date}</td>
                      <td>{typeLabel(entry.type)}</td>
                      <td>{entry.category}</td>
                      <td>{entry.description || '—'}</td>
                      <td className={`fl-${entry.type}`}>
                        {signedAmount(entry)}
                      </td>
                      <td>
                        {entry.proof_file_id ? (
                          <span className="fl-badge">
                            {entry.proof_filename || '已有凭证'}
                          </span>
                        ) : (
                          <span className="fl-badge fl-badge--warn">
                            无凭证
                          </span>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </section>
        </>
      )}
    </section>
  )
}
