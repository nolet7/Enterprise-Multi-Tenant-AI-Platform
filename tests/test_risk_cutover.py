"""Risk cutover preserves historical department records and creates only requested resources."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from scripts import onboard_departments, seed_risk_agent
from scripts.prepare_gcp_features import DEPARTMENTS
from scripts.activate_gcp_features import worker_values

class RiskCutoverTests(unittest.TestCase):
    def test_add_only_risk(self):
        calls=[]
        def fake_api(base,method,path,token=None,data=None):
            calls.append((method,path,data))
            if path=="/readyz": return {"status":"ready"}
            if path=="/v1/tenants": return {"tenant_id":"a"*32,"token":"admin"}
            if path=="/v1/identities": return {"token":data["role"],"identity_id":data["role"]}
            if path=="/v1/apps" and method=="POST": return {"id":"b"*32}
            if path=="/v1/apps": return [{"id":"b"*32}]
            return {}
        with tempfile.TemporaryDirectory() as tmp:
            folder=Path(tmp)
            legacy=folder/"maint.json"
            legacy.write_text('{"historical":true}')
            argv=["onboard_departments","--department","risk","--output",tmp,"--apply"]
            with patch("sys.argv",argv),patch.dict("os.environ",{"BOOTSTRAP_TOKEN":"fake"}),patch.object(onboard_departments,"api",fake_api):
                onboard_departments.main()
                with self.assertRaises(SystemExit): onboard_departments.main()
            self.assertEqual(legacy.read_text(),'{"historical":true}')
            self.assertEqual(json.loads((folder/"risk.json").read_text())["status"],"created")
            self.assertEqual([d["name"] for m,p,d in calls if m=="POST" and p=="/v1/tenants"],["Enterprise Risk Management"])

    def test_existing_risk_agent_not_mutated(self):
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp,"risk.json").write_text(json.dumps({"slug":"risk","status":"created","tenant_id":"a"*32,"app_id":"b"*32,"developer":{"token":"fake"}}))
            calls=[]
            def fake_api(base,method,path,token=None,data=None):
                calls.append(method)
                if path=="/v1/apps": return [{"id":"b"*32,"name":"Risk Intelligence"}]
                if path=="/v1/models": return [{"id":"local-evidence"}]
                return [{"name":"Enterprise Risk Copilot"}]
            with patch("sys.argv",["seed_risk_agent","--credentials",tmp,"--apply"]),patch.object(seed_risk_agent,"api",fake_api):
                with self.assertRaises(SystemExit): seed_risk_agent.main()
            self.assertEqual(calls,["GET","GET","GET"])

    def test_legacy_worker_is_preserved(self):
        self.assertIn("risk",DEPARTMENTS)
        self.assertNotIn("maint",DEPARTMENTS)
        item={"tenant_id":"a"*32,"service_account":"worker@example","subscription":"projects/p/subscriptions/s"}
        values={}
        worker_values(values,{**{s:item for s in DEPARTMENTS},"maint":item},True)
        self.assertIn("maint",values["ingestion"]["workers"])
        self.assertIn("risk",values["ingestion"]["workers"])

if __name__=="__main__": unittest.main()
