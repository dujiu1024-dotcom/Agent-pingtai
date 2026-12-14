import type {
  ApiClientOptions,
  ApiErrorEnvelope,
  ApiErrorResponse,
  ApiRequestOptions,
  PageEnvelope,
  PaginationParams,
} from './types'

export class ApiError extends Error {
  readonly status: number
  readonly code: string
  readonly requestId?: string
  readonly details?: unknown
  readonly retryable: boolean

  constructor(
    message: string,
    options: {
      status: number
      code: string
      requestId?: string
      details?: unknown
      retryable?: boolean
    },
  ) {
    super(message)
    this.name = 'ApiError'
    this.status = options.status
    this.code = options.code
    this.requestId = options.requestId
    this.details = options.details
    this.retryable = options.retryable ?? false
  }
}

export class ApiConflictError extends ApiError {
  constructor(
    message: string,
    options: ConstructorParameters<typeof ApiError>[1],
  ) {
    super(message, options)
    this.name = 'ApiConflictError'
  }
}

interface CachedResponse {
  etag: string
  body: unknown
}

function isBodyInit(value: unknown): value is BodyInit {
  return (
    typeof value === 'string' ||
    value instanceof Blob ||
    value instanceof FormData ||
    value instanceof URLSearchParams ||
    value instanceof ArrayBuffer ||
    ArrayBuffer.isView(value) ||
    value instanceof ReadableStream
  )
}

function makeIdempotencyKey(): string {
  if (typeof crypto !== 'undefined' && 'randomUUID' in crypto) {
    return crypto.randomUUID()
  }
  const timestamp = Date.now().toString(36)
  const random = Math.random().toString(36).slice(2)
  return `idem-${timestamp}-${random}`
}

function appendQuery(url: URL, params: Record<string, unknown>): void {
  for (const [key, value] of Object.entries(params)) {
    if (value === undefined || value === null || value === '') continue
    if (typeof value === 'object') {
      url.searchParams.set(key, JSON.stringify(value))
    } else {
      url.searchParams.set(key, String(value))
    }
  }
}

export class ApiClient {
  private readonly baseUrl: string
  private readonly timeoutMs: number
  private readonly fetcher: typeof fetch
  private readonly defaultHeaders: HeadersInit
  private readonly credentials: RequestCredentials
  private readonly etagCache = new Map<string, CachedResponse>()

  constructor(options: ApiClientOptions = {}) {
    this.baseUrl = options.baseUrl ?? '/api'
    this.timeoutMs = options.timeoutMs ?? 15_000
    this.fetcher = options.fetcher ?? fetch.bind(globalThis)
    this.defaultHeaders = options.defaultHeaders ?? {}
    this.credentials = options.credentials ?? 'same-origin'
  }

  /** Clear transport validators and their 304 fallback representations. */
  clearEtagCache(): void {
    this.etagCache.clear()
  }

