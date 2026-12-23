import io
import json
import unittest
from urllib.error import HTTPError

from scripts.onboard_departments import admission_diagnostic

class AdmissionDiagnosticTests(unittest.TestCase):
    def error(self, code, detail, headers=None):
        return HTTPError("http://127.0.0.1:8000", code, "error", headers or {},
                         io.BytesIO(json.dumps({"detail": detail}).encode()))

    def test_quota_and_budget_are_distinct(self):
        self.assertIn("daily application usage quota", admission_diagnostic(self.error(429, "Daily usage quota exceeded")))
        self.assertIn("monetary AI budget", admission_diagnostic(self.error(429, "Monetary AI budget exceeded")))

    def test_rate_retry_and_no_untrusted_message(self):
        self.assertIn("Retry-After: 60 seconds", admission_diagnostic(self.error(429, "Shared provider rate limit", {"Retry-After":"60"})))
        self.assertNotIn("sensitive-secret", admission_diagnostic(self.error(429, "sensitive-secret")))
        self.assertEqual(admission_diagnostic(self.error(403, "sensitive-secret")), "")
        self.assertNotIn("sensitive-secret", admission_diagnostic(self.error(429, ["sensitive-secret"])))

if __name__ == "__main__":
    unittest.main()
