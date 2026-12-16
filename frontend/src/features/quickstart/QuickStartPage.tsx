import { useMemo, useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Link } from 'react-router-dom'
import { CheckCircle2, Play } from 'lucide-react'

import { ApiError, apiClient } from '@/lib/api'
import { LoadingState } from '@/components/States'
import {
  AGENTS_API,
  CAPABILITIES_API,
  TASKS_API,
  cacheTask,
  fetchMonthCost,
  filterTodayTasks,
  formatUsd,
  mergeRecentTasks,
  monthCostKey,
  quickstartKeys,
  readCachedTasks,
  taskTitle,
} from './landing'
import type { TaskRecord, UsageSummary } from './landing'
import './quickstart.css'

type AgentItem = {
  item_id: string
  kind: string
  version: number
  status: string
  definition: Record<string, unknown>
}

type SubmitResult = {
  task_id?: string
  run_id?: string
  status?: string
}

const statusLabels: Record<string, string> = {
  queued: '排队中',
  running: '执行中',
  paused: '已暂停',
  cancelling: '取消中',
  succeeded: '已完成',
  completed: '已完成',
  failed: '失败',
  cancelled: '已取消',
  timed_out: '超时',
  interrupted: '已中断',
}

function agentName(item: AgentItem): string {
  const name = item.definition?.name ?? item.definition?.title
  return typeof name === 'string' && name.trim() ? name : item.item_id
}

function agentSummary(item: AgentItem): string {
  const description = item.definition?.description ?? item.definition?.summary
  return typeof description === 'string' ? description : ''
}

function errorText(error: unknown): string {
  if (error instanceof ApiError) {
    return error.requestId
      ? `${error.message}（request_id: ${error.requestId}）`
      : error.message
  }
  return error instanceof Error ? error.message : '请求失败'
}

