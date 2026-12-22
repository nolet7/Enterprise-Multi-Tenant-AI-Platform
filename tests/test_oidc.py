import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
import jwt
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient
from platform_app.auth import OIDCVerifier
from platform_app.main import create_app

class OIDCAndRateTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.private=rsa.generate_private_key(public_exponent=65537,key_size=2048)
        key=self.private.public_key()
        keys=SimpleNamespace(get_signing_key_from_jwt=lambda token:SimpleNamespace(key=key))
        self.verifier=OIDCVerifier("https://issuer.example","platform","https://issuer.example/jwks",keys)
        self.client=TestClient(create_app(Path(self.tmp.name)/"test.db","bootstrap",verifier=self.verifier,requests_per_minute=1))
        self.h=lambda t:{"Authorization":"Bearer "+t}
        self.tenant=self.client.post("/v1/tenants",headers=self.h("bootstrap"),json={"name":"finance"}).json()
        self.admin=self.tenant["token"]
        self.binding={"tenant_id":self.tenant["tenant_id"],"subject":"alice","role":"viewer"}
    def tearDown(self): self.client.close(); self.tmp.cleanup()
    def token(self,**kw):
        return jwt.encode({"iss":"https://issuer.example","aud":"platform","sub":"alice","exp":int(time.time())+120,**kw},self.private,algorithm="RS256")
    def test_oidc_verifies_and_maps(self):
        self.assertEqual(self.client.post("/v1/oidc-bindings",headers=self.h(self.admin),json=self.binding).status_code,403)
        result=self.client.post("/v1/oidc-bindings",headers=self.h("bootstrap"),json=self.binding)
        self.assertEqual(result.status_code,201,result.text)
        good=self.client.get("/v1/me",headers=self.h(self.token(tenant="untrusted"))).json()
        self.assertEqual(good["tenant"],self.tenant["tenant_id"])
        self.assertEqual(good["role"],"viewer")
        for bad in (self.token(aud="wrong"),self.token(iss="wrong"),self.token(exp=1),self.token(sub="unbound")):
            self.assertEqual(self.client.get("/v1/me",headers=self.h(bad)).status_code,401)
        self.assertEqual(self.client.delete("/v1/identities/"+result.json()["identity_id"],headers=self.h(self.admin)).status_code,200)
        self.assertEqual(self.client.get("/v1/me",headers=self.h(self.token())).status_code,401)
    def test_rate_is_tenant_scoped(self):
        aid=self.client.post("/v1/apps",headers=self.h(self.admin),json={"name":"x"}).json()["id"]
        path="/v1/apps/"+aid+"/query"
        self.assertEqual(self.client.post(path,headers=self.h(self.admin),json={"question":"one"}).status_code,200)
        self.assertEqual(self.client.post(path,headers=self.h(self.admin),json={"question":"two"}).status_code,429)
    def test_rejected_action_cannot_execute(self):
        dev=self.client.post("/v1/identities",headers=self.h(self.admin),json={"role":"developer"}).json()["token"]
        aid=self.client.post("/v1/apps",headers=self.h(dev),json={"name":"x"}).json()["id"]
        rid=self.client.post("/v1/apps/"+aid+"/actions",headers=self.h(dev),json={"title":"synthetic","idempotency_key":"reject-me"}).json()["id"]
        self.assertEqual(self.client.post("/v1/actions/"+rid+"/reject",headers=self.h(self.admin)).json()["state"],"rejected")
        self.assertEqual(self.client.post("/v1/actions/"+rid+"/approve",headers=self.h(self.admin)).status_code,409)
