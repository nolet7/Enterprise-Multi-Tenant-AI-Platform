"""Offline mock API contract and fail-closed release tests."""
from copy import deepcopy
import unittest
from unittest.mock import patch

from scripts.release_department_agents import DepartmentRelease, desired_spec
from scripts.verify_tenant_isolation import matrix

BUNDLE = {
    "application": "Employee Policy Assistant",
    "agent": "HR Employee Policy Copilot",
    "documents": [{"test": {"question": f"Policy question {i}", "expect_sources": True,
                             "answer_contains": f"value {i}"}} for i in range(3)],
    "negative_test": {"question": "Astronomy telescope galaxy", "expect_sources": False}
}
RECORD = {"app_id": "app", "developer": {"token": "dev", "identity_id": "developer"},
          "admin": {"token": "admin", "identity_id": "administrator"},
          "viewer": {"token": "viewer", "identity_id": "viewer"}}
DOCS = [{"title": "policy", "text": "fictional"}]


class Service:
    def __init__(self):
        self.specs = {}
        self.eval = {}
        self.deployments = {}
        self.releases = []
        self.calls = []
        self.pass_evaluation = True
        self.bad_runtime = False
        self.knowledge = 3

    def __call__(self, base, method, path, token, data=None):
        self.calls.append((method, path, token))
        root = "/v1/apps/app/agents"
        agent = root + "/agent"
        if method == "GET" and path == "/v1/apps":
            return [{"id": "app", "name": BUNDLE["application"]}]
        if method == "GET" and path == "/v1/models":
            return [{"id": "local-evidence"}]
        if path == root:
            if method == "POST":
                self.specs[1] = deepcopy(data["spec"])
                return {"id": "agent", "version": 1}
            if token == "viewer" and "production" not in self.deployments:
                return []
            return [{"id": "agent", "name": BUNDLE["agent"]}] if self.specs else []
        if method == "GET" and path == agent:
            return deepcopy({"versions": [{"version": v} for v in self.specs],
                "deployments": list(self.deployments.values()), "knowledge_revision": self.knowledge,
                "releases": self.releases})
        if method == "POST" and path == agent+"/versions":
            v = max(self.specs)+1
            self.specs[v] = deepcopy(data)
            return {"version": v}
        if path.startswith(agent+"/versions/"):
            number = int(path.split("/")[7])
            if method == "GET":
                return deepcopy({"version": number, "spec": self.specs[number], "evaluation": self.eval.get(number)})
            if path.endswith("/evaluate"):
                ev = {"state": "passed" if self.pass_evaluation else "failed",
                      "knowledge_revision": self.knowledge, "results": []}
                self.eval[number] = ev
                return deepcopy(ev)
        if method == "POST" and path == agent+"/releases":
            assert token == "dev"
            env = data["environment"]
            rid = f"release-{len(self.releases)+1}"
            state = "pending" if env == "production" else "deployed"
            entry = {**data, "id": rid, "state": state, "requester": "developer"}
            self.releases.append(entry)
            if env != "production":
                self.deployments[env] = {"environment": env, "version": data["version"],
                    "revision": data["expected_revision"]+1, "knowledge_revision": self.knowledge}
            return {"id": rid, "state": state}
        if method == "POST" and path.endswith("/review"):
            assert token == "admin"
            r = next(r for r in self.releases if r["id"] == path.split("/")[-2])
            r["state"] = "deployed" if data["decision"] == "approve" else "rejected"
            if r["state"] == "deployed":
                self.deployments["production"] = {"environment": "production",
                    "version": r["version"], "revision": r["expected_revision"]+1,
                    "knowledge_revision": self.knowledge}
            return {"id": r["id"], "state": r["state"]}
        if method == "POST" and path == agent+"/run":
            env = data["environment"]
            assert token == ("viewer" if env == "production" else "dev")
            v = self.deployments[env]["version"]
            case = next(c for c in self.specs[v]["tests"] if c["question"] == data["question"])
            return {"version": v, "result": {"sources": ["fixture"] if case["expect_sources"] and not self.bad_runtime else [],
                "answer": case["answer_contains"]}}
        raise AssertionError((method, path, token))


