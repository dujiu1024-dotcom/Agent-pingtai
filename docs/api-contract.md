# 对外 HTTP API 契约（v1）

## 版本与兼容

- 稳定路径前缀：`/api/platform/v1`。路径版本是权威版本；`X-API-Version: v1` 是可选的一致性声明，省略该头的现有客户端保持兼容。
- 不支持的路径版本返回 404 `UNSUPPORTED_API_VERSION`；未知或不匹配的版本头返回 400。
- v1 的向后兼容变更限于新增可选字段、响应头和新资源/端点。不得删除字段、改变既有字段含义或收紧已承诺的输入约束。
- 破坏性变更必须使用新的主版本路径，并提供迁移窗口、弃用公告和迁移说明；不得在 v1 静默改变语义。
- v1 响应统一带有 `X-API-Version` 和 `X-Request-ID`。客户端可传入 1–128 位安全字符作为请求 ID；缺失或格式不合法时由服务端生成。

## 认证与授权

- `GET /api/platform/v1/bootstrap` 为公开启动元信息接口，仅返回 `auth.enabled`、应用版本和非敏感 capability 布尔值；不得返回密钥、凭据或租户配置。
- `auth.enabled=false` 时业务请求不要求 Principal；实例级只读 Office 状态通过部署显式配置的 `instance_tenant_id` 选择数据命名空间，不创建匿名用户或伪造 actor。
- 无身份请求的审计主体语义为 `actor=null`：不得映射为默认用户。配置请求审计时，必须显式提供 instance_tenant_id；请求审计写入 append-only ledger，actor_id 为 SQL NULL。

- `auth.enabled=true` 时，`/api/platform/v1/**`（bootstrap 元信息接口除外）受身份中间件保护，使用平台已配置的 Bearer/API credential 或安全会话认证方式。
- `auth.enabled=false` 时不要求用户身份；需要 tenant-scoped 存储的路由必须使用显式 instance/workspace context，不得伪造 Principal。
- `auth.enabled=true` 下认证失败为 401 `UNAUTHENTICATED`；身份有效但无资源/操作权限为 403 `FORBIDDEN`。`auth.enabled=false` 不以身份缺失返回 401/403，但业务不变量、配置缺失和资源不存在仍按各端点契约返回错误。
- 授权由具体业务路由按 tenant、principal、resource 和 action 执行。不得仅凭请求体或 URL 中的 tenant/resource 标识授权。
- 提供租户 ID、资源 ID 或幂等键均不能代替认证授权。

## 限流

- 对 `/api/platform/v1/**` 使用共享 Redis 滑动窗口，默认每个客户端 IP 与 HTTP method 每 60 秒 120 次；登录接口保留身份中间件自己的独立限流。
- 超限返回 429 `RATE_LIMITED`，提供 `RateLimit-Limit`、`RateLimit-Remaining`、`RateLimit-Reset` 和 `Retry-After`。
- Redis 限流后端不可用时 fail-closed，返回 503 `SERVICE_UNAVAILABLE`，不绕过限流继续处理。
- 当前基础限流维度为客户端 IP + method；生产反向代理必须正确配置可信客户端地址解析，不能直接信任任意客户端提交的转发头。

## 幂等

- 支持安全重试的写接口应声明支持幂等，并要求客户端发送 `Idempotency-Key`。键长度 1–128，仅允许 ASCII 字母、数字、点、下划线、冒号和连字符。
- 唯一作用域至少包含 tenant、principal、HTTP method、规范化 route 和 key；禁止跨租户、跨主体或跨路由重放结果。
- 同一作用域、同一请求摘要重试应返回首次执行结果；同 key 不同请求摘要返回 409 `CONFLICT`；处理中重复请求不得并发执行副作用。
- 幂等记录必须由路由使用的持久化存储实现，并定义保留期、并发占位/租约和失败恢复语义。当前契约模块提供键校验与作用域构造，不会自动为未接入持久化幂等存储的路由承诺重放能力。

## 分页

