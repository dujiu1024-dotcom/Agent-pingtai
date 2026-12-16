import { useEffect, useState } from 'react'
import { Link, useParams } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'

import { ErrorState, LoadingState } from '@/components/States'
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
import type { ApprovalRecord } from './approval-status'
import { APPROVALS_API } from './ApprovalCenterPage'
import './approvals.css'

interface ApprovalDetail extends ApprovalRecord {
  decided_by?: string | null
  policy_version?: string
  action_hash?: string
}

export function ApprovalDetailPage() {
  const { approvalId = '' } = useParams()
  const queryClient = useQueryClient()
  const detailKey = ['approvals', 'detail', approvalId]
  const [now, setNow] = useState(() => Date.now())
  const [actionError, setActionError] = useState('')
  const [decidedStatus, setDecidedStatus] = useState('')

  const detail = useQuery({
    queryKey: detailKey,
    queryFn: () =>
      apiClient.get<ApprovalDetail>(
        `${APPROVALS_API}/${encodeURIComponent(approvalId)}`,
      ),
    retry: false,
    enabled: Boolean(approvalId),
  })

  useEffect(() => {
    const timer = window.setInterval(() => setNow(Date.now()), 5_000)
    return () => window.clearInterval(timer)
  }, [])

  const decision = useMutation({
    mutationFn: (approved: boolean) =>
      apiClient.post<{ approval_id: string; status: string }>(
        `${APPROVALS_API}/${encodeURIComponent(approvalId)}/decision`,
        { approved },
      ),
    onMutate: () => setActionError(''),
    onSuccess: (result) => {
      setDecidedStatus(result?.status ?? '')
    },
    onError: (error) => setActionError(approvalErrorMessage(error)),
    onSettled: async () => {
      await queryClient.invalidateQueries({ queryKey: detailKey })
      await queryClient.invalidateQueries({ queryKey: ['approvals'] })
    },
  })

  const record = detail.data
  const status = decidedStatus
    ? decidedStatus
    : record
      ? resolveApprovalStatus(record, now)
      : 'unknown'
  const decidable = record
    ? canDecideApproval(record, now) && !decidedStatus
    : false

  return (
    <section className="page-content">
      <div className="page-heading">
        <p className="eyebrow">详情 · 审批</p>
        <h1>审批详情</h1>
        <p>审批决定会记录到审计事件，并驱动对应 Run 继续或终止。</p>
        <small>
          {approvalId} ·{' '}
          <span className={`status-pill status-${status}`}>
            {approvalStatusLabel(status)}
          </span>
        </small>
      </div>

      {decidable && (
        <div className="detail-actions">
          <button
            className="button-primary"
            type="button"
            disabled={decision.isPending}
            onClick={() => decision.mutate(true)}
          >
            {decision.isPending ? '提交中…' : '通过'}
          </button>
          <button
            className="button-secondary"
            type="button"
            disabled={decision.isPending}
            onClick={() => decision.mutate(false)}
          >
            拒绝
          </button>
        </div>
      )}

      {record && !decidable && status === 'expired' && (
        <p className="detail-empty" role="status">
          该审批已过期，不能再通过或拒绝；如需继续，请重新发起审批。
        </p>
      )}

      {actionError && (
        <p className="auth-error" role="alert">
          {actionError}
        </p>
      )}
      {decidedStatus && !actionError && (
        <p className="approval-result" role="status">
          审批已更新为「{approvalStatusLabel(decidedStatus)}」。
        </p>
      )}

      {detail.isPending && <LoadingState label="正在加载审批详情" />}
      {detail.isError && (
        <ErrorState
          title="审批详情加载失败"
          description={
            detail.error instanceof Error
              ? detail.error.message
              : '无法读取审批详情'
          }
          onRetry={() => void detail.refetch()}
        />
      )}

      {record && (
        <dl className="detail-fields">
          <div className="detail-field">
            <dt>审批 ID</dt>
            <dd>{record.approval_id}</dd>
          </div>
          <div className="detail-field">
            <dt>状态</dt>
            <dd>{approvalStatusLabel(status)}</dd>
          </div>
          <div className="detail-field">
            <dt>动作</dt>
            <dd>{record.action || '—'}</dd>
          </div>
          <div className="detail-field">
            <dt>资源</dt>
            <dd>{record.resource || '—'}</dd>
          </div>
          <div className="detail-field">
            <dt>风险等级</dt>
            <dd>{riskLevelLabel(record.risk_level)}</dd>
          </div>
          <div className="detail-field">
            <dt>发起人</dt>
            <dd>{record.requested_by || '—'}</dd>
          </div>
          <div className="detail-field">
            <dt>决策人</dt>
            <dd>{record.decided_by || '—'}</dd>
          </div>
          <div className="detail-field">
            <dt>关联运行</dt>
            <dd>{record.run_id || '—'}</dd>
          </div>
          <div className="detail-field">
            <dt>过期时间</dt>
            <dd>
              {formatDateTime(record.expires_at)}
              <small className="approval-remaining">
                {remainingLabel(record.expires_at, now)}
              </small>
            </dd>
          </div>
          {record.policy_version && (
            <div className="detail-field">
              <dt>策略版本</dt>
              <dd>{record.policy_version}</dd>
            </div>
          )}
        </dl>
      )}

      <p className="detail-back">
        <Link className="text-link" to="/operations/approvals">
          返回审批中心
        </Link>
      </p>
    </section>
  )
}
