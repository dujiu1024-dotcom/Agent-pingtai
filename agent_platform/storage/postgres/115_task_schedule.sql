-- B2-03: 任务排期与队列可执行时间解耦（架构签字版 v1.0）。
--
-- available_at 是队列可领取时间，fail() 会按指数退避重写它；用户排期若复用它
-- 会被重试冲掉。这里新增两列独立保存用户排期：
--   scheduled_at: 计划开始；NULL = 未排期（尽快），不得解释为 0/epoch/创建时间。
--   due_at:       计划截止；NULL = 无截止，不参与逾期统计。
-- 两者都是 UTC timestamptz，API 输入输出使用带偏移的 ISO-8601。
BEGIN;

ALTER TABLE platform_tasks ADD COLUMN IF NOT EXISTS scheduled_at timestamptz;
ALTER TABLE platform_tasks ADD COLUMN IF NOT EXISTS due_at timestamptz;

-- 同时存在时截止必须晚于计划开始；允许“只有截止、没有计划开始”。
ALTER TABLE platform_tasks DROP CONSTRAINT IF EXISTS ck_task_due_after_scheduled;
ALTER TABLE platform_tasks ADD CONSTRAINT ck_task_due_after_scheduled
    CHECK (due_at IS NULL OR scheduled_at IS NULL OR due_at > scheduled_at);

-- 租户日程落格：仅覆盖已排期任务。
CREATE INDEX IF NOT EXISTS idx_platform_tasks_schedule
    ON platform_tasks (tenant_id, scheduled_at)
    WHERE scheduled_at IS NOT NULL;

-- 租户逾期扫描：带上 status，便于过滤终态。
CREATE INDEX IF NOT EXISTS idx_platform_tasks_due
    ON platform_tasks (tenant_id, status, due_at)
    WHERE due_at IS NOT NULL;

COMMIT;
