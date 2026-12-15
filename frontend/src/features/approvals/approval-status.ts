import { ApiError } from '@/lib/api/api-client'

/**
 * 审批状态的展示口径。
 *
 * 后端 `GET /platform/v1/approvals` 只返回 pending 且未过期的记录，并会把
 * 到期记录改为 expired；因此「过期」既可能来自服务端 status，也可能是前端
 * 在两轮刷新之间按 expires_at 推导出来的，两者都按过期展示、禁止再决策。
 */
export type ApprovalStatus =
  | 'pending'
  | 'approved'
  | 'rejected'
  | 'revoked'
  | 'expired'
  | 'consumed'
  | 'unknown'

export interface ApprovalRecord {
  approval_id: string
  run_id?: string | null
  action?: string
  resource?: string
  risk_level?: number | string | null
  status?: string
  requested_by?: string
  decided_by?: string | null
  expires_at?: string
}

export interface DecidedApproval {
  approval_id: string
  status: string
  action?: string
  resource?: string
  decidedAt: string
}

const STATUS_LABELS: Record<string, string> = {
  pending: '待审批',
  approved: '已通过',
  rejected: '已拒绝',
  revoked: '已撤回',
  expired: '已过期',
  consumed: '已消费',
  unknown: '未知状态',
}

export function approvalStatusLabel(status: string): string {
  return STATUS_LABELS[status] ?? (status || STATUS_LABELS.unknown)
}

function expiresAtMs(expiresAt: string | null | undefined): number | null {
  if (!expiresAt) return null
  const parsed = Date.parse(expiresAt)
  return Number.isFinite(parsed) ? parsed : null
}

/** pending 且已过 expires_at 的记录在前端按 expired 展示。 */
export function resolveApprovalStatus(
  record: ApprovalRecord,
  now: number = Date.now(),
): ApprovalStatus {
  const status = (record.status ?? '').trim() || 'pending'
  if (status !== 'pending') {
    return status in STATUS_LABELS ? (status as ApprovalStatus) : 'unknown'
  }
  const expiresAt = expiresAtMs(record.expires_at)
  return expiresAt !== null && expiresAt <= now ? 'expired' : 'pending'
}

/** 只有 pending 且未过期的审批允许通过 / 拒绝。 */
export function canDecideApproval(
  record: ApprovalRecord,
  now: number = Date.now(),
): boolean {
  return resolveApprovalStatus(record, now) === 'pending'
}

export function remainingLabel(
  expiresAt: string | null | undefined,
  now: number = Date.now(),
): string {
  const deadline = expiresAtMs(expiresAt)
  if (deadline === null) return '有效期未知'
  const remaining = deadline - now
  if (remaining <= 0) return '已过期'
  const totalMinutes = Math.ceil(remaining / 60_000)
  const hours = Math.floor(totalMinutes / 60)
  const minutes = totalMinutes % 60
  if (hours > 0) return `剩余 ${hours} 小时 ${minutes} 分钟`
  return `剩余 ${Math.max(1, totalMinutes)} 分钟`
}

const RISK_LABELS: Record<number, string> = {
  0: '只读',
  1: '内部可逆',
  2: '外部/不可逆',
  3: '财务/安全',
}

export function riskLevelLabel(
  level: number | string | null | undefined,
): string {
  if (level === null || level === undefined || level === '') return '—'
  const numeric = Number(level)
  return Number.isFinite(numeric)
    ? (RISK_LABELS[numeric] ?? `等级 ${numeric}`)
    : String(level)
}

/** 把审批决策失败映射成可读文案；409 表示过期或已被他人处理。 */
export function approvalErrorMessage(error: unknown): string {
  if (error instanceof ApiError) {
    switch (error.status) {
      case 401:
        return '登录状态已失效（401），请重新登录后再处理审批。'
      case 403:
        return '当前账号没有该审批的处理权限（403）。'
      case 404:
        return '审批不存在或对当前身份不可见（404）。'
      case 409:
        return '审批已过期或已被处理（409），列表已刷新。'
      default:
        return error.message || '审批操作失败，请稍后重试。'
    }
  }
  return error instanceof Error ? error.message : '审批操作失败，请稍后重试。'
}
