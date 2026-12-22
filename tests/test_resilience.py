import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch
from concurrent.futures import ThreadPoolExecutor
import httpx
from fastapi.testclient import TestClient
from platform_app.main import create_app
from platform_app.provider import ModelProvider
from platform_app.queue_notify import QueueNotifier
from platform_app.workflows import build_workflow
from scripts.finops_report_job import combine,billing_sql

class ResilienceTests(unittest.TestCase):
    use_postgres=False
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.path=Path(self.tmp.name)/"db"
        self.app=create_app(None if self.use_postgres else self.path,"boot")
        self.c=TestClient(self.app,raise_server_exceptions=False)
        self.t=self.post("/v1/tenants","boot",{"name":"tenant"})
        self.other=self.post("/v1/tenants","boot",{"name":"other"})
        self.token=self.t["token"]
        self.a="/v1/apps/"+self.post("/v1/apps",self.token,{"name":"app"})["id"]
        self.post(self.a+"/documents",self.token,{"title":"Policy","text":"Travel claims must be filed within thirty days."})
    def tearDown(self): self.c.close();self.app.state.close_worker();self.tmp.cleanup()
    def post(self,path,token,body,code=None):
        r=self.c.post(path,headers={"Authorization":"Bearer "+token},json=body)
        self.assertIn(r.status_code,(200,201,202) if code is None else (code,),r.text)
        return r.json() if r.status_code<500 else None
    def test_batch_and_missed_notification_recovery(self):
        with patch.object(QueueNotifier,"notify",return_value=False):
            result=self.post(self.a+"/ingestion-batches",self.token,{"documents":[{"title":"Parking","text":"Parking is free."},{"title":"Leave","text":"Leave requires approval."}]})
        self.assertEqual(len(result["jobs"]),2)
        jid=result["jobs"][0]["id"]
        self.assertEqual(self.app.state.process_ingestion(self.other["token"],jid)["status"],"idle")
        self.assertEqual(self.app.state.process_ingestion(self.token,jid)["status"],"completed")
        self.assertEqual(self.app.state.process_ingestion(self.token,jid)["status"],"idle")
        self.assertEqual(self.app.state.process_ingestion(self.token)["status"],"completed")
    def test_checkpoint_recovery_does_not_repeat_retrieval(self):
        body={"question":"travel","ticket_title":"Create ticket","idempotency_key":"durable-key"}
        def fail_proposal(retrieve,propose,checkpoint):
            def bad(_): raise RuntimeError("injected failure after retrieval")
            return build_workflow(retrieve,bad,checkpoint)
        with patch("platform_app.main.build_workflow",side_effect=fail_proposal):
            self.post(self.a+"/workflows",self.token,body,500)
        original=self.c.get("/v1/usage",headers={"Authorization":"Bearer "+self.token}).json()["days"][0]["requests"]
        result=self.app.state.recover_workflow(self.token)
        self.assertEqual(result["state"],"pending_approval")
        self.assertEqual(self.c.get("/v1/usage",headers={"Authorization":"Bearer "+self.token}).json()["days"][0]["requests"],original)
        self.assertEqual(self.post(self.a+"/workflows",self.token,body),result)
    def test_outbox_idempotent_approval_and_delivery(self):
        dev=self.post("/v1/identities",self.token,{"role":"developer"})["token"]
        request=self.post(self.a+"/actions",dev,{"title":"Approved ticket","idempotency_key":"one-action"})
        rid=request["id"]
        delivered=[]
        class Connector:
            def __init__(self,**kw): pass
            def __enter__(self): return self
            def __exit__(self,*args): pass
            def post(self,url,**kw):
                delivered.append(kw["headers"]["Idempotency-Key"])
                return httpx.Response(200,request=httpx.Request("POST",url))
        with patch.dict(os.environ,{"TICKET_CONNECTOR_URL":"https://tickets.example/create"}):
            self.post("/v1/actions/"+rid+"/approve",self.token,{})
            self.post("/v1/actions/"+rid+"/approve",self.token,{})
            with patch("platform_app.main.httpx.Client",Connector):
                self.assertEqual(self.app.state.deliver_action(self.token)["status"],"delivered")
                self.assertEqual(self.app.state.deliver_action(self.token)["status"],"idle")
        self.assertEqual(delivered,[self.t["tenant_id"]+":"+rid])
        self.assertEqual(self.c.get("/v1/actions/"+rid+"/delivery",headers={"Authorization":"Bearer "+self.other["token"]}).status_code,404)
    def test_billing_sources_and_overlap(self):
        line="provider,line_id,month,service,category,currency,net_cost_usd,tenant,app\nopenai,1,2026-12,LLM,model,USD,5.25,t,a\n"
        result=combine([{"service":"GKE","currency":"USD","net_cost_usd":"10.50"}],[("approved.csv",line)],"2026-12")
        self.assertEqual(result["invoice_total"],"15.75")
        with self.assertRaises(ValueError): combine([], [("duplicate.csv",line.replace("openai","gcp"))],"2026-12")
        with self.assertRaises(ValueError): billing_sql("malicious`table")
        self.assertIn("@invoice_month",billing_sql("project.dataset.table"))

