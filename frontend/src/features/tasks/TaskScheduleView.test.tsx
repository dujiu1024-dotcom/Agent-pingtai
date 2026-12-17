// @vitest-environment jsdom
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const getMock = vi.hoisted(() => vi.fn())
const patchMock = vi.hoisted(() => vi.fn())

vi.mock('@/lib/api/api-client', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/api/api-client')>()
  return { ...actual, apiClient: { get: getMock, patch: patchMock } }
})

import { TaskScheduleView } from './TaskScheduleView'

const todayTask = {
  task_id: 't-today',
  run_id: 'r-today',
  agent_id: 'finance',
  status: 'running',
  input: { title: '整理本周账单' },
  due_at: '2026-12-17T18:00:00+08:00',
  planned_date: '2026-12-17',
  matched_by: 'due',
}

const overdueTask = {
  task_id: 't-overdue',
  run_id: 'r-overdue',
  agent_id: 'finance',
  status: 'running',
  input: { title: '补开发票' },
  due_at: '2026-12-16T10:00:00+08:00',
  planned_date: '2026-12-16',
}

function renderView() {
  const client = new QueryClient({
    defaultOptions: {
      queries: { retry: false },
      mutations: { retry: false },
    },
  })
  return {
    client,
    ...render(
      <QueryClientProvider client={client}>
        <MemoryRouter>
          <TaskScheduleView />
        </MemoryRouter>
      </QueryClientProvider>,
    ),
  }
}

describe('P0-6 TaskScheduleView', () => {
  let client: QueryClient | undefined

  beforeEach(() => {
    getMock.mockReset()
    patchMock.mockReset()
    getMock.mockImplementation((path: string) => {
      const due = new URL(path, 'http://localhost').searchParams.get('due')
      if (due === 'today') {
        return Promise.resolve({
          items: [todayTask],
          matched_by: 'today',
          unscheduled_count: 3,
        })
      }
      if (due === 'overdue') {
        return Promise.resolve({
          items: [overdueTask],
          matched_by: 'overdue',
          unscheduled_count: 3,
        })
      }
      return Promise.reject(new Error(`unexpected path: ${path}`))
    })
    patchMock.mockImplementation((_path: string, body: unknown) =>
      Promise.resolve({ ...todayTask, ...(body as object) }),
    )
  })

  afterEach(() => {
    cleanup()
    client?.clear()
    client = undefined
  })

  it('shows today, overdue and unscheduled buckets from the due filters', async () => {
    const rendered = renderView()
    client = rendered.client

    expect(await screen.findByText('整理本周账单')).toBeTruthy()
    expect(await screen.findByText('补开发票')).toBeTruthy()
    expect(screen.getByRole('heading', { name: '今天该做什么' })).toBeTruthy()
    expect(screen.getByRole('heading', { name: '逾期' })).toBeTruthy()
    expect(screen.getByRole('heading', { name: '未排期' })).toBeTruthy()
    expect(screen.getByText(/未排期任务共 3 条/)).toBeTruthy()
    expect(screen.getByText(/计划日期 2026-12-17/)).toBeTruthy()
    expect(getMock.mock.calls.map(([path]) => String(path))).toEqual(
      expect.arrayContaining([
        expect.stringContaining('due=today&limit=200'),
        expect.stringContaining('due=overdue&limit=200'),
      ]),
    )
  })

  it('edits due_at only, sends +08:00, and warns that rescheduling is audited', async () => {
    const rendered = renderView()
    client = rendered.client

    const input = await screen.findByLabelText('修改任务 t-today 的截止时间')
    fireEvent.change(input, { target: { value: '2026-12-18T09:00' } })
    const row = input.closest('li')
    expect(row).toBeTruthy()
    fireEvent.click(
      within(row as HTMLElement).getByRole('button', { name: '保存改期' }),
    )

    await waitFor(() =>
      expect(patchMock).toHaveBeenCalledWith(
        '/platform/v1/workbench/tasks/t-today/schedule',
        { due_at: '2026-12-18T09:00:00+08:00' },
      ),
    )
    expect(await screen.findByText(/改期会写入审计留痕，不可撤销/)).toBeTruthy()
    const body = patchMock.mock.calls[0][1] as Record<string, unknown>
    expect(body).toEqual({ due_at: '2026-12-18T09:00:00+08:00' })
    expect(body).not.toHaveProperty('planned_date')
    expect(body).not.toHaveProperty('scheduled_at')
  })
})
