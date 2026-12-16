#!/usr/bin/env bash
# D4：为指定租户补齐 queue/worker_pool 并发预算，保证干净环境开箱可领取任务。
#
#   TENANT_ID=fde PG_DSN=postgresql://... scripts/seed_concurrency_budgets.sh
#
# 幂等，可重复执行；已存在的预算不会被覆盖。
set -euo pipefail

: "${PG_DSN:?PG_DSN must be set}"
TENANT_ID="${TENANT_ID:-fde}"

ROOT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
SEED_SQL="${SEED_SQL:-$ROOT_DIR/deploy/seed_concurrency_budgets.sql}"

[[ -f "$SEED_SQL" ]] || { echo "seed SQL not found: $SEED_SQL" >&2; exit 2; }
[[ "$TENANT_ID" =~ ^[A-Za-z0-9._-]+$ ]] || {
  echo "TENANT_ID may only contain letters, digits, dot, underscore or hyphen" >&2
  exit 2
}
command -v psql >/dev/null || { echo "psql is required" >&2; exit 2; }

psql "$PG_DSN" -X -v ON_ERROR_STOP=1 -v tenant_id="$TENANT_ID" -f "$SEED_SQL"
echo "Concurrency budgets ensured for tenant: $TENANT_ID (queue/default, worker_pool/local)"
