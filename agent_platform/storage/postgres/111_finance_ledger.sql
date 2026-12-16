-- Minimal durable schema for the finance ledger tool family
-- (ledger_create / ledger_add_entry / ledger_query / ledger_report in
-- agent_platform/tools/registry_tools.py).
--
-- The handlers have been writing these rows since the finance tools landed,
-- but neither table existed in the migration tree. This migration adds only
-- what those handlers read and write: no budget, payroll or reporting columns.
BEGIN;

CREATE TABLE IF NOT EXISTS platform_finance_ledger (
    tenant_id       text NOT NULL REFERENCES platform_tenants(tenant_id),
    ledger_id       text NOT NULL,
    ledger_name     text NOT NULL,
    currency        char(3) NOT NULL DEFAULT 'CNY',
    opening_date    date NOT NULL DEFAULT CURRENT_DATE,
    current_balance numeric(18,2) NOT NULL DEFAULT 0,
    created_at      timestamptz NOT NULL DEFAULT now(),
    updated_at      timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, ledger_id)
);

CREATE TABLE IF NOT EXISTS platform_finance_entries (
    tenant_id       text NOT NULL,
    entry_id        uuid NOT NULL DEFAULT gen_random_uuid(),
    ledger_id       text NOT NULL,
    entry_date      date NOT NULL DEFAULT CURRENT_DATE,
    type            text NOT NULL CHECK (type IN ('income','expense')),
    amount          numeric(18,2) NOT NULL CHECK (amount > 0),
    category        text NOT NULL,
    description     text,
    run_id          text,
    agent_id        text,
    proof_file_id   uuid NOT NULL,
    created_at      timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, entry_id),
    FOREIGN KEY (tenant_id, ledger_id)
        REFERENCES platform_finance_ledger(tenant_id, ledger_id),
    -- 凭证必须属于同一租户的真实文件资产；handler 已做应用层校验，这里再加一道库级约束。
    FOREIGN KEY (tenant_id, proof_file_id)
        REFERENCES platform_file_assets(tenant_id, asset_id)
);

CREATE INDEX IF NOT EXISTS idx_finance_entries_ledger_date
    ON platform_finance_entries (tenant_id, ledger_id, entry_date DESC, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_finance_entries_category
    ON platform_finance_entries (tenant_id, ledger_id, category);

-- Keep platform_finance_ledger.current_balance in sync with its entries so
-- ledger_query/ledger_report never need to re-sum the whole history.
CREATE OR REPLACE FUNCTION platform_finance_apply_entry() RETURNS trigger AS $$
DECLARE
    delta numeric(18,2);
BEGIN
    IF TG_OP = 'INSERT' THEN
        delta := CASE WHEN NEW.type = 'income' THEN NEW.amount ELSE -NEW.amount END;
        UPDATE platform_finance_ledger
           SET current_balance = current_balance + delta, updated_at = now()
         WHERE tenant_id = NEW.tenant_id AND ledger_id = NEW.ledger_id;
        RETURN NEW;
    ELSIF TG_OP = 'UPDATE' THEN
        delta := CASE WHEN NEW.type = 'income' THEN NEW.amount ELSE -NEW.amount END
               - CASE WHEN OLD.type = 'income' THEN OLD.amount ELSE -OLD.amount END;
        UPDATE platform_finance_ledger
           SET current_balance = current_balance + delta, updated_at = now()
         WHERE tenant_id = NEW.tenant_id AND ledger_id = NEW.ledger_id;
        RETURN NEW;
    ELSE
        delta := CASE WHEN OLD.type = 'income' THEN -OLD.amount ELSE OLD.amount END;
        UPDATE platform_finance_ledger
           SET current_balance = current_balance + delta, updated_at = now()
         WHERE tenant_id = OLD.tenant_id AND ledger_id = OLD.ledger_id;
        RETURN OLD;
    END IF;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS platform_finance_entries_balance ON platform_finance_entries;
CREATE TRIGGER platform_finance_entries_balance
    AFTER INSERT OR UPDATE OR DELETE ON platform_finance_entries
    FOR EACH ROW EXECUTE FUNCTION platform_finance_apply_entry();

COMMIT;
