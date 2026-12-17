// @vitest-environment jsdom
import { cleanup, render, screen } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const getMock = vi.hoisted(() => vi.fn())

vi.mock('@/lib/api/api-client', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/api/api-client')>()
  return { ...actual, apiClient: { get: getMock } }
})

import { ScheduleOverview } from './ScheduleOverview'

function renderOverview() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  })
  return {
    client,
    ...render(
      <QueryClientProvider client={client}>
        <MemoryRouter>
          <ScheduleOverview />
        </MemoryRouter>
      </QueryClientProvider>,
    ),
  }
}

describe('P0-6 home schedule entry', () => {
  let client: QueryClient | undefined

  beforeEach(() => {
    getMock.mockReset()
  })

  afterEach(() => {
    cleanup()
    client?.clear()
    client = undefined
  })

  it('shows today, overdue and unscheduled counts from due filters', async () => {
    getMock.mockImplementation((path: string) => {
      const due = new URL(path, 'http://localhost').searchParams.get('due')
      if (due === 'today') {
        return Promise.resolve({
          items: [
            {
              task_id: 't-1',
              status: 'running',
              agent_id: 'finance',
              input: { title: '整理账单' },
              due_at: '2026-12-17T18:00:00+08:00',
              planned_date: '2026-12-17',
            },
          ],
          unscheduled_count: 2,
        })
      }
      if (due === 'overdue') {
        return Promise.resolve({
          items: [
            {
              task_id: 't-2',
              status: 'running',
              input: { title: '补发票' },
              due_at: '2026-12-16T10:00:00+08:00',
            },
          ],
          unscheduled_count: 2,
        })
      }
      return Promise.reject(new Error(`unexpected path: ${path}`))
    })
    const rendered = renderOverview()
    client = rendered.client

    expect(screen.getByRole('heading', { name: '日程' })).toBeTruthy()
    expect(await screen.findByText('整理账单')).toBeTruthy()
    expect(screen.getByText('今天该做')).toBeTruthy()
    expect(
      document.querySelector('.home-r3-schedule-overdue')?.textContent,
    ).toBe('逾期')
    expect(screen.getByText('未排期')).toBeTruthy()
    expect(
      screen.getByRole('link', { name: /打开日程/ }).getAttribute('href'),
    ).toBe('/workspace/tasks?view=schedule')
    expect(getMock.mock.calls.map(([path]) => String(path))).toEqual(
      expect.arrayContaining([
        expect.stringContaining('due=today'),
        expect.stringContaining('due=overdue'),
      ]),
    )
  })

  it('degrades to a readable note when both schedule queries fail', async () => {
    getMock.mockRejectedValue(new Error('offline'))
    const rendered = renderOverview()
    client = rendered.client

    expect(await screen.findByText(/日程暂不可用/)).toBeTruthy()
  })
})
