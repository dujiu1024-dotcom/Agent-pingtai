/**
 * P0-6 任务排期接口客户端。
 *
 * - GET /api/platform/v1/workbench/tasks?due=today|overdue&limit=
 *   响应含 items / matched_by / unscheduled_count；unscheduled_count 按 due_at IS NULL 统计。
 * - PATCH /api/platform/v1/workbench/tasks/{task_id}/schedule
 *   只改 due_at（可显式 null 清空），服务端会写 task.schedule.update 审计。
 */
import { apiClient } from '@/lib/api/api-client'
import { normalizeTaskListResponse } from './schedule-model'
import type { TaskListResponse } from './schedule-model'
import type { TaskRecord } from './task-model'

export const WORKBENCH_TASKS_API = '/platform/v1/workbench/tasks'

export type DueFilter = 'today' | 'overdue'

export const scheduleKeys = {
  due: (due: DueFilter, limit: number) => ['tasks', 'due', due, limit] as const,
}

export async function listTasksByDue(
  due: DueFilter,
  limit = 200,
): Promise<TaskListResponse> {
  const safeLimit = Math.min(200, Math.max(1, Math.trunc(limit)))
  const search = new URLSearchParams({
    due,
    limit: String(safeLimit),
  })
  const payload = await apiClient.get<unknown>(
    `${WORKBENCH_TASKS_API}?${search.toString()}`,
  )
  return normalizeTaskListResponse(payload)
}

/**
 * 改 due_at。传入 null 表示清空截止时间。
 * 输入必须是带偏移的 ISO-8601（由调用方的 Asia/Shanghai 输入转换得到）。
 */
export async function updateTaskDueAt(
  taskId: string,
  dueAt: string | null,
): Promise<TaskRecord> {
  return apiClient.patch<TaskRecord>(
    `${WORKBENCH_TASKS_API}/${encodeURIComponent(taskId)}/schedule`,
    { due_at: dueAt },
  )
}
