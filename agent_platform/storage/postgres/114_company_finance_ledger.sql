-- B2-05 company finance ledger hardening.
--
-- The two tables from 111 are the company's real cash book. This migration
-- only adds what the service/API contract needs; it does not create a second
-- book and never touches the run cost ledger (platform_usage_ledger / quota
-- cost tables). Everything is idempotent so existing environments that
-- already created the tables by hand keep their data.
BEGIN;

-- Ledger: opening balance plus an explicit kind so a cost ledger row can
-- never be mistaken for the company book.
ALTER TABLE platform_finance_ledger
    ADD COLUMN IF NOT EXISTS opening_balance numeric(18,2) NOT NULL DEFAULT 0;
ALTER TABLE platform_finance_ledger
    ADD COLUMN IF NOT EXISTS ledger_kind text NOT NULL DEFAULT 'company_finance';

ALTER TABLE platform_finance_ledger
    DROP CONSTRAINT IF EXISTS chk_finance_ledger_kind;
ALTER TABLE platform_finance_ledger
    ADD CONSTRAINT chk_finance_ledger_kind
    CHECK (ledger_kind = 'company_finance');

-- Entries: proof may be attached later; expenses are gated by a B1 approval
-- and every entry is idempotent/reversible.
ALTER TABLE platform_finance_entries
    ALTER COLUMN proof_file_id DROP NOT NULL;
ALTER TABLE platform_finance_entries
    ADD COLUMN IF NOT EXISTS idempotency_key text;
ALTER TABLE platform_finance_entries
    ADD COLUMN IF NOT EXISTS reverses_entry_id uuid;
ALTER TABLE platform_finance_entries
    ADD COLUMN IF NOT EXISTS approval_id uuid;
ALTER TABLE platform_finance_entries
    ADD COLUMN IF NOT EXISTS source text NOT NULL DEFAULT 'manual';
ALTER TABLE platform_finance_entries
    ADD COLUMN IF NOT EXISTS recorded_by text;

ALTER TABLE platform_finance_entries
    DROP CONSTRAINT IF EXISTS chk_finance_entries_idempotency_key;
ALTER TABLE platform_finance_entries
    ADD CONSTRAINT chk_finance_entries_idempotency_key
    CHECK (idempotency_key IS NULL OR length(btrim(idempotency_key)) BETWEEN 1 AND 200);

ALTER TABLE platform_finance_entries
    DROP CONSTRAINT IF EXISTS chk_finance_entries_description;
ALTER TABLE platform_finance_entries
    ADD CONSTRAINT chk_finance_entries_description
    CHECK (description IS NULL OR length(description) <= 2000);

ALTER TABLE platform_finance_entries
    DROP CONSTRAINT IF EXISTS chk_finance_entries_source;
ALTER TABLE platform_finance_entries
    ADD CONSTRAINT chk_finance_entries_source
    CHECK (source IN ('manual', 'agent', 'reversal', 'import'));

ALTER TABLE platform_finance_entries
    DROP CONSTRAINT IF EXISTS fk_finance_entries_reverses;
ALTER TABLE platform_finance_entries
    ADD CONSTRAINT fk_finance_entries_reverses
    FOREIGN KEY (tenant_id, reverses_entry_id)
    REFERENCES platform_finance_entries (tenant_id, entry_id);

ALTER TABLE platform_finance_entries
    DROP CONSTRAINT IF EXISTS fk_finance_entries_approval;
ALTER TABLE platform_finance_entries
    ADD CONSTRAINT fk_finance_entries_approval
    FOREIGN KEY (tenant_id, approval_id)
    REFERENCES platform_approvals (tenant_id, approval_id);

-- One idempotency key per ledger, one reversal per original entry.
CREATE UNIQUE INDEX IF NOT EXISTS uq_finance_entries_idempotency
    ON platform_finance_entries (tenant_id, ledger_id, idempotency_key)
    WHERE idempotency_key IS NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS uq_finance_entries_reverses
    ON platform_finance_entries (tenant_id, ledger_id, reverses_entry_id)
    WHERE reverses_entry_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_finance_entries_timeline
    ON platform_finance_entries (tenant_id, ledger_id, entry_date DESC, entry_id DESC);
