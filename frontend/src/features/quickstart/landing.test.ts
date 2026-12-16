// @vitest-environment jsdom
import { beforeEach, describe, expect, it } from 'vitest'

import {
  cacheTask,
  filterTodayTasks,
  isToday,
  mergeRecentTasks,
  monthCostRange,
  readCachedTasks,
  taskTitle,
} from './landing'
import type { TaskRecord } from './landing'

function task(taskId: string, overrides: Partial<TaskRecord> = {}): TaskRecord {
  return {
    task_id: taskId,
    status: 'queued',
    created_at: '2026-12-15T10:00:00.000Z',
    input: { message: `任务 ${taskId}` },
    ...overrides,
  }
}

describe('quickstart landing task helpers', () => {
  beforeEach(() => {
    window.localStorage.clear()
  })

  it('merges server and cached tasks with server records taking priority', () => {
    const cached = task('t-1', { status: 'running' })
    const server = task('t-1', { status: 'succeeded' })
    const merged = mergeRecentTasks([server], [cached])
    expect(merged).toHaveLength(1)
    expect(merged[0].status).toBe('succeeded')
  })

  it('sorts newest first and caps the merged list', () => {
    const older = task('older', { created_at: '2026-12-14T10:00:00.000Z' })
    const newer = task('newer', { created_at: '2026-12-16T10:00:00.000Z' })
    expect(
      mergeRecentTasks([older], [newer]).map((item) => item.task_id),
    ).toEqual(['newer', 'older'])
    expect(
      mergeRecentTasks([older, newer], [], 1).map((item) => item.task_id),
    ).toEqual(['newer'])
  })

  it('persists a submitted task snapshot for refresh resilience', () => {
    expect(readCachedTasks()).toEqual([])
    cacheTask(task('t-cache', { status: 'queued' }))
    cacheTask(task('t-cache', { status: 'running' }))
    const cached = readCachedTasks()
    expect(cached).toHaveLength(1)
    expect(cached[0]).toMatchObject({
      task_id: 't-cache',
      status: 'running',
    })
  })

  it('ignores corrupt local snapshots instead of throwing', () => {
    window.localStorage.setItem(
      'platform.quickstart.recent-tasks.v1',
      '{not json',
    )
    expect(readCachedTasks()).toEqual([])
  })

  it('groups only tasks created today into 今天的事', () => {
    const now = new Date(2026, 11, 16, 9, 0, 0)
    const today = task('today', {
      created_at: new Date(2026, 11, 16, 1).toISOString(),
    })
    const yesterday = task('yesterday', {
      created_at: new Date(2026, 11, 15, 23).toISOString(),
    })
    expect(isToday(today.created_at, now)).toBe(true)
    expect(isToday(yesterday.created_at, now)).toBe(false)
    expect(isToday(undefined, now)).toBe(false)
    expect(filterTodayTasks([today, yesterday], now)).toEqual([today])
  })

  it('uses the task message as the card title with an id fallback', () => {
    expect(taskTitle(task('t-1'))).toBe('任务 t-1')
    expect(taskTitle({ task_id: 't-2', input: { message: '   ' } })).toBe('t-2')
  })

  it('builds a timezone-aware current-month range for the cost API', () => {
    const now = new Date(2026, 2, 15, 10, 30, 0)
    const { start, end } = monthCostRange(now)
    expect(start).toBe(new Date(2026, 2, 1).toISOString())
    expect(end).toBe(now.toISOString())
    expect(Date.parse(end)).toBeGreaterThan(Date.parse(start))
  })
})
