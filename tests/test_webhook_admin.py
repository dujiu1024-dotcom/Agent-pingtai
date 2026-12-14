from __future__ import annotations

try:
    import unittest
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from agent_platform.events.admin import WebhookSubscriptionService
    from agent_platform.events.webhooks import WebhookSubscription, signature, verify_signature
    from agent_platform.api.webhooks import create_webhook_admin_router
    from agent_platform.identity.models import Principal
except ModuleNotFoundError as _exc:  # 可选依赖缺失：整模块干净跳过，不计为失败
    import unittest
    raise unittest.SkipTest(f"缺少可选依赖 {_exc.name!r}") from _exc


class FakeWebhookAdminStore:
    def __init__(self):
        self.items = {}
        self.pending_revocations = set()
    async def create_subscription(self, subscription: WebhookSubscription, *, created_by: str):
        self.items[(subscription.tenant_id, subscription.subscription_id)] = {
            "subscription_id": subscription.subscription_id, "url": subscription.url,
            "topics": subscription.topics, "status": "active",
            "secret_ref": subscription.secret_ref, "created_by": created_by,
        }
    async def list_subscriptions(self, tenant_id: str):
        return [
            {k: v for k, v in item.items() if k != "secret_ref"}
            for (tenant, _), item in self.items.items() if tenant == tenant_id
        ]
    async def update_secret_ref(self, tenant_id: str, subscription_id: str, *, secret_ref: str):
        item = self.items.get((tenant_id, subscription_id))
        if item is None or item["status"] != "active":
            return None
        old = item["secret_ref"]
        if old != secret_ref:
            self.pending_revocations.add((tenant_id, subscription_id, old))
        item["secret_ref"] = secret_ref
        return old
    async def disable_subscription(self, tenant_id: str, subscription_id: str):
        item = self.items.get((tenant_id, subscription_id))
        if item is None:
            return None
        item["status"] = "disabled"
        self.pending_revocations.add((tenant_id, subscription_id, item["secret_ref"]))
        return item["secret_ref"]

    async def list_pending_secret_revocations(self, *, limit=100):
        return [
            {"tenant_id": tenant, "subscription_id": subscription, "secret_ref": secret_ref}
            for tenant, subscription, secret_ref in list(self.pending_revocations)[:limit]
        ]
    async def complete_secret_revocation(self, tenant_id, subscription_id, *, secret_ref):
        item = (tenant_id, subscription_id, secret_ref)
        existed = item in self.pending_revocations
        self.pending_revocations.discard(item)
        return existed

class FakeAudit:
    def __init__(self):
        self.events = []
    async def record(self, **event):
        self.events.append(event)


class FakeSecrets:
    def __init__(self):
        self.values = {}
        self.revoked = []
        self.counter = 0
        self.fail_revoke_once = False
        self.fail_revoke_always = False
    async def store(self, *, tenant_id: str, secret: bytes):
        self.counter += 1
        ref = f"secret://{tenant_id}/{self.counter}"
        self.values[ref] = secret
        return ref
    async def revoke(self, *, secret_ref: str):
        if self.fail_revoke_always or self.fail_revoke_once:
            self.fail_revoke_once = False
            raise RuntimeError("secret manager temporarily unavailable")
        self.revoked.append(secret_ref)
        self.values.pop(secret_ref, None)


class WebhookSignatureValidationTests(unittest.TestCase):
    def test_signature_verification_checks_digest_shape_and_timestamp_window(self):
        secret = b"s" * 32
        body = b'{"id":"evt-1","type":"run.completed"}'
        timestamp = "1700000000"
        signed = signature(secret, timestamp, body)
        self.assertTrue(verify_signature(
            secret, timestamp, body, signed, now=1700000000,
        ))
        self.assertFalse(verify_signature(
            secret, timestamp, body, signed, now=1700000400,
        ))
        self.assertFalse(verify_signature(
            secret, timestamp, body, "sha256=not-a-digest", now=1700000000,
        ))
        self.assertFalse(verify_signature(
            secret, timestamp, body, None, now=1700000000,
        ))
        self.assertFalse(verify_signature(
            b"weak", timestamp, body, signed, now=1700000000,
        ))
        self.assertFalse(verify_signature(
            secret, timestamp, bytearray(body), signed, now=1700000000,
        ))


