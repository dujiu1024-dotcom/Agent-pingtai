from __future__ import annotations

import unittest


class WorkbenchCapabilityTests(unittest.TestCase):
    def test_capabilities_report_only_mounted_services(self):
        try:
            from fastapi import FastAPI
            from fastapi.testclient import TestClient

            from agent_platform.api.workbench import create_workbench_router
        except ImportError:
            self.skipTest("FastAPI is installed in the platform API test environment")

        app = FastAPI()
        app.include_router(create_workbench_router(features={
            "knowledge": True,
            "memory": True,
            "sessions": False,
            "registry": True,
            "agent_management": False,
            "task_execution": False,
            "approvals": False,
            "blackboard": False,
        }))
        response = TestClient(app).get("/api/platform/v1/workbench/capabilities")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["features"], {
            "knowledge": True,
            "memory": True,
            "sessions": False,
            "registry": True,
            "agent_management": False,
            "task_execution": False,
            "approvals": False,
            "blackboard": False,
        })


    def test_task_submission_accepts_and_validates_priority(self):
        try:
            from types import SimpleNamespace

            from fastapi import FastAPI
            from fastapi.testclient import TestClient

            from agent_platform.api.workbench import create_workbench_router
        except ImportError:
            self.skipTest("FastAPI is installed in the platform API test environment")

        captured = {}

        class TaskService:
            tenant_id = "tenant-a"

            async def submit_task(self, **kwargs):
                captured.update(kwargs)
                return {"task_id": "task-1", "priority": kwargs["priority"]}

        async def resolve_principal(_request):
            return SimpleNamespace(tenant_id="tenant-a", user_id="user-a")

        async def resolve_service(_principal):
            return TaskService()

        async def authorize(_principal, _resource, _action):
            return True

        app = FastAPI()
        app.include_router(create_workbench_router(
            features={"task_execution": True},
            resolve_principal=resolve_principal,
            resolve_task_service=resolve_service,
            authorize_task=authorize,
        ))
        client = TestClient(app)
        response = client.post(
            "/api/platform/v1/workbench/tasks",
            json={"agent_id": "researcher", "input": {"text": "hello"}, "priority": 850},
        )
        self.assertEqual(response.status_code, 202)
        self.assertEqual(response.json()["priority"], 850)
        self.assertEqual(captured["priority"], 850)

        invalid = client.post(
            "/api/platform/v1/workbench/tasks",
            json={"agent_id": "researcher", "input": {"text": "hello"}, "priority": 1001},
        )
        self.assertEqual(invalid.status_code, 422)

    def test_task_submission_without_agent_uses_four_level_routing(self):
        try:
            from types import SimpleNamespace

            from fastapi import FastAPI
            from fastapi.testclient import TestClient

            from agent_platform.api.workbench import create_workbench_router
            from agent_platform.control_plane.agent_routing import RoutingDecision
        except ImportError:
            self.skipTest("FastAPI is installed in the platform API test environment")

        captured = {}

        class TaskService:
            tenant_id = "tenant-a"

            async def submit_task(self, **kwargs):
                captured.update(kwargs)
                return {
                    "task_id": "task-1", "agent_id": kwargs["agent_id"],
                    "routing": {
                        "agent_id": kwargs["agent_id"],
                        "reason": kwargs["routing_reason"],
                        "fallback_used": True,
                    },
                }

        class RoutingService:
            async def route(self, *, text, explicit_agent_id=None):
                self.text = text
                return RoutingDecision(
                    agent_id="local-assistant", reason="platform_fallback",
                )

        async def resolve_principal(_request):
            return SimpleNamespace(tenant_id="tenant-a", user_id="user-a")

        async def resolve_service(_principal):
            return TaskService()

        async def resolve_routing(_principal):
            return RoutingService()

        async def authorize(_principal, _resource, _action):
            return True

        app = FastAPI()
        app.include_router(create_workbench_router(
            features={"task_execution": True},
            resolve_principal=resolve_principal,
            resolve_task_service=resolve_service,
            authorize_task=authorize,
            resolve_agent_routing=resolve_routing,
        ))
        response = TestClient(app).post(
            "/api/platform/v1/workbench/tasks",
            json={"input": {"prompt": "帮我处理报销"}},
        )
        self.assertEqual(response.status_code, 202)
        self.assertEqual(captured["agent_id"], "local-assistant")
        self.assertEqual(captured["routing_reason"], "platform_fallback")
        self.assertEqual(response.json()["routing"]["reason"], "platform_fallback")
        self.assertTrue(response.json()["routing"]["fallback_used"])

    def test_idempotent_replay_returns_original_routing_without_rerouting(self):
        try:
            from types import SimpleNamespace

            from fastapi import FastAPI
            from fastapi.testclient import TestClient

            from agent_platform.api.workbench import create_workbench_router
        except ImportError:
            self.skipTest("FastAPI is installed in the platform API test environment")

        existing = {
            "task_id": "task-1", "agent_id": "finance",
            "routing": {
                "agent_id": "finance", "reason": "rule",
                "fallback_used": False, "rule_id": "r-finance",
            },
        }
        routed = {"called": False}

        class TaskService:
            tenant_id = "tenant-a"

            async def get_task_by_idempotency(self, **_kwargs):
                return existing

            async def submit_task(self, **_kwargs):
                raise AssertionError("replay must not submit again")

        class RoutingService:
            async def route(self, **_kwargs):
                routed["called"] = True
                raise AssertionError("replay must not re-route")

        async def resolve_principal(_request):
            return SimpleNamespace(tenant_id="tenant-a", user_id="user-a")

        async def resolve_service(_principal):
            return TaskService()

        async def resolve_routing(_principal):
            return RoutingService()

        async def authorize(_principal, _resource, _action):
            return True

        app = FastAPI()
        app.include_router(create_workbench_router(
            features={"task_execution": True},
            resolve_principal=resolve_principal,
            resolve_task_service=resolve_service,
            authorize_task=authorize,
            resolve_agent_routing=resolve_routing,
        ))
        response = TestClient(app).post(
            "/api/platform/v1/workbench/tasks",
            json={"input": {"prompt": "帮我处理报销"}, "idempotency_key": "k-1"},
        )
        self.assertEqual(response.status_code, 202)
        self.assertEqual(response.json()["routing"]["reason"], "rule")
        self.assertFalse(routed["called"])

    def test_due_filters_and_reschedule_patch(self):
        try:
            from types import SimpleNamespace

            from fastapi import FastAPI
            from fastapi.testclient import TestClient

            from agent_platform.api.workbench import create_workbench_router
        except ImportError:
            self.skipTest("FastAPI is installed in the platform API test environment")

        calls = {}

        class TaskService:
            tenant_id = "tenant-a"

            async def list_tasks(self, **kwargs):
                calls["list"] = kwargs
                return [{"task_id": "task-1", "due_at": "2026-12-16T10:00:00+08:00"}]

            async def count_unscheduled_tasks(self, **_kwargs):
                return 3

            async def get_task(self, **_kwargs):
                return {
                    "task_id": "task-1",
                    "scheduled_at": None,
                    "due_at": "2026-12-16T10:00:00+08:00",
                }

            async def reschedule_task(self, **kwargs):
                calls["reschedule"] = kwargs
                return {"task_id": "task-1", "scheduled_at": "2026-12-16T09:00:00+00:00"}

        async def resolve_principal(_request):
            return SimpleNamespace(tenant_id="tenant-a", user_id="user-a")

        async def resolve_service(_principal):
            return TaskService()

        async def authorize(_principal, _resource, _action):
            return True

        app = FastAPI()
        app.include_router(create_workbench_router(
            features={"task_execution": True},
            resolve_principal=resolve_principal,
            resolve_task_service=resolve_service,
            authorize_task=authorize,
        ))
        client = TestClient(app)
        listing = client.get("/api/platform/v1/workbench/tasks?due=today")
        self.assertEqual(listing.status_code, 200)
        self.assertEqual(listing.json()["matched_by"], "today")
        self.assertEqual(listing.json()["unscheduled_count"], 3)
        self.assertEqual(calls["list"]["due"], "today")

        patched = client.patch(
            "/api/platform/v1/workbench/tasks/task-1/schedule",
            json={"scheduled_at": "2026-12-16T17:00:00+08:00"},
        )
        self.assertEqual(patched.status_code, 200)
        self.assertEqual(
            calls["reschedule"]["scheduled_at"].isoformat(),
            "2026-12-16T17:00:00+08:00",
        )
        self.assertEqual(
            calls["reschedule"]["due_at"].isoformat(),
            "2026-12-16T10:00:00+08:00",
        )

if __name__ == "__main__":
    unittest.main()
