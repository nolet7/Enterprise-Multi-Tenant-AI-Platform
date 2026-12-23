import unittest
from datetime import timedelta
from types import SimpleNamespace
from scripts.load_smoke import acceptance_failures
from scripts.enterprise_lab_acceptance import billing_config, deployment_status, check_report, now
from scripts.prepare_gcp_features import DEPARTMENTS

class AcceptanceTests(unittest.TestCase):
    def test_config(self):
        args=("ai-platform-lab-509800","ai-platform-lab-509800.billing.gcp_billing_export_resource_v1_ABC_DEF","invoice-example","reports-example",10**9)
        self.assertEqual(billing_config(*args)["max_bytes"],10**9)
        for invalid in [(*args[:3],args[2],args[4]),(args[0],"fake.table.bad",*args[2:]),(*args[:4],0)]:
            with self.assertRaises(ValueError):
                billing_config(*invalid)

    def test_inventory_requires_all_eight_and_two_api_replicas(self):
        def item(name,count):
            return {"metadata":{"name":name,"generation":1},"spec":{"replicas":count},
                    "status":{"availableReplicas":count,"updatedReplicas":count,"observedGeneration":1}}
        items=[item("lsk-platform",2)]+[item("lsk-worker-"+slug,1) for slug in DEPARTMENTS]
        self.assertTrue(all(r["ready"] for r in deployment_status(items).values()))
        self.assertFalse(deployment_status(items[:-1])["lsk-worker-"+DEPARTMENTS[-1]]["ready"])
        self.assertFalse(deployment_status([item("lsk-platform",1)])["lsk-platform"]["ready"])
        items[0]["status"]["updatedReplicas"]=1
        self.assertFalse(deployment_status(items)["lsk-platform"]["ready"])

    def test_load_thresholds_fail_short_run(self):
        args=SimpleNamespace(min_duration=1800,min_rps=50,max_p95_ms=500,max_p99_ms=1000)
        record={"seconds":1800,"requests_per_second":80,"p95_ms":300,"p99_ms":900}
        self.assertEqual(acceptance_failures(record,args),[])
        self.assertEqual(acceptance_failures({**record,"seconds":60,"p99_ms":1500},args),["min_duration","max_p99_ms"])

    def test_billing_fresh_and_correlated(self):
        started=now()-timedelta(seconds=5)
        record={"month":"2026-12","currency":"USD","generated_at":now().isoformat(),
                "by_service":[{"provider":"gcp"}],"invoice_total":"0.25","validation_run_id":"job-a"}
        self.assertFalse(check_report(record,"2026-12",started,"job-a")["invoice_completeness_verified"])
        for edit in [{"validation_run_id":"other"},{"by_service":[]},{"generated_at":(started-timedelta(seconds=1)).isoformat()},{"month":"2026-11"}]:
            with self.assertRaises(ValueError):
                check_report({**record,**edit},"2026-12",started,"job-a")

if __name__=="__main__":
    unittest.main()