- 新增列表接口统一采用 `limit` + 不透明 `cursor`；默认 limit=50，最大 200。
- 建议响应字段为 `items`、`next_cursor`、`has_more`；末页 `next_cursor=null`。
- cursor 必须绑定租户和规范化查询条件并防篡改；使用 `encode_secure_cursor` / `decode_secure_cursor` 的 HMAC-SHA256 签名封装，签名密钥至少 32 bytes，默认有效期 1 小时（最长 7 天）。校验时必须同时验证签名、过期时间、tenant 与 query fingerprint；客户端不得解析、修改或构造 cursor。不得把未签名的 Base64 编码当作安全 cursor。
- 不把 offset/page-number 作为新列表 API 的默认协议。既有路由迁移到该协议时应保持现有客户端兼容，并逐路由补充契约测试。

## 错误模型

错误统一采用如下结构：

```json
{
  "error": {
    "code": "VALIDATION_ERROR",
    "message": "Request validation failed",
    "request_id": "req-123"
  }
}
```

| HTTP 状态 | 稳定错误码 |
|---:|---|
| 400 | INVALID_REQUEST、VALIDATION_ERROR、UNSUPPORTED_API_VERSION、API_VERSION_MISMATCH |
| 401 | UNAUTHENTICATED |
| 403 | FORBIDDEN |
| 404 | NOT_FOUND、UNSUPPORTED_API_VERSION |
| 409 | CONFLICT |
| 410 | GONE |
| 412 | PRECONDITION_FAILED |
| 422 | VALIDATION_ERROR |
| 429 | RATE_LIMITED |
| 500 | INTERNAL_ERROR |
| 502 | UPSTREAM_ERROR |
| 503 | SERVICE_UNAVAILABLE |
| 504 | UPSTREAM_TIMEOUT |

服务端 5xx 不得暴露异常文本、凭据、SQL、内部路径或 Provider 响应正文。客户端通过 request_id 关联服务端日志。

## OpenAPI 与变更流程

- FastAPI 自动生成的 OpenAPI JSON 是路由级机器可读 schema；Swagger UI 位于应用默认文档入口。
- 本文定义跨路由语义；新增/变更路由必须说明认证、授权动作、分页参数、幂等支持情况、错误码和版本兼容性。
- 契约 helper 存在不代表所有既有路由都已切换到 cursor 分页或持久化幂等。路由接线须有对应测试，不得仅凭文档宣称覆盖。


## 标准 HTTP 错误码扩展

除上表列出的核心状态外，常见 HTTP 失败状态也使用稳定、可分支处理的错误码：

| HTTP 状态 | 稳定错误码 |
|---:|---|
| 405 | METHOD_NOT_ALLOWED |
| 408 | REQUEST_TIMEOUT |
| 413 | PAYLOAD_TOO_LARGE |
| 415 | UNSUPPORTED_MEDIA_TYPE |
| 416 | RANGE_NOT_SATISFIABLE |
| 418 | REQUEST_REJECTED |
| 423 | RESOURCE_LOCKED |
| 424 | FAILED_DEPENDENCY |
| 428 | PRECONDITION_REQUIRED |
| 431 | REQUEST_HEADER_FIELDS_TOO_LARGE |

未显式登记的 4xx 映射为 `REQUEST_FAILED`；未显式登记的 5xx 映射为 `INTERNAL_ERROR`，并始终隐藏内部异常文本。客户端应优先依赖稳定错误码，不应解析 message 文本。


## Agent Definition registry extensions (UI-G2-757)

The versioned registry is the source of truth for Agent definitions. Agent records use
`kind=agent`; the immutable `definition` snapshot carries instructions, model template
reference/version, tool and skill allowlists, workflow reference, and input/output schemas.
Only fields actually supported by a referenced registry definition may be offered by UI.
Secret values are rejected by the registry; use secret references and never serialize
secret material.

| Operation | Method / path | Authorization action | Concurrency / errors |
|---|---|---|---|
| List latest Agent definitions | GET `/api/platform/v1/registry/agent` | read on kind + wildcard | limit 1–500; 400 invalid limit; tenant scoped |
| Read immutable version | GET `/api/platform/v1/registry/agent/{agent_id}/versions/{version}` | read | 404 absent/out-of-tenant |
| Create draft / next definition revision | POST `/api/platform/v1/registry/agent/{agent_id}/versions` | write | 201; immutable version; 422 invalid definition; 409 revision race |
| List versions | GET `/api/platform/v1/registry/agent/{agent_id}/versions` | read | ordered ascending |
| Compare versions | GET `/api/platform/v1/registry/agent/{agent_id}/diff/{from_version}/{to_version}` | read | 400 invalid pair; 404 absent version; nested JSON paths |
| Publish draft | POST `/api/platform/v1/registry/agent/{agent_id}/versions/{version}/publish` | publish | creates immutable published snapshot and activates it; 404/409 |
| Read active definition | GET `/api/platform/v1/registry/agent/{agent_id}/active` | read | 404 no active version |
| Roll back | POST `/api/platform/v1/registry/agent/{agent_id}/rollback/{target_version}` | publish | creates a new published snapshot; history is not rewritten |
| Disable active definition | POST `/api/platform/v1/registry/agent/{agent_id}/disable` | publish | clears active pointer and records disabled revision |

