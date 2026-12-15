import { describe, expect, it } from 'vitest'

import { ApiError } from '@/lib/api/api-client'
import {
  approvalErrorMessage,
  approvalStatusLabel,
  canDecideApproval,
  remainingLabel,
  resolveApprovalStatus,
  riskLevelLabel,
} from './approval-status'
import type { ApprovalRecord } from './approval-status'

const pending: ApprovalRecord = {
  approval_id: 'ap-1',
  action: 'deploy.release',
  resource: 'project:demo',
  risk_level: 2,
  status: 'pending',
  expires_at: '2026-12-15T10:15:00+00:00',
}

const now = Date.parse('2026-12-15T10:00:00+00:00')

describe('approval status helpers', () => {
  it('keeps an unexpired pending approval decidable', () => {
    expect(resolveApprovalStatus(pending, now)).toBe('pending')
    expect(canDecideApproval(pending, now)).toBe(true)
    expect(approvalStatusLabel('pending')).toBe('待审批')
  })

  it('derives expired once expires_at has passed and blocks decisions', () => {
    const later = Date.parse('2026-12-15T10:16:00+00:00')
    expect(resolveApprovalStatus(pending, later)).toBe('expired')
    expect(canDecideApproval(pending, later)).toBe(false)
    expect(remainingLabel(pending.expires_at, later)).toBe('已过期')
  })

  it('trusts terminal statuses returned by the server', () => {
    for (const status of [
      'approved',
      'rejected',
      'revoked',
      'expired',
      'consumed',
    ]) {
      const record = { ...pending, status }
      expect(resolveApprovalStatus(record, now)).toBe(status)
      expect(canDecideApproval(record, now)).toBe(false)
    }
    expect(approvalStatusLabel('approved')).toBe('已通过')
    expect(approvalStatusLabel('rejected')).toBe('已拒绝')
    expect(approvalStatusLabel('expired')).toBe('已过期')
  })

  it('treats a missing status as pending and an unknown status as unknown', () => {
    expect(
      resolveApprovalStatus(
        { approval_id: 'ap-2', expires_at: pending.expires_at },
        now,
      ),
    ).toBe('pending')
    expect(
      resolveApprovalStatus({ approval_id: 'ap-3', status: 'weird' }, now),
    ).toBe('unknown')
    expect(approvalStatusLabel('weird')).toBe('weird')
  })

  it('formats the remaining validity window and risk level', () => {
    expect(remainingLabel('2026-12-15T10:15:00+00:00', now)).toBe(
      '剩余 15 分钟',
    )
    expect(remainingLabel(undefined, now)).toBe('有效期未知')
    expect(riskLevelLabel(2)).toBe('外部/不可逆')
    expect(riskLevelLabel(3)).toBe('财务/安全')
    expect(riskLevelLabel(null)).toBe('—')
  })

  it('maps decision failures to readable messages', () => {
    expect(
      approvalErrorMessage(
        new ApiError('conflict', { status: 409, code: 'conflict' }),
      ),
    ).toContain('已过期或已被处理')
    expect(
      approvalErrorMessage(
        new ApiError('forbidden', { status: 403, code: 'forbidden' }),
      ),
    ).toContain('没有该审批的处理权限')
    expect(approvalErrorMessage(new Error('网络错误'))).toBe('网络错误')
  })
})
