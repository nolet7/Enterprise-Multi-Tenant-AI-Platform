import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from concurrent.futures import ThreadPoolExecutor
import httpx
from fastapi.testclient import TestClient
from platform_app.main import create_app
from platform_app.provider import ModelProvider
from platform_app.finops import Rate

CARDS={
    "inference:paid":{"version":"test-v1","provider":"openai","model":"synthetic","input_micros_per_million":1000000,"output_micros_per_million":2000000},
    "embedding:semantic":{"version":"test-v1","provider":"embedding-compatible","model":"semantic","input_micros_per_million":1000000,"output_micros_per_million":0}
}

class FinOpsTests(unittest.TestCase):
    use_postgres=False
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.calls=[]
        self.mode="ok"
        def transport(req):
            self.calls.append(req)
            if self.mode=="fail": return httpx.Response(503)
            payload={"choices":[{"message":{"content":"[1] Thirty days."}}]}
            if self.mode=="ok": payload["usage"]={"prompt_tokens":100,"completion_tokens":20}
            return httpx.Response(200,json=payload)
        self.provider=ModelProvider(transport=httpx.MockTransport(transport))
        self.provider.routes["paid"]={"type":"openai","url":"https://example.test/v1","model":"synthetic"}
        self.config=patch.dict(os.environ,{"FINOPS_RATE_CARDS_JSON":json.dumps(CARDS),"FINOPS_ENFORCE":"1"})
        self.config.start()
        self.client=TestClient(create_app(None if self.use_postgres else Path(self.tmp.name)/"db","boot",self.provider))
        self.client.__enter__()
        self.t=self.post("/v1/tenants","boot",{"name":"A","daily_budget":1000000})
        self.other=self.post("/v1/tenants","boot",{"name":"B"})
        self.aid=self.post("/v1/apps",self.t["token"],{"name":"App"})["id"]
        self.path="/v1/apps/"+self.aid
        self.post(self.path+"/documents",self.t["token"],{"title":"Policy","text":"Travel claims must be filed within thirty days."})
        self.assertEqual(self.client.put("/v1/tenants/"+self.t["tenant_id"]+"/policy",headers=self.h("boot"),json={"external_allowed":True,"allowed_models":["paid"]}).status_code,200)
    def tearDown(self):
        self.client.__exit__(None,None,None);self.config.stop();self.tmp.cleanup()
    def h(self,t):return {"Authorization":"Bearer "+t}
    def post(self,path,token,data):
        r=self.client.post(path,headers=self.h(token),json=data);self.assertIn(r.status_code,(200,201),r.text);return r.json()
    def budget(self,daily=100000,monthly=200000,app=None):
        r=self.client.put("/v1/tenants/"+self.t["tenant_id"]+"/finops/budget",headers=self.h("boot"),json={"daily_micros":daily,"monthly_micros":monthly,"app_id":app})
        self.assertEqual(r.status_code,200,r.text)
    def query(self):
        return self.client.post(self.path+"/query",headers=self.h(self.t["token"]),json={"question":"travel","model":"paid","max_tokens":64})
    def summary(self,token=None):
        return self.client.get("/v1/finops/summary",headers=self.h(token or self.t["token"])).json()
    def events(self):
        return self.client.get("/v1/finops/events",headers=self.h(self.t["token"])).json()
    def test_budget_and_estimate_and_reconciliation(self):
        self.assertEqual(self.query().status_code,403)
        self.assertEqual(len(self.calls),0)
        self.budget()
        self.assertEqual(self.query().status_code,200)
        total=self.summary()["totals"]
        self.assertEqual(total["estimated"],140)
        self.assertEqual(total["held"],0)
        self.assertEqual(total["unresolved"],0)
        self.assertEqual(self.summary()["by_model"][0]["estimated_micros"],140)
        self.assertEqual(self.summary()["by_application"][0]["estimated"],140)
        event=self.events()[0]
        self.assertEqual(event["rate_version"],"test-v1")
        r="/v1/tenants/"+self.t["tenant_id"]+"/finops/events/"+event["id"]+"/reconcile"
        self.assertEqual(self.client.post(r,headers=self.h(self.t["token"]),json={"confirmed_micros":150,"reference":"synthetic-invoice"}).status_code,403)
        self.post(r,"boot",{"confirmed_micros":150,"reference":"synthetic-invoice"})
        self.post(r,"boot",{"confirmed_micros":150,"reference":"synthetic-invoice"})
        self.assertEqual(self.summary()["totals"]["estimated"],0)
        self.assertEqual(self.summary()["totals"]["reconciled"],150)
        self.budget(150,150)
        self.assertEqual(self.query().status_code,429)
        self.assertEqual(len(self.calls),1)
        self.assertEqual(self.summary(self.other["token"])["totals"]["reconciled"],0)
    def test_failed_provider_retains_reservation(self):
        self.budget()
        self.mode="fail"
        self.assertEqual(self.query().status_code,503)
        e=self.events()[0]
        self.assertEqual(e["state"],"unknown")
        self.assertGreater(e["held_micros"],0)
        self.assertEqual(self.summary()["totals"]["held"],e["held_micros"])
        self.assertEqual(self.summary()["totals"]["unresolved"],1)
    def test_missing_token_usage_not_zero(self):
        self.budget();self.mode="missing"
        self.assertEqual(self.query().status_code,200)
        self.assertEqual(self.events()[0]["state"],"unknown")
        self.assertGreater(self.summary()["totals"]["held"],0)
    def test_app_cap_and_viewer_denial(self):
        self.budget()
        self.budget(0,0,self.aid)
        self.assertEqual(self.query().status_code,429)
        self.assertEqual(len(self.calls),0)
        viewer=self.post("/v1/identities",self.t["token"],{"role":"viewer"})["token"]
        self.assertEqual(self.client.get("/v1/finops/summary",headers=self.h(viewer)).status_code,403)
    def test_integer_currency_rounding(self):
        self.assertEqual(Rate("v","p","m",1,0).price(1,0),1)


@unittest.skipUnless(os.getenv("TEST_DATABASE_URL"), "Requires migrated PostgreSQL")
class PostgresFinOpsTests(FinOpsTests):
    use_postgres=True
    def setUp(self):
        self.pg=patch.dict(os.environ,{"DATABASE_URL":os.environ["TEST_DATABASE_URL"]})
        self.pg.start()
        self.addCleanup(self.pg.stop)
        super().setUp()
    def test_concurrent_reservations(self):
        import threading
        started=threading.Event()
        release=threading.Event()
        def transport(req):
            self.calls.append(req)
            started.set()
            release.wait(5)
            return httpx.Response(200,json={"choices":[{"message":{"content":"[1] Thirty days."}}],"usage":{"prompt_tokens":100,"completion_tokens":20}})
        self.provider.transport=httpx.MockTransport(transport)
        self.budget()
        with ThreadPoolExecutor(max_workers=2) as pool:
            # Determine exact reservation from a blocked call and lower budget while it is in flight.
            first=pool.submit(self.query)
            try:
                self.assertTrue(started.wait(5))
                held=self.summary()["totals"]["held"]
                self.assertGreater(held,0)
                self.budget(held,held)
                self.assertEqual(pool.submit(self.query).result(timeout=5).status_code,429)
            finally:
                release.set()
            self.assertEqual(first.result(timeout=5).status_code,200)
        self.assertEqual(len(self.calls),1)