  async request<T>(path: string, options: ApiRequestOptions = {}): Promise<T> {
    const {
      body,
      timeoutMs = this.timeoutMs,
      idempotencyKey,
      ifMatch,
      etag = true,
      responseType = 'json',
      method: inputMethod = 'GET',
      retries = inputMethod.toUpperCase() === 'GET' ? 2 : 0,
      retryDelayMs = 250,
      headers: requestHeaders,
      signal: callerSignal,
      ...rest
    } = options
    const method = inputMethod.toUpperCase()
    const url = new URL(path.replace(/^\//, ''), this.resolveBaseUrl())
    const headers = new Headers(this.defaultHeaders)
    new Headers(requestHeaders).forEach((value, key) => headers.set(key, value))
    if (!headers.has('Accept')) headers.set('Accept', 'application/json')
    const cacheKey = `${method}:${url.toString()}`
    const cached =
      method === 'GET' && etag ? this.etagCache.get(cacheKey) : undefined
    if (cached) headers.set('If-None-Match', cached.etag)

    let requestBody: BodyInit | null | undefined
    if (body === null || body === undefined) {
      requestBody = body
    } else if (isBodyInit(body)) {
      requestBody = body
    } else {
      headers.set('Content-Type', 'application/json')
      requestBody = JSON.stringify(body)
    }

    if (ifMatch) headers.set('If-Match', ifMatch)

    if (
      ['POST', 'PATCH', 'PUT', 'DELETE'].includes(method) &&
      typeof document !== 'undefined' &&
      !headers.has('X-CSRF-Token')
    ) {
      const match = document.cookie
        .split('; ')
        .find((item) => item.startsWith('__Host-platform_csrf='))
      if (match) {
        headers.set('X-CSRF-Token', decodeURIComponent(match.split('=').slice(1).join('=')))
      }
    }

    if (['POST', 'PATCH', 'PUT', 'DELETE'].includes(method)) {
      headers.set('Idempotency-Key', idempotencyKey ?? makeIdempotencyKey())
    } else if (idempotencyKey) {
      headers.set('Idempotency-Key', idempotencyKey)
    }

    const controller = new AbortController()
    const onCallerAbort = () => controller.abort(callerSignal?.reason)
    if (callerSignal?.aborted) onCallerAbort()
    else callerSignal?.addEventListener('abort', onCallerAbort, { once: true })
    const timeout = setTimeout(
      () =>
        controller.abort(new DOMException('Request timed out', 'TimeoutError')),
      timeoutMs,
    )

    try {
      let response: Response | undefined
      for (let attempt = 0; attempt <= Math.max(0, retries); attempt += 1) {
        try {
          response = await this.fetcher(url, {
            ...rest,
            method,
            headers,
            body: requestBody,
            credentials: this.credentials,
            signal: controller.signal,
          })
        } catch (error) {
          const canRetry = attempt < retries && !controller.signal.aborted &&
            (method === 'GET' || method === 'HEAD') && error instanceof TypeError
          if (!canRetry) throw error
          await new Promise<void>((resolve, reject) => {
            const timerId = setTimeout(resolve, retryDelayMs * 2 ** attempt)
            controller.signal.addEventListener('abort', () => {
              clearTimeout(timerId)
              reject(controller.signal.reason)
            }, { once: true })
          })
          continue
        }
        const transientStatus = [429, 500, 502, 503, 504].includes(response.status)
        if (transientStatus && attempt < retries && (method === 'GET' || method === 'HEAD')) {
          await new Promise<void>((resolve, reject) => {
            const timerId = setTimeout(resolve, retryDelayMs * 2 ** attempt)
            controller.signal.addEventListener('abort', () => {
              clearTimeout(timerId)
              reject(controller.signal.reason)
            }, { once: true })
          })
          continue
        }
        break
      }
      if (!response) throw new ApiError('请求未收到服务端响应', { status: 0, code: 'NETWORK_ERROR', retryable: true })

      if (response.status === 304 && cached) return cached.body as T

      const requestId = response.headers.get('x-request-id') ?? undefined
      const responseBody = await this.readBody(response, responseType, !response.ok)
      if (!response.ok) {
        const error = this.toError(response.status, responseBody, requestId)
        if (response.status === 409 || response.status === 412) {
          throw new ApiConflictError(error.message, {
            status: error.status,
            code: error.code,
            requestId: error.requestId,
            details: error.details,
            retryable: error.retryable,
          })
        }
        throw error
      }

      if (method !== 'GET') this.clearEtagCache()

      if (method === 'GET' && etag) {
        const responseEtag = response.headers.get('etag')
        if (responseEtag) {
          this.etagCache.delete(cacheKey)
          this.etagCache.set(cacheKey, {
            etag: responseEtag,
            body: responseBody,
          })
          if (this.etagCache.size > 256) {
            const oldestKey = this.etagCache.keys().next().value as
              | string
              | undefined
            if (oldestKey) this.etagCache.delete(oldestKey)
          }
        }
      }
      return responseBody as T
    } catch (error) {
      if (controller.signal.aborted) {
        if (
          controller.signal.reason instanceof DOMException &&
          controller.signal.reason.name === 'TimeoutError'
        ) {
          throw new ApiError('Request timed out', {
            status: 408,
            code: 'REQUEST_TIMEOUT',
            retryable: true,
          })
        }
        throw error
      }
      throw error
    } finally {
      clearTimeout(timeout)
      callerSignal?.removeEventListener('abort', onCallerAbort)
    }
  }

  get<T>(
    path: string,
    options: Omit<ApiRequestOptions, 'method' | 'body'> = {},
  ) {
    return this.request<T>(path, { ...options, method: 'GET' })
  }

  post<T>(
    path: string,
    body?: ApiRequestOptions['body'],
    options: Omit<ApiRequestOptions, 'method' | 'body'> = {},
  ) {
    return this.request<T>(path, { ...options, method: 'POST', body })
  }

  patch<T>(
    path: string,
    body?: ApiRequestOptions['body'],
    options: Omit<ApiRequestOptions, 'method' | 'body'> = {},
  ) {
    return this.request<T>(path, { ...options, method: 'PATCH', body })
  }

  put<T>(
    path: string,
    body?: ApiRequestOptions['body'],
    options: Omit<ApiRequestOptions, 'method' | 'body'> = {},
  ) {
    return this.request<T>(path, { ...options, method: 'PUT', body })
  }

  delete<T>(path: string, options: Omit<ApiRequestOptions, 'method'> = {}) {
    return this.request<T>(path, { ...options, method: 'DELETE' })
  }

  list<T>(
    path: string,
    params: PaginationParams = {},
    options: Omit<ApiRequestOptions, 'method' | 'body'> = {},
  ): Promise<PageEnvelope<T>> {
    const url = new URL(path.replace(/^\//, ''), this.resolveBaseUrl())
    appendQuery(url, {
      page: params.page,
      page_size: params.page_size,
      cursor: params.cursor,
      sort: params.sort,
      filters: params.filters,
    })
    return this.get<PageEnvelope<T>>(url.toString(), {
      ...options,
      etag: options.etag ?? true,
    })
  }

  private resolveBaseUrl(): string {
    const normalized = this.baseUrl.endsWith('/')
      ? this.baseUrl
      : `${this.baseUrl}/`
    if (normalized.startsWith('http://') || normalized.startsWith('https://')) {
      return new URL(normalized).toString()
    }
    if (typeof window === 'undefined') {
      return new URL(normalized, 'http://localhost').toString()
    }
    return new URL(normalized, window.location.origin).toString()
  }

  private async readBody(response: Response, responseType: 'json' | 'blob' | 'text' = 'json', parseError = false): Promise<unknown> {
    if (response.status === 204) return undefined
    if (responseType === 'blob' && !parseError) return response.blob()
    const text = await response.text()
    if (responseType === 'text' && !parseError) return text
    if (!text) return undefined
    try {
      return JSON.parse(text) as unknown
    } catch {
      return text
    }
  }

  private toError(
    status: number,
    payload: unknown,
    requestId?: string,
  ): ApiError {
    // The platform API returns `{error: {code, message, details}}`; legacy and
    // probe endpoints still return a flat envelope or an arbitrary payload.
    const body =
      payload && typeof payload === 'object'
        ? (payload as Record<string, unknown>)
        : null
    const nested =
      body?.error && typeof body.error === 'object'
        ? (body.error as ApiErrorResponse['error'])
        : undefined
    const envelope = (nested ?? body ?? {}) as Partial<ApiErrorEnvelope>
    const topLevelRequestId =
      typeof body?.request_id === 'string' ? body.request_id : undefined
    const message =
      typeof envelope.message === 'string' && envelope.message.trim()
        ? envelope.message
        : `Request failed with status ${status}`
    return new ApiError(message, {
      status,
      code:
        typeof envelope.code === 'string' && envelope.code
          ? envelope.code
          : 'HTTP_ERROR',
      requestId: envelope.request_id ?? topLevelRequestId ?? requestId,
      details: envelope.details ?? payload,
      retryable: envelope.retryable ?? status >= 500,
    })
  }
}

export const apiClient = new ApiClient()
/** Root-relative health endpoints share transport/error handling without the /api prefix. */
export const healthApiClient = new ApiClient({ baseUrl: '/' })
