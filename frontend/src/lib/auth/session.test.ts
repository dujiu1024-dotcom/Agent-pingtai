import { afterEach, describe, expect, it, vi } from 'vitest'

import type { SessionInfo } from './session'

const jsonResponse = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })

/** `authClient` binds `fetch` at module load, so stub before importing it. */
async function loadSessionModule() {
  vi.resetModules()
  return import('./session')
}

afterEach(() => {
  vi.unstubAllGlobals()
  vi.resetModules()
})

describe('fetchSession', () => {
  it('returns the flat /auth/me payload published by the identity API', async () => {
    const payload: SessionInfo = {
      tenant_id: 'tenant-1',
      principal_type: 'user',
      user_id: 'user-1',
      email: 'user@example.test',
      display_name: 'User One',
    }
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse(payload)))
    const { fetchSession } = await loadSessionModule()

    await expect(fetchSession()).resolves.toEqual(payload)
  })

  it('keeps service-account sessions without a user profile', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue(
        jsonResponse({
          tenant_id: 'tenant-1',
          principal_type: 'service_account',
          service_account_id: 'sa-1',
          agent_id: 'agent-1',
        }),
      ),
    )
    const { fetchSession } = await loadSessionModule()

    const session = await fetchSession()
    expect(session).toMatchObject({
      principal_type: 'service_account',
      service_account_id: 'sa-1',
      agent_id: 'agent-1',
    })
    expect(session?.user_id).toBeUndefined()
  })

  it('treats a 401 as an anonymous session', async () => {
    vi.stubGlobal(
      'fetch',
      vi
        .fn()
        .mockResolvedValue(
          jsonResponse({ detail: 'authentication required' }, 401),
        ),
    )
    const { fetchSession } = await loadSessionModule()

    await expect(fetchSession()).resolves.toBeNull()
  })

  it('propagates other failures with the server error code and message', async () => {
    vi.stubGlobal(
      'fetch',
      vi
        .fn()
        .mockResolvedValue(
          jsonResponse(
            { error: { code: 'FORBIDDEN', message: '租户会话已失效' } },
            403,
          ),
        ),
    )
    const { fetchSession } = await loadSessionModule()

    await expect(fetchSession()).rejects.toMatchObject({
      status: 403,
      code: 'FORBIDDEN',
      message: '租户会话已失效',
    })
  })
})
