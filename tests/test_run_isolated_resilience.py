import unittest
from unittest.mock import patch
from scripts import run_isolated_resilience as r

class ResilienceTests(unittest.TestCase):
    def test_network_and_no_ports_or_keys(self):
        cfg=r.config("lskdrill123456abcdef","owner","runtime","token")
        self.assertTrue(cfg["networks"]["lab"]["internal"])
        self.assertEqual(set(cfg["services"]),{"postgres","migrate","api"})
        for svc in cfg["services"].values():
            self.assertEqual(svc["networks"],["lab"])
            self.assertNotIn("ports",svc)
            self.assertNotIn("network_mode",svc)
            self.assertNotIn("MODEL_API_KEY",svc.get("environment",{}))
        self.assertIn("8765",cfg["services"]["api"]["command"][-1])
        self.assertIn("8766",cfg["services"]["api"]["command"][-1])
        self.assertFalse(cfg["volumes"]["pg"].get("external",False))

    def test_compare_requires_fixtures_and_all_tables(self):
        counts={t:0 for t in r.TABLES}
        self.assertFalse(r.compare_counts(counts,counts))
        counts.update(tenants=2,documents=2)
        self.assertTrue(r.compare_counts(counts,counts))
        self.assertFalse(r.compare_counts(counts,{**counts,"documents":1}))
        self.assertFalse(r.compare_counts({"tenants":2,"documents":2},{"tenants":2,"documents":2}))

    def test_project_guard(self):
        with patch.object(r,"docker") as docker:
            with self.assertRaises(ValueError):
                r.ensure_unused("production")
            docker.assert_not_called()

    def test_collision_guard(self):
        with patch.object(r,"docker",return_value="existing"):
            with self.assertRaises(ValueError):
                r.ensure_unused("lskdrill123456abcdef")

if __name__=="__main__":
    unittest.main()
