"""Real PostgreSQL integration for Gateway credentials, endpoint ownership and Run state."""
import json
import os
import unittest
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from tests.pg_migrations import reset_and_apply_migrations

DSN=os.environ.get("AGENT_PLATFORM_TEST_DSN")
if DSN:
 from psycopg import AsyncConnection
 from psycopg.rows import dict_row

 from agent_platform.control_plane.tokens import PostgresRunTokenStore, RunTokenService
 from agent_platform.gateway.postgres import PostgresEndpointDirectory
 from agent_platform.gateway.service import EndpointRecord
 from agent_platform.runtime.execution import LangGraphRunExecutor
 from agent_platform.runtime.lifecycle import RunLifecycleManager, RunSnapshot, RunStatus
 from agent_platform.runtime.postgres_lifecycle import PostgresRunStateStore
@unittest.skipUnless(DSN,"AGENT_PLATFORM_TEST_DSN is not configured")
class PostgresGatewayRuntimeIntegrationTests(unittest.IsolatedAsyncioTestCase):
 async def asyncSetUp(self):
  migration_dir=Path("agent_platform/storage/postgres")
  migration_paths=sorted(migration_dir.glob("*.sql"))
  grouped={}
  for path in migration_paths: grouped.setdefault(path.name.split("_",1)[0],[]).append(path.name)
  duplicates={number: names for number,names in grouped.items() if len(names)>1}
  baseline=json.loads((migration_dir/"migration_duplicates.baseline.json").read_text(encoding="utf-8"))["duplicates"]
  self.assertEqual(
   {number: sorted(names) for number,names in duplicates.items()},
   {number: sorted(names) for number,names in baseline.items()},
   "duplicate migration numbers must match the frozen migration_duplicates.baseline.json",
  )
  self.tenant=f"gateway-it-{uuid4().hex}"; self.agent=f"agent-{uuid4().hex}"
  self.template=f"template-{uuid4().hex}"; self.run=str(uuid4())
  async with await AsyncConnection.connect(DSN,autocommit=True) as conn:
   await reset_and_apply_migrations(conn)
  async with await AsyncConnection.connect(DSN) as conn:
   await conn.execute("INSERT INTO platform_tenants(tenant_id,display_name) VALUES(%s,%s)",(self.tenant,"Gateway integration"))
   await conn.execute("INSERT INTO platform_agents(tenant_id,agent_id,display_name,role_definition) VALUES(%s,%s,'Integration Agent','test')",(self.tenant,self.agent))
   await conn.execute("INSERT INTO platform_model_templates(tenant_id,template_id,version,definition,status,created_by) VALUES(%s,%s,1,'{}'::jsonb,'active','integration')",(self.tenant,self.template))
   await conn.execute("INSERT INTO platform_runs(tenant_id,run_id,agent_id,template_id,template_version,status) VALUES(%s,%s,%s,%s,1,'queued')",(self.tenant,self.run,self.agent,self.template))
   await conn.commit()
  async def connect(): return await AsyncConnection.connect(DSN,row_factory=dict_row)
  self.connect=connect; self.tokens=RunTokenService(PostgresRunTokenStore(connect))
  self.directory=PostgresEndpointDirectory(connect); self.states=PostgresRunStateStore(connect)
 async def test_token_revocation_is_shared_and_cleanup_is_persistent(self):
  issued=await self.tokens.issue(tenant_id=self.tenant,run_id=self.run,agent_id=self.agent,actor_id="integration-user",endpoint_url=f"https://gateway.example/tenants/{self.tenant}/runs/{self.run}/mcp")
  other=RunTokenService(PostgresRunTokenStore(self.connect))
  self.assertIsNotNone(await other.resolve(issued.token))
  self.assertEqual(await other.revoke_run(tenant_id=self.tenant,run_id=self.run),1)
  self.assertIsNone(await self.tokens.resolve(issued.token))
  another=await self.tokens.issue(tenant_id=self.tenant,run_id=self.run,agent_id=self.agent,actor_id="integration-user",endpoint_url="https://gateway.example/mcp")
  async with await self.connect() as conn:
   await conn.execute("UPDATE platform_run_tokens SET expires_at=now()-interval '1 second' WHERE token_id=%s",(another.token_id,))
   await conn.commit()
  self.assertEqual(await self.tokens.cleanup_expired(),1)
  self.assertIsNone(await self.tokens.resolve(another.token))
 async def test_endpoint_directory_is_shared_and_deactivates(self):
  record=EndpointRecord(self.tenant,self.run,"gateway-a",f"https://gateway.example/tenants/{self.tenant}/runs/{self.run}/mcp","active",datetime.now(timezone.utc))
  await self.directory.register(record)
  other=PostgresEndpointDirectory(self.connect); found=await other.get(self.tenant,self.run)
  self.assertEqual(found.instance_id,"gateway-a")
  self.assertTrue(await other.heartbeat(self.tenant,self.run,"gateway-a",lease_seconds=20))
  async with await self.connect() as conn:
   await conn.execute("UPDATE platform_gateway_endpoints SET lease_expires_at=now()-interval '1 second' WHERE tenant_id=%s AND run_id=%s",(self.tenant,self.run))
   await conn.commit()
  takeover=EndpointRecord(self.tenant,self.run,"gateway-b","https://gateway-b.example/mcp","active",datetime.now(timezone.utc))
  await other.register(takeover)
  self.assertEqual((await self.directory.get(self.tenant,self.run)).instance_id,"gateway-b")
  self.assertFalse(await self.directory.deactivate(self.tenant,self.run,"gateway-a"))
  self.assertTrue(await self.directory.heartbeat(self.tenant,self.run,"gateway-b",lease_seconds=20))
  self.assertTrue(await self.directory.deactivate(self.tenant,self.run,"gateway-b"))
  self.assertEqual((await self.directory.get(self.tenant,self.run)).status,"inactive")
 async def test_worker_lease_is_exclusive_and_expired_lease_can_be_reclaimed(self):
  first=await self.states.claim_recoverable("worker-a",tenant_id=self.tenant,limit=10,lease_seconds=5)
  self.assertEqual([row.run_id for row in first],[self.run])
  worker_a_token=first[0].lease_token
  self.assertGreaterEqual(worker_a_token,1)
  second=await self.states.claim_recoverable("worker-b",tenant_id=self.tenant,limit=10,lease_seconds=5)
  self.assertEqual(second,[])
  queued=await self.states.get(self.tenant,self.run)
  await self.states.transition(RunSnapshot(self.tenant,self.run,RunStatus.RUNNING,queued.version,lease_token=worker_a_token),expected_version=queued.version)
  self.assertTrue(await self.states.heartbeat(self.tenant,self.run,"worker-a",lease_token=worker_a_token,lease_seconds=5))
  async with await self.connect() as conn:
   await conn.execute("UPDATE platform_runs SET lease_expires_at=now()-interval '1 second' WHERE tenant_id=%s AND run_id=%s",(self.tenant,self.run))
   await conn.commit()
  reclaimed=await self.states.claim_recoverable("worker-b",tenant_id=self.tenant,limit=10,lease_seconds=5)
  self.assertEqual([row.run_id for row in reclaimed],[self.run])
  worker_b_token=reclaimed[0].lease_token
  self.assertGreater(worker_b_token,worker_a_token)
  # The stale owner is fenced out even though its worker_id still matches.
  self.assertFalse(await self.states.heartbeat(self.tenant,self.run,"worker-a",lease_token=worker_a_token,lease_seconds=5))
  self.assertTrue(await self.states.release_lease(self.tenant,self.run,"worker-b",lease_token=worker_b_token))
 async def test_worker_recovery_claim_is_tenant_scoped(self):
  other_tenant=f"gateway-it-{uuid4().hex}"
  other_agent=f"agent-{uuid4().hex}"
  other_template=f"template-{uuid4().hex}"
  other_run=str(uuid4())
  async with await AsyncConnection.connect(DSN) as conn:
   await conn.execute("INSERT INTO platform_tenants(tenant_id,display_name) VALUES(%s,%s)",(other_tenant,"Other gateway integration"))
   await conn.execute("INSERT INTO platform_agents(tenant_id,agent_id,display_name,role_definition) VALUES(%s,%s,'Other Agent','test')",(other_tenant,other_agent))
   await conn.execute("INSERT INTO platform_model_templates(tenant_id,template_id,version,definition,status,created_by) VALUES(%s,%s,1,'{}'::jsonb,'active','integration')",(other_tenant,other_template))
   await conn.execute("INSERT INTO platform_runs(tenant_id,run_id,agent_id,template_id,template_version,status) VALUES(%s,%s,%s,%s,1,'queued')",(other_tenant,other_run,other_agent,other_template))
   await conn.commit()
  claimed=await self.states.claim_recoverable("worker-tenant-scope",tenant_id=self.tenant,limit=100,lease_seconds=5)
  self.assertEqual([row.run_id for row in claimed],[self.run])
  async with await self.connect() as conn:
   cur=await conn.execute("SELECT worker_id FROM platform_runs WHERE tenant_id=%s AND run_id=%s",(other_tenant,other_run))
   other=await cur.fetchone()
  self.assertIsNone(other["worker_id"])

 async def test_expired_worker_lease_recovers_run_through_langgraph_executor(self):
  claimed=await self.states.claim_recoverable("worker-dead",tenant_id=self.tenant,limit=10,lease_seconds=5)
  self.assertEqual([row.run_id for row in claimed],[self.run])
  await self.states.transition(RunSnapshot(self.tenant,self.run,RunStatus.RUNNING,claimed[0].version),
   expected_version=claimed[0].version)
  async with await self.connect() as conn:
   await conn.execute("UPDATE platform_runs SET lease_expires_at=now()-interval '1 second' WHERE tenant_id=%s AND run_id=%s",(self.tenant,self.run))
   await conn.commit()
  class Graph:
   checkpointer=object()
   async def ainvoke(self,payload,*,config):return {"recovered":payload}
   async def aget_state(self,config):return type("State",(),{"config":{"configurable":{"checkpoint_id":None}}})()
  manager=RunLifecycleManager(self.states)
  executor=LangGraphRunExecutor(graph=Graph(),lifecycle=manager,worker_id="worker-new",lease_seconds=5)
  recovered=await executor.recover(load_initial_input=lambda row:{"run":row.run_id},tenant_id=self.tenant)
  self.assertEqual(recovered,[self.run])
  self.assertEqual((await self.states.get(self.tenant,self.run)).status,RunStatus.SUCCEEDED)
 async def test_executor_can_acquire_lease_while_run_is_queued(self):
  class Graph:
   checkpointer=object()
   async def ainvoke(self,payload,*,config):return {"accepted":payload}
   async def aget_state(self,config):return type("State",(),{"config":{"configurable":{"checkpoint_id":None}}})()
  executor=LangGraphRunExecutor(
   graph=Graph(),lifecycle=RunLifecycleManager(self.states),
   worker_id="worker-queued",lease_seconds=5,
  )
  result=await executor.execute(
   tenant_id=self.tenant,run_id=self.run,input={"hello":"world"},
  )
  self.assertEqual(result,{"accepted":{"hello":"world"}})
  self.assertEqual((await self.states.get(self.tenant,self.run)).status,RunStatus.SUCCEEDED)

 async def test_run_state_store_enforces_transitions_and_optimistic_version(self):
  queued=await self.states.get(self.tenant,self.run); self.assertEqual(queued.status,RunStatus.QUEUED)
  running=await self.states.transition(RunSnapshot(self.tenant,self.run,RunStatus.RUNNING,queued.version),expected_version=queued.version)
  self.assertEqual(running.version,queued.version+1)
  with self.assertRaises(ValueError):
   await self.states.transition(RunSnapshot(self.tenant,self.run,RunStatus.QUEUED,running.version),expected_version=running.version)
  with self.assertRaises(RuntimeError):
   await self.states.transition(RunSnapshot(self.tenant,self.run,RunStatus.SUCCEEDED,queued.version),expected_version=queued.version)
  done=await self.states.transition(RunSnapshot(self.tenant,self.run,RunStatus.SUCCEEDED,running.version),expected_version=running.version)
  self.assertEqual(done.status,RunStatus.SUCCEEDED)
if __name__=="__main__":unittest.main()
