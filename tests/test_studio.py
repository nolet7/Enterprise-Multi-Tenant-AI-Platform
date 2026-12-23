"""End-to-end agent studio contract tests; repeated on real PostgreSQL when configured."""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import httpx
from fastapi.testclient import TestClient
from platform_app.main import create_app
from platform_app.provider import ModelProvider

class StudioTests(unittest.TestCase):
    use_postgres=False
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        config=patch.dict(os.environ,{"APP_ACCESS_MODE":"explicit","FINOPS_ENFORCE":"0",**({"DATABASE_URL":os.environ["TEST_DATABASE_URL"]} if self.use_postgres else {})})
        config.start();self.addCleanup(config.stop)
        self.calls=[]
        def respond(req):
            self.calls.append(json.loads(req.content))
            return httpx.Response(200,json={"choices":[{"message":{"content":"[1] within thirty days"}}],"usage":{"prompt_tokens":20,"completion_tokens":5}})
        provider=ModelProvider(transport=httpx.MockTransport(respond))
        provider.routes["paid"]={"type":"openai","url":"https://models.example/v1","model":"paid"}
        self.app=create_app(None if self.use_postgres else Path(self.temp.name)/"db","boot",provider,requests_per_minute=120)
        self.client=TestClient(self.app);self.client.__enter__();self.addCleanup(self.client.__exit__,None,None,None)
        self.tenant=self.post("/v1/tenants","boot",{"name":"Operations","daily_budget":1000000})
        self.admin=self.tenant["token"]
        self.developer=self.post("/v1/identities",self.admin,{"role":"developer"})
        self.viewer=self.post("/v1/identities",self.admin,{"role":"viewer"})
        self.dev=self.developer["token"];self.view=self.viewer["token"]
        self.other=self.post("/v1/tenants","boot",{"name":"Other"})["token"]
        self.aid=self.post("/v1/apps",self.dev,{"name":"Enterprise Risk Management"})["id"]
        self.base="/v1/apps/"+self.aid
        self.post(self.base+"/documents",self.dev,{"title":"Policy","text":"Travel claims must be filed within thirty days."})
        self.client.put(self.base+"/grants/"+self.viewer["identity_id"],headers=self.h(self.admin))
        self.spec={"description":"Policy assistant","instructions":"Answer concisely.","model":"local-evidence","max_tokens":256,"workflow":"grounded_qa","tests":[{"question":"Travel claims deadline","expect_sources":True,"answer_contains":"thirty days"},{"question":"astronomy telescope galaxy","expect_sources":False}]}
        agent=self.post(self.base+"/agents",self.dev,{"name":"Enterprise Risk Copilot","spec":self.spec})
        self.agent=self.base+"/agents/"+agent["id"]
    def h(self,token):return {"Authorization":"Bearer "+token}
    def post(self,path,token,data,status=None):
        r=self.client.post(path,headers=self.h(token),json=data)
        self.assertIn(r.status_code,[200,201] if status is None else [status],r.text)
        return r.json()
    def get(self,path,token,status=200):
        r=self.client.get(path,headers=self.h(token));self.assertEqual(r.status_code,status,r.text);return r.json()
    def evaluate(self,n=1):
        data=self.post(self.agent+f"/versions/{n}/evaluate",self.dev,{})
        self.assertEqual(data["state"],"passed",data)
    def release(self,n,env,rev=0,operation="promote",status=None):
        return self.post(self.agent+"/releases",self.dev,{"version":n,"environment":env,"expected_revision":rev,"operation":operation},status)
    def promote(self,n,rev=0):
        self.evaluate(n)
        self.release(n,"development",rev);self.release(n,"staging",rev)
        pending=self.release(n,"production",rev)
        self.assertEqual(pending["state"],"pending")
        self.post(self.agent+"/releases/"+pending["id"]+"/review",self.admin,{"decision":"approve"})
    def test_lifecycle_and_rollback(self):
        self.release(1,"development",status=409)
        self.assertIn("thirty days",self.post(self.agent+"/versions/1/preview",self.dev,{"question":"travel"})["result"]["answer"])
        self.post(self.agent+"/versions/1/preview",self.view,{"question":"travel"},403)
        self.post(self.base+"/query",self.view,{"question":"travel"},403)
        self.evaluate()
        self.release(1,"production",status=409)
        self.release(1,"development")
        self.release(1,"staging")
        pending=self.release(1,"production")
        self.post(self.agent+"/releases/"+pending["id"]+"/review",self.dev,{"decision":"approve"},403)
        self.post(self.agent+"/run",self.view,{"question":"travel","environment":"production"},409)
        self.post(self.agent+"/releases/"+pending["id"]+"/review",self.admin,{"decision":"approve"})
        self.assertEqual(self.post(self.agent+"/run",self.view,{"question":"travel"})["version"],1)
        self.assertEqual(self.post(self.agent+"/versions",self.dev,{**self.spec,"instructions":"New instructions"})["version"],2)
        self.assertEqual(self.get(self.agent+"/versions/1",self.dev)["spec"]["instructions"],"Answer concisely.")
        self.promote(2,1)
        self.assertEqual(self.post(self.agent+"/run",self.view,{"question":"travel"})["version"],2)
        self.release(1,"production",1,"rollback",409)
        pending=self.release(1,"production",2,"rollback")
        self.post(self.agent+"/releases/"+pending["id"]+"/review",self.admin,{"decision":"approve"})
        self.assertEqual(self.post(self.agent+"/run",self.view,{"question":"travel"})["version"],1)
    def test_scope_and_knowledge_revision(self):
        self.get(self.agent,self.other,404)
        self.get(self.agent,self.view,403)
        self.post(self.agent+"/versions",self.view,self.spec,403)
        self.post(self.agent+"/run",self.view,{"question":"travel","environment":"development"},403)
        self.assertEqual(self.get(self.base+"/agents",self.view),[])
        self.evaluate()
        self.post(self.base+"/documents",self.dev,{"title":"Parking","text":"Parking is free."})
        self.release(1,"development",status=409)
        self.evaluate()
        self.release(1,"development")
        r=self.client.delete(self.base+"/grants/"+self.developer["identity_id"],headers=self.h(self.admin))
        self.assertEqual(r.status_code,200)
        self.get(self.agent,self.dev,404)
    def test_failed_evaluation_blocks_promotion(self):
        spec={**self.spec,"tests":[{"question":"travel","expect_sources":True,"answer_contains":"XZZZ impossible"},{"question":"astronomy telescope","expect_sources":False}]}
        n=self.post(self.agent+"/versions",self.dev,spec)["version"]
        self.assertEqual(self.post(self.agent+f"/versions/{n}/evaluate",self.dev,{})["state"],"failed")
        self.release(n,"development",status=409)
    def test_ticket_proposal_requires_approval_and_idempotency(self):
        n=self.post(self.agent+"/versions",self.dev,{**self.spec,"workflow":"ticket_proposal"})["version"]
        self.promote(n)
        body={"question":"travel","ticket_title":"Investigate policy","idempotency_key":"ticket-one"}
        self.post(self.agent+"/run",self.view,body,403)
        self.post(self.agent+"/run",self.dev,{**body,"environment":"staging"},403)
        first=self.post(self.agent+"/run",self.dev,body)
        second=self.post(self.agent+"/run",self.dev,body)
        self.assertEqual(first["result"]["id"],second["result"]["id"])
        approval=first["result"]["result"]["approval"]["id"]
        self.post("/v1/actions/"+approval+"/approve",self.admin,{})
    def test_external_instructions_and_policy(self):
        spec={**self.spec,"model":"paid"}
        self.post(self.agent+"/versions",self.dev,spec,403)
        self.assertEqual(self.client.put("/v1/tenants/"+self.tenant["tenant_id"]+"/policy",headers=self.h("boot"),json={"external_allowed":True,"allowed_models":["paid"]}).status_code,200)
        n=self.post(self.agent+"/versions",self.dev,spec)["version"]
        self.evaluate(n)
        self.assertEqual(len(self.calls),1)
        data=json.loads(self.calls[0]["messages"][-1]["content"])
        self.assertEqual(data["agent_instructions"],"Answer concisely.")
        self.release(n,"development")
        self.client.put("/v1/tenants/"+self.tenant["tenant_id"]+"/policy",headers=self.h("boot"),json={"external_allowed":False,"allowed_models":[]})
        self.post(self.agent+"/run",self.dev,{"question":"travel","environment":"development"},403)
        self.assertEqual(len(self.calls),1)
    def test_knowledge_release_refresh_and_catalog(self):
        self.promote(1)
        self.assertTrue(self.get("/v1/studio/catalog",self.view)[0]["ready"])
        self.assertEqual(self.get("/v1/studio/catalog",self.other),[])
        self.post(self.base+"/documents",self.dev,{"title":"New policy","text":"Parking requires permission."})
        self.assertFalse(self.get("/v1/studio/catalog",self.view)[0]["ready"])
        self.post(self.agent+"/run",self.view,{"question":"travel"},409)
        self.evaluate()
        self.release(1,"staging",1,"refresh",409)
        self.release(1,"development",1,"refresh")
        self.release(1,"staging",1,"refresh")
        pending=self.release(1,"production",1,"refresh")
        self.evaluate() # a changed evaluation cannot silently replace requested approval
        self.post(self.agent+"/releases/"+pending["id"]+"/review",self.admin,{"decision":"approve"},409)
        self.post(self.agent+"/releases/"+pending["id"]+"/review",self.admin,{"decision":"reject"})
        pending=self.release(1,"production",1,"refresh")
        self.post(self.agent+"/releases/"+pending["id"]+"/review",self.admin,{"decision":"approve"})
        self.assertEqual(self.post(self.agent+"/run",self.view,{"question":"travel"})["version"],1)
    def test_queued_evaluation_checkpoints_and_authorization(self):
        r=self.post(self.agent+"/versions/1/evaluation-jobs",self.dev,{},202)
        self.assertEqual(r["state"],"queued")
        self.assertEqual(self.app.state.process_studio_evaluation(self.other)["status"],"idle")
        self.assertEqual(self.app.state.process_studio_evaluation(self.admin)["status"],"queued")
        e=self.get(self.agent+"/versions/1",self.dev)["evaluation"]
        self.assertEqual(len(e["results"]),1)
        self.assertEqual(self.app.state.process_studio_evaluation(self.admin)["status"],"passed")
        self.release(1,"development")
        self.post(self.agent+"/versions/1/evaluation-jobs",self.dev,{},202)
        self.client.delete("/v1/identities/"+self.developer["identity_id"],headers=self.h(self.admin))
        self.assertEqual(self.app.state.process_studio_evaluation(self.admin)["status"],"failed")
    def test_shared_circuit_breaker_single_probe(self):
        import uuid
        from platform_app.distributed import DistributedLimiter,RateDenied
        from platform_app.db import open_database
        db=open_database(None if self.use_postgres else Path(self.temp.name)/"db")
        if hasattr(db,"close"): self.addCleanup(db.close)
        limiter=DistributedLimiter(db);replica=DistributedLimiter(db)
        group="test-"+uuid.uuid4().hex;t=self.tenant["tenant_id"]
        for n in range(3):
            with db.write(t) as con: limiter.acquire(con,t,group,"lease-"+group+str(n),10,now=1000+n)
            limiter.release("lease-"+group+str(n),False,now=1000+n)
        with self.assertRaises(RateDenied):
            with db.write(t) as con: replica.acquire(con,t,group,"reject-"+group,10,now=1003)
        with db.write(t) as con: replica.acquire(con,t,group,"probe-"+group,10,now=1033)
        with self.assertRaises(RateDenied):
            with db.write(t) as con: limiter.acquire(con,t,group,"second-"+group,10,now=1034)
        replica.release("probe-"+group,True,now=1035)
        with db.write(t) as con: limiter.acquire(con,t,group,"recovered-"+group,10,now=1036)
        limiter.release("recovered-"+group,True,now=1037)
    def test_portal_and_assets(self):
        for path in ["/","/studio.js","/studio.css","/workspace"]:
            r=self.client.get(path);self.assertEqual(r.status_code,200)
        self.assertIn("Agent Studio",self.client.get("/").text)
        self.assertNotIn("unsafe-inline",self.client.get("/").headers["content-security-policy"])
    def test_independent_admin_and_revoked_requester(self):
        self.evaluate();self.release(1,"development");self.release(1,"staging")
        pending=self.post(self.agent+"/releases",self.admin,{"version":1,"environment":"production","expected_revision":0})
        self.post(self.agent+"/releases/"+pending["id"]+"/review",self.admin,{"decision":"approve"},403)
        independent=self.post("/v1/identities",self.admin,{"role":"tenant_admin"})["token"]
        self.post(self.agent+"/releases/"+pending["id"]+"/review",independent,{"decision":"reject"})
        pending=self.release(1,"production")
        self.client.delete("/v1/identities/"+self.developer["identity_id"],headers=self.h(self.admin))
        self.post(self.agent+"/releases/"+pending["id"]+"/review",self.admin,{"decision":"approve"},409)

@unittest.skipUnless(os.getenv("TEST_DATABASE_URL"),"Requires migrated PostgreSQL")
class PostgresStudioTests(StudioTests):
    use_postgres=True
