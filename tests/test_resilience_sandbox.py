import unittest
from unittest.mock import patch
import json

from scripts.provision_resilience_sandbox import validate_plan, require_project
from scripts.run_sandbox_recovery import assert_markers

PROJECT = "lsk-drill-example"

class SandboxTests(unittest.TestCase):
    def plan(self, actions, project=PROJECT, resource_project=PROJECT):
        return {"variables":{"project_id":{"value":project}},
                "resource_changes":[{"mode":"managed","address":"example",
                "change":{"actions":actions,"before":None,"after":{"project":resource_project}}}]}

    def test_create_and_destroy_are_separate(self):
        self.assertEqual(validate_plan(self.plan(["create"]),PROJECT),[("example",("create",))])
        with self.assertRaises(ValueError): validate_plan(self.plan(["delete"]),PROJECT)
        with self.assertRaises(ValueError): validate_plan(self.plan(["delete","create"]),PROJECT)
        self.assertEqual(validate_plan(self.plan(["delete"]),PROJECT,True),[("example",("delete",))])
        with self.assertRaises(ValueError): validate_plan(self.plan(["update"]),PROJECT,True)

    def test_cross_project_and_live_rejected(self):
        with self.assertRaises(ValueError): validate_plan(self.plan(["create"],resource_project="other"),PROJECT)
        with self.assertRaises(ValueError): validate_plan(self.plan(["create"],project="other"),PROJECT)
        with self.assertRaises(ValueError): validate_plan(self.plan(["create"],project="ai-platform-lab-509800"),"ai-platform-lab-509800")

    @patch("scripts.provision_resilience_sandbox.command")
    def test_project_requires_explicit_label(self, command):
        command.return_value=json.dumps({"projectId":PROJECT,"labels":{}})
        with self.assertRaises(ValueError): require_project(PROJECT)
        command.return_value=json.dumps({"projectId":PROJECT,"labels":{"lsk-purpose":"disposable-resilience"}})
        require_project(PROJECT)
        command.reset_mock()
        with self.assertRaises(ValueError): require_project("ai-platform-lab-509800")
        command.assert_not_called()

    def test_recovery_marker_boundary(self):
        assert_markers({"phases":["after","before"]})
        assert_markers({"phases":["before"]},pitr=True)
        with self.assertRaises(ValueError): assert_markers({"phases":["after","before"]},pitr=True)
        with self.assertRaises(ValueError): assert_markers({"phases":["before"]})

if __name__ == "__main__":
    unittest.main()