The registry router is conditionally mounted only when its service resolver and
authorizer are configured in `create_platform_app`. It currently resolves an authenticated
Principal; this document does not claim no-auth support. Actor and tenant values are
derived from the Principal. The UI must not expose unsupported actions as active controls.

## 双认证模式端点矩阵（UI-G1-755-c）

本矩阵区分三种状态：**已由集成测试请求成功**、**已确认条件挂载但未验证业务访问**、**本测试 fixture 未挂载**。未挂载或未测试绝不等同于 no-auth 通过。集成测试位于 `tests/test_issue_755_c_dual_mode_integration.py`，使用 HTTPS TestClient 和内存依赖；不启动真实服务器、不访问外部身份服务。

| 领域 / endpoint | 注册条件与实现位置 | auth=false 无 token | auth=true | 集成测试证据 |
|---|---|---|---|---|
| Bootstrap GET `/api/platform/v1/bootstrap` | 始终注册；`api/bootstrap.py` | **200**；返回 auth mode、version、capabilities | **200**；公开元信息 | `test_no_auth_without_token_or_cookie_reaches_real_business_handlers`; `test_auth_mode_requires_credentials_for_business_routes_but_keeps_bootstrap_public` |
| Workbench capabilities GET `/api/platform/v1/workbench/capabilities` | 始终注册；`api/workbench.py` | **200**；无 Authorization/Cookie | **401** 无凭据 | 同上 |
| Office state GET `/api/platform/v1/office/state` | 配置 `office_state_service` 后注册；`api/office.py` | **200**；显式 instance tenant resolver，无凭据 | **401** 无凭据 | 同上；验证实例 namespace 为 `instance-workspace` |
| Knowledge documents GET `/api/platform/v1/knowledge/documents` | 常驻；`api/knowledge_memory.py` | **200**；无 Authorization/Cookie | **401** 无凭据；有效 session **200** | 上述两项测试 |
| Workbench Task CRUD / worker | task service resolver + authorizer + worker；`api/app.py` | 本 fixture 未配置，未验证 | 依赖真实 Principal + task authorizer | 无本项 no-auth 证据 |
| Run detail/events/stream/control | run resolvers / authorizer；`api/runs.py` | 本 fixture 未配置，未验证 | 依赖 Principal + run authorizer | 无本项 no-auth 证据 |
| Approvals list/detail/decision | approval service + authorizer + risk resolver；`api/approvals.py` | 本 fixture 未配置，未验证 | 依赖 Principal + approver authorization | 无本项 no-auth 证据 |
| Knowledge collections/search/upload、Memory | Knowledge/Memory router 常驻；`api/knowledge_memory.py`、`api/knowledge_upload.py` | 仅 documents GET 已验证；其他 handlers 未验证 | KnowledgePrincipal / MemoryPrincipal + permissions | 仅 documents GET 有 no-auth 证据 |
| Sessions/messages | session service resolver + authorizer；`api/sessions.py` | 本 fixture 未配置，未验证 | Principal + resource/project ACL | 无本项 no-auth 证据 |
| Files upload/read/download | session service resolver + authorizer；sessions/files composition | 本 fixture 未配置，未验证 | Principal + file/session/project ACL | 无本项 no-auth 证据 |
| SSE / run stream | 依赖 run/session router 和事件流配置 | 本 fixture 未配置，未验证 | Identity middleware + run/session policy | 无本项 no-auth 证据 |
| Registry / Model | registry service resolver + authorizer；`api/registry.py` | 本 fixture 未配置，未验证 | Principal + registry authorizer | 无本项 no-auth 证据 |

### 测试解释与安全边界

