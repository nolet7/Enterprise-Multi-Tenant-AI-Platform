"""Offline tests for forward recovery and exact, separate batch review."""
from copy import deepcopy
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from scripts.automate_department_delivery import (
    reconcile, build_plan, validate_plan, approve_plan, main
)
from scripts.release_department_agents import DepartmentRelease, desired_spec
from test_department_release_cli import BUNDLE, RECORD, DOCS, Service

BASE = "http://127.0.0.1:8000"


class ReviewService(Service):
    def __call__(self, base, method, path, token, data=None):
        result = super().__call__(base, method, path, token, data)
        if method == "POST" and path.endswith("/evaluate"):
            v = int(path.split("/")[-2])
            self.eval[v]["seq"] = self.eval[v].get("seq", 0) + 1
            self.eval[v]["results"] = [{"case": 1, "passed": self.pass_evaluation}]
            return deepcopy(self.eval[v])
        return result


def client(service):
    return DepartmentRelease(BASE, {**RECORD, "tenant_id": "tenant"}, BUNDLE, DOCS, service)


class AutomationTests(unittest.TestCase):
    def pending(self):
        s = ReviewService()
        c = client(s)
        with patch("scripts.release_department_agents.existing_documents", return_value=DOCS):
            reconcile(c)
        return s, c

    def test_valid_empty_plan_successful_noop(self):
        plan = build_plan(BASE, {}, now=100)
        self.assertEqual(validate_plan(BASE, plan, {}, now=101), {})
        self.assertIsNone(approve_plan(BASE, plan, {}, now=101))
        with self.assertRaisesRegex(ValueError, "expired"):
            approve_plan(BASE, plan, {}, now=1901)
        with self.assertRaisesRegex(ValueError, "different API"):
            approve_plan("http://localhost:8000", plan, {}, now=101)

    def test_cli_empty_plan_does_not_load_credentials(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/"review.json"
            path.write_text(json.dumps(build_plan(BASE, {}, now=int(time.time()))), encoding="utf-8")
            with patch("sys.argv", ["automation", "approve", "--apply", "--plan", str(path)]):
                with patch("scripts.automate_department_delivery.make_clients") as load:
                    main()
                    load.assert_not_called()

    def test_missing_release_mapping_not_treated_as_empty(self):
        plan = build_plan(BASE, {}, now=100)
        del plan["releases"]
        with self.assertRaisesRegex(ValueError, "Missing"):
            approve_plan(BASE, plan, {}, now=101)

    def test_pending_is_preserved_without_reevaluation(self):
        s, c = self.pending()
        before = [x for x in s.calls if x[0] == "POST"]
        reconcile(c)
        self.assertEqual(before, [x for x in s.calls if x[0] == "POST"])
        self.assertNotIn("production", s.deployments)

    def test_approve_only_exact_saved_plan(self):
        s, c = self.pending()
        plan = build_plan(BASE, {"hr": c}, now=100)
        self.assertEqual(len(plan["releases"]), 1)
        self.assertEqual(plan["releases"]["hr"]["version"], 1)
        self.assertFalse(any(x[1].endswith("/review") for x in s.calls))
        approve_plan(BASE, plan, {"hr": c}, now=101)
        self.assertEqual(s.deployments["production"]["version"], 1)
        c.verify()
        before = len([x for x in s.calls if x[0] == "POST"])
        reconcile(c)
        self.assertEqual(before, len([x for x in s.calls if x[0] == "POST"]))

    def test_tampered_plan_and_expired_plan_fail(self):
        s, c = self.pending()
        plan = build_plan(BASE, {"hr": c}, now=100)
        bad = deepcopy(plan)
        bad["releases"]["hr"]["release_id"] = "wrong"
        with self.assertRaisesRegex(ValueError, "changed"):
            approve_plan(BASE, bad, {"hr": c}, now=101)
        with self.assertRaisesRegex(ValueError, "expired"):
            approve_plan(BASE, plan, {"hr": c}, now=1901)
        self.assertNotIn("production", s.deployments)

    def test_whole_batch_prevalidated_before_review(self):
        s1, c1 = self.pending()
        s2, c2 = self.pending()
        clients = {"hr": c1, "ops": c2}
        plan = build_plan(BASE, clients, now=100)
        s2.eval[1]["seq"] += 1
        with self.assertRaisesRegex(ValueError, "changed for ops"):
            approve_plan(BASE, plan, clients, now=101)
        self.assertNotIn("production", s1.deployments)
        self.assertNotIn("production", s2.deployments)

    def test_stale_production_clones_forward_not_latest_draft(self):
        s, c = self.pending()
        plan = build_plan(BASE, {"hr": c}, now=100)
        approve_plan(BASE, plan, {"hr": c}, now=101)
        old = deepcopy(s.specs[1])
        s.specs[2] = {**old, "description": "unreviewed draft"}
        s.deployments["development"]["version"] = 2
        s.knowledge += 1
        reconcile(c)
        self.assertEqual(s.specs[3], old)
        self.assertEqual(s.deployments["development"]["version"], 3)
        self.assertEqual(s.deployments["staging"]["version"], 3)
        self.assertEqual(s.deployments["production"]["version"], 1)
        self.assertEqual(s.releases[-1]["state"], "pending")
        self.assertEqual(s.releases[-1]["version"], 3)

    def test_new_knowledge_blocks_old_review(self):
        s, c = self.pending()
        plan = build_plan(BASE, {"hr": c}, now=100)
        s.knowledge += 1
        with self.assertRaisesRegex(ValueError, "stale"):
            validate_plan(BASE, plan, {"hr": c}, now=101)


if __name__ == "__main__":
    unittest.main()
