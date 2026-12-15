BEGIN;

-- B1-04: bind a human approval to the task and the exact tool call that
-- triggered it. The trusted executor creates the record, so the idempotency
-- key (tenant_id, run_id, call_id) must be durable across worker restarts.
ALTER TABLE platform_approvals ADD COLUMN IF NOT EXISTS task_id uuid;
ALTER TABLE platform_approvals ADD COLUMN IF NOT EXISTS call_id text;

ALTER TABLE platform_approvals
    DROP CONSTRAINT IF EXISTS platform_approvals_call_id_nonempty;
ALTER TABLE platform_approvals
    ADD CONSTRAINT platform_approvals_call_id_nonempty
    CHECK (call_id IS NULL OR length(btrim(call_id)) > 0);

ALTER TABLE platform_approvals
    DROP CONSTRAINT IF EXISTS platform_approvals_task_fk;
ALTER TABLE platform_approvals
    ADD CONSTRAINT platform_approvals_task_fk
    FOREIGN KEY (tenant_id, task_id) REFERENCES platform_tasks(tenant_id, task_id);

CREATE UNIQUE INDEX IF NOT EXISTS uq_platform_approvals_run_call
    ON platform_approvals (tenant_id, run_id, call_id)
    WHERE call_id IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_platform_approvals_run
    ON platform_approvals (tenant_id, run_id);

COMMIT;
