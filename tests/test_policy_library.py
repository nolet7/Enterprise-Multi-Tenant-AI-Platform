"""Offline policy fixture and conservative ingestion planning checks."""
import unittest

from scripts.ingest_policy_library import APPLICATIONS, classify, load_bundle


class PolicyLibraryTests(unittest.TestCase):
    def test_all_departments_have_three_valid_policies(self):
        self.assertEqual(len(APPLICATIONS), 8)
        titles = set()
        for slug in APPLICATIONS:
            bundle, docs = load_bundle(slug)
            self.assertEqual(len(docs), 3)
            self.assertFalse(bundle["negative_test"]["expect_sources"])
            for doc in docs:
                self.assertNotIn(doc["title"], titles)
                titles.add(doc["title"])
        self.assertEqual(len(titles), 24)

    def test_conservative_title_reconciliation(self):
        doc = {"title": "policy v1", "text": "example"}
        def state(existing=(), jobs=()):
            return classify([doc], existing, jobs)[0][1]
        self.assertEqual(state(), "missing")
        self.assertEqual(state([doc]), "present")
        self.assertEqual(state(jobs=[{"title": doc["title"], "status": "queued"}]), "queued")
        self.assertEqual(state(jobs=[{"title": doc["title"], "status": "failed"}]), "review-required")
        self.assertEqual(state(jobs=[{"title": doc["title"], "status": "completed"}]), "review-required")
        self.assertEqual(state([doc, doc]), "conflict")
        self.assertEqual(state([doc], [{"title": doc["title"], "status": "running"}]), "conflict")


if __name__ == "__main__":
    unittest.main()
