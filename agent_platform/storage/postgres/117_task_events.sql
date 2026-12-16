-- B2-07：任务完成/失败事件。
-- 事件只记录终态一次，event_id 由 (tenant, task, run, event_type) 确定性生成，
-- 配合主键实现重放/重复 transition 去重；站内通知直接读取本表。

CREATE TABLE IF NOT EXISTS platform_task_events (
    tenant_id   text NOT NULL,
    event_id    uuid NOT NULL,
    task_id     uuid NOT NULL,
    run_id      uuid NOT NULL,
    event_type  text NOT NULL CHECK (event_type IN ('task.completed', 'task.failed')),
    actor_id    text,
    payload     jsonb NOT NULL DEFAULT '{}'::jsonb,
    occurred_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, event_id),
    UNIQUE (tenant_id, task_id, run_id, event_type)
);

CREATE INDEX IF NOT EXISTS idx_platform_task_events_feed
    ON platform_task_events (tenant_id, occurred_at DESC);
