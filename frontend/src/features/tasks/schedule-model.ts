/**
 * P0-6 任务排期模型与格式化工具。
 *
 * 契约口径：
 * - due_at 对外是 ISO-8601 带偏移（UTC 存、展示 Asia/Shanghai），可空。
 * - planned_date 是服务端按 Asia/Shanghai 派生的只读日期，前端不写入。
 * - 逾期 = due_at < now 且任务未进入终态。
 * - 前端提交改期时只提交 due_at，显式换算成 +08:00 偏移，避免按浏览器时区猜测。
 */
import type { TaskRecord } from './task-model'

export const TASK_TERMINAL_STATUSES = new Set([
  'succeeded',
  'failed',
  'cancelled',
  'canceled',
  'timed_out',
])

const SHANGHAI_OFFSET_MS = 8 * 60 * 60 * 1000

export function isTaskTerminal(status: string | null | undefined): boolean {
  return TASK_TERMINAL_STATUSES.has(String(status ?? '').toLowerCase())
}

export function isTaskOverdue(
  task: Pick<TaskRecord, 'due_at' | 'status' | 'is_overdue'>,
  now: number = Date.now(),
): boolean {
  if (typeof task.is_overdue === 'boolean') return task.is_overdue
  if (!task.due_at) return false
  const due = Date.parse(task.due_at)
  if (!Number.isFinite(due)) return false
  return due < now && !isTaskTerminal(task.status)
}

function pad(value: number): string {
  return String(value).padStart(2, '0')
}

function shanghaiParts(iso: string): {
  year: number
  month: number
  day: number
  hour: number
  minute: number
} | null {
  const date = new Date(iso)
  if (Number.isNaN(date.getTime())) return null
  const shifted = new Date(date.getTime() + SHANGHAI_OFFSET_MS)
  return {
    year: shifted.getUTCFullYear(),
    month: shifted.getUTCMonth() + 1,
    day: shifted.getUTCDate(),
    hour: shifted.getUTCHours(),
    minute: shifted.getUTCMinutes(),
  }
}

/** ISO 时间 → Asia/Shanghai 的 YYYY-MM-DD HH:mm，用于展示。 */
export function formatShanghaiDateTime(iso: string | null | undefined): string {
  if (!iso) return '—'
  const parts = shanghaiParts(iso)
  if (!parts) return '—'
  return `${parts.year}-${pad(parts.month)}-${pad(parts.day)} ${pad(parts.hour)}:${pad(parts.minute)}`
}

/** ISO 时间 → datetime-local 输入值（按 Asia/Shanghai 墙上时间）。 */
export function toShanghaiDateTimeLocal(
  iso: string | null | undefined,
): string {
  if (!iso) return ''
  const parts = shanghaiParts(iso)
  if (!parts) return ''
  return `${parts.year}-${pad(parts.month)}-${pad(parts.day)}T${pad(parts.hour)}:${pad(parts.minute)}`
}

/**
 * datetime-local 输入值（按 Asia/Shanghai 解释）→ 带 +08:00 偏移的 ISO 字符串。
 * 空值返回 null（表示清空 due_at）；非法格式返回 null。
 */
export function fromShanghaiDateTimeLocal(value: string): string | null {
  const trimmed = value.trim()
  if (!trimmed) return null
  const match = trimmed.match(
    /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})(?::(\d{2}))?$/,
  )
  if (!match) return null
  const [, year, month, day, hour, minute, second] = match
  const monthNumber = Number(month)
  const dayNumber = Number(day)
  const hourNumber = Number(hour)
  const minuteNumber = Number(minute)
  if (
    monthNumber < 1 ||
    monthNumber > 12 ||
    dayNumber < 1 ||
    dayNumber > 31 ||
    hourNumber > 23 ||
    minuteNumber > 59
  )
    return null
  return `${year}-${month}-${day}T${hour}:${minute}:${second ?? '00'}+08:00`
}

/** 只读计划日期：优先服务端 planned_date；退回 due_at 的上海日期；否则未排期。 */
export function plannedDateLabel(task: TaskRecord): string {
  if (task.planned_date && String(task.planned_date).trim())
    return String(task.planned_date).trim()
  if (task.due_at) {
    const parts = shanghaiParts(task.due_at)
    if (parts) return `${parts.year}-${pad(parts.month)}-${pad(parts.day)}`
  }
  return '未排期'
}

export interface TaskListResponse {
  items: TaskRecord[]
  matched_by: string | null
  unscheduled_count: number
}

/** 兼容数组 / {items} / {data:{items}} 三种列表包裹。 */
export function normalizeTaskListResponse(raw: unknown): TaskListResponse {
  let payload: unknown = raw
  if (payload && typeof payload === 'object' && !Array.isArray(payload)) {
    const record = payload as Record<string, unknown>
    if (record.data && typeof record.data === 'object') payload = record.data
  }
  const record =
    payload && typeof payload === 'object' && !Array.isArray(payload)
      ? (payload as Record<string, unknown>)
      : null
  const items = Array.isArray(payload)
    ? payload
    : Array.isArray(record?.items)
      ? record.items
      : []
  const matchedBy =
    typeof record?.matched_by === 'string' ? record.matched_by : null
  const unscheduledRaw = Number(record?.unscheduled_count)
  return {
    items: items.filter(
      (item): item is TaskRecord =>
        Boolean(item) && typeof item === 'object' && !Array.isArray(item),
    ),
    matched_by: matchedBy,
    unscheduled_count: Number.isFinite(unscheduledRaw)
      ? Math.max(0, Math.trunc(unscheduledRaw))
      : 0,
  }
}
