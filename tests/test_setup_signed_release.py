import unittest
from scripts.setup_signed_release import condition,validate_provider,MAPPING

class SignedSetupTests(unittest.TestCase):
    def test_restricts_exact_claims(self):
        c=condition('1506443650','59913890')
        for v in ('repository_id','repository_owner_id','environment:signed-gcp-release','event_name','refs/tags/signed-release-','workflow_ref'):self.assertIn(v,c)
        with self.assertRaises(ValueError):condition('not-numeric','1')
    def test_rejects_unsafe_existing_provider(self):
        c=condition('1','2');p={'state':'ACTIVE','oidc':{'issuerUri':'https://token.actions.githubusercontent.com'},'attributeMapping':MAPPING,'attributeCondition':c}
        validate_provider(p,c)
        with self.assertRaises(ValueError):validate_provider({**p,'attributeCondition':'true'},c)
        with self.assertRaises(ValueError):validate_provider({**p,'disabled':True},c)

if __name__=='__main__':unittest.main()
