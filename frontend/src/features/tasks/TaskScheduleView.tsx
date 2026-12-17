import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { AlarmClock, CalendarClock, Inbox } from 'lucide-react'

import { ErrorState, LoadingState } from '@/components/States'
import { ApiError } from '@/lib/api/api-client'
import { resolveAgentId, resolveTaskTitle } from './task-model'
import type { TaskRecord } from './task-model'
import {
  listTasksByDue,
  scheduleKeys,
  updateTaskDueAt,
} from './task-schedule-api'
import {
  formatShanghaiDateTime,
  fromShanghaiDateTimeLocal,
  isTaskOverdue,
  plannedDateLabel,
  toShanghaiDateTimeLocal,
} from './schedule-model'

const SCHEDULE_LIMIT = 200

function scheduleErrorMessage(error: unknown): string {
  if (error instanceof ApiError) {
    switch (error.status) {
      case 0:
      case 502:
      case 503:
        return `任务排期接口尚未就绪（${error.status || '网络'}）。`
      case 401:
        return '登录状态已失效（401），请重新登录。'
      case 403:
        return '当前账号没有修改该任务排期的权限（403）。'
      case 404:
        return '任务不存在或对当前身份不可见（404）。'
      case 409:
        return '任务已进入终态，不能再改期（409）。'
      case 422:
        return `改期请求不符合契约（422）：${error.message}`
      default:
        return error.message || '任务排期操作失败。'
    }
  }
  return error instanceof Error ? error.message : '任务排期操作失败。'
}

export function TaskDueEditor({
  task,
  compact = false,
}: {
  task: TaskRecord
  compact?: boolean
}) {
  const queryClient = useQueryClient()
  const [draft, setDraft] = useState(() => toShanghaiDateTimeLocal(task.due_at))
  const [message, setMessage] = useState('')
  const [error, setError] = useState('')

  useEffect(() => {
    setDraft(toShanghaiDateTimeLocal(task.due_at))
  }, [task.task_id, task.due_at])

  const mutation = useMutation({
    mutationFn: (value: string | null) => updateTaskDueAt(task.task_id, value),
    onMutate: () => {
      setMessage('')
      setError('')
    },
    onSuccess: async () => {
      setMessage('已更新截止时间；本次改期会写入审计留痕，不可撤销。')
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['tasks'] }),
        queryClient.invalidateQueries({ queryKey: ['home-workspace'] }),
        queryClient.invalidateQueries({ queryKey: ['task', task.task_id] }),
      ])
    },
    onError: (reason) => setError(scheduleErrorMessage(reason)),
  })

  function submit() {
    if (draft.trim()) {
      const iso = fromShanghaiDateTimeLocal(draft)
      if (!iso) {
        setError('请填写合法的日期时间（Asia/Shanghai）。')
        return
      }
      mutation.mutate(iso)
      return
    }
    mutation.mutate(null)
  }

  return (
    <div className={compact ? 'task-due-editor is-compact' : 'task-due-editor'}>
      <label className="task-due-field">
        <span>截止时间（due_at，Asia/Shanghai）</span>
        <input
          type="datetime-local"
          value={draft}
          aria-label={`修改任务 ${task.task_id} 的截止时间`}
          onChange={(event) => {
            setDraft(event.target.value)
            setMessage('')
            setError('')
          }}
        />
      </label>
      <div className="task-due-actions">
        <button
          className="button-secondary"
          type="button"
          disabled={mutation.isPending}
          onClick={submit}
        >
          {mutation.isPending ? '保存中…' : '保存改期'}
        </button>
        <button
          className="text-link"
          type="button"
          disabled={mutation.isPending || !draft}
          onClick={() => {
            setDraft('')
            setMessage('')
            setError('')
          }}
        >
          清空
        </button>
      </div>
      <p className="task-due-hint">
        改期会写入 <code>task.schedule.update</code> 审计（含 before / after
        与操作人），留痕不可撤销；planned_date 由服务端按 Asia/Shanghai 派生。
      </p>
      {message && (
        <div className="task-due-ok" role="status">
          {message}
        </div>
      )}
      {error && (
        <div className="task-due-error" role="alert">
          {error}
        </div>
      )}
    </div>
  )
}

