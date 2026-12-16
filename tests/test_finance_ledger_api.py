"""HTTP contract tests for the company finance ledger API."""
from __future__ import annotations

import json
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient

from agent_platform.api.finance import create_finance_router
from agent_platform.approval.policy import RiskLevel
from agent_platform.finance.ledger import (
    FinanceLedgerService,
    InMemoryFinanceLedgerRepository,
)
from agent_platform.identity.models import Principal


class FakeApprovalService:
    def __init__(self) -> None:
        self.requests: list[dict] = []

    async def request(self, **kwargs):
        self.requests.append(kwargs)
        return SimpleNamespace(
            approval_id="approval-1", status="pending",
            expires_at=datetime.now(timezone.utc) + timedelta(minutes=15),
        )


class RecordingApprovalVerifier:
    def __init__(self) -> None:
        self.grants: set[tuple[str, ...]] = set()

    def grant(self, *, tenant_id: str, actor_id: str, approval_id: str,
              action: str, resource: str, parameters: dict) -> None:
        self.grants.add((
            tenant_id, actor_id, approval_id, action, resource,
            json.dumps(parameters, sort_keys=True, ensure_ascii=False),
        ))

    async def __call__(self, **kwargs) -> bool:
        key = (
            kwargs["tenant_id"], kwargs["actor_id"], kwargs["approval_id"],
            kwargs["action"], kwargs["resource"],
            json.dumps(kwargs["parameters"], sort_keys=True, ensure_ascii=False),
        )
        if key not in self.grants:
            return False
        self.grants.remove(key)
        return True


def build_app(*, audit_writer):
    repository = InMemoryFinanceLedgerRepository()
    repository.seed_proof_asset("tenant-a", "asset-1", "invoice.pdf")
    verifier = RecordingApprovalVerifier()
    approval_service = FakeApprovalService()
    services = {
        tenant: FinanceLedgerService(repository, verify_approval=verifier)
        for tenant in ("tenant-a",)
    }

    def authorize(actor: Principal, permission: str) -> bool:
        if actor.user_id == "viewer" and permission.endswith(".write"):
            return False
        return True

    app = FastAPI()
    app.include_router(create_finance_router(
        resolve_service=lambda actor: services[actor.tenant_id],
        authorize=authorize,
        approval_service=approval_service,
        verify_approval=verifier,
        audit_writer=audit_writer,
    ))

    @app.middleware("http")
    async def identity(request, call_next):
        user = request.headers.get("x-user")
        tenant = request.headers.get("x-tenant", "tenant-a")
        if user:
            request.state.identity = SimpleNamespace(principal=Principal(
                user_id=user, tenant_id=tenant, session_id="s",
                email=f"{user}@example.test", display_name=user,
            ))
        return await call_next(request)

    return app, repository, verifier, approval_service


