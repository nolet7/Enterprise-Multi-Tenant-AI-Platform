import copy
import unittest
from scripts.complete_gcp_release import validate_plan
from scripts.advance_risk_release import next_action, verify_result
from scripts.enable_enterprise_access import merge_access, validate_access

class ReleaseCompletionTests(unittest.TestCase):
    def test_plan_does_not_allow_replacements(self):
        self.assertEqual(validate_plan({"resource_changes":[{"address":"worker","mode":"managed","change":{"actions":["create"]}}]}),[("worker",["create"])])
        for actions in (["delete"],["delete","create"],["create","delete"]):
            with self.assertRaises(ValueError): validate_plan({"resource_changes":[{"address":"db","change":{"actions":actions}}]})
        with self.assertRaises(ValueError):validate_plan({"complete":False})

    def test_release_never_implicitly_rolls_back(self):
        self.assertEqual(next_action(None,2,3),{"operation":"promote","expected_revision":0})
        self.assertIsNone(next_action({"version":2,"revision":1,"knowledge_revision":3},2,3))
        self.assertEqual(next_action({"version":2,"revision":1,"knowledge_revision":2},2,3)["operation"],"refresh")
        with self.assertRaises(ValueError): next_action({"version":3,"revision":1,"knowledge_revision":3},2,3)

    def test_smoke_requires_version_evidence_and_phrase(self):
        case={"expect_sources":True,"answer_contains":"one business day"}
        run={"version":1,"result":{"sources":[1],"answer":"Within one business day."}}
        verify_result(run,1,case)
        for broken in ({"version":2,"result":run["result"]},{"version":1,"result":{"sources":[],"answer":run["result"]["answer"]}},{"version":1,"result":{"sources":[1],"answer":"Unknown"}}):
            with self.assertRaises(ValueError): verify_result(broken,1,case)

    def test_sso_merges_without_overwriting_model_or_workers(self):
        profile={"enabled":True,"ingressClass":"company-private","tlsSecret":"tls",
                 "host":"agents.corp.test","oidc":{"issuer":"https://id.corp.test","audience":"api",
                   "jwksUrl":"https://id.corp.test/jwks","browserClientId":"client",
                   "authorizationUrl":"https://id.corp.test/auth","tokenUrl":"https://id.corp.test/token"}}
        values={"postgres":{"enabled":True},"cloudSql":{"enabled":True},
                "extraEnvFrom":[{"secretRef":{"name":"provider"}}],"scale":{"labPasswordLogin":True,"rateCards":{"existing":{}}},
                "ingestion":{"workers":{"risk":{}}}}
        before=copy.deepcopy(values)
        result=merge_access(values,profile)
        self.assertFalse(result["scale"]["labPasswordLogin"])
        self.assertEqual(result["scale"]["rateCards"],before["scale"]["rateCards"])
        self.assertEqual(result["extraEnvFrom"],before["extraEnvFrom"])
        self.assertEqual(result["ingestion"],before["ingestion"])
        profile["host"]="agents.example.com"
        with self.assertRaises(ValueError):validate_access(profile)

if __name__=="__main__":unittest.main()
