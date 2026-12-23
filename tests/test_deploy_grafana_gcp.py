import json
import unittest
from unittest.mock import patch
from scripts import deploy_grafana_gcp as g

S = dict(project_id="lab-project",region="us-central1",cluster_name="lsk-ai",namespace="lsk-platform")

class GrafanaDeployTests(unittest.TestCase):
    def test_private_storage_and_no_application_resources(self):
        resources=g.manifest(S,"standard-rwo")
        self.assertTrue(all(x["metadata"]["namespace"]==g.NS for x in resources))
        self.assertEqual(next(x for x in resources if x["kind"]=="Service")["spec"]["type"],"ClusterIP")
        dep=next(x for x in resources if x["kind"]=="Deployment")["spec"]
        self.assertEqual(dep["replicas"],1)
        self.assertEqual(dep["strategy"]["type"],"Recreate")
        self.assertFalse(dep["template"]["spec"]["automountServiceAccountToken"])
        self.assertEqual(next(x for x in resources if x["kind"]=="PersistentVolumeClaim")["spec"]["resources"]["requests"]["storage"],"5Gi")
        self.assertFalse(any(x["kind"]=="Secret" for x in resources))

    def test_scope_in_every_existing_target(self):
        scope=g.metric_scope(S)
        ds=g.dashboards(S)
        self.assertEqual(set(ds),{"finops.json","platform.json"})
        for content in ds.values():
            for panel in json.loads(content)["panels"]:
                for target in panel["targets"]:
                    self.assertIn(scope,target["expr"])
        self.assertEqual(g.scope_expression('platform_a{status="200"} + platform_b',scope),
                         'platform_a{'+scope+',status="200"} + platform_b{'+scope+'}')

    def test_sync_token_secret_reference(self):
        cron=g.sync_manifest(S["project_id"])
        self.assertEqual(cron["spec"]["schedule"],"*/10 * * * *")
        self.assertEqual(cron["spec"]["concurrencyPolicy"],"Forbid")
        pod=cron["spec"]["jobTemplate"]["spec"]["template"]["spec"]
        self.assertEqual(pod["serviceAccountName"],g.SYNC)
        self.assertEqual(pod["containers"][0]["env"][0]["valueFrom"]["secretKeyRef"]["name"],g.SYNC)

    def test_no_remote_url(self):
        with patch.object(g.HTTP,"open") as send:
            for url in ("https://external.example:3000","http://localhost:3000","http://127.0.0.1:3000/path","http://127.0.0.1:3000/?x=y"):
                with self.assertRaises(ValueError):
                    g.grafana(url,"/api/datasources","secret")
            send.assert_not_called()

    def test_no_valid_project_injection(self):
        with self.assertRaises(ValueError):
            g.metric_scope({**S,"namespace":'foo"bar'})

if __name__=="__main__":
    unittest.main()
