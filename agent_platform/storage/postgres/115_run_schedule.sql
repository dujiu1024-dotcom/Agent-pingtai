-- B2-03 v1.1：排期只落在 platform_runs，platform_tasks 不做任何变更。
-- scheduled_at / due_at 为 NULL 时分别表示“不排期（按创建时间尽快）”与“无截止”。
-- 领取顺序由 COALESCE(scheduled_at, created_at) 决定。

ALTER TABLE platform_runs
    ADD COLUMN IF NOT EXISTS scheduled_at timestamptz,
    ADD COLUMN IF NOT EXISTS due_at timestamptz;

ALTER TABLE platform_runs DROP CONSTRAINT IF EXISTS ck_run_due_after_scheduled;
ALTER TABLE platform_runs ADD CONSTRAINT ck_run_due_after_scheduled
    CHECK (due_at IS NULL OR scheduled_at IS NULL OR due_at > scheduled_at);

CREATE INDEX IF NOT EXISTS idx_platform_runs_schedule
    ON platform_runs (tenant_id, scheduled_at)
    WHERE scheduled_at IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_platform_runs_due
    ON platform_runs (tenant_id, due_at)
    WHERE due_at IS NOT NULL;
