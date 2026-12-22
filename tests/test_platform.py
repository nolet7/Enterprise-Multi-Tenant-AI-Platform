import tempfile
import unittest
from pathlib import Path
from fastapi.testclient import TestClient
from platform_app.main import create_app
from platform_app.provider import ProviderError

class PlatformTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.path=Path(self.tmp.name)/"test.db"
        self.client=TestClient(create_app(self.path,"test-bootstrap"))
        self.a=self.tenant("Finance")
        self.b=self.tenant("Support")
        self.app=self.post("/v1/apps",{"name":"Finance assistant"},self.a)["id"]
        self.prefix="/v1/apps/"+self.app
    def tearDown(self): self.client.close(); self.tmp.cleanup()
    def headers(self,t): return {"Authorization":"Bearer "+t}
    def tenant(self,name,budget=50000):
        r=self.client.post("/v1/tenants",json={"name":name,"daily_budget":budget},headers=self.headers("test-bootstrap"))
        self.assertEqual(r.status_code,201,r.text)
        return r.json()["token"]
    def post(self,path,body,token):
        r=self.client.post(path,json=body,headers=self.headers(token))
        self.assertIn(r.status_code,(200,201),r.text)
        return r.json()
    def test_requires_auth(self):
        self.assertEqual(self.client.get("/v1/apps").status_code,401)
        self.assertEqual(self.client.post("/v1/tenants",json={"name":"bad"}).status_code,403)
    def test_tenant_isolation(self):
        self.assertEqual(self.client.get("/v1/apps",headers=self.headers(self.b)).json(),[])
        self.assertEqual(self.client.get(self.prefix+"/documents",headers=self.headers(self.b)).status_code,404)
        self.assertEqual(self.client.post(self.prefix+"/query",json={"question":"secret"},headers=self.headers(self.b)).status_code,404)
    def test_rag_duplicate_delete(self):
        doc={"title":"Travel policy","text":"Travel expenses must be submitted within thirty days."}
        a=self.post(self.prefix+"/documents",doc,self.a)
        b=self.post(self.prefix+"/documents",doc,self.a)
        self.assertEqual(a["id"],b["id"])
        r=self.post(self.prefix+"/query",{"question":"travel expenses"},self.a)
        self.assertIn("thirty days",r["answer"])
        self.assertEqual(r["sources"][0]["document_id"],a["id"])
        self.assertEqual(self.client.delete(self.prefix+"/documents/"+a["id"],headers=self.headers(self.b)).status_code,404)
        self.assertEqual(self.client.delete(self.prefix+"/documents/"+a["id"],headers=self.headers(self.a)).status_code,200)
        self.assertEqual(self.post(self.prefix+"/query",{"question":"travel"},self.a)["sources"],[])
    def test_viewer_denied(self):
        viewer=self.post("/v1/identities",{"role":"viewer"},self.a)["token"]
        self.assertEqual(self.client.post(self.prefix+"/documents",json={"title":"abc","text":"abc"},headers=self.headers(viewer)).status_code,403)
        self.assertEqual(self.client.get("/v1/audit",headers=self.headers(viewer)).status_code,403)
    def test_approval_and_replay(self):
        dev=self.post("/v1/identities",{"role":"developer"},self.a)["token"]
        body={"title":"Investigate synthetic issue","idempotency_key":"unique-123"}
        request=self.post(self.prefix+"/actions",body,dev)
        self.assertEqual(request,self.post(self.prefix+"/actions",body,dev))
        rid=request["id"]
        self.assertEqual(self.client.post("/v1/actions/"+rid+"/approve",headers=self.headers(dev)).status_code,403)
        self.assertEqual(self.client.post("/v1/actions/"+rid+"/approve",headers=self.headers(self.b)).status_code,404)
        approved=self.post("/v1/actions/"+rid+"/approve",{},self.a)
        self.assertEqual(approved,self.post("/v1/actions/"+rid+"/approve",{},self.a))
        self.assertEqual(approved["state"],"executed")
        self.assertEqual(self.client.post(self.prefix+"/actions",json={**body,"title":"Changed"},headers=self.headers(dev)).status_code,409)
    def test_self_approval(self):
        req=self.post(self.prefix+"/actions",{"title":"ticket","idempotency_key":"unique-456"},self.a)
        self.assertEqual(self.client.post("/v1/actions/"+req["id"]+"/approve",headers=self.headers(self.a)).status_code,403)
    def test_quota(self):
        token=self.tenant("Small",100)
        aid=self.post("/v1/apps",{"name":"Small"},token)["id"]
        r=self.client.post("/v1/apps/"+aid+"/query",json={"question":"test"},headers=self.headers(token))
        self.assertEqual(r.status_code,429)
    def test_revoke(self):
        ident=self.post("/v1/identities",{"role":"developer"},self.a)
        self.assertEqual(self.client.delete("/v1/identities/"+ident["identity_id"],headers=self.headers(self.b)).status_code,404)
        self.assertEqual(self.client.delete("/v1/identities/"+ident["identity_id"],headers=self.headers(self.a)).status_code,200)
        self.assertEqual(self.client.get("/v1/me",headers=self.headers(ident["token"])).status_code,401)
    def test_audit_scope(self):
        self.assertTrue(self.client.get("/v1/audit",headers=self.headers(self.a)).json())
        self.assertNotIn(self.app,str(self.client.get("/v1/audit",headers=self.headers(self.b)).json()))
    def test_health_and_portal(self):
        for route in ("/","/healthz","/readyz","/metrics"):
            self.assertEqual(self.client.get(route).status_code,200)
    def test_provider_failure(self):
        class Failing:
            model="failure"
            def answer(self,*args): raise ProviderError()
        with TestClient(create_app(self.path,"test-bootstrap",Failing())) as client:
            r=client.post(self.prefix+"/query",json={"question":"test"},headers=self.headers(self.a))
            self.assertEqual(r.status_code,503)

if __name__=="__main__": unittest.main()
