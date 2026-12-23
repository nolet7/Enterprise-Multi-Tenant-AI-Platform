import os
import tempfile
import unittest
import unittest.mock
from pathlib import Path
import base64
import json
import httpx
from fastapi.testclient import TestClient
from platform_app.main import create_app
from platform_app.provider import ModelProvider, ProviderError
from platform_app.retrieval import Embedder

class EnterpriseTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.calls=[]
        def respond(r):
            self.calls.append(r)
            return httpx.Response(200,json={"choices":[{"message":{"content":"[1] Thirty days."}}],"usage":{"prompt_tokens":17,"completion_tokens":4}})
        self.provider=ModelProvider(transport=httpx.MockTransport(respond))
        self.provider.routes["approved"]={"type":"openai","url":"https://models.example/v1","model":"approved","key_env":"UNSET_TEST_KEY"}
        self.client=TestClient(create_app(Path(self.tmp.name)/"db","boot",self.provider))
        self.a=self.post("/v1/tenants","boot",{"name":"Finance"})
        self.b=self.post("/v1/tenants","boot",{"name":"Other"})
        self.token=self.a["token"]
        self.app=self.post("/v1/apps",self.token,{"name":"Finance"})["id"]
        self.path="/v1/apps/"+self.app
        self.post(self.path+"/documents",self.token,{"title":"policy","text":"Travel reimbursement claims must be filed within thirty days."})
    def tearDown(self): self.client.close(); self.tmp.cleanup()
    def h(self,t): return {"Authorization":"Bearer "+t}
    def post(self,path,token,body):
        r=self.client.post(path,headers=self.h(token),json=body); self.assertIn(r.status_code,(200,201),r.text); return r.json()
    def test_policy_blocks_egress_and_records_usage(self):
        denied=self.client.post(self.path+"/query",headers=self.h(self.token),json={"question":"travel","model":"approved"})
        self.assertEqual(denied.status_code,403)
        self.assertEqual(len(self.calls),0)
        path="/v1/tenants/"+self.a["tenant_id"]+"/policy"
        policy={"external_allowed":True,"allowed_models":["approved"]}
        self.assertEqual(self.client.put(path,headers=self.h(self.token),json=policy).status_code,403)
        self.assertEqual(self.client.put(path,headers=self.h("boot"),json=policy).status_code,200)
        result=self.post(self.path+"/query",self.token,{"question":"travel","model":"approved"})
        self.assertEqual(result["answer"],"[1] Thirty days.")
        self.assertEqual(len(self.calls),1)
        usage=self.client.get("/v1/usage",headers=self.h(self.token)).json()["provider_usage"]
        self.assertEqual(usage[0]["input_tokens"],17)
        self.assertEqual(usage[0]["output_tokens"],4)
    def test_workflow_persistent_and_idempotent(self):
        dev=self.post("/v1/identities",self.token,{"role":"developer"})["token"]
        body={"question":"travel","ticket_title":"Synthetic report","idempotency_key":"workflow-x"}
        result=self.post(self.path+"/workflows",dev,body)
        self.assertEqual(result["state"],"pending_approval")
        self.assertEqual(result,self.post(self.path+"/workflows",dev,body))
        self.assertEqual(self.client.get("/v1/workflows/"+result["id"],headers=self.h(self.b["token"])).status_code,404)
        approval=result["result"]["approval"]["id"]
        self.assertEqual(self.post("/v1/actions/"+approval+"/approve",self.token,{})["state"],"executed")
    def test_no_evidence_no_action(self):
        r=self.post(self.path+"/workflows",self.token,{"question":"astronomy telescope","ticket_title":"Not justified","idempotency_key":"workflow-y"})
        self.assertEqual(r["state"],"insufficient_evidence")
        self.assertNotIn("approval",r["result"])
    def test_upload_and_metrics(self):
        self.post(self.path+"/upload",self.token,{"title":"Parking","format":"csv","content_base64":base64.b64encode(b"parking,free for registered vehicles").decode()})
        result=self.post(self.path+"/query",self.token,{"question":"parking"})
        self.assertIn("registered vehicles",result["answer"])
        self.assertIn("platform_http_request_duration_seconds_bucket",self.client.get("/metrics").text)
    def test_durable_ingestion(self):
        r=self.client.post(self.path+"/ingestion-jobs",headers=self.h(self.token),json={"title":"Office","text":"Employee parking is free."})
        self.assertEqual(r.status_code,202)
        self.assertEqual(self.post("/v1/ingestion-jobs/process",self.b["token"],{})["status"],"idle")
        self.assertEqual(self.post("/v1/ingestion-jobs/process",self.token,{})["status"],"completed")
        self.assertEqual(self.post("/v1/ingestion-jobs/process",self.token,{})["status"],"idle")
        self.assertIn("parking is free",self.post(self.path+"/query",self.token,{"question":"parking"})["answer"])
    def test_targeted_ingestion_preserves_tenant_and_job_scope(self):
        jobs=[]
        for title in ("First", "Second"):
            r=self.client.post(self.path+"/ingestion-jobs",headers=self.h(self.token),json={"title":title,"text":"Synthetic departmental document: "+title})
            self.assertEqual(r.status_code,202)
            jobs.append(r.json()["id"])
        process=self.client.app.state.process_ingestion
        self.assertEqual(process(self.b["token"],jobs[1])["status"],"idle")
        self.assertEqual(process(self.token,"missing-job")["status"],"idle")
        result=process(self.token,jobs[1])
        self.assertEqual((result["status"],result["id"]),("completed",jobs[1]))
        self.assertEqual(process(self.token,jobs[1])["status"],"idle")
        result=process(self.token)
        self.assertEqual((result["status"],result["id"]),("completed",jobs[0]))
        self.assertEqual(process(self.token)["status"],"idle")

    def test_semantic_adapter(self):
        transport=httpx.MockTransport(lambda r:httpx.Response(200,json={"data":[{"index":0,"embedding":[1.0]+[0.0]*383}]}))
        self.assertEqual(len(Embedder("https://embed.example/v1","", "semantic",transport).encode(["hello"])[0]),384)
    def test_circuit_breaker(self):
        calls=[]
        def fail(r): calls.append(r);return httpx.Response(503)
        provider=ModelProvider(httpx.MockTransport(fail))
        provider.routes["bad"]={"type":"openai","url":"https://bad.example/v1","model":"bad"}
        for _ in range(4):
            with self.assertRaises(ProviderError): provider.complete("bad","q",[{"text":"test"}],32)
        self.assertEqual(len(calls),3)
    def test_bedrock_adapter(self):
        class Bedrock:
            def converse(self,**kwargs): return {"output":{"message":{"content":[{"text":"[1] reply"}]}},"usage":{"inputTokens":12,"outputTokens":3}}
        provider=ModelProvider(bedrock_client=Bedrock())
        provider.routes["bedrock"]={"type":"bedrock","model":"test","region":"us-east-1"}
        c=provider.complete("bedrock","q",[{"text":"test"}],64)
        self.assertEqual((c.answer,c.input_tokens,c.output_tokens),("[1] reply",12,3))

