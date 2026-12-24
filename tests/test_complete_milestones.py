import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from scripts.complete_milestones import load, approved_cidr, confirm_plan, DEFAULT
from scripts.configure_milestone_billing import validate, verify_render, PROJECT
from scripts.sandbox_governance import expect_denial
from scripts.verify_account_disablement import status_only

class CompletionTests(unittest.TestCase):
    def test_config_valid_and_live_sandbox_rejected(self):
        self.assertEqual(load(DEFAULT)["sandbox_project"],"lsk-drill-lateef-509800")
        c=json.loads(DEFAULT.read_text());c["sandbox_project"]=PROJECT
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"config.json";p.write_text(json.dumps(c))
            with self.assertRaises(ValueError):load(p)

    def test_cidr_restrictions(self):
        self.assertEqual(approved_cidr("8.8.8.8/32"),"8.8.8.8/32")
        for invalid in ("0.0.0.0/0","192.168.1.2/32","::/128","8.8.0.0/16"):
            with self.assertRaises(ValueError):approved_cidr(invalid)

    def test_exact_confirmation(self):
        from scripts.deploy_enterprise import Blocked
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"plan.json";p.write_text(json.dumps({"plan_sha256":"a"*64}))
            with patch("builtins.input",return_value=""):
                with self.assertRaises(Blocked):confirm_plan(p)
            with patch("builtins.input",return_value="a"*64):
                self.assertEqual(confirm_plan(p),"a"*64)

    def test_finops_plan_boundaries(self):
        def plan(addr,actions,project=PROJECT):
            return {"variables":{"project_id":{"value":project}},"resource_changes":[{"address":addr,"mode":"managed","change":{"actions":actions}}]}
        validate(plan("google_service_account.finops[0]",["create"]))
        for addr,actions in (("google_sql_database_instance.main",["update"]),("google_service_account.finops[0]",["delete"]),("google_service_account.finops[0]",["delete","create"])):
            with self.assertRaises(ValueError):validate(plan(addr,actions))
        with self.assertRaises(ValueError):validate(plan("google_service_account.finops[0]",["create"],"wrong"))

    def test_helm_only_new_reporter(self):
        old={("Deployment","lsk-platform"):{"spec":"old"}}
        added={**old,("CronJob","lsk-platform-finops-report"):{"spec":"cron"}}
        verify_render(old,added)
        added[("Deployment","lsk-platform")]={"spec":"new"}
        with self.assertRaises(ValueError):verify_render(old,added)

    def test_denial_is_not_any_error(self):
        def denied():raise RuntimeError("GET /x: HTTP 403")
        expect_denial(denied,403)
        with self.assertRaises(RuntimeError):expect_denial(denied,404)
        with self.assertRaises(ValueError):expect_denial(lambda:None,403)

    def test_empty_keycloak_response(self):
        status_only((204,{},b""),204)
        with self.assertRaises(ValueError):status_only((403,{},b""),204)

if __name__=="__main__":unittest.main()
