import json
import tempfile
import unittest
from pathlib import Path
from scripts.activate_gcp_features import worker_values, policy_with_trace, secret
from scripts.prepare_gcp_features import DEPARTMENTS, tenants
from scripts.reconcile_openrouter import confirmed_micros
from platform_app.db import Database
from platform_app.finops import FinOps

class CompletionFeatures(unittest.TestCase):
    def test_policy_preserves_model(self):
        self.assertEqual(policy_with_trace({"external_allowed":True,"allowed_models":["gemini","embedding"]})["allowed_models"],
                         ["gemini","embedding","langsmith-metadata"])
        with self.assertRaises(ValueError): policy_with_trace({"external_allowed":False,"allowed_models":[]})

    def test_worker_merge_and_cutover(self):
        v={"ingestion":{"workers":{"maint":{"maxReplicas":2}}}}
        item={"tenant_id":"a"*32,"service_account":"worker@example.com","subscription":"projects/a/subscriptions/b"}
        with self.assertRaises(ValueError): worker_values(v,{"maint":item},True)
        worker_values(v,{"maint":item})
        self.assertEqual(v["ingestion"]["workers"]["maint"]["maxReplicas"],2)
        worker_values(v,{s:item for s in DEPARTMENTS},True)
        self.assertTrue(v["ingestion"]["workerOnly"])

    def test_mapping_validation(self):
        with tempfile.TemporaryDirectory() as tmp:
            d=Path(tmp)
            for slug in ("maint","hr"):
                (d/f"{slug}.json").write_text(json.dumps({"slug":slug,"status":"created","tenant_id":"a"*32}))
            self.assertEqual(tenants(d,["maint"]),{"maint":"a"*32})
            with self.assertRaises(ValueError): tenants(d,["maint","hr"])

    def test_cost_generation_match(self):
        event={"generation_id":"gen-abc","model":"gemini"}
        self.assertEqual(confirmed_micros(event,{"id":"gen-abc","model":"gemini","total_cost":"0.0000424"}),43)
        self.assertEqual(confirmed_micros(event,{"id":"gen-abc","model":"gemini","total_cost":0}),0)
        for record in ({"id":"wrong","model":"gemini","total_cost":0},{"id":"gen-abc","model":"gemini","total_cost":None}):
            with self.assertRaises(ValueError): confirmed_micros(event,record)

    def test_secret_does_not_put_key_in_metadata(self):
        s=secret("x","TOKEN","sensitive",{"tenant":"t"})
        self.assertNotIn("sensitive",json.dumps(s))
        with self.assertRaises(ValueError): secret("x","TOKEN","")

    def test_correlation_persisted_with_cost(self):
        with tempfile.TemporaryDirectory() as tmp:
            db=Database(Path(tmp)/"test.db")
            f=FinOps(db,{"inference:route":{"version":"test","provider":"openai","model":"model",
                       "input_micros_per_million":100000,"output_micros_per_million":400000}},False)
            with db.write("t") as c:
                c.execute("INSERT INTO tenants VALUES ('t','test',100)")
                c.execute("INSERT INTO applications VALUES ('t','a','app')")
                eid,_=f.reserve(c,"t","a","inference","route","openai","model",1000,100)
            f.settle("t",eid,10,10,"gen-test",None)
            with db.connect("t") as c:
                row=c.execute("SELECT generation_id,error_kind FROM provider_call_details WHERE tenant=? AND event_id=?",("t",eid)).fetchone()
                self.assertEqual(row["generation_id"],"gen-test")
                self.assertIsNone(row["error_kind"])
            self.assertIsNone(f.settle("t",eid,10,10,"gen-other",None))

if __name__=="__main__": unittest.main()
