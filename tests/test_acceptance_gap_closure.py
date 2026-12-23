import json
import tempfile
import unittest
from datetime import datetime,timezone
from decimal import Decimal
from pathlib import Path
from scripts.verify_release_ci import successful_run
from scripts.record_enterprise_review import GATES,digest,verify_record
from scripts.finalize_enterprise_milestones import status
from scripts.verify_live_sso import validate_accounts,ROLES
from scripts.prepare_gcp_features import DEPARTMENTS
from scripts.verify_finops_reconciliation import compare

class GapTests(unittest.TestCase):
    def test_latest_ci_cannot_be_replaced_with_older_success(self):
        sha="a"*40
        first={"headSha":sha,"event":"push","createdAt":"2026-12-22","databaseId":1,"attempt":1,"status":"completed","conclusion":"success","url":"https://github.com/run/1"}
        self.assertIsNotNone(successful_run([first],sha))
        self.assertIsNone(successful_run([first,{**first,"attempt":2,"conclusion":"failure"}],sha))
        self.assertIsNone(successful_run([first],"b"*40))
    def test_signed_gate_needs_both_exact_ci_and_signature(self):
        with tempfile.TemporaryDirectory() as t:
            folder=Path(t);sha="a"*40;base={"project":"test","release_sha":sha}
            (folder/"release-ci-verification.json").write_text(json.dumps({**base,"commit_specific_ci_verified":True,"workflows":{"ci.yml":{"id":1},"gcp-validation.yml":{"id":2}}}))
            self.assertEqual(status(folder,"test",sha)["gates"]["signed_provenance"]["status"],"pending")
            (folder/"signed-release-verification.json").write_text(json.dumps({**base,"attestation_verified":True,"signed_deployed_spec_verified":False}))
            self.assertEqual(status(folder,"test",sha)["gates"]["signed_provenance"]["status"],"observed")
            self.assertEqual(status(folder,"test",sha)["gates"]["signed_deployed_spec"]["status"],"pending")
    def test_review_bound_to_artifacts_and_release(self):
        with tempfile.TemporaryDirectory() as t:
            folder=Path(t);file=folder/"report.txt";file.write_text("synthetic test evidence")
            sha="a"*40;gate="security_review"
            r={"project":"test","release_sha":sha,"gate":gate,"decision":"accepted","reviewer":"reviewer","operator":"operator","change_reference":"TEST-1","reviewed_at":datetime.now(timezone.utc).isoformat(),"checks":{k:{"artifact":file.name,"sha256":digest(file)} for k in GATES[gate]}}
            path=folder/"reviews"/sha;path.mkdir(parents=True);(path/(gate+".json")).write_text(json.dumps(r))
            self.assertTrue(verify_record(r,"test",sha,gate,folder))
            self.assertEqual(status(folder,"test",sha)["gates"][gate]["status"],"review_recorded")
            self.assertFalse(status(folder,"test",sha)["production_certified"])
            self.assertFalse(verify_record({**r,"reviewer":"OPERATOR"},"test",sha,gate,folder))
            self.assertFalse(verify_record(r,"test","b"*40,gate,folder))
            file.write_text("modified")
            self.assertEqual(status(folder,"test",sha)["gates"][gate]["status"],"pending")
    def test_live_browser_technical_evidence_not_review(self):
        with tempfile.TemporaryDirectory() as t:
            folder=Path(t);sha="a"*40
            (folder/"live-sso-verification.json").write_text(json.dumps({"project":"test","release_sha":sha,"browser_login_pass":True,"tls_verified":True,"password_login_disabled":True,"tenant_role_matches":24,"cross_tenant_denials":56}))
            self.assertEqual(status(folder,"test",sha)["gates"]["live_sso"]["status"],"technical_observed")
            self.assertEqual(status(folder,"test","b"*40)["gates"]["live_sso"]["status"],"pending")
    def test_browser_exact_account_matrix(self):
        rows=[{"department":d,"role":r,"username":d+"-"+r,"password":"synthetic"} for d in DEPARTMENTS for r in ROLES]
        self.assertEqual(len(validate_accounts(rows)),24)
        with self.assertRaises(ValueError):validate_accounts(rows[:-1]+[rows[0]])
    def test_pitr_timestamp_requires_past_utc(self):
        from scripts.run_managed_pitr import recovery_time
        self.assertEqual(recovery_time("2020-01-01T00:00:00Z").year,2020)
        with self.assertRaises(ValueError):recovery_time("2020-01-01")
        with self.assertRaises(ValueError):recovery_time("2999-01-01T00:00:00Z")
    def test_finops_requires_all_actual_providers(self):
        r={"month":"2026-12","currency":"USD","invoice_total":"10.01","by_service":[{"provider":"gcp","net_cost_usd":"10.00"},{"provider":"openrouter","net_cost_usd":"0.01"}]}
        e={"month":"2026-12","currency":"USD","totals":{"gcp":{"usd":"10.00","reference":"invoice A"},"openrouter":{"usd":"0.02","reference":"invoice B"}}}
        self.assertTrue(compare(r,e,Decimal("0.01"))["openrouter"]["within_tolerance"])
        self.assertFalse(compare(r,e,Decimal("0.00"))["openrouter"]["within_tolerance"])
        with self.assertRaises(ValueError):compare(r,{**e,"totals":{"gcp":e["totals"]["gcp"]}},Decimal("0.01"))

if __name__=="__main__":unittest.main()
