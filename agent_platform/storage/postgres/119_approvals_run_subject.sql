BEGIN;

-- P0 审批归属主体收敛：审批按 Run 关联，task 由 run_id join 推导，不再双写。
--
-- 1) 旧的 task 外键不再生效。列保留且可空，只服务存量行的读取。
ALTER TABLE platform_approvals
    DROP CONSTRAINT IF EXISTS platform_approvals_task_fk;

-- 2) 写路径守卫：新写入不得再带 task_id。存量行不受影响（只拦 INSERT）。
CREATE OR REPLACE FUNCTION platform_approvals_reject_task_id()
RETURNS trigger
LANGUAGE plpgsql
AS $$
BEGIN
    IF NEW.task_id IS NOT NULL THEN
        RAISE EXCEPTION
            'platform_approvals.task_id is a legacy column and must not be written; approvals are attributed to the Run'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS platform_approvals_task_id_write_guard ON platform_approvals;
CREATE TRIGGER platform_approvals_task_id_write_guard
    BEFORE INSERT ON platform_approvals
    FOR EACH ROW
    EXECUTE FUNCTION platform_approvals_reject_task_id();

-- 3) 按 run 查审批、按 task 聚合审批都走这个索引（112 已建，这里幂等确认）。
CREATE INDEX IF NOT EXISTS idx_platform_approvals_run
    ON platform_approvals (tenant_id, run_id);

COMMIT;

-- DOWN（手工回滚，迁移 runner 不会自动执行；回滚前先确认没有孤儿 task_id）：
-- DROP TRIGGER IF EXISTS platform_approvals_task_id_write_guard ON platform_approvals;
-- DROP FUNCTION IF EXISTS platform_approvals_reject_task_id();
-- ALTER TABLE platform_approvals
--     ADD CONSTRAINT platform_approvals_task_fk
--     FOREIGN KEY (tenant_id, task_id) REFERENCES platform_tasks(tenant_id, task_id);
