"""Run budget usage read model backed by the quota/cost ledger.

The optional host-side :class:`PostgresRunBudgetLedger` records per-model-call
reservations and settlements. Deployments that never configure it (the local
box is one) still need ``GET /runs/{run_id}/budget-usage`` to answer with the
same amounts the cost book reports, otherwise the ledger contract has no way to
compare ``book=cost`` rows with a Run.

This adapter reads the append-only cost ledger (``platform_usage_ledger``) and
the active quota reservations, and delegates to the Run budget ledger whenever a
budget account actually exists. It never invents provider usage: limits that are
only known at quota-scope level stay ``None`` instead of being guessed.
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any
from uuid import UUID

COST_SCALE = 8
logger = logging.getLogger(__name__)


def _money(value: Any) -> str:
    amount = Decimal(str(value))
    return format(amount.quantize(Decimal(1).scaleb(-COST_SCALE)), f".{COST_SCALE}f")


class RunBudgetUsageView:
    """Tenant-scoped Run budget report with a cost-ledger fallback.

    Contract constraints:

    * strict read-only. Nothing in the enforcement path may import or call this
      view; ``max_*``/``remaining_*`` are ``None`` in the fallback and must never
      be treated as 0 or as unlimited by callers;
    * ``source`` is exactly ``run_budget_ledger`` or ``quota_usage_ledger``;
    * the append-only cost ledger is the single source of truth. A Run budget
      account is only a projection of it: when the two disagree the cost ledger
      wins, the disagreement is logged, and the response reports it;
    * fallback reservations are restricted to the same tenant, ``status='active'``
      and ``expires_at > now()``.
    """

    def __init__(self, connection_factory: Any, run_budget_ledger: Any | None = None) -> None:
        self._connection_factory = connection_factory
        self._run_budget_ledger = run_budget_ledger

    async def get_run_budget_report(self, tenant_id: str, run_id: str) -> dict[str, Any] | None:
        UUID(run_id)
        usage_report = None
        if self._run_budget_ledger is not None:
            try:
                report = await self._run_budget_ledger.get_run_budget_report(tenant_id, run_id)
            except KeyError:
                report = None
            if report is not None:
                usage_report = await self._usage_backed_report(tenant_id, run_id)
                if usage_report is None:
                    return None
                account_cost = Decimal(str(report["budget"]["actual_cost_usd"]))
                ledger_cost = Decimal(str(usage_report["budget"]["actual_cost_usd"]))
                if account_cost != ledger_cost:
                    logger.warning(
                        "run budget account disagrees with cost ledger; using ledger "
                        "tenant=%s run=%s account_actual_cost_usd=%s ledger_actual_cost_usd=%s",
                        tenant_id, run_id, account_cost, ledger_cost,
                    )
                    usage_report["account_mismatch"] = {
                        "account_actual_cost_usd": _money(account_cost),
                        "ledger_actual_cost_usd": _money(ledger_cost),
                        "authoritative": "quota_usage_ledger",
                    }
                    return usage_report
                report["source"] = "run_budget_ledger"
                report["read_only"] = True
                report["run_budget_enforced"] = False
                return report
        if usage_report is not None:
            return usage_report
        return await self._usage_backed_report(tenant_id, run_id)

    async def snapshot(self, tenant_id: str, run_id: str) -> Any:
        """Keep ``GET /runs/{run_id}`` honest: no budget account means no budget."""
        if self._run_budget_ledger is not None:
            return await self._run_budget_ledger.snapshot(tenant_id, run_id)
        raise KeyError("Run budget account not configured")

    async def list_model_calls(
        self, *, tenant_id: str, run_id: str, limit: int = 200,
    ) -> list[dict[str, Any]]:
        if self._run_budget_ledger is not None:
            return await self._run_budget_ledger.list_model_calls(
                tenant_id=tenant_id, run_id=run_id, limit=limit,
            )
        report = await self._usage_backed_report(tenant_id, run_id, limit=limit)
        return report["calls"] if report is not None else []

    async def _usage_backed_report(
        self, tenant_id: str, run_id: str, *, limit: int = 200,
    ) -> dict[str, Any] | None:
        connection = await self._connection_factory()
        async with connection:
            cursor = await connection.execute(
                "SELECT 1 AS found FROM platform_runs WHERE tenant_id=%s AND run_id=%s",
                (tenant_id, UUID(run_id)),
            )
            if await cursor.fetchone() is None:
                return None
            cursor = await connection.execute(
                """SELECT event_id,model_key,input_tokens,output_tokens,cost_usd,
                          occurred_at,source,task_id
                   FROM platform_usage_ledger
                   WHERE tenant_id=%s AND run_id=%s
                   ORDER BY occurred_at,event_id LIMIT %s""",
                (tenant_id, UUID(run_id), limit),
            )
            events = await cursor.fetchall()
            cursor = await connection.execute(
                """SELECT scope_type,scope_id,reserved_tokens,reserved_cost_usd,status
                   FROM platform_quota_reservations
                   WHERE tenant_id=%s AND run_id=%s AND status='active'
                     AND expires_at > now()""",
                (tenant_id, UUID(run_id)),
            )
            reservations = await cursor.fetchall()

        calls = [
            {
                "call_id": str(event["event_id"]),
                "model_key": event["model_key"],
                "status": "settled",
                "estimated_input_tokens": None,
                "estimated_output_tokens": None,
                "estimated_total_tokens": None,
                "estimated_cost_usd": None,
                "actual_input_tokens": int(event["input_tokens"]),
                "actual_output_tokens": int(event["output_tokens"]),
                "actual_total_tokens": int(event["input_tokens"]) + int(event["output_tokens"]),
                "actual_cost_usd": _money(event["cost_usd"]),
                "token_delta": None,
                "cost_delta_usd": None,
                "remaining_tokens": None,
                "remaining_cost_usd": None,
                "overrun_reason": None,
                "created_at": event["occurred_at"].isoformat(),
                "settled_at": event["occurred_at"].isoformat(),
            }
            for event in events
        ]
        actual_tokens = sum(int(event["input_tokens"]) + int(event["output_tokens"]) for event in events)
        actual_cost = sum((Decimal(str(event["cost_usd"])) for event in events), Decimal("0"))
        reserved_tokens = sum(int(row["reserved_tokens"]) for row in reservations)
        reserved_cost = sum(
            (Decimal(str(row["reserved_cost_usd"])) for row in reservations), Decimal("0")
        )
        return {
            "tenant_id": tenant_id,
            "run_id": run_id,
            "source": "quota_usage_ledger",
            "read_only": True,
            "run_budget_enforced": False,
            "reservation_scope": "tenant=self,status=active,expires_at>now()",
            "budget": {
                "max_tokens": None,
                "max_cost_usd": None,
                "reserved_tokens": reserved_tokens,
                "reserved_cost_usd": _money(reserved_cost),
                "actual_tokens": actual_tokens,
                "actual_cost_usd": _money(actual_cost),
                "remaining_tokens": None,
                "remaining_cost_usd": None,
                "overrun_reason": None,
                "quota_scopes": [
                    {
                        "scope_type": row["scope_type"],
                        "scope_id": row["scope_id"],
                        "reserved_tokens": int(row["reserved_tokens"]),
                        "reserved_cost_usd": _money(row["reserved_cost_usd"]),
                    }
                    for row in reservations
                ],
            },
            "calls": calls,
            "summary": {
                "call_count": len(calls),
                "settled_calls": len(calls),
                "reserved_calls": 0,
                "rejected_calls": 0,
                "estimated_tokens": 0,
                "actual_tokens": actual_tokens,
                "estimated_cost_usd": _money(Decimal("0")),
                "actual_cost_usd": _money(actual_cost),
            },
            "generated_at": datetime.now(timezone.utc).isoformat(),
        }
