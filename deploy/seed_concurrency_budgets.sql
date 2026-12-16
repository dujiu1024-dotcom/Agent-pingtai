-- D4：干净部署的 queue/worker_pool 并发预算种子。
--
-- Worker claim 到任务后先抢占 queue 槽位；platform_quota_budgets 里没有
-- queue/<scope> 行时 reserve_concurrency 直接抛 BudgetExceeded，任务在
-- 干净环境里根本领不下去。本文件为该租户幂等补齐两条并发预算：
--   queue/default       = 8  （本地 queue_scope_resolver 缺省落到 default）
--   worker_pool/local   = 4  （本地 worker 池 scope）
--
-- 用法（必须显式指定租户）：
--   psql "$PG_DSN" -X -v ON_ERROR_STOP=1 -v tenant_id=fde \
--        -f deploy/seed_concurrency_budgets.sql
-- 或直接执行：TENANT_ID=fde PG_DSN=... scripts/seed_concurrency_budgets.sh
--
-- 幂等：同一 (tenant, scope_type, scope_id, period_start) 已存在时保持原值，
-- 不覆盖运维后续调过的上限。
BEGIN;

INSERT INTO platform_quota_budgets
    (tenant_id, scope_type, scope_id, period_start, period_end, hard_concurrency)
SELECT
    :'tenant_id',
    seed.scope_type,
    seed.scope_id,
    timestamptz '2020-01-01 00:00:00+00',
    timestamptz '2100-01-01 00:00:00+00',
    seed.hard_concurrency
FROM (VALUES
    ('queue', 'default', 8),
    ('worker_pool', 'local', 4)
) AS seed(scope_type, scope_id, hard_concurrency)
ON CONFLICT (tenant_id, scope_type, scope_id, period_start) DO NOTHING;

COMMIT;
