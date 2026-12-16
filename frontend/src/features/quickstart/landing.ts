/**
 * B2-01 指令中心的数据层：最近任务本地副本、今天的事、本月成本。
 *
 * 「刷新后仍在」有两层保障：
 * 1. 服务端 GET /platform/v1/workbench/tasks 是任务记录的权威来源；
 * 2. 本页提交成功的任务同时写入 localStorage 快照，在任务列表接口尚未就绪或
 *    短暂不可用时仍能看到自己刚下达的任务，避免刷新后凭空消失。
 */
import { apiClient } from '@/lib/api/api-client'

export interface TaskRecord {
  task_id: string
  run_id?: string
  agent_id?: string
  status?: string
  created_at?: string
  updated_at?: string
  last_error?: string | null
  input?: { message?: string; [key: string]: unknown }
}

export const TASKS_API = '/platform/v1/workbench/tasks'
export const AGENTS_API = '/platform/v1/registry/agent?limit=100'
export const CAPABILITIES_API = '/platform/v1/workbench/capabilities'
export const USAGE_SUMMARY_API = '/platform/v1/quotas/usage/summary'

const CACHE_KEY = 'platform.quickstart.recent-tasks.v1'
const CACHE_LIMIT = 20
export const RECENT_LIMIT = 8

export const quickstartKeys = {
  capabilities: ['quickstart', 'capabilities'] as const,
  agents: ['quickstart', 'agents'] as const,
  recent: ['quickstart', 'recent-tasks'] as const,
  monthCost: (month: string) => ['quickstart', 'month-cost', month] as const,
}

function isTaskRecord(value: unknown): value is TaskRecord {
  if (!value || typeof value !== 'object') return false
  const record = value as Record<string, unknown>
  return typeof record.task_id === 'string' && record.task_id.length > 0
}

export function readCachedTasks(): TaskRecord[] {
  if (typeof window === 'undefined') return []
  try {
    const raw = window.localStorage.getItem(CACHE_KEY)
    if (!raw) return []
    const parsed: unknown = JSON.parse(raw)
    return Array.isArray(parsed) ? parsed.filter(isTaskRecord) : []
  } catch {
    return []
  }
}

export function cacheTask(task: TaskRecord): TaskRecord[] {
  const next = [
    task,
    ...readCachedTasks().filter((item) => item.task_id !== task.task_id),
  ].slice(0, CACHE_LIMIT)
  if (typeof window !== 'undefined') {
    try {
      window.localStorage.setItem(CACHE_KEY, JSON.stringify(next))
    } catch {
      // 隐私模式或配额不足时放弃本地快照，服务端列表仍是权威来源。
    }
  }
  return next
}

export function mergeRecentTasks(
  serverTasks: TaskRecord[],
  cachedTasks: TaskRecord[],
  limit = RECENT_LIMIT,
): TaskRecord[] {
  const merged = new Map<string, TaskRecord>()
  for (const task of cachedTasks) merged.set(task.task_id, task)
  for (const task of serverTasks) merged.set(task.task_id, task)
  return [...merged.values()]
    .sort(
      (a, b) =>
        (Date.parse(b.created_at ?? '') || 0) -
        (Date.parse(a.created_at ?? '') || 0),
    )
    .slice(0, limit)
}

export function taskTitle(task: TaskRecord): string {
  const message = task.input?.message
  const text = typeof message === 'string' ? message.trim() : ''
  return text || task.task_id
}

/** 按本地时区判断是否今天，仅用于「今天的事」分组。 */
export function isToday(
  value: string | undefined,
  now: Date = new Date(),
): boolean {
  if (!value) return false
  const parsed = new Date(value)
  if (Number.isNaN(parsed.getTime())) return false
  return (
    parsed.getFullYear() === now.getFullYear() &&
    parsed.getMonth() === now.getMonth() &&
    parsed.getDate() === now.getDate()
  )
}

export function filterTodayTasks(
  tasks: TaskRecord[],
  now: Date = new Date(),
): TaskRecord[] {
  return tasks.filter((task) => isToday(task.created_at, now))
}

export interface UsageSummary {
  events?: number
  total_tokens?: number
  estimated_cost_usd?: string
  provider_reported_cost_usd?: string
}

export function monthCostKey(now: Date = new Date()): string {
  return `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, '0')}`
}

/** 本月成本区间：自然月 1 号 00:00 至当前时刻，带时区偏移。 */
export function monthCostRange(now: Date = new Date()): {
  start: string
  end: string
} {
  return {
    start: new Date(now.getFullYear(), now.getMonth(), 1).toISOString(),
    end: now.toISOString(),
  }
}

export async function fetchMonthCost(
  now: Date = new Date(),
): Promise<UsageSummary> {
  const { start, end } = monthCostRange(now)
  const search = new URLSearchParams({ start, end })
  return apiClient.get<UsageSummary>(
    `${USAGE_SUMMARY_API}?${search.toString()}`,
  )
}

/** 成本以美元计价（模型用量账本），与财务账本的 CNY 严格分开。 */
export function formatUsd(value: string | number | null | undefined): string {
  if (value === null || value === undefined || value === '') return '—'
  const numeric = Number(value)
  if (!Number.isFinite(numeric)) return '—'
  return new Intl.NumberFormat('zh-CN', {
    style: 'currency',
    currency: 'USD',
    minimumFractionDigits: 2,
  }).format(numeric)
}
