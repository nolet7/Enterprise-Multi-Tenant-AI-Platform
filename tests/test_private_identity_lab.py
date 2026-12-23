import tempfile
import unittest
from pathlib import Path

from scripts.run_private_identity_lab import realm,users,config,STUDIO,ISSUER,LoginForm
from scripts.finalize_enterprise_milestones import status


class PrivateIdentityTests(unittest.TestCase):
    def test_realm(self):
        template=realm(STUDIO)
        self.assertEqual(template["users"],[])
        client=template["clients"][0]
        self.assertTrue(client["publicClient"])
        self.assertTrue(client["standardFlowEnabled"])
        self.assertFalse(client["directAccessGrantsEnabled"])
        self.assertFalse(client["implicitFlowEnabled"])
        self.assertEqual(client["redirectUris"],[STUDIO])
        self.assertEqual(client["attributes"]["pkce.code.challenge.method"],"S256")
        self.assertEqual(len(template["groups"]),8)
        records=users()
        self.assertEqual(len(records),24)
        self.assertEqual(len({u["credentials"][0]["value"] for u in records}),24)
        with self.assertRaises(ValueError):
            realm("http://unsafe.example/")
    def test_only_private_network(self):
        c=config("lskdrill0123456789ab",Path("/tmp/example"),"fixture")
        self.assertTrue(c["networks"]["lab"]["internal"])
        for service in c["services"].values():
            self.assertNotIn("ports",service)
            self.assertNotIn("env_file",service)
            self.assertEqual(service["networks"],["lab"])
        env=c["services"]["platform"]["environment"]
        self.assertEqual(env["OIDC_ISSUER"],ISSUER)
        self.assertEqual(env["LAB_PASSWORD_LOGIN"],"0")
    def test_login_form(self):
        p=LoginForm()
        p.feed('<form id="kc-form-login" action="https://keycloak:8443/path?a=1&amp;b=2">')
        self.assertTrue(p.action.endswith("a=1&b=2"))
    def test_cloud_objects_and_stage(self):
        from scripts.deploy_private_keycloak import objects, profile
        from scripts.enable_enterprise_access import merge_access
        c={"id_host":"id.corp.test","studio_host":"agents.corp.test",
           "ingress_class":"lsk-private","ingress_namespace":"lsk-ingress","tls_secret":"keycloak-tls",
           "database_host":"db.corp.test","database_secret":"keycloak-db","bootstrap_secret":"keycloak-bootstrap",
           "image":"quay.io/keycloak/keycloak@sha256:"+"a"*64}
        items=objects(c)
        svc=next(o for o in items if o["kind"]=="Service")
        self.assertEqual(svc["spec"]["type"],"ClusterIP")
        deploy=next(o for o in items if o["kind"]=="Deployment")
        env=deploy["spec"]["template"]["spec"]["containers"][0]["env"]
        self.assertIn("sslmode=verify-full",next(e["value"] for e in env if e["name"]=="KC_DB_URL"))
        values={"postgres":{"enabled":True},"cloudSql":{"enabled":True},
                "scale":{"labPasswordLogin":True},"enterpriseAccess":{"enabled":False}}
        staged=merge_access(values,profile(c),stage=True)
        self.assertTrue(staged["scale"]["labPasswordLogin"])
        self.assertFalse(staged["enterpriseAccess"]["enabled"])
        self.assertTrue(staged["enterpriseAccess"]["verifierOnly"])
        result=merge_access(staged,profile(c))
        self.assertFalse(result["scale"]["labPasswordLogin"])
        self.assertFalse(result["enterpriseAccess"]["verifierOnly"])
        self.assertTrue(result["enterpriseAccess"]["enabled"])
        with self.assertRaises(ValueError):
            objects({**c,"image":"quay.io/keycloak/keycloak:latest"})
    def test_cloud_sql_proxy_is_loopback_and_dedicated(self):
        from scripts.deploy_private_keycloak import objects
        config={"id_host":"id.corp.test","studio_host":"agents.corp.test",
           "ingress_class":"lsk-private","ingress_namespace":"lsk-ingress","tls_secret":"keycloak-tls",
           "database_secret":"keycloak-db","bootstrap_secret":"keycloak-bootstrap",
           "image":"quay.io/keycloak/keycloak@sha256:"+"a"*64,
           "cloud_sql_connection":"ai-platform-lab-509800:us-central1:lsk-ai",
           "proxy_image":"gcr.io/cloud-sql-connectors/cloud-sql-proxy@sha256:"+"b"*64,
           "service_account":"lsk-keycloak"}
        pod=next(o for o in objects(config) if o["kind"]=="Deployment")["spec"]["template"]["spec"]
        self.assertEqual(pod["serviceAccountName"],"lsk-keycloak")
        self.assertIn("--private-ip",pod["initContainers"][0]["args"])
        self.assertIn("--address=127.0.0.1",pod["initContainers"][0]["args"])
        self.assertNotIn("dbca",[x["name"] for x in pod["volumes"]])
        env={e["name"]:e.get("value") for e in pod["containers"][0]["env"]}
        self.assertEqual(env["KC_DB_URL"],"jdbc:postgresql://127.0.0.1:5432/keycloak?sslmode=disable")
        with self.assertRaises(ValueError):
            objects({**config,"service_account":"lsk-runtime"})
    def test_db_provisioning_secret_and_program(self):
        from scripts.prepare_keycloak_cloud_sql import secret, PROVISION
        import base64
        doc=secret("test", "lsk-identity", {"password":"synthetic"})
        self.assertEqual(doc["metadata"]["namespace"],"lsk-identity")
        self.assertEqual(base64.b64decode(doc["data"]["password"]).decode(),"synthetic")
        compile(PROVISION,"<provision>","exec")
        self.assertIn("NOBYPASSRLS",PROVISION)
        self.assertIn("has_table_privilege",PROVISION)

    def test_private_ingress_rejects_public_exposure(self):
        from scripts.deploy_private_ingress import values,validate_render,ANNOTATION
        v=values(["10.0.0.0/24"])
        self.assertEqual(v["service"]["annotations"][ANNOTATION],"Internal")
        self.assertNotIn("type",v["service"])
        self.assertEqual(v["service"]["spec"]["type"],"LoadBalancer")
        svc={"kind":"Service","metadata":{"name":"private","annotations":{ANNOTATION:"Internal"}},
             "spec":{"type":"LoadBalancer","ports":[{"port":443}],"loadBalancerSourceRanges":["10.0.0.0/24"]}}
        cls={"kind":"IngressClass","metadata":{"name":"lsk-private"}}
        self.assertEqual(validate_render([svc,cls],["10.0.0.0/24"]),"private")
        svc["metadata"]["annotations"]={}
        with self.assertRaises(ValueError):
            validate_render([svc,cls],["10.0.0.0/24"])
        with self.assertRaises(ValueError):
            values(["0.0.0.0/0"])
    def test_signed_pin_scope(self):
        from scripts.verify_signed_release import pins
        image="test@sha256:"+"a"*64
        item={"metadata":{"name":"lsk-platform"},"spec":{"template":{"spec":{"containers":[{"name":"platform","image":image}]}}}}
        matched=pins([item],image)
        self.assertTrue(matched["lsk-platform"])
        self.assertFalse(matched["lsk-worker-risk"])
        self.assertEqual(len(matched),9)
    def test_subject_mapping(self):
        from scripts.bind_enterprise_subjects import validate
        r={"department":"hr","role":"viewer","subject":"id-123"}
        self.assertEqual(validate([r]),[r])
        with self.assertRaises(ValueError):
            validate([r,{**r,"department":"risk"}])
    def test_evidence_does_not_promote_local_to_live(self):
        import json
        with tempfile.TemporaryDirectory() as tmp:
            folder=Path(tmp)
            (folder/"identity-local.json").write_text(json.dumps({"identity_probe_pass":True,"cleanup_pass":True,
                "tls_verified":True,"wrong_pkce_rejected":True,"cross_tenant_denials":56}))
            result=status(folder,"project","a"*40)
            self.assertEqual(result["gates"]["local_oidc"]["status"],"observed")
            self.assertEqual(result["gates"]["live_sso"]["status"],"pending")
            self.assertFalse(result["production_certified"])


if __name__=="__main__":
    unittest.main()
