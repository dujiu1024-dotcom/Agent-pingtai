import { Link } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import { ArrowRight, AlarmClock, CalendarClock, Inbox } from 'lucide-react'

import { LoadingState } from '@/components/States'
import { resolveAgentId, resolveTaskTitle } from '@/features/tasks/task-model'
import { listTasksByDue } from '@/features/tasks/task-schedule-api'
import {
  formatShanghaiDateTime,
  isTaskOverdue,
  plannedDateLabel,
} from '@/features/tasks/schedule-model'

const SCHEDULE_LIMIT = 50

export function ScheduleOverview() {
  const todayQuery = useQuery({
    queryKey: ['home-workspace', 'schedule', 'today', SCHEDULE_LIMIT],
    queryFn: () => listTasksByDue('today', SCHEDULE_LIMIT),
    refetchInterval: 30_000,
    retry: false,
  })
  const overdueQuery = useQuery({
    queryKey: ['home-workspace', 'schedule', 'overdue', SCHEDULE_LIMIT],
    queryFn: () => listTasksByDue('overdue', SCHEDULE_LIMIT),
    refetchInterval: 30_000,
    retry: false,
  })

  const today = todayQuery.data?.items ?? []
  const overdue = overdueQuery.data?.items ?? []
  const unscheduled =
    todayQuery.data?.unscheduled_count ??
    overdueQuery.data?.unscheduled_count ??
    0
  const loading = todayQuery.isPending || overdueQuery.isPending
  const failed = todayQuery.isError && overdueQuery.isError

  return (
    <section
      className="home-r3-panel home-r3-schedule-panel"
      aria-labelledby="home-r3-schedule-title"
    >
      <header className="home-r3-panel-heading">
        <div>
          <span className="home-r3-eyebrow">SCHEDULE</span>
          <h2 id="home-r3-schedule-title">日程</h2>
        </div>
        <Link className="home-r3-more" to="/workspace/tasks?view=schedule">
          打开日程 <ArrowRight size={14} />
        </Link>
      </header>

      {loading ? (
        <LoadingState label="正在读取今天的任务排期" />
      ) : failed ? (
        <p className="home-r3-schedule-note" role="status">
          日程暂不可用；任务接口恢复后会显示今天、逾期与未排期数量。
        </p>
      ) : (
        <>
          <div className="home-r3-schedule-metrics">
            <Link to="/workspace/tasks?view=schedule">
              <span className="home-r3-schedule-icon">
                <CalendarClock size={15} aria-hidden="true" />
              </span>
              <strong>{today.length}</strong>
              <small>今天该做</small>
            </Link>
            <Link to="/workspace/tasks?view=schedule">
              <span className="home-r3-schedule-icon is-danger">
                <AlarmClock size={15} aria-hidden="true" />
              </span>
              <strong className={overdue.length ? 'is-danger' : ''}>
                {overdue.length}
              </strong>
              <small>逾期</small>
            </Link>
            <Link to="/workspace/tasks?view=schedule">
              <span className="home-r3-schedule-icon is-muted">
                <Inbox size={15} aria-hidden="true" />
              </span>
              <strong>{unscheduled}</strong>
              <small>未排期</small>
            </Link>
          </div>

          {today.length === 0 ? (
            <p className="home-r3-schedule-note">
              今天没有排期任务。
              {unscheduled > 0
                ? `另有 ${unscheduled} 条任务未排期，可在任务详情补截止时间。`
                : ''}
            </p>
          ) : (
            <ul className="home-r3-schedule-list">
              {today.slice(0, 4).map((task) => (
                <li key={task.task_id}>
                  <Link
                    to={`/operations/tasks/${encodeURIComponent(task.task_id)}`}
                  >
                    <span className="home-r3-schedule-time">
                      {plannedDateLabel(task)}
                    </span>
                    <span className="home-r3-schedule-copy">
                      <strong>{resolveTaskTitle(task)}</strong>
                      <small>
                        {resolveAgentId(task) ?? '未分配 Agent'} · 截止{' '}
                        {formatShanghaiDateTime(task.due_at)}
                        {isTaskOverdue(task) && (
                          <b className="home-r3-schedule-overdue">逾期</b>
                        )}
                      </small>
                    </span>
                  </Link>
                </li>
              ))}
            </ul>
          )}
        </>
      )}

      <footer className="home-r3-panel-foot">
        数据源：任务接口 due=today / due=overdue，未排期按 due_at IS NULL 统计
      </footer>
    </section>
  )
}
