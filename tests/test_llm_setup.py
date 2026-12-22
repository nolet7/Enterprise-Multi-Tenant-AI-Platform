import copy
import json
import unittest

from scripts.llm_config import ROOT, merge
from scripts.configure_department_budgets import budget_plan, local_url

class LLMSetupTests(unittest.TestCase):
    def setUp(self):
        self.profile = json.loads((ROOT/"config/models/openrouter.json").read_text())
        self.values = {
            "image": {"digest": "sha256:" + "a"*64},
            "scale": {"labPasswordLogin": True, "rateCards": {"existing": {"version": "prior"}}},
            "extraEnvFrom": [{"secretRef": {"name": "other"}}],
            "ingestion": {"workers": {"maint": {"enabled": True}}},
        }

    def test_merge_preserves_settings_and_is_repeatable(self):
        values, routes = merge(self.profile, self.values, {"other": {"type": "test"}})
        self.assertTrue(values["scale"]["labPasswordLogin"])
        self.assertIn("existing", values["scale"]["rateCards"])
        self.assertIn("other", routes)
        self.assertEqual(values["ingestion"]["workers"]["maint"], {"enabled": True})
        self.assertIn({"secretRef":{"name":"other"}}, values["extraEnvFrom"])
        before = copy.deepcopy((values, routes))
        self.assertEqual(merge(self.profile, values, routes), before)

    def test_conflict_and_mutable_image_rejected(self):
        with self.assertRaises(ValueError):
            merge(self.profile, self.values, {self.profile["route_id"]: {"type": "other"}})
        self.values["image"]["digest"] = ""
        with self.assertRaises(ValueError):
            merge(self.profile, self.values, {})

    def test_invalid_rate_rejected(self):
        self.profile["rate_card"]["input_micros_per_million"] = -1
        with self.assertRaises(ValueError):
            merge(self.profile, self.values, {})

    def test_budget_validation(self):
        cfg = json.loads((ROOT/"config/departments/lab-budgets.json").read_text())
        t, a = budget_plan(cfg)
        self.assertEqual(t["daily_micros"], 1000000)
        self.assertEqual(a["monthly_micros"], 5000000)
        cfg["defaults"]["application"]["monthly_micros"] = 10000001
        with self.assertRaises(ValueError):
            budget_plan(cfg)

    def test_local_only(self):
        self.assertEqual(local_url("http://localhost:8001/"), "http://localhost:8001")
        for url in ("https://example.com", "http://localhost@example.com", "http://localhost/policy", "http://localhost?x=1"):
            with self.assertRaises(ValueError):
                local_url(url)

if __name__ == "__main__":
    unittest.main()