class WebhookAdminTests(unittest.IsolatedAsyncioTestCase):
    async def test_create_list_rotate_disable_are_tenant_scoped_and_hide_secret_refs(self):
        store, secrets = FakeWebhookAdminStore(), FakeSecrets()
        service = WebhookSubscriptionService(store=store, secrets=secrets)
        subscription_id = await service.create(
            tenant_id="tenant-a", actor_id="user-a",
            url="https://hooks.example.test/agent", topics=("run.completed",),
            signing_secret=b"a" * 32,
        )
        listed = await service.list(tenant_id="tenant-a")
        self.assertEqual(len(listed), 1)
        self.assertNotIn("secret_ref", listed[0])
        self.assertEqual(await service.list(tenant_id="tenant-b"), [])
        self.assertTrue(await service.rotate(
            tenant_id="tenant-a", subscription_id=subscription_id,
            signing_secret=b"b" * 32,
        ))
        self.assertEqual(secrets.revoked, ["secret://tenant-a/1"])
        self.assertTrue(await service.disable(
            tenant_id="tenant-a", subscription_id=subscription_id,
        ))
        self.assertEqual(secrets.revoked, ["secret://tenant-a/1", "secret://tenant-a/2"])
        self.assertFalse(await service.disable(
            tenant_id="tenant-b", subscription_id=subscription_id,
        ))

    async def test_disable_retries_secret_revocation_after_external_failure(self):
        store, secrets = FakeWebhookAdminStore(), FakeSecrets()
        service = WebhookSubscriptionService(store=store, secrets=secrets)
        subscription_id = await service.create(
            tenant_id="tenant-a", actor_id="user-a",
            url="https://hooks.example.test/agent", topics=("run.completed",),
            signing_secret=b"a" * 32,
        )
        secret_ref = "secret://tenant-a/1"
        secrets.fail_revoke_once = True
        with self.assertRaisesRegex(RuntimeError, "temporarily unavailable"):
            await service.disable(tenant_id="tenant-a", subscription_id=subscription_id)
        self.assertEqual(store.items[("tenant-a", subscription_id)]["status"], "disabled")
        self.assertIn(secret_ref, secrets.values)

        self.assertIn(("tenant-a", subscription_id, secret_ref), store.pending_revocations)

        # The durable revocation queue is retried independently of subscription
        # state; a disabled subscription must not need to be re-enabled or
        # disabled again to finish secret cleanup.
        result = await service.retry_pending_secret_revocations()
        self.assertEqual(result, {"claimed": 1, "revoked": 1, "failed": 0})
        self.assertNotIn(secret_ref, secrets.values)
        self.assertNotIn(("tenant-a", subscription_id, secret_ref), store.pending_revocations)
        self.assertEqual(secrets.revoked, [secret_ref])

    async def test_failed_background_revocation_keeps_durable_queue_entry(self):
        store, secrets = FakeWebhookAdminStore(), FakeSecrets()
        service = WebhookSubscriptionService(store=store, secrets=secrets)
        subscription_id = await service.create(
            tenant_id="tenant-a", actor_id="user-a",
            url="https://hooks.example.test/agent", topics=("run.completed",),
            signing_secret=b"a" * 32,
        )
        secret_ref = "secret://tenant-a/1"
        secrets.fail_revoke_always = True
        with self.assertRaisesRegex(RuntimeError, "temporarily unavailable"):
            await service.disable(tenant_id="tenant-a", subscription_id=subscription_id)

        result = await service.retry_pending_secret_revocations()
        self.assertEqual(result, {"claimed": 1, "revoked": 0, "failed": 1})
        self.assertIn(("tenant-a", subscription_id, secret_ref), store.pending_revocations)
        self.assertIn(secret_ref, secrets.values)

        secrets.fail_revoke_always = False
        retried = await service.retry_pending_secret_revocations()
        self.assertEqual(retried, {"claimed": 1, "revoked": 1, "failed": 0})
        self.assertNotIn(("tenant-a", subscription_id, secret_ref), store.pending_revocations)

    async def test_rotation_persists_failed_old_secret_revocation_for_retry(self):
        store, secrets = FakeWebhookAdminStore(), FakeSecrets()
        service = WebhookSubscriptionService(store=store, secrets=secrets)
        subscription_id = await service.create(
            tenant_id="tenant-a", actor_id="user-a",
            url="https://hooks.example.test/agent", topics=("run.completed",),
            signing_secret=b"a" * 32,
        )
        secrets.fail_revoke_once = True
        with self.assertRaisesRegex(RuntimeError, "temporarily unavailable"):
            await service.rotate(
                tenant_id="tenant-a", subscription_id=subscription_id,
                signing_secret=b"b" * 32,
            )
        old_ref = "secret://tenant-a/1"
        self.assertIn(old_ref, secrets.values)
        self.assertIn(("tenant-a", subscription_id, old_ref), store.pending_revocations)
        self.assertEqual(store.items[("tenant-a", subscription_id)]["secret_ref"], "secret://tenant-a/2")

        retried = await service.retry_pending_secret_revocations()
        self.assertEqual(retried, {"claimed": 1, "revoked": 1, "failed": 0})
        self.assertNotIn(old_ref, secrets.values)
        self.assertNotIn(("tenant-a", subscription_id, old_ref), store.pending_revocations)

    async def test_create_rejects_weak_secret_and_private_destination(self):
        service = WebhookSubscriptionService(store=FakeWebhookAdminStore(), secrets=FakeSecrets())
        with self.assertRaises(ValueError):
            await service.create(
                tenant_id="tenant-a", actor_id="user-a",
                url="https://hooks.example.test", topics=("run.completed",),
                signing_secret=b"weak",
            )
        secrets = FakeSecrets()
        service = WebhookSubscriptionService(store=FakeWebhookAdminStore(), secrets=secrets)
        with self.assertRaises(ValueError):
            await service.create(
                tenant_id="tenant-a", actor_id="user-a",
                url="https://127.0.0.1/hook", topics=("run.completed",),
                signing_secret=b"a" * 32,
            )
        self.assertEqual(secrets.revoked, ["secret://tenant-a/1"])
        self.assertEqual(secrets.values, {})


    async def test_mutations_fail_closed_without_audit_writer(self):
        app = FastAPI()
        store, secrets = FakeWebhookAdminStore(), FakeSecrets()
        service = WebhookSubscriptionService(store=store, secrets=secrets)
        app.include_router(create_webhook_admin_router(
            service=service, authorize_manage=lambda actor: True,
        ))
        @app.middleware("http")
        async def attach_principal(request, call_next):
            setattr(request.state, "identity.principal", Principal(
                user_id="user-a", tenant_id="tenant-a", session_id="s",
                email="a@example.test", display_name="A",
            ))
            return await call_next(request)
        response = TestClient(app).post("/api/platform/v1/webhooks", json={
            "url": "https://hooks.example.test/agent",
            "topics": ["run.completed"], "signing_secret": "s" * 32,
        })
        self.assertEqual(response.status_code, 503)
        self.assertEqual(store.items, {})
        self.assertEqual(secrets.values, {})

    async def test_http_api_derives_tenant_and_actor_from_authenticated_principal(self):
        store, secrets = FakeWebhookAdminStore(), FakeSecrets()
        service = WebhookSubscriptionService(store=store, secrets=secrets)
        audit = FakeAudit()

        def client_for(user_id):
            app = FastAPI()
            app.include_router(create_webhook_admin_router(
                service=service, authorize_manage=lambda actor: actor.user_id == "user-a",
                audit_writer=audit,
            ))

            @app.middleware("http")
            async def attach_principal(request, call_next):
                setattr(request.state, "identity.principal", Principal(
                    user_id=user_id, tenant_id="tenant-a", session_id="session-1",
                    email="user@example.test", display_name=user_id,
                ))
                return await call_next(request)

            return TestClient(app)

        with client_for("user-a") as client:
            created = client.post("/api/platform/v1/webhooks", json={
                "url": "https://hooks.example.test/agent?token=destination-secret",
                "topics": ["run.completed"],
                "signing_secret": "s" * 32,
                "tenant_id": "tenant-attacker",
                "actor_id": "attacker",
            })
            self.assertEqual(created.status_code, 201)
            subscription_id = created.json()["subscription_id"]
            listed = client.get("/api/platform/v1/webhooks")
            self.assertEqual(listed.status_code, 200)
            self.assertEqual(len(listed.json()["items"]), 1)
            self.assertNotIn("secret_ref", listed.json()["items"][0])
            rotated = client.post(
                f"/api/platform/v1/webhooks/{subscription_id}/rotate",
                json={"signing_secret": "r" * 32},
            )
            self.assertEqual(rotated.status_code, 200)
            disabled = client.post(f"/api/platform/v1/webhooks/{subscription_id}/disable")
            self.assertEqual(disabled.status_code, 200)
            self.assertEqual(
                [event["action"] for event in audit.events],
                [
                    "webhook.subscription.create.requested",
                    "webhook.subscription.secret_rotate.requested",
                    "webhook.subscription.disable.requested",
                ],
            )
            self.assertNotIn("destination-secret", repr(audit.events))
            self.assertNotIn("signing_secret", repr(audit.events))
            self.assertEqual(audit.events[0]["detail"]["destination_host"], "hooks.example.test")
            self.assertEqual(audit.events[0]["subject_id"], "webhook-subscription")

        with client_for("user-b") as denied:
            self.assertEqual(
                denied.get("/api/platform/v1/webhooks").status_code, 403,
            )
            self.assertEqual(audit.events[-1]["action"], "webhook.subscription.list.denied")
            self.assertEqual(audit.events[-1]["outcome"], "denied")


if __name__ == "__main__":
    unittest.main()