CREATE INDEX IF NOT EXISTS idx_finance_entries_run
    ON platform_finance_entries (tenant_id, ledger_id, run_id)
    WHERE run_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_finance_entries_approval
    ON platform_finance_entries (tenant_id, approval_id)
    WHERE approval_id IS NOT NULL;

-- Append-only entries: the only legal UPDATE is attaching proof_file_id when
-- it is still NULL. Everything else must be corrected with a reversal entry.
CREATE OR REPLACE FUNCTION platform_finance_entries_proof_only_update()
RETURNS trigger AS $$
BEGIN
    IF NEW.tenant_id IS DISTINCT FROM OLD.tenant_id
       OR NEW.entry_id IS DISTINCT FROM OLD.entry_id
       OR NEW.ledger_id IS DISTINCT FROM OLD.ledger_id
       OR NEW.entry_date IS DISTINCT FROM OLD.entry_date
       OR NEW.type IS DISTINCT FROM OLD.type
       OR NEW.amount IS DISTINCT FROM OLD.amount
       OR NEW.category IS DISTINCT FROM OLD.category
       OR NEW.description IS DISTINCT FROM OLD.description
       OR NEW.run_id IS DISTINCT FROM OLD.run_id
       OR NEW.agent_id IS DISTINCT FROM OLD.agent_id
       OR NEW.idempotency_key IS DISTINCT FROM OLD.idempotency_key
       OR NEW.reverses_entry_id IS DISTINCT FROM OLD.reverses_entry_id
       OR NEW.approval_id IS DISTINCT FROM OLD.approval_id
       OR NEW.source IS DISTINCT FROM OLD.source
       OR NEW.recorded_by IS DISTINCT FROM OLD.recorded_by
       OR NEW.created_at IS DISTINCT FROM OLD.created_at THEN
        RAISE EXCEPTION 'platform_finance_entries is append-only; only proof_file_id may be attached'
            USING ERRCODE = 'check_violation';
    END IF;
    IF OLD.proof_file_id IS NOT NULL
       AND NEW.proof_file_id IS DISTINCT FROM OLD.proof_file_id THEN
        RAISE EXCEPTION 'proof_file_id is write-once and may only be set when NULL'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS platform_finance_entries_proof_only ON platform_finance_entries;
CREATE TRIGGER platform_finance_entries_proof_only
    BEFORE UPDATE ON platform_finance_entries
    FOR EACH ROW EXECUTE FUNCTION platform_finance_entries_proof_only_update();

-- finance.read / finance.write are granted to the tenant owner role that
-- bootstrap_tenant_owner creates. New tenants get the same keys through
-- agent_platform/identity/bootstrap.py.
INSERT INTO platform_permissions (permission_key, description) VALUES
    ('finance.read', 'Read the company finance ledger'),
    ('finance.write', 'Create, correct and reverse company finance entries'),
    ('finance.approve', 'Approve company finance expense entries')
ON CONFLICT (permission_key) DO NOTHING;

INSERT INTO platform_role_permissions (tenant_id, role_id, permission_key)
SELECT tenant_id, role_id, 'finance.read'
FROM platform_roles WHERE role_id = 'tenant_admin'
ON CONFLICT DO NOTHING;

INSERT INTO platform_role_permissions (tenant_id, role_id, permission_key)
SELECT tenant_id, role_id, 'finance.write'
FROM platform_roles WHERE role_id = 'tenant_admin'
ON CONFLICT DO NOTHING;

INSERT INTO platform_role_permissions (tenant_id, role_id, permission_key)
SELECT tenant_id, role_id, 'finance.approve'
FROM platform_roles WHERE role_id = 'tenant_admin'
ON CONFLICT DO NOTHING;

COMMENT ON TABLE platform_finance_ledger IS
    'Company finance ledger (real cash). Not the run cost ledger.';
COMMENT ON TABLE platform_finance_entries IS
    'Company finance entries (real cash). Append-only; corrections use reversals.';
COMMENT ON COLUMN platform_finance_ledger.ledger_kind IS
    'Always company_finance; model usage / quota cost lives elsewhere.';

COMMIT;