class FinanceLedgerApiTests(unittest.TestCase):
    def setUp(self) -> None:
        self.events: list[dict] = []
        self.app, self.repository, self.verifier, self.approvals = build_app(
            audit_writer=self.events.append,
        )
        self.client = TestClient(self.app)
        self.headers = {"x-user": "owner"}

    def create_ledger(self):
        return self.client.post(
            "/api/platform/v1/finance/ledgers", headers=self.headers,
            json={
                "ledger_id": "main", "ledger_name": "公司主账",
                "currency": "CNY", "opening_date": "2026-12-01",
                "opening_balance": "1000.00",
            },
        )

    def test_full_manual_flow_with_expense_approval(self):
        created = self.create_ledger()
        self.assertEqual(created.status_code, 201, created.text)
        self.assertEqual(created.json()["current_balance"], "1000.00")
        self.assertEqual(created.json()["ledger_kind"], "company_finance")
        again = self.create_ledger()
        self.assertEqual(again.status_code, 200, again.text)

        income = self.client.post(
            "/api/platform/v1/finance/ledgers/main/entries", headers={
                **self.headers, "Idempotency-Key": "income-1",
            },
            json={
                "entry_date": "2026-12-05", "type": "income",
                "amount": "2000.00", "category": "服务费",
            },
        )
        self.assertEqual(income.status_code, 201, income.text)
        self.assertEqual(income.json()["balance_after"], "3000.00")
        self.assertFalse(income.json()["idempotent_replay"])

        replay = self.client.post(
            "/api/platform/v1/finance/ledgers/main/entries", headers={
                **self.headers, "Idempotency-Key": "income-1",
            },
            json={
                "entry_date": "2026-12-05", "type": "income",
                "amount": "2000.00", "category": "服务费",
            },
        )
        self.assertTrue(replay.json()["idempotent_replay"])

        pending = self.client.post(
            "/api/platform/v1/finance/ledgers/main/entries", headers={
                **self.headers, "Idempotency-Key": "expense-1",
            },
            json={
                "entry_date": "2026-12-06", "type": "expense",
                "amount": "500.00", "category": "办公费",
            },
        )
        self.assertEqual(pending.status_code, 202, pending.text)
        approval_body = pending.json()
        self.assertEqual(approval_body["status"], "approval_required")
        self.assertEqual(approval_body["action"], "finance.entry.expense")
        self.assertEqual(approval_body["approval_status"], "pending")
        requested = self.approvals.requests[0]
        self.assertEqual(requested["action"], "finance.entry.expense")
        self.assertEqual(requested["risk_level"], RiskLevel.EXTERNAL_OR_IRREVERSIBLE)
        self.assertEqual(len(self.repository.entries), 1)

        self.verifier.grant(
            tenant_id="tenant-a", actor_id="owner",
            approval_id=approval_body["approval_id"],
            action=approval_body["action"], resource=approval_body["resource"],
            parameters=approval_body["parameters"],
        )
        expense = self.client.post(
            "/api/platform/v1/finance/ledgers/main/entries", headers={
                **self.headers, "Idempotency-Key": "expense-1",
            },
            json={
                "entry_date": "2026-12-06", "type": "expense",
                "amount": "500.00", "category": "办公费",
                "approval_id": approval_body["approval_id"],
            },
        )
        self.assertEqual(expense.status_code, 201, expense.text)
        self.assertEqual(expense.json()["balance_after"], "2500.00")

        listed = self.client.get(
            "/api/platform/v1/finance/ledgers/main/entries", headers=self.headers,
        )
        self.assertEqual(listed.status_code, 200, listed.text)
        self.assertEqual(len(listed.json()["items"]), 2)
        self.assertEqual(
            listed.json()["items"][0]["amount"], "500.00",
        )
        self.assertTrue(all(item["proof_missing"] for item in listed.json()["items"]))

        attached = self.client.patch(
            f"/api/platform/v1/finance/ledgers/main/entries/"
            f"{income.json()['entry_id']}/proof",
            headers=self.headers, json={"proof_file_id": "asset-1"},
        )
        self.assertEqual(attached.status_code, 200, attached.text)
        self.assertFalse(attached.json()["proof_missing"])
        self.assertEqual(attached.json()["proof_filename"], "invoice.pdf")

        summary = self.client.get(
            "/api/platform/v1/finance/summary?month=2026-12", headers=self.headers,
        )
        self.assertEqual(summary.status_code, 200, summary.text)
        body = summary.json()
        self.assertEqual(body["income"], "2000.00")
        self.assertEqual(body["expense"], "500.00")
        self.assertEqual(body["net"], "1500.00")
        self.assertEqual(body["closing_balance"], "2500.00")
        self.assertEqual(body["currency"], "CNY")
        self.assertEqual(body["entry_count"], 2)
        self.assertEqual(body["proof_missing_count"], 1)

        ledgers = self.client.get(
            "/api/platform/v1/finance/ledgers", headers=self.headers,
        )
        self.assertEqual(len(ledgers.json()["items"]), 1)
        actions = [event["action"] for event in self.events]
        self.assertEqual(actions[0], "finance.ledger.create")
        self.assertGreaterEqual(actions.count("finance.entry.create"), 2)
        self.assertIn("finance.entry.proof.attach", actions)
        self.assertTrue(all(event["tenant_id"] == "tenant-a" for event in self.events))
        # platform_identity_audit only accepts these terminal outcomes.
        self.assertTrue(all(
            event["outcome"] in {"succeeded", "failed"} for event in self.events
        ))
        self.assertNotIn("started", {event["outcome"] for event in self.events})

    def test_read_permission_and_auth_are_enforced(self):
        self.create_ledger()
        unauthenticated = self.client.get(
            "/api/platform/v1/finance/ledgers",
        )
        self.assertEqual(unauthenticated.status_code, 401)
        viewer_read = self.client.get(
            "/api/platform/v1/finance/ledgers", headers={"x-user": "viewer"},
        )
        self.assertEqual(viewer_read.status_code, 200)
        viewer_write = self.client.post(
            "/api/platform/v1/finance/ledgers/main/entries",
            headers={"x-user": "viewer", "Idempotency-Key": "viewer-1"},
            json={"type": "income", "amount": "1.00", "category": "服务费"},
        )
        self.assertEqual(viewer_write.status_code, 403)

    def test_unknown_ledger_and_conflicting_idempotency(self):
        self.create_ledger()
        missing = self.client.get(
            "/api/platform/v1/finance/ledgers/second", headers=self.headers,
        )
        self.assertEqual(missing.status_code, 404)
        self.client.post(
            "/api/platform/v1/finance/ledgers/main/entries",
            headers={**self.headers, "Idempotency-Key": "k1"},
            json={"type": "income", "amount": "10.00", "category": "服务费"},
        )
        conflict = self.client.post(
            "/api/platform/v1/finance/ledgers/main/entries",
            headers={**self.headers, "Idempotency-Key": "k1"},
            json={"type": "income", "amount": "11.00", "category": "服务费"},
        )
        self.assertEqual(conflict.status_code, 409, conflict.text)
        self.assertTrue(any(
            event["action"] == "finance.entry.create" and event["outcome"] == "failed"
            for event in self.events
        ))
        conflicting_headers = self.client.post(
            "/api/platform/v1/finance/ledgers/main/entries",
            headers={**self.headers, "Idempotency-Key": "k2"},
            json={
                "type": "income", "amount": "12.00", "category": "服务费",
                "idempotency_key": "k3",
            },
        )
        self.assertEqual(conflicting_headers.status_code, 400)

    def test_audit_failure_after_commit_returns_503_and_retry_is_idempotent(self):
        audit = SwitchableAudit()
        app, repository, _verifier, _approvals = build_app(audit_writer=audit)
        client = TestClient(app)
        created = client.post(
            "/api/platform/v1/finance/ledgers", headers={"x-user": "owner"},
            json={"ledger_name": "公司主账", "opening_balance": "0.00"},
        )
        self.assertEqual(created.status_code, 201, created.text)
        before = len(repository.entries)
        audit.fail = True
        response = client.post(
            "/api/platform/v1/finance/ledgers/main/entries",
            headers={"x-user": "owner", "Idempotency-Key": "audit-fail"},
            json={"type": "income", "amount": "10.00", "category": "服务费"},
        )
        self.assertEqual(response.status_code, 503, response.text)
        self.assertEqual(len(repository.entries), before + 1)
        audit.fail = False
        retry = client.post(
            "/api/platform/v1/finance/ledgers/main/entries",
            headers={"x-user": "owner", "Idempotency-Key": "audit-fail"},
            json={"type": "income", "amount": "10.00", "category": "服务费"},
        )
        self.assertEqual(retry.status_code, 201, retry.text)
        self.assertTrue(retry.json()["idempotent_replay"])
        self.assertEqual(len(repository.entries), before + 1)


class SwitchableAudit:
    def __init__(self) -> None:
        self.fail = False
        self.events: list[dict] = []

    def __call__(self, event: dict) -> None:
        if self.fail:
            raise RuntimeError("audit store down")
        self.events.append(event)


if __name__ == "__main__":
    unittest.main()