- No-auth 集成测试使用 `auth_enabled=false`、`identity=None`，请求不发送 Authorization 或 Cookie，并直接命中真实 FastAPI handler；不是只测 middleware 的空路径。此次测试同时修正了 app composition 未将 `auth_enabled` 传递给 `IdentityASGIMiddleware` 的接线缺陷，否则 no-auth 配置仍会在 middleware 初始化时按 auth=true fail-closed。
- 当前生产 middleware 在 no-auth 模式会注入兼容性 dummy Principal（`user_id=anon`、`tenant_id=default`）。本测试证明的是无凭据请求可进入上述已测 handler，不证明“完全不创建匿名 Principal/默认 tenant”这一独立验收项已经满足。
- No-auth fixture 仍提供 `identity_repository`，用于构造 Knowledge/Memory resolver；因此不声称“无 identity repository 的干净启动”已通过。
- Office 测试使用显式 instance tenant resolver，验证状态读取选择 `instance-workspace`；没有连接真实数据库。
- Auth=true 测试验证 bootstrap 保持公开、Workbench/Office/Knowledge 业务路径无凭据返回 401，以及有效 Bearer session 可访问 Knowledge documents。既有 RBAC、CSRF、跨租户隔离测试仍是独立验收项。
- 可选 router 在 fixture 中未配置时，测试通过路由表确认其未挂载；404 或未挂载不计作 no-auth 成功。
- 本轮未覆盖真实 SSE/WebSocket、文件上传下载/range、任务执行/审批决策和跨模块状态变更；这些端点不得据此标记双模式通过。
- CORS allowlist、共享 Redis rate limiting、安全响应头、输入校验、上传大小/类型限制、业务不变量和审计不因 auth.enabled=false 关闭。



## auth.enabled=true 回归安全契约（Issue #755 L1-T15）

启用身份认证时，关闭模式的便捷路径不得改变既有安全边界。以下行为是发布契约：

| 安全域 | 契约 | 回归证据 |
|---|---|---|
| 认证 | 除 bootstrap 外，受保护的 `/api` 与 `/auth` 路由必须解析真实 Bearer/API credential 或有效会话；缺失/无效身份返回 401，不得回退为匿名主体 | `tests/test_platform_api_app.py::test_business_routes_require_authenticated_session`；`tests/test_identity_http.py::test_protected_path_requires_authentication` |
| CSRF | 使用 Cookie 会话执行 POST/PUT/PATCH/DELETE 时，必须同时提供 CSRF Cookie 与 `X-CSRF-Token`，且常量时间比较一致；缺失或不匹配返回 403。Bearer 请求不依赖 Cookie CSRF，但仍受认证和授权约束 | `tests/test_identity_http.py::test_cookie_mutation_requires_matching_csrf_token`；`tests/test_issue_755_l1_t15_auth_enabled_regression.py` |
| CORS / 安全响应头 | 非允许 Origin 的受保护请求返回 403；允许来源按精确 allowlist 返回 CORS 凭据头；安全响应头继续注入 | `tests/test_identity_http.py::test_disallowed_origin_is_rejected`、`test_bearer_session_populates_principal_and_security_headers`；L1-T15 regression suite |
| RBAC / 资源授权 | 认证成功只建立 Principal，不代表拥有权限。每个业务 handler 仍须执行对应 permission/resource/action 授权；缺少授权不得因 auth=true composition 或 no-auth 代码路径而放行 | `tests/test_platform_api_app.py::test_knowledge_catalog_routes_are_wired_with_authenticated_context`；`test_file_assets_are_isolated_by_tenant_in_authenticated_api` |
| 跨租户隔离 | tenant scope 必须从已认证 Principal 派生；不得信任请求体/URL 提供的 tenant_id。跨租户读取不得返回其他租户资源（可按资源契约返回 404/403） | `tests/test_platform_api_app.py::test_knowledge_catalog_routes_are_wired_with_authenticated_context`；`test_file_assets_are_isolated_by_tenant_in_authenticated_api` |
| 审计 | 已认证请求审计 actor 必须解析为真实 AuditActor；无法解析时 fail-closed。审计意图先于业务副作用写入，完成记录保留 succeeded/denied/failed 结果 | `tests/test_audit_http.py::test_records_intent_before_completion_with_authenticated_actor`、`test_authenticated_principal_without_actor_fails_closed`、`test_maps_client_and_server_failures_to_audit_outcomes` |

### 认证模式边界