function ScheduleRow({ task }: { task: TaskRecord }) {
  const overdue = isTaskOverdue(task)
  const agent = resolveAgentId(task) ?? '未分配 Agent'
  return (
    <li
      className={overdue ? 'task-schedule-row is-overdue' : 'task-schedule-row'}
    >
      <div className="task-schedule-main">
        <Link to={`/operations/tasks/${encodeURIComponent(task.task_id)}`}>
          {resolveTaskTitle(task)}
        </Link>
        <small>
          {task.task_id} · {agent} · {task.status}
          {overdue && <b className="task-schedule-overdue">逾期</b>}
        </small>
        <small>
          计划日期 {plannedDateLabel(task)} · 截止{' '}
          {formatShanghaiDateTime(task.due_at)}
          {task.matched_by ? ` · 匹配 ${task.matched_by}` : ''}
        </small>
      </div>
      <TaskDueEditor task={task} compact />
    </li>
  )
}

function ScheduleSection({
  title,
  description,
  tasks,
  emptyText,
}: {
  title: string
  description: string
  tasks: TaskRecord[]
  emptyText: string
}) {
  return (
    <section className="task-schedule-section">
      <header>
        <div>
          <h2>{title}</h2>
          <p>{description}</p>
        </div>
        <span>{tasks.length} 条</span>
      </header>
      {tasks.length === 0 ? (
        <p className="task-schedule-empty">{emptyText}</p>
      ) : (
        <ul className="task-schedule-list">
          {tasks.map((task) => (
            <ScheduleRow key={task.task_id} task={task} />
          ))}
        </ul>
      )}
    </section>
  )
}

export function TaskScheduleView() {
  const todayQuery = useQuery({
    queryKey: scheduleKeys.due('today', SCHEDULE_LIMIT),
    queryFn: () => listTasksByDue('today', SCHEDULE_LIMIT),
    refetchInterval: 15_000,
    retry: false,
  })
  const overdueQuery = useQuery({
    queryKey: scheduleKeys.due('overdue', SCHEDULE_LIMIT),
    queryFn: () => listTasksByDue('overdue', SCHEDULE_LIMIT),
    refetchInterval: 15_000,
    retry: false,
  })

  if (todayQuery.isPending || overdueQuery.isPending) {
    return <LoadingState label="正在读取今天的任务排期" />
  }
  if (todayQuery.isError && overdueQuery.isError) {
    return (
      <ErrorState
        title="日程读取失败"
        description={scheduleErrorMessage(todayQuery.error)}
        onRetry={() => {
          void todayQuery.refetch()
          void overdueQuery.refetch()
        }}
      />
    )
  }

  const today = todayQuery.data?.items ?? []
  const overdue = overdueQuery.data?.items ?? []
  const unscheduled =
    todayQuery.data?.unscheduled_count ??
    overdueQuery.data?.unscheduled_count ??
    0
  const partialError = todayQuery.error ?? overdueQuery.error

  return (
    <div className="task-schedule">
      <section className="task-schedule-metrics" aria-label="日程概览">
        <div>
          <span className="task-schedule-icon">
            <CalendarClock size={16} aria-hidden="true" />
          </span>
          <strong>{today.length}</strong>
          <small>今天该做</small>
        </div>
        <div className="is-danger">
          <span className="task-schedule-icon">
            <AlarmClock size={16} aria-hidden="true" />
          </span>
          <strong>{overdue.length}</strong>
          <small>逾期</small>
        </div>
        <div>
          <span className="task-schedule-icon">
            <Inbox size={16} aria-hidden="true" />
          </span>
          <strong>{unscheduled}</strong>
          <small>未排期（due_at 为空）</small>
        </div>
      </section>

      {partialError && (
        <div className="task-schedule-warn" role="status">
          部分日程数据暂不可用：{scheduleErrorMessage(partialError)}
        </div>
      )}

      <ScheduleSection
        title="今天该做什么"
        description="按 Asia/Shanghai 本地日匹配 scheduled_at 或 due_at，未终态任务。"
        tasks={today}
        emptyText="今天没有排期任务。"
      />
      <ScheduleSection
        title="逾期"
        description="due_at 已早于当前时间且任务未进入终态；只标记，不自动改期。"
        tasks={overdue}
        emptyText="没有逾期任务。"
      />
      <section className="task-schedule-section">
        <header>
          <div>
            <h2>未排期</h2>
            <p>due_at 为空的任务不进入今天/逾期列表，只统计数量。</p>
          </div>
          <span>{unscheduled} 条</span>
        </header>
        <p className="task-schedule-empty">
          未排期任务共 {unscheduled} 条；可在任务详情或上方任务卡为它们补
          due_at。
        </p>
      </section>
    </div>
  )
}
