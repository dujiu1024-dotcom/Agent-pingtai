import { describe, expect, it } from 'vitest'

import {
  formatShanghaiDateTime,
  fromShanghaiDateTimeLocal,
  isTaskOverdue,
  normalizeTaskListResponse,
  plannedDateLabel,
  toShanghaiDateTimeLocal,
} from './schedule-model'

describe('P0-6 task schedule model', () => {
  it('converts between UTC ISO and Asia/Shanghai wall clock', () => {
    expect(toShanghaiDateTimeLocal('2026-12-17T01:30:00Z')).toBe(
      '2026-12-17T09:30',
    )
    expect(formatShanghaiDateTime('2026-12-17T01:30:00Z')).toBe(
      '2026-12-17 09:30',
    )
    expect(formatShanghaiDateTime(null)).toBe('—')
  })

  it('submits an explicit +08:00 offset and keeps empty as null', () => {
    expect(fromShanghaiDateTimeLocal('2026-12-17T09:30')).toBe(
      '2026-12-17T09:30:00+08:00',
    )
    expect(fromShanghaiDateTimeLocal('2026-12-17T09:30:45')).toBe(
      '2026-12-17T09:30:45+08:00',
    )
    expect(fromShanghaiDateTimeLocal('')).toBeNull()
    expect(fromShanghaiDateTimeLocal('not-a-date')).toBeNull()
  })

  it('marks overdue only when due_at is past and the task is not terminal', () => {
    const now = Date.parse('2026-12-17T10:00:00Z')
    expect(
      isTaskOverdue({ due_at: '2026-12-17T09:00:00Z', status: 'running' }, now),
    ).toBe(true)
    expect(
      isTaskOverdue(
        { due_at: '2026-12-17T09:00:00Z', status: 'succeeded' },
        now,
      ),
    ).toBe(false)
    expect(isTaskOverdue({ due_at: null, status: 'running' }, now)).toBe(false)
    expect(
      isTaskOverdue(
        {
          due_at: '2026-12-17T09:00:00Z',
          status: 'running',
          is_overdue: false,
        },
        now,
      ),
    ).toBe(false)
  })

  it('uses server planned_date first and never writes it', () => {
    expect(
      plannedDateLabel({
        task_id: 't-1',
        status: 'running',
        planned_date: '2026-12-17',
        due_at: '2026-12-18T01:00:00Z',
      }),
    ).toBe('2026-12-17')
    expect(
      plannedDateLabel({
        task_id: 't-2',
        status: 'running',
        due_at: '2026-12-18T01:00:00Z',
      }),
    ).toBe('2026-12-18')
    expect(plannedDateLabel({ task_id: 't-3', status: 'running' })).toBe(
      '未排期',
    )
  })

  it('normalizes today/overdue list envelopes and unscheduled_count', () => {
    const page = normalizeTaskListResponse({
      items: [{ task_id: 't-1', status: 'running' }],
      matched_by: 'due',
      unscheduled_count: 3,
    })
    expect(page.items).toHaveLength(1)
    expect(page.matched_by).toBe('due')
    expect(page.unscheduled_count).toBe(3)

    expect(
      normalizeTaskListResponse({ data: { items: [], unscheduled_count: '4' } })
        .unscheduled_count,
    ).toBe(4)
    expect(normalizeTaskListResponse([]).items).toEqual([])
  })
})
