import { useEffect, useMemo, useRef, useState } from 'react'
import { Link } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'

import { EmptyState, ErrorState, LoadingState } from '@/components/States'
import { apiClient } from '@/lib/api/api-client'
import { formatDateTime } from '@/lib/i18n/labels'
import {
  approvalErrorMessage,
  approvalStatusLabel,
  canDecideApproval,
  remainingLabel,
  resolveApprovalStatus,
  riskLevelLabel,
} from './approval-status'
import type { ApprovalRecord, DecidedApproval } from './approval-status'
import './approvals.css'

export const APPROVALS_API = '/platform/v1/approvals'
export const approvalsQueryKey = ['approvals', 'pending']

type FilterKey = 'all' | 'pending' | 'expired'

interface EndedApproval {
  record: ApprovalRecord
  status: string
}

const FILTERS: { key: FilterKey; label: string }[] = [
  { key: 'all', label: '全部' },
  { key: 'pending', label: '待审批' },
  { key: 'expired', label: '已过期' },
]

function decisionPath(approvalId: string): string {
  return `${APPROVALS_API}/${encodeURIComponent(approvalId)}/decision`
}

export function ApprovalCenterPage() {
  const queryClient = useQueryClient()
  const [filter, setFilter] = useState<FilterKey>('all')
  const [now, setNow] = useState(() => Date.now())
  const [decided, setDecided] = useState<DecidedApproval[]>([])
  const [actionError, setActionError] = useState('')
  const [decidingId, setDecidingId] = useState('')
  const [ended, setEnded] = useState<Record<string, EndedApproval>>({})
  const seen = useRef(new Map<string, ApprovalRecord>())
  const lookups = useRef(new Set<string>())

  const list = useQuery({
    queryKey: approvalsQueryKey,
    queryFn: () => apiClient.get<{ items: ApprovalRecord[] }>(APPROVALS_API),
    retry: false,
    refetchInterval: 15_000,
  })

  const decidedIds = useMemo(
    () => new Set(decided.map((item) => item.approval_id)),
    [decided],
  )

  useEffect(() => {
    // 服务端清理到期/已决审批后就不再返回它；用详情接口取一次最终状态，
    // 让「已过期」等结束态在本页仍可见，而不是直接从列表消失。
    const items = list.data?.items
    if (!items) return
    const currentIds = new Set(items.map((item) => item.approval_id))
    for (const item of items) seen.current.set(item.approval_id, item)
    for (const record of seen.current.values()) {
      const id = record.approval_id
      if (
        currentIds.has(id) ||
        decidedIds.has(id) ||
        ended[id] ||
        lookups.current.has(id)
      ) {
        continue
      }
      lookups.current.add(id)
      void apiClient
        .get<ApprovalRecord>(`${APPROVALS_API}/${encodeURIComponent(id)}`)
        .then((detail) =>
          setEnded((previous) => ({
            ...previous,
            [id]: { record: detail, status: resolveApprovalStatus(detail) },
          })),
        )
        .catch(() => undefined)
    }
  }, [list.data, decidedIds, ended])

  useEffect(() => {
    // 过期判定依赖本地时钟；即使两次刷新之间也要把到期项标成已过期。
    const timer = window.setInterval(() => setNow(Date.now()), 5_000)
    return () => window.clearInterval(timer)
  }, [])

  const rows = useMemo(() => {
    const serverRows = (list.data?.items ?? []).map((record) => ({
      record,
      status: resolveApprovalStatus(record, now),
    }))
    const serverIds = new Set(serverRows.map((row) => row.record.approval_id))
    const endedRows = Object.values(ended)
      .filter(
        (item) =>
          !serverIds.has(item.record.approval_id) &&
          !decidedIds.has(item.record.approval_id),
      )
      .map((item) => ({ record: item.record, status: item.status }))
    return [...serverRows, ...endedRows]
  }, [list.data, now, ended, decidedIds])
  const pendingRows = rows.filter((row) => row.status === 'pending')
  const expiredRows = rows.filter((row) => row.status === 'expired')
  const visibleRows =
    filter === 'pending'
      ? pendingRows
      : filter === 'expired'
        ? expiredRows
        : rows

  const decision = useMutation({
    mutationFn: ({
      record,
      approved,
    }: {
      record: ApprovalRecord
      approved: boolean
    }) =>
      apiClient.post<{ approval_id: string; status: string }>(
        decisionPath(record.approval_id),
        { approved },
      ),
    onMutate: ({ record }) => {
      setActionError('')
      setDecidingId(record.approval_id)
    },
    onSuccess: (result, { record, approved }) => {
      setDecided((current) => [
        {
          approval_id: record.approval_id,
          status: result?.status ?? (approved ? 'approved' : 'rejected'),
          action: record.action,
          resource: record.resource,
          decidedAt: new Date().toISOString(),
        },
        ...current.filter((item) => item.approval_id !== record.approval_id),
      ])
    },
    onError: (error) => setActionError(approvalErrorMessage(error)),
    onSettled: async () => {
      setDecidingId('')
      await queryClient.invalidateQueries({ queryKey: ['approvals'] })
    },
  })

  const decide = (record: ApprovalRecord, approved: boolean) => {
    decision.mutate({ record, approved })
  }

  const busy = decision.isPending

  return (
    <section className="page-content">
      <div className="page-heading">
        <h1>审批中心</h1>
        <p>
          服务端只返回当前身份有权处理的待审批请求；通过或拒绝会写入审计事件，并驱动对应
          Run 继续或终止。
        </p>
        <small>
          服务端数据 · 待审批 {pendingRows.length} 条 · 已过期{' '}
          {expiredRows.length} 条 · 每 15 秒自动刷新
        </small>
      </div>

      <div className="crud-toolbar">
        <button
          className="button-secondary"
          type="button"
          onClick={() => void list.refetch()}
          disabled={list.isFetching}
        >
          刷新
        </button>
        {actionError && (
          <span className="auth-error" role="alert">
            {actionError}
          </span>
        )}
      </div>

      <div className="crud-filter-bar">
        {FILTERS.map((item) => {
          const count =
            item.key === 'pending'
              ? pendingRows.length
              : item.key === 'expired'
                ? expiredRows.length
                : rows.length
          return (
            <button
              key={item.key}
              type="button"
              className={`crud-filter-chip${filter === item.key ? ' active' : ''}`}
              aria-pressed={filter === item.key}
              onClick={() => setFilter(item.key)}
            >
              {item.label}
              <span className="crud-filter-count">{count}</span>
            </button>
          )
        })}
      </div>

      {list.isPending && <LoadingState label="正在加载审批" />}
      {list.isError && (
        <ErrorState
          title="审批中心加载失败"
          description={
            list.error instanceof Error
              ? `${list.error.message} (API: ${APPROVALS_API})`
              : String(list.error)
          }
          onRetry={() => void list.refetch()}
        />
      )}

      {list.data !== undefined && rows.length === 0 && (
        <EmptyState
          title="暂无待处理审批"
          description="服务端没有返回当前身份可处理的审批请求。"
        />
      )}

      {rows.length > 0 && visibleRows.length === 0 && (
        <EmptyState
          title={filter === 'expired' ? '没有已过期的审批' : '没有待审批的请求'}
          description="切换上方筛选条件查看其他状态的审批。"
        />
      )}

      {visibleRows.length > 0 && (
        <div className="generic-table-wrap">
          <table className="generic-table" aria-label="审批列表">
            <thead>
              <tr>
                <th>审批 ID</th>
                <th>动作</th>
                <th>资源</th>
                <th>风险等级</th>
                <th>状态</th>
                <th>发起人</th>
                <th>过期时间</th>
                <th>操作</th>
              </tr>
            </thead>
            <tbody>
              {visibleRows.map(({ record, status }) => {
                const decidable = canDecideApproval(record, now)
                return (
                  <tr key={record.approval_id} data-status={status}>
                    <td className="cell-nowrap">{record.approval_id}</td>
                    <td>{record.action || '—'}</td>
                    <td>{record.resource || '—'}</td>
                    <td>{riskLevelLabel(record.risk_level)}</td>
                    <td>
                      <span className={`status-pill status-${status}`}>
                        {approvalStatusLabel(status)}
                      </span>
                      <small className="approval-remaining">
                        {status === 'pending'
                          ? remainingLabel(record.expires_at, now)
                          : approvalStatusLabel(status)}
                      </small>
                    </td>
                    <td>{record.requested_by || '—'}</td>
                    <td className="cell-nowrap">
                      {formatDateTime(record.expires_at)}
                    </td>
                    <td className="cell-nowrap crud-actions">
                      {decidable ? (
                        <>
                          <button
                            className="text-link"
                            type="button"
                            disabled={busy}
                            aria-label={`通过审批 ${record.approval_id}`}
                            onClick={() => decide(record, true)}
                          >
                            {decidingId === record.approval_id &&
                            decision.isPending
                              ? '提交中…'
                              : '通过'}
                          </button>
                          <button
                            className="text-link text-link--danger"
                            type="button"
                            disabled={busy}
                            aria-label={`拒绝审批 ${record.approval_id}`}
                            onClick={() => decide(record, false)}
                          >
                            拒绝
                          </button>
                        </>
                      ) : (
                        <span className="detail-empty">
                          {status === 'expired'
                            ? '已过期，不能再决策'
                            : '已结束'}
                        </span>
                      )}
                      <Link
                        className="text-link"
                        to={`/operations/approvals/${encodeURIComponent(record.approval_id)}`}
                      >
                        详情
                      </Link>
                    </td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
      )}

      {decided.length > 0 && (
        <section className="approval-decided" aria-label="本次处理结果">
          <h2 className="detail-section-title">本次处理结果</h2>
          <p className="detail-empty">
            以下状态来自本次决策接口的返回；刷新页面后不再保留。
          </p>
          <ul className="approval-decided-list">
            {decided.map((item) => (
              <li key={item.approval_id}>
                <span className={`status-pill status-${item.status}`}>
                  {approvalStatusLabel(item.status)}
                </span>
                <code>{item.approval_id}</code>
                <span>
                  {item.action || '—'} · {item.resource || '—'}
                </span>
                <small>{formatDateTime(item.decidedAt)}</small>
              </li>
            ))}
          </ul>
        </section>
      )}
    </section>
  )
}
