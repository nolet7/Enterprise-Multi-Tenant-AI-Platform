import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch, Mock
from scripts import deploy_enterprise as d

class DeploymentAutomationTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.folder=Path(self.tmp.name)
        self.sha="a"*40
        self.pipeline=d.Pipeline(d.PROJECT,self.sha,self.folder)

    def test_windows_user_site_preserved_without_provider_credentials(self):
        env = d.governance_environment({
            "APPDATA": r"C:\Users\operator\AppData\Roaming",
            "LOCALAPPDATA": r"C:\Users\operator\AppData\Local",
            "USERPROFILE": r"C:\Users\operator",
            "PYTHONUSERBASE": r"C:\python-user",
            "PATH": "python-path",
            "DATABASE_URL": "production",
            "OPENROUTER_API_KEY": "private",
            "GOOGLE_APPLICATION_CREDENTIALS": "private",
            "PYTHONPATH": "external-code",
        })
        self.assertEqual(set(env), {"APPDATA","LOCALAPPDATA","USERPROFILE","PYTHONUSERBASE","PATH"})

    @patch.object(d, "state")
    @patch.object(d, "review_checklist")
    @patch.object(d, "local_governance")
    def test_governance_only_avoids_cloud_checks(self, governance, checklist, state):
        governance.return_value = None
        with patch.object(d,"PRIVATE",self.folder), patch("sys.argv",["deploy_enterprise","governance","--release-sha",self.sha]):
            # The default Pipeline folder is bound at import; use a fresh local pipeline
            # for the initial status read as well.
            with patch.object(d,"Pipeline",side_effect=lambda project,sha,folder=None: self.pipeline):
                d.main()
        state.assert_not_called()
        governance.assert_called_once_with(d.PROJECT, self.sha)
        checklist.assert_called_once_with(d.PROJECT, self.sha)
        self.assertEqual(self.pipeline.rows["governance_regressions"]["status"],"observed")

    def test_resume_billable_operation_exact_config_only(self):
        run=Mock(return_value={})
        self.assertTrue(self.pipeline.step("capacity",run,once={"duration":1800}))
        resumed=d.Pipeline(d.PROJECT,self.sha,self.folder)
        self.assertTrue(resumed.step("capacity",run,once={"duration":1800}))
        self.assertFalse(resumed.step("capacity",run,once={"duration":3600}))
        run.assert_called_once()

    def test_blocked_prerequisite_can_resume(self):
        run=Mock(side_effect=d.Blocked("Missing approved configuration"))
        self.assertFalse(self.pipeline.step("dr",run,once={}))
        self.assertEqual(self.pipeline.rows["dr"]["status"],"blocked")
        self.assertTrue(self.pipeline.step("dr",lambda:None,once={"project":"test-sandbox"}))

    def test_failed_mutation_not_retried(self):
        run=Mock(side_effect=RuntimeError("Sensitive failure body"))
        self.assertFalse(self.pipeline.step("restore",run,once={"target":"lsk-drill-target"}))
        self.assertFalse(self.pipeline.step("restore",run,once={"target":"lsk-drill-target"}))
        run.assert_called_once()
        self.assertNotIn("Sensitive",self.pipeline.path.read_text())

    def test_corrupt_journal_refused(self):
        self.pipeline.checkpoint()
        self.pipeline.path.write_text("{invalid")
        with self.assertRaises(ValueError):
            d.Pipeline(d.PROJECT,self.sha,self.folder)

    def test_lock_refuses_concurrent_execution(self):
        with d.lock(self.folder/"lock"):
            with self.assertRaises(d.Blocked):
                with d.lock(self.folder/"lock"):
                    self.fail("Unexpected second lock")
        self.assertFalse((self.folder/"lock").exists())

    def test_config_rejects_live_project_drills(self):
        path=self.folder/"config.json"
        path.write_text(json.dumps({"dr":{"project":d.PROJECT}}))
        with self.assertRaises(ValueError):
            d.load_config(path,d.PROJECT)
        with self.assertRaises(d.Blocked):
            d.sandbox_args({"project":d.PROJECT},d.PROJECT)

    def test_capacity_rejects_nonfinite_threshold(self):
        row=dict(project="sandbox-test-123",region="us-central1",cluster="lsk-drill-capacity",
                 namespace="lsk-drill-capacity",bootstrap_secret="test",duration=1800,
                 min_rps=float("nan"),max_p95_ms=100,max_p99_ms=200,concurrency=8)
        with self.assertRaises(ValueError):
            d.sandbox_args(row,d.PROJECT)

    @patch.object(d,"read",return_value={"project":d.PROJECT,"release_sha":"a"*40,
                                      "attestation_verified":True,"signed_deployed_spec_verified":False})
    @patch.object(d,"call")
    def test_signed_candidate_not_deployed_fails(self,call,read):
        with self.assertRaises(ValueError):
            d.verify_release(d.PROJECT,self.sha)

    @patch.object(d,"billing_discover",return_value={"detailed_export_tables":[]})
    @patch.object(d,"call")
    def test_missing_billing_export_never_runs_job(self,call,discover):
        a=Mock(project=d.PROJECT,billing_run=True)
        with self.assertRaises(d.Blocked):
            d.billing(a,{},None,{})
        call.assert_not_called()

    @patch("scripts.setup_rtellus_sso.helm_values",return_value={"enterpriseAccess":{"enabled":True}})
    @patch.object(d,"call")
    def test_enabled_sso_never_cutover_again(self,call,values):
        d.sso(Mock(project=d.PROJECT,release_sha=self.sha,sso_cutover=True),{},None)
        call.assert_called_once_with("scripts.setup_rtellus_sso","verify","--project",d.PROJECT,
                                     "--release-sha",self.sha)

if __name__=="__main__":
    unittest.main()
