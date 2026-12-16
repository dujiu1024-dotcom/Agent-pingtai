-- B2-02: 规则路由与默认 Agent（架构签字版 v1.1）。
--
-- 四级顺序：显式指定 → 租户规则表 → 租户默认 Agent → 平台兜底。
-- 不做 LLM 语义路由；规则只做确定性匹配（keyword/prefix/regex）。
-- 编号排在 115 之后，避免与 B2-03 排期迁移抢号。
BEGIN;

-- 租户规则表：priority 升序求值，同优先级按 rule_id 字典序。
CREATE TABLE IF NOT EXISTS platform_agent_routing_rules (
    tenant_id        text NOT NULL REFERENCES platform_tenants(tenant_id) ON DELETE CASCADE,
    rule_id          text NOT NULL CHECK (length(btrim(rule_id)) > 0),
    priority         integer NOT NULL DEFAULT 100,
    match_type       text NOT NULL DEFAULT 'keyword'
                     CHECK (match_type IN ('keyword', 'prefix', 'regex')),
    pattern          text NOT NULL CHECK (length(btrim(pattern)) > 0),
    target_agent_id  text NOT NULL CHECK (length(btrim(target_agent_id)) > 0),
    enabled          boolean NOT NULL DEFAULT true,
    created_by       text NOT NULL DEFAULT '',
    created_at       timestamptz NOT NULL DEFAULT now(),
    updated_at       timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (tenant_id, rule_id),
    FOREIGN KEY (tenant_id, target_agent_id)
        REFERENCES platform_agents(tenant_id, agent_id) ON DELETE RESTRICT
);

CREATE INDEX IF NOT EXISTS idx_platform_agent_routing_rules_match
    ON platform_agent_routing_rules (tenant_id, enabled, priority ASC, rule_id ASC);

-- 租户默认 Agent：一个租户最多一行。
CREATE TABLE IF NOT EXISTS platform_agent_routing_defaults (
    tenant_id         text PRIMARY KEY
                      REFERENCES platform_tenants(tenant_id) ON DELETE CASCADE,
    default_agent_id  text NOT NULL CHECK (length(btrim(default_agent_id)) > 0),
    updated_by        text NOT NULL DEFAULT '',
    updated_at        timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (tenant_id, default_agent_id)
        REFERENCES platform_agents(tenant_id, agent_id) ON DELETE RESTRICT
);

-- 平台兜底 Agent：平台级单行配置，部署必配。
CREATE TABLE IF NOT EXISTS platform_agent_routing_platform_default (
    singleton_id      smallint PRIMARY KEY DEFAULT 1 CHECK (singleton_id = 1),
    default_agent_id  text NOT NULL CHECK (length(btrim(default_agent_id)) > 0),
    updated_by        text NOT NULL DEFAULT '',
    updated_at        timestamptz NOT NULL DEFAULT now()
);

-- 路由决策固化：任务创建时写入，规则后续变更不回溯历史任务。
ALTER TABLE platform_runs ADD COLUMN IF NOT EXISTS routing_reason text
    CHECK (routing_reason IS NULL OR routing_reason IN (
        'explicit', 'rule', 'tenant_default', 'platform_fallback'
    ));
ALTER TABLE platform_runs ADD COLUMN IF NOT EXISTS routing_rule_id text;
ALTER TABLE platform_runs ADD COLUMN IF NOT EXISTS routing_matched_pattern text;

COMMIT;