@unittest.skipUnless(os.getenv("TEST_DATABASE_URL"),"Requires migrated PostgreSQL")
class PostgresResilienceTests(ResilienceTests):
    use_postgres=True
    def setUp(self):
        config=patch.dict(os.environ,{"DATABASE_URL":os.environ["TEST_DATABASE_URL"]})
        config.start()
        self.addCleanup(config.stop)
        super().setUp()

class ReplicaLimiterTests(unittest.TestCase):
    def test_two_api_instances_share_limits(self):
        self.run_scenario(False)
    @unittest.skipUnless(os.getenv("TEST_DATABASE_URL"),"Requires PostgreSQL")
    def test_two_postgres_replicas_share_limits(self):
        self.run_scenario(True)
    def run_scenario(self,pg):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ,{"PROVIDER_CONCURRENCY":"1","PROVIDER_RPM":"10000","PROVIDER_TPM":"1000000","FINOPS_ENFORCE":"0",**({"DATABASE_URL":os.environ["TEST_DATABASE_URL"]} if pg else {})}):
            entered=threading.Event(); release=threading.Event();calls=[]
            def transport(req):
                calls.append(req)
                entered.set()
                release.wait(10)
                return httpx.Response(200,json={"choices":[{"message":{"content":"[1] answer"}}],"usage":{"prompt_tokens":10,"completion_tokens":2}})
            providers=[ModelProvider(transport=httpx.MockTransport(transport)) for _ in range(2)]
            for provider in providers: provider.routes["paid"]={"type":"openai","url":"https://example.test/v1","model":"paid"}
            db=None if pg else Path(tmp)/"db"
            with TestClient(create_app(db,"boot",providers[0])) as a,TestClient(create_app(db,"boot",providers[1])) as b:
                def post(c,path,token,data):
                    return c.post(path,headers={"Authorization":"Bearer "+token},json=data)
                fixtures=[]
                for c in (a,b):
                    t=post(c,"/v1/tenants","boot",{"name":"tenant"}).json()
                    token=t["token"]
                    aid=post(c,"/v1/apps",token,{"name":"app"}).json()["id"]
                    path="/v1/apps/"+aid
                    self.assertEqual(post(c,path+"/documents",token,{"title":"Policy","text":"Travel policy claims."}).status_code,201)
                    self.assertEqual(c.put("/v1/tenants/"+t["tenant_id"]+"/policy",headers={"Authorization":"Bearer boot"},json={"external_allowed":True,"allowed_models":["paid"]}).status_code,200)
                    fixtures.append((c,path,token))
                def query(f):
                    c,path,token=f
                    return post(c,path+"/query",token,{"question":"travel","model":"paid"})
                with ThreadPoolExecutor(max_workers=2) as pool:
                    first=pool.submit(query,fixtures[0])
                    try:
                        self.assertTrue(entered.wait(5))
                        second=pool.submit(query,fixtures[1]).result(timeout=5)
                        self.assertEqual(second.status_code,429,second.text)
                    finally: release.set()
                    self.assertEqual(first.result(timeout=10).status_code,200)
                self.assertEqual(len(calls),1)
                self.assertEqual(query(fixtures[1]).status_code,200)