export function QuickStartPage() {
  const queryClient = useQueryClient()
  const [agentId, setAgentId] = useState('')
  const [message, setMessage] = useState('')
  const [submitting, setSubmitting] = useState(false)
  const [submitError, setSubmitError] = useState<string | null>(null)
  const [result, setResult] = useState<TaskRecord | null>(null)
  const [cachedTasks, setCachedTasks] = useState<TaskRecord[]>(() =>
    readCachedTasks(),
  )
  const [submittedAt] = useState(() => new Date())
  const monthKey = monthCostKey(submittedAt)

  const capabilitiesQuery = useQuery({
    queryKey: quickstartKeys.capabilities,
    queryFn: () =>
      apiClient.get<{ features?: Record<string, boolean> }>(CAPABILITIES_API),
    staleTime: 60_000,
    retry: false,
  })
  const agentsQuery = useQuery({
    queryKey: quickstartKeys.agents,
    queryFn: () => apiClient.get<{ items?: AgentItem[] }>(AGENTS_API),
    retry: false,
  })
  const recentQuery = useQuery({
    queryKey: quickstartKeys.recent,
    queryFn: () => apiClient.get<{ items?: TaskRecord[] }>(TASKS_API),
    refetchInterval: 10_000,
    retry: false,
  })
  const monthCostQuery = useQuery<UsageSummary>({
    queryKey: quickstartKeys.monthCost(monthKey),
    queryFn: () => fetchMonthCost(submittedAt),
    staleTime: 60_000,
    retry: false,
  })

  const agents = agentsQuery.data?.items ?? []
  const features = capabilitiesQuery.data?.features ?? {}
  // 只有服务端明确声明 task_execution=false 时才阻止提交；能力接口不可用时
  // 允许用户尝试，由任务接口返回真实错误，避免把「接口没上线」误判为「功能关闭」。
  const taskExecutionBlocked =
    capabilitiesQuery.isSuccess && features.task_execution === false
  const selected = agents.find((item) => item.item_id === agentId)
  const canSubmit =
    Boolean(agentId) &&
    message.trim().length > 0 &&
    !submitting &&
    !taskExecutionBlocked

  const mergedTasks = useMemo(
    () => mergeRecentTasks(recentQuery.data?.items ?? [], cachedTasks, 50),
    [recentQuery.data, cachedTasks],
  )
  const recentTasks = mergedTasks.slice(0, 8)
  const todayTasks = filterTodayTasks(mergedTasks).slice(0, 4)
  const monthCost = monthCostQuery.data

  async function submit() {
    if (!canSubmit) return
    const text = message.trim()
    setSubmitting(true)
    setSubmitError(null)
    setResult(null)
    try {
      const response = await apiClient.post<SubmitResult>(TASKS_API, {
        agent_id: agentId,
        input: { message: text },
        priority: 100,
      })
      const task: TaskRecord = {
        task_id: response.task_id ?? '',
        run_id: response.run_id,
        agent_id: agentId,
        status: response.status,
        created_at: new Date().toISOString(),
        input: { message: text },
      }
      if (task.task_id) setCachedTasks(cacheTask(task))
      setResult(task)
      setMessage('')
      await queryClient.invalidateQueries({ queryKey: quickstartKeys.recent })
    } catch (error) {
      setSubmitError(errorText(error))
    } finally {
      setSubmitting(false)
    }
  }

  return (
    <section className="page-content quickstart quickstart--landing">
      <header className="qs-hero">
        <div className="qs-hero-copy">
          <p className="eyebrow">指令中心</p>
          <h1>今天要做什么？</h1>
          <p>选一个 Agent，一句话说清楚；平台自己排期、派活、记账、回报。</p>
        </div>

        <form
          className="qs-composer"
          aria-label="下达任务"
          onSubmit={(event) => {
            event.preventDefault()
            void submit()
          }}
        >
          <select
            className="qs-select qs-composer-agent"
            aria-label="选择 Agent"
            value={agentId}
            onChange={(event) => setAgentId(event.target.value)}
          >
            <option value="">
              {agentsQuery.isPending ? '正在读取 Agent…' : '选择 Agent…'}
            </option>
            {agents.map((item) => (
              <option key={item.item_id} value={item.item_id}>
                {agentName(item)}（v{item.version}）
              </option>
            ))}
          </select>
          <input
            className="qs-composer-input"
            aria-label="一句话任务"
            placeholder="例如：把上周的对账单核一遍，标出差异并给出处理建议"
            value={message}
            onChange={(event) => setMessage(event.target.value)}
          />
          <button className="qs-submit" type="submit" disabled={!canSubmit}>
            <Play size={16} strokeWidth={2.2} aria-hidden="true" />
            {submitting ? '下达中…' : '下达'}
          </button>
        </form>

        {agentsQuery.isPending && (
          <p className="qs-agent-desc">正在读取 Agent 列表…</p>
        )}
        {agentsQuery.isError && (
          <div className="qs-note">
            Agent 列表读取失败：{errorText(agentsQuery.error)}
            <Link className="text-link" to="/admin/agents">
              查看 Agent 定义
            </Link>
          </div>
        )}
        {agentsQuery.isSuccess && agents.length === 0 && (
          <div className="qs-note">
            注册表中还没有可用的 Agent。
            <Link className="text-link" to="/admin/agents">
              先去定义 Agent
            </Link>
          </div>
        )}
        {selected && (
          <p className="qs-agent-desc">
            {agentSummary(selected) || '该 Agent 未填写说明。'}
          </p>
        )}
        {taskExecutionBlocked && (
          <div className="qs-banner qs-banner--warn" role="status">
            当前实例尚未启用任务执行能力，暂时无法提交任务。
          </div>
        )}
        {submitError && (
          <div className="qs-note qs-note--error" role="alert">
            提交失败：{submitError}
          </div>
        )}
      </header>

      <div className="qs-pulse">
        <section className="qs-pulse-card" aria-label="今天的事">
          <header className="qs-pulse-head">
            <div>
              <h2>今天的事</h2>
              <small>{todayTasks.length} 条今天下达的任务</small>
            </div>
            <Link className="text-link" to="/workspace/tasks">
              我的事 →
            </Link>
          </header>
          {recentQuery.isError && (
            <div className="qs-note">
              任务列表暂不可用：{errorText(recentQuery.error)}
              {cachedTasks.length > 0 ? '（以下为本地快照）' : ''}
            </div>
          )}
          {todayTasks.length === 0 ? (
            recentQuery.isError ? null : (
              <p className="qs-empty">
                今天还没有安排，写下第一句就会出现在这里。
              </p>
            )
          ) : (
            <ul className="qs-task-list">
              {todayTasks.map((task) => (
                <TaskRow key={task.task_id} task={task} />
              ))}
            </ul>
          )}
        </section>

        <section className="qs-pulse-card" aria-label="本月成本">
          <header className="qs-pulse-head">
            <div>
              <h2>本月成本</h2>
              <small>模型用量账本 · USD</small>
            </div>
            <Link className="text-link" to="/workspace/quality-cost">
              成本 →
            </Link>
          </header>
          {monthCostQuery.isPending ? (
            <LoadingState label="正在读取本月成本" />
          ) : monthCostQuery.isError ? (
            <p className="qs-empty">
              成本接口未就绪：{errorText(monthCostQuery.error)}
            </p>
          ) : (
            <>
              <strong className="qs-cost-value">
                {formatUsd(monthCost?.estimated_cost_usd)}
              </strong>
              <p className="qs-empty">
                {monthCost?.events ?? 0} 次调用 ·{' '}
                {(monthCost?.total_tokens ?? 0).toLocaleString('zh-CN')} tokens
              </p>
            </>
          )}
        </section>
      </div>

      {result && (
        <section className="qs-result qs-task-card" aria-label="刚下达的任务">
          <CheckCircle2 size={18} strokeWidth={2} aria-hidden="true" />
          <div>
            <strong>{taskTitle(result)}</strong>
            <small>
              任务 {result.task_id || '—'} · 状态{' '}
              {statusLabels[result.status ?? ''] ?? result.status ?? '未知'}
              {result.agent_id ? ` · ${result.agent_id}` : ''}
            </small>
          </div>
          {result.task_id && (
            <Link
              className="text-link"
              to={`/operations/tasks/${encodeURIComponent(result.task_id)}`}
            >
              查看任务
            </Link>
          )}
        </section>
      )}

      <section className="qs-recent">
        <header className="qs-recent-head">
          <h2>最近任务</h2>
          <Link className="text-link" to="/workspace/tasks">
            全部任务 →
          </Link>
        </header>
        {recentQuery.isError && (
          <div className="qs-note">
            任务列表暂不可用：{errorText(recentQuery.error)}
            {cachedTasks.length > 0 ? '（以下为本地快照）' : ''}
          </div>
        )}
        {recentTasks.length > 0 && (
          <ul className="qs-task-list">
            {recentTasks.map((task) => (
              <TaskRow key={task.task_id} task={task} />
            ))}
          </ul>
        )}
        {recentTasks.length === 0 && !recentQuery.isError && (
          <div className="qs-note">
            还没有任务记录，提交第一条后会出现在这里。
          </div>
        )}
        <p className="qs-agent-desc">
          列表来自服务端任务记录；刚下达的任务同时保留本地快照，刷新后仍可见。
        </p>
      </section>
    </section>
  )
}

function TaskRow({ task }: { task: TaskRecord }) {
  const status = task.status ?? 'unknown'
  return (
    <li>
      <span className={`qs-dot qs-dot--${status}`} aria-hidden="true" />
      <Link
        className="qs-task-title"
        to={`/operations/tasks/${encodeURIComponent(task.task_id)}`}
      >
        {taskTitle(task).slice(0, 46)}
      </Link>
      <small>{task.agent_id ?? '—'}</small>
      <span className={`qs-status qs-status--${status}`}>
        {statusLabels[status] ?? status}
      </span>
    </li>
  )
}
