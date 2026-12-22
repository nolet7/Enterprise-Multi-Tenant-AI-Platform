import unittest
from scripts.cloud_cost_report import report

class CloudCostReportTests(unittest.TestCase):
    def test_net_cost_ownership_and_duplicates(self):
        line = dict(month="2026-12",currency="USD",provider="gcp",category="infrastructure",service="GKE",line_id="one",tenant="",app="",net_cost_usd="10.25")
        credit = dict(line,line_id="two",net_cost_usd="-0.25")
        model = dict(line,line_id="three",category="model",service="Vertex",tenant="tenant-a",app="app-a",net_cost_usd="4.10")
        result = report([line,credit,model],"2026-12")
        self.assertEqual(result["invoice_total"],"14.10")
        self.assertEqual(result["by_ownership"][0]["net_cost_usd"],"10.00")
        with self.assertRaises(ValueError):
            report([line,line],"2026-12")
        with self.assertRaises(ValueError):
            report([dict(line,currency="EUR")],"2026-12")
