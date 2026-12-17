"""生产装配下的 Run 暂停接线测试。

回归点：生产装配把 worker 侧的 ``executor_resolver(record, worker_id)``
直接交给 HTTP 暂停路由，而路由原来只传 ``principal``，导致
``RegistryLangGraphExecutorResolver.__call__() missing 1 required positional
argument: 'worker_id'`` 的 500。这里用真实的两参数解析器 + 真实
``create_platform_app`` 装配覆盖，避免 ``lambda _p: executor`` 把签名不一致盖住。
"""
from __future__ import annotations

import asyncio
import unittest
from contextlib import asynccontextmanager

from fastapi.testclient import TestClient

from agent_platform.api.app import create_platform_app
from agent_platform.identity.models import AuthorizationContext, Principal
from agent_platform.identity.service import AuthenticationError
from agent_platform.knowledge.repository import InMemoryKnowledgeRepository
from agent_platform.knowledge.service import KnowledgeService
from agent_platform.memory.service import InMemoryMemoryRepository, MemoryService
from agent_platform.runtime.lifecycle import (
    InMemoryRunStateStore,
    RunLifecycleManager,
    RunSnapshot,
    RunStatus,
)
from agent_platform.runtime.production_composition import create_pause_executor_resolver


class _Identity:
    async def authenticate(self, token: str):
        if token != "valid-session":
            raise AuthenticationError("invalid")
        return Principal(
            user_id="user-a", tenant_id="tenant-a", session_id="session-a",
            email="a@example.test", display_name="A",
        )

    async def authenticate_api_credential(self, token: str):
        raise AuthenticationError("invalid")


class _IdentityRepository:
    async def get_authorization_context(self, *, tenant_id: str, user_id: str):
        if (tenant_id, user_id) != ("tenant-a", "user-a"):
            return None
        return AuthorizationContext(
            tenant_id=tenant_id,
            user_id=user_id,
            tenant_roles=frozenset({"tenant_admin"}),
            effective_role_ids=frozenset({"tenant_admin"}),
            tenant_permissions=frozenset(),
            project_ids=frozenset(),
            knowledge_manage_project_ids=frozenset(),
            memory_manage_project_ids=frozenset(),
            agent_ids=frozenset(),
            memory_manage_agent_ids=frozenset(),
        )


class _Redis:
    async def eval(self, *args):
        return 1


class _RunStore:
    """只提供暂停解析所需的两个读取口，模拟 PostgresRunStateStore。"""

    def __init__(self) -> None:
        self.records = {
            "task-1": {
                "tenant_id": "tenant-a", "run_id": "run-1", "task_id": "task-1",
                "agent_id": "agent-a", "agent_version": 1,
                "template_id": "template-a", "template_version": 1,
            },
        }

    async def get_run_record(self, tenant_id: str, run_id: str):
        if (tenant_id, run_id) != ("tenant-a", "run-1"):
            return None
        return {"tenant_id": tenant_id, "run_id": run_id, "task_id": "task-1"}

    async def get_task_record(self, tenant_id: str, task_id: str):
        record = self.records.get(task_id)
        if record is None or record["tenant_id"] != tenant_id:
            return None
        return dict(record)


class ProductionPauseWiringTests(unittest.TestCase):
    def setUp(self) -> None:
        self.store = InMemoryRunStateStore()
        asyncio.run(self.store.create("tenant-a", "run-1"))
        asyncio.run(self._mark_running())
        self.lifecycle = RunLifecycleManager(self.store)
        self.resolver_calls: list[tuple[dict, str]] = []
        self.audit_records: list[dict] = []

        async def lifecycle_resolver(_principal):
            return self.lifecycle

        async def authorize(_principal, resource_type, _resource_id, action):
            return resource_type == "run" and action == "pause"

        class _Interventions:
            async def record_action(inner, **kwargs):
                self.audit_records.append(kwargs)
                return {"event_type": kwargs["event_type"], **kwargs}

        async def intervention_resolver(_principal):
            return _Interventions()

        async def executor_resolver(record, worker_id):
            # 与 RegistryLangGraphExecutorResolver.__call__ 相同的两参数契约。
            self.resolver_calls.append((dict(record), worker_id))
            if not isinstance(record, dict) or not worker_id:
                raise TypeError("executor resolver requires a task record and a worker id")
            lifecycle = self.lifecycle

            class _Executor:
                async def pause(inner, *, tenant_id, run_id, reason):
                    return await lifecycle.pause(
                        tenant_id, run_id, checkpoint_ref="checkpoint-1", reason=reason,
                    )

            @asynccontextmanager
            async def scoped():
                # 生产解析器在图是 async context manager 时返回同样形态。
                yield _Executor()

            return scoped()

        self.executor_resolver = executor_resolver
        self.app = create_platform_app(
            auth_enabled=True,
            identity=_Identity(),
            identity_repository=_IdentityRepository(),
            knowledge=KnowledgeService(InMemoryKnowledgeRepository()),
            memory=MemoryService(InMemoryMemoryRepository()),
            redis=_Redis(),
            allowed_origins=("https://console.example.test",),
            run_lifecycle_resolver=lifecycle_resolver,
            run_authorizer=authorize,
            run_intervention_resolver=intervention_resolver,
            # 生产装配会同时注入这两者；暂停必须走 resolve_pause。
            run_executor_resolver=executor_resolver,
            run_pause_executor_resolver=create_pause_executor_resolver(
                run_store=_RunStore(), executor_resolver=executor_resolver,
            ),
        )
        self.client = TestClient(self.app, base_url="https://platform.example.test")

    async def _mark_running(self) -> None:
        current = await self.store.get("tenant-a", "run-1")
        await self.store.transition(
            RunSnapshot("tenant-a", "run-1", RunStatus.RUNNING, current.version),
            expected_version=current.version,
        )

    def test_pause_uses_record_and_worker_id_resolver_in_production_assembly(self):
        response = self.client.post(
            "/api/platform/v1/runs/run-1/pause",
            headers={"Authorization": "Bearer valid-session"},
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["status"], "paused")
        self.assertEqual(response.json()["run_id"], "run-1")

        # 解析器拿到的是持久化任务记录 + worker 身份，而不是 Principal。
        self.assertEqual(len(self.resolver_calls), 1)
        record, worker_id = self.resolver_calls[0]
        self.assertEqual(record["tenant_id"], "tenant-a")
        self.assertEqual(record["run_id"], "run-1")
        self.assertEqual(record["task_id"], "task-1")
        self.assertEqual(record["agent_id"], "agent-a")
        self.assertEqual(worker_id, "pause-api:user-a")

        snapshot = asyncio.run(self.store.get("tenant-a", "run-1"))
        self.assertEqual(snapshot.status, RunStatus.PAUSED)
        self.assertEqual(snapshot.checkpoint_ref, "checkpoint-1")
        self.assertEqual(self.audit_records[0]["event_type"], "human.run_paused")
        self.assertEqual(self.audit_records[0]["actor_id"], "user-a")

    def test_pause_on_unknown_run_returns_404(self):
        response = self.client.post(
            "/api/platform/v1/runs/run-missing/pause",
            headers={"Authorization": "Bearer valid-session"},
        )
        self.assertEqual(response.status_code, 404, response.text)


if __name__ == "__main__":
    unittest.main()
