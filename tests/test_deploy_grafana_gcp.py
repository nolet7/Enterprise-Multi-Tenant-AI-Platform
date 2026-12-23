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

    def test_iam_quota_retries_only_binding(self):
        from subprocess import CompletedProcess
        throttle=CompletedProcess([],1,"",'{"code": 429, "reason": "RATE_LIMIT_EXCEEDED"}')
        ok=CompletedProcess([],0,"","")
        with patch.object(g.shutil,"which",return_value="gcloud"), patch.object(g.subprocess,"run",side_effect=[throttle,throttle,ok]) as run:
            delays=[]
            g.iam_binding("projects","add-iam-policy-binding","lab-project",sleep=delays.append,jitter=lambda a,b:0)
            self.assertEqual(delays,[65,120])
            self.assertEqual(run.call_count,3)

    def test_iam_permission_error_not_retried(self):
        from subprocess import CompletedProcess
        with patch.object(g.shutil,"which",return_value="gcloud"), patch.object(g.subprocess,"run",return_value=CompletedProcess([],1,"",'{"code":403}')) as run:
            with self.assertRaises(RuntimeError):
                g.iam_binding("projects","add-iam-policy-binding","lab-project",sleep=lambda _:self.fail("unexpected retry"))
            self.assertEqual(run.call_count,1)

    def test_iam_persistent_quota_bounded(self):
        from subprocess import CompletedProcess
        with patch.object(g.shutil,"which",return_value="gcloud"), patch.object(g.subprocess,"run",return_value=CompletedProcess([],1,"","HttpError: {'status': 429}")) as run:
            delays=[]
            with self.assertRaisesRegex(RuntimeError,"rate limit persists"):
                g.iam_binding("projects","add-iam-policy-binding","lab-project",sleep=delays.append,jitter=lambda a,b:0)
            self.assertEqual(delays,[65,120,120])
            self.assertEqual(run.call_count,4)

    def test_failed_job_returns_immediately(self):
        with patch.object(g,"get",return_value={"status":{"conditions":[{"type":"Failed","status":"True"}]}}):
            self.assertFalse(g.wait_sync_job("context","job",sleep=lambda _:self.fail("slept")))

    def test_metadata_failure_matches_only_token_denial(self):
        pods=json.dumps({"items":[{"metadata":{"name":"pod"}}]})
        with patch.object(g,"kube",side_effect=[pods,"compute: 403 Permission iam.serviceAccounts.getAccessToken denied"]):
            self.assertTrue(g.token_permission_failure("context","job"))
        with patch.object(g,"kube",side_effect=[pods,"Grafana 403 Forbidden"]):
            self.assertFalse(g.token_permission_failure("context","job"))

    def test_sync_retries_only_confirmed_permission_error(self):
        cron=g.sync_manifest(S["project_id"])
        delays=[]
        with patch.object(g,"validate_identity_link"),patch.object(g,"get",side_effect=[cron,{"data":{}}]),patch.object(g,"kube") as kube,patch.object(g,"wait_sync_job",side_effect=[False,False,True]),patch.object(g,"token_permission_failure",return_value=True):
            g.run_sync(S,"context",sleep=delays.append)
            self.assertEqual(delays,[120,300])
            self.assertEqual(sum("create" in c.args for c in kube.call_args_list),3)

    def test_sync_unknown_failure_does_not_retry(self):
        cron=g.sync_manifest(S["project_id"])
        with patch.object(g,"validate_identity_link"),patch.object(g,"get",side_effect=[cron,{"data":{}}]),patch.object(g,"kube"),patch.object(g,"wait_sync_job",return_value=False),patch.object(g,"token_permission_failure",return_value=False):
            with self.assertRaisesRegex(RuntimeError,"different reason"):
                g.run_sync(S,"context",sleep=lambda _:self.fail("slept"))

if __name__=="__main__":
    unittest.main()