- `auth.enabled=true` 是 fail-closed 模式：身份服务缺失、身份无效、权限不足或审计主体无法解析，不得静默降级为 no-auth。
- Cookie 会话的 CSRF 检查仅豁免安全方法；Bearer/API credential 的 CSRF 处理不替代 RBAC、资源授权、CORS 或审计。
- 本节引用的是各安全边界的独立回归测试；它们不能被解释为所有可选 router 均已挂载，也不能替代逐路由端点矩阵及真实部署验收。
- 本契约不承诺未挂载的可选能力可访问；能力状态以 bootstrap capability 与 router composition 为准。

## 任务排期字段与过滤（Workbench）

适用于 `GET /api/platform/v1/workbench/tasks`（列表）与 `GET /api/platform/v1/workbench/tasks/{task_id}`（详情）。字段均为只读派生，不落库、不可写；写入只经 `PATCH /api/platform/v1/workbench/tasks/{task_id}/schedule`。

| 字段 | 类型 / 可空 | 端点 | 口径 |
|---|---|---|---|
| `scheduled_at` | string(ISO-8601 带偏移) / null | 列表、详情 | 用户意图“计划何时开始”，影响 worker 领取时机 |
| `due_at` | string(ISO-8601 带偏移) / null | 列表、详情 | 用户意图“何时到期”，只用于逾期判定，不影响领取 |
| `planned_date` | `YYYY-MM-DD` / null | 列表、详情 | **由 `scheduled_at` 的 `Asia/Shanghai` 日期派生**；`scheduled_at` 为 null 即 null（只看 `due_at` 不会产生值） |
| `is_overdue` | boolean | 列表、详情 | 读时计算：`due_at` 非空且 `due_at < now()` 且状态非 `succeeded/failed/cancelled/timed_out`；与 `due=overdue` 共用同一判定，`due_at` 为 null 一律 false；列表与详情结果必须一致 |
| `matched_by` | string / **仅列表、仅 `due=today` 的 item** | 仅列表且 `due=today` | 取值 `planned_date`（`scheduled_at` 的上海日期=今天）、`due_at`（`due_at` 的上海日期=今天）、`planned_date+due_at`（两者都是今天） |
| `matched_by`（顶层） | string / null | 仅列表 | 回显本次过滤名：`today` / `overdue` / `unscheduled` / null |
| `unscheduled_count` | integer | 仅列表 | 当前 actor 名下、`task_id` 非空、**`scheduled_at IS NULL`** 的条数，与 `due=unscheduled` 同一谓词 |

**过滤口径**

- `due=today`：`scheduled_at` 或 `due_at` 的上海日期 = 今天（并集）；逐条 `matched_by` 见上表。
- `due=overdue`：`is_overdue` 的同一判定（`due_at < now()` 且非终态）；item 不返回 `matched_by`。
- `due=unscheduled`：`scheduled_at IS NULL`；条数与 `unscheduled_count` 相等；item 不返回 `matched_by`。
- `due` 只接受 `today` / `overdue` / `unscheduled`（缺省不过滤），其他值返回 422；`due=none` P0 不开放。

`matched_by` 不扩展到详情，也不扩展到 `overdue` / `unscheduled` / 无过滤的列表；详情与其他过滤一律不返回该字段。

## 审批归属与 `task_id` 读口径（迁移 119 起）

审批的归属主体是 **Run**；task 是 Run 的上级，两者只通过 `run_id` 关联，不双写。

- **写路径**：`POST /api/platform/v1/approvals` 及可信执行层创建的审批一律不写 `platform_approvals.task_id`；数据库有 `BEFORE INSERT` 守卫，携带非空 `task_id` 的新写入直接失败（SQLSTATE `23514`）。列保留且可空，仅服务存量行。
- **读路径**：`GET /api/platform/v1/approvals/{approval_id}` 与 `GET /api/platform/v1/approvals`（列表 item）返回 `task_id`，取值 = `COALESCE(platform_runs.task_id, platform_approvals.task_id)`：新审批由 `run_id` join 推导，存量审批回落列内历史值，两者都没有则为 `null`。
- **聚合口径**：按 task 统计审批数一律用 `platform_approvals.run_id = platform_runs.run_id` join 后按 `platform_runs.task_id` 分组，不要读 `platform_approvals.task_id` 列，否则新审批会漏计。
- **边界**：不写 `platform_tasks` 影子行、不删列；未来非 Run 类审批另立 `subject_type/subject_id` 泛化，不再新增第二个外键。