@unittest.skipUnless(os.getenv("TEST_DATABASE_URL"),"Requires migrated pgvector database")
class PostgresTests(unittest.TestCase):
    def test_real_rls_and_vectors(self):
        import psycopg
        from platform_app.db import PostgresDatabase
        dsn=os.environ["TEST_DATABASE_URL"]
        with unittest.mock.patch.dict(os.environ,{"DATABASE_URL":dsn}):
            with TestClient(create_app(bootstrap="pg-bootstrap")) as c:
                def post(path,token,data):
                    r=c.post(path,headers={"Authorization":"Bearer "+token},json=data)
                    self.assertIn(r.status_code,(200,201),r.text);return r.json()
                a=post("/v1/tenants","pg-bootstrap",{"name":"Finance"})
                b=post("/v1/tenants","pg-bootstrap",{"name":"Other"})
                aid=post("/v1/apps",a["token"],{"name":"Finance"})["id"]
                path="/v1/apps/"+aid
                doc=post(path+"/documents",a["token"],{"title":"Policy","text":"Travel claims are due in thirty days."})
                self.assertEqual(post(path+"/query",a["token"],{"question":"travel"})["sources"][0]["document_id"],doc["id"])
                db=PostgresDatabase(dsn)
                with db.connect(b["tenant_id"]) as con:
                    self.assertEqual(con.execute("SELECT * FROM documents").fetchall(),[])
                    self.assertEqual(con.execute("SELECT * FROM document_chunks").fetchall(),[])
                    self.assertEqual(con.execute("SELECT * FROM identities").rowcount,1)
                with db.connect() as con:
                    self.assertEqual(con.execute("SELECT * FROM documents").fetchall(),[])
                with self.assertRaises(psycopg.errors.InsufficientPrivilege):
                    with db.write(b["tenant_id"]) as con:
                        con.execute("INSERT INTO applications VALUES(?,?,?)",(a["tenant_id"],"attack","cross-tenant"))
                with self.assertRaises(psycopg.errors.InsufficientPrivilege):
                    with db.write(a["tenant_id"]) as con: con.execute("DELETE FROM audit")
                result=post(path+"/workflows",a["token"],{"question":"travel","ticket_title":"Synthetic ticket","idempotency_key":"pg-workflow"})
                self.assertEqual(result["state"],"pending_approval")
                self.assertEqual(c.get(path+"/documents",headers={"Authorization":"Bearer "+b["token"]}).status_code,404)
