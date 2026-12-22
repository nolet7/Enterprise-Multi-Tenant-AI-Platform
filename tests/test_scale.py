import asyncio
import os
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch
from fastapi.testclient import TestClient
from platform_app.guard import AdmissionGuard
from platform_app.ai_telemetry import MetadataTracer, TRACE_PERMISSION
from platform_app.main import create_app
from platform_app.db import PostgresDatabase

class GuardTests(unittest.IsolatedAsyncioTestCase):
    async def test_chunked_body_is_bounded(self):
        seen=[]
        async def app(scope,receive,send):
            self.fail("Oversized body reached application")
        messages=iter([{"type":"http.request","body":b"123","more_body":True},
                       {"type":"http.request","body":b"456","more_body":False}])
        async def receive(): return next(messages)
        async def send(msg): seen.append(msg)
        await AdmissionGuard(app,max_body=5)({"type":"http","path":"/api","headers":[]},receive,send)
        self.assertEqual(seen[0]["status"],413)

    async def test_admission_rejects_concurrent_request(self):
        entered=asyncio.Event()
        release=asyncio.Event()
        async def app(scope,receive,send):
            entered.set()
            await release.wait()
        async def receive(): return {"type":"http.request","body":b"","more_body":False}
        seen=[]
        async def send(msg): seen.append(msg)
        scope={"type":"http","path":"/api","headers":[]}
        guard=AdmissionGuard(app,max_active=1)
        task=asyncio.create_task(guard(scope,receive,send))
        await entered.wait()
        await guard(scope,receive,send)
        self.assertEqual(seen[0]["status"],503)
        release.set()
        await task
        self.assertEqual(guard.active,0)

class TracingTests(unittest.TestCase):
    def test_langsmith_explicit_tenant_opt_in_only_metadata(self):
        class Client:
            def __init__(self): self.runs=[]
            def create_run(self,**kw): self.runs.append(kw)
        client=Client()
        tracer=MetadataTracer(client=client,enabled=True)
        with tempfile.TemporaryDirectory() as tmp:
            with TestClient(create_app(Path(tmp)/"db","boot",metadata_tracer=tracer)) as c:
                def post(path, token, body):
                    r=c.post(path,json=body,headers={"Authorization":"Bearer "+token})
                    self.assertIn(r.status_code,(200,201),r.text)
                    return r.json()
                t=post("/v1/tenants","boot",{"name":"ConfidentialName"})
                token=t["token"]
                aid=post("/v1/apps",token,{"name":"SecretApp"})["id"]
                p="/v1/apps/"+aid
                post(p+"/documents",token,{"title":"SecretTitle","text":"Confidential travel policy"})
                post(p+"/query",token,{"question":"Confidential travel"})
                tracer.queue.join()
                self.assertEqual(client.runs,[])
                r=c.put("/v1/tenants/"+t["tenant_id"]+"/policy",json={"external_allowed":True,"allowed_models":[TRACE_PERMISSION]},headers={"Authorization":"Bearer boot"})
                self.assertEqual(r.status_code,200)
                post(p+"/query",token,{"question":"Confidential travel"})
                tracer.queue.join()
                self.assertEqual(len(client.runs),1)
                self.assertEqual(client.runs[0]["inputs"],{"source_count":1})
                self.assertEqual(client.runs[0]["outputs"],{"success":True,"input_tokens":0,"output_tokens":0})
                self.assertNotIn("Confidential",repr(client.runs))
                self.assertNotIn(t["tenant_id"],repr(client.runs))

@unittest.skipUnless(os.getenv("TEST_DATABASE_URL"),"Requires migrated PostgreSQL")
class PoolTests(unittest.TestCase):
    def test_reuse_does_not_leak_tenant_or_credential(self):
        dsn=os.environ["TEST_DATABASE_URL"]
        with patch.dict(os.environ,{"DB_POOL_MAX":"1","DATABASE_URL":dsn}):
            with TestClient(create_app(bootstrap="pool-test")) as c:
                def create(name):
                    r=c.post("/v1/tenants",json={"name":name},headers={"Authorization":"Bearer pool-test"})
                    self.assertEqual(r.status_code,201,r.text)
                    return r.json()
                a,b=create("Pool A"),create("Pool B")
                db=PostgresDatabase(dsn)
                try:
                    with db.connect(a["tenant_id"]) as con:
                        pid_a=con.execute("SELECT pg_backend_pid() AS pid").fetchone()["pid"]
                        self.assertEqual(con.execute("SELECT id FROM tenants").fetchone()["id"],a["tenant_id"])
                    with db.connect(b["tenant_id"]) as con:
                        self.assertEqual(con.execute("SELECT pg_backend_pid() AS pid").fetchone()["pid"],pid_a)
                        self.assertEqual(con.execute("SELECT id FROM tenants").fetchone()["id"],b["tenant_id"])
                    with db.connect() as con:
                        self.assertEqual(con.execute("SELECT id FROM tenants").fetchall(),[])
                        self.assertEqual(con.execute("SELECT id FROM identities").fetchall(),[])
                finally: db.close()

    def test_concurrent_quota_enforced_across_pool(self):
        with patch.dict(os.environ,{"DATABASE_URL":os.environ["TEST_DATABASE_URL"]}):
            with TestClient(create_app(bootstrap="rate-test",requests_per_minute=5)) as c:
                t=c.post("/v1/tenants",headers={"Authorization":"Bearer rate-test"},json={"name":"Rate test","daily_budget":100000}).json()
                h={"Authorization":"Bearer "+t["token"]}
                aid=c.post("/v1/apps",headers=h,json={"name":"App"}).json()["id"]
                p="/v1/apps/"+aid
                c.post(p+"/documents",headers=h,json={"title":"Policy","text":"Travel claims must be submitted in thirty days."})
                # Freeze minute for deterministic boundary behavior.
                with patch("platform_app.main.time.time",return_value=1700000020):
                    with ThreadPoolExecutor(max_workers=8) as ex:
                        codes=list(ex.map(lambda _:c.post(p+"/query",headers=h,json={"question":"travel"}).status_code,range(12)))
                self.assertEqual(codes.count(200),5,codes)
                self.assertEqual(codes.count(429),7,codes)

class AppGrantTests(unittest.TestCase):
    def test_explicit_access_and_revocation(self):
        with patch.dict(os.environ,{"APP_ACCESS_MODE":"explicit"}), tempfile.TemporaryDirectory() as tmp:
            with TestClient(create_app(Path(tmp)/"db","boot")) as c:
                h=lambda t: {"Authorization":"Bearer "+t}
                t=c.post("/v1/tenants",headers=h("boot"),json={"name":"Bank"}).json()
                admin=h(t["token"])
                d=c.post("/v1/identities",headers=admin,json={"role":"developer"}).json()
                dev=h(d["token"])
                aid=c.post("/v1/apps",headers=admin,json={"name":"HR"}).json()["id"]
                p="/v1/apps/"+aid
                self.assertEqual(c.get("/v1/apps",headers=dev).json(),[])
                self.assertEqual(c.get(p+"/documents",headers=dev).status_code,404)
                grant=p+"/grants/"+d["identity_id"]
                self.assertEqual(c.put(grant,headers=dev).status_code,403)
                self.assertEqual(c.put(grant,headers=admin).status_code,200)
                self.assertEqual(c.get(p+"/documents",headers=dev).status_code,200)
                self.assertEqual(len(c.get("/v1/apps",headers=dev).json()),1)
                self.assertEqual(c.delete(grant,headers=admin).status_code,200)
                self.assertEqual(c.get(p+"/documents",headers=dev).status_code,404)