class ReleaseTests(unittest.TestCase):
    def setup_client(self, service):
        return DepartmentRelease("http://127.0.0.1:8000", RECORD, BUNDLE, DOCS, service)

    def test_full_pipeline_and_pending_resume(self):
        s = Service()
        c = self.setup_client(s)
        with patch("scripts.release_department_agents.existing_documents", return_value=DOCS):
            c.preflight("local-evidence")
        r = c.submit("local-evidence")
        self.assertEqual(r["state"], "pending")
        self.assertNotIn("production", s.deployments)
        self.assertFalse(any(token == "admin" for _, _, token in s.calls))
        before = len([x for x in s.calls if x[0] == "POST"])
        c.submit("local-evidence")
        self.assertEqual(before, len([x for x in s.calls if x[0] == "POST"]))
        c.review(r["id"], 1)
        c.verify()
        self.assertEqual(s.deployments["production"]["version"], 1)

    def test_failed_evaluation_stops_before_release(self):
        s = Service(); s.pass_evaluation = False
        c = self.setup_client(s)
        with self.assertRaisesRegex(ValueError, "Evaluation failed"):
            c.submit("local-evidence")
        self.assertFalse(s.releases)

    def test_runtime_failure_stops_before_staging(self):
        s = Service(); s.bad_runtime = True
        c = self.setup_client(s)
        with self.assertRaisesRegex(ValueError, "Runtime"):
            c.submit("local-evidence")
        self.assertEqual(list(s.deployments), ["development"])

    def test_existing_spec_requires_explicit_update(self):
        s = Service()
        s.specs[1] = {**desired_spec(BUNDLE, "local-evidence"), "description": "different"}
        c = self.setup_client(s); c.find()
        with self.assertRaisesRegex(ValueError, "update-existing"):
            c.submit("local-evidence")
        self.assertEqual(len(s.specs), 1)
        self.assertFalse(s.releases)

    def test_wrong_version_and_stale_knowledge_block_review(self):
        s = Service(); c = self.setup_client(s)
        release = c.submit("local-evidence")
        with self.assertRaisesRegex(ValueError, "exact matching"):
            c.review(release["id"], 2)
        s.knowledge += 1
        with self.assertRaisesRegex(ValueError, "stale"):
            c.review(release["id"], 1)
        self.assertNotIn("production", s.deployments)

    def test_missing_policy_stops_preflight(self):
        s = Service(); c = self.setup_client(s)
        with patch("scripts.release_department_agents.existing_documents", return_value=[]):
            with self.assertRaisesRegex(ValueError, "missing or duplicated"):
                c.preflight("local-evidence")
        self.assertFalse(any(method == "POST" for method, _, _ in s.calls))


class IsolationTests(unittest.TestCase):
    def test_eight_viewers_56_denials(self):
        records = {str(i): {"app_id": str(i), "viewer": {"token": str(i)}} for i in range(8)}
        def request(base, method, path, token):
            if path.split("/")[3] != token:
                raise RuntimeError("GET " + path + ": HTTP 404")
            return []
        self.assertEqual(matrix("local", records, request), (56, 0))

    def test_other_errors_not_marked_pass(self):
        records = {"a": {"app_id": "a", "viewer": {"token": "a"}},
                   "b": {"app_id": "b", "viewer": {"token": "b"}}}
        def request(base, method, path, token):
            if path.split("/")[3] != token:
                raise RuntimeError("GET " + path + ": HTTP 503")
            return []
        with self.assertRaisesRegex(RuntimeError, "503"):
            matrix("local", records, request)


if __name__ == "__main__":
    unittest.main()
