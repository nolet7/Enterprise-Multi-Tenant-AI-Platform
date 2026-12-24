import unittest
from unittest.mock import patch, MagicMock
from scripts import setup_rtellus_sso as s
from scripts.prepare_private_endpoints import validate_config


class RtellusSSOTests(unittest.TestCase):
    def test_private_domain_config(self):
        c=s.config('quay.io/keycloak/keycloak@sha256:'+'a'*64,
                   'gcr.io/cloud-sql-connectors/cloud-sql-proxy@sha256:'+'b'*64,
                   'ai-platform-lab-509800:us-central1:lsk-ai')
        self.assertEqual(validate_config(c),'lab.rtellus-maint.com')
        self.assertEqual(c['identity']['id_host'],'id.lab.rtellus-maint.com')
        self.assertNotEqual(c['tls']['identity']['key'],c['tls']['studio']['key'])

    @patch.object(s,'command')
    def test_pins_manifest_not_child(self,cmd):
        cmd.return_value='Name: image\nDigest: sha256:'+'a'*64+'\n  Digest: sha256:'+'b'*64
        self.assertEqual(s.pinned_image('quay.io/keycloak/keycloak:26.8.4'),
                         'quay.io/keycloak/keycloak@sha256:'+'a'*64)
        cmd.return_value='missing digest'
        with self.assertRaises(ValueError):s.pinned_image('quay.io/keycloak/keycloak:26.8.4')

    def test_propagation_requires_exact_owner_and_token(self):
        name='_acme-challenge.id.lab.rtellus-maint.com'
        token='A'*43
        row={'type':16,'name':name+'.','data':'"'+token+'"'}
        self.assertTrue(s.txt_matches({'Status':0,'Answer':[row]},name,token))
        self.assertTrue(s.txt_matches({'Status':0,'Answer':[{**row,'data':token}]},name,token))
        self.assertFalse(s.txt_matches({'Status':3},name,token))
        self.assertFalse(s.txt_matches({'Status':0,'Answer':[row]},name,'B'*43))
        self.assertFalse(s.txt_matches({'Status':0,'Answer':[{**row,'name':'elsewhere.example.'}]},name,token))

    def test_hook_challenge_scope(self):
        from scripts.acme_dns_gate import challenge
        token='A'*43
        self.assertEqual(challenge({'CERTBOT_IDENTIFIER':s.ID,'CERTBOT_VALIDATION':token}),
                         {'host':s.ID,'value':token})
        with self.assertRaises(ValueError):challenge({'CERTBOT_DOMAIN':'other.example','CERTBOT_VALIDATION':token})
        with self.assertRaises(ValueError):challenge({'CERTBOT_DOMAIN':s.ID,'CERTBOT_VALIDATION':'bad'})

    @patch.object(s,'build_opener')
    def test_both_public_resolvers_must_match(self,opener):
        name='_acme-challenge.'+s.ID;token='A'*43
        import json
        client=opener.return_value
        response=client.open.return_value.__enter__.return_value
        valid=json.dumps({'Status':0,'Answer':[{'type':16,'name':name+'.','data':'"'+token+'"'}]}).encode()
        response.read.side_effect=[valid,b'{"Status":3}']
        self.assertFalse(s.public_dns_ready(name,token))
        response.read.side_effect=[valid,valid]
        self.assertTrue(s.public_dns_ready(name,token))

    @patch.object(s,'call')
    @patch.object(s,'https_session')
    def test_login_rejects_foreign_form(self,http,call):
        call.return_value=(200,{},b'<form id="kc-form-login" action="https://foreign.invalid/realms/lsk-enterprise/login-actions/authenticate"></form>')
        with self.assertRaises(ValueError):s.authorize({'username':'u','password':'p'})
        self.assertEqual(call.call_count,1)

    @patch.object(s,'state')
    def test_mutating_phases_require_confirmation(self,state):
        for phase in ('prepare','stage','cutover','certificates'):
            with patch('sys.argv',['cmd',phase,'--project',s.PROJECT,'--release-sha','a'*40]):
                with self.assertRaises(SystemExit):s.main()
        state.assert_not_called()

    @patch.object(s,'cert_paths',return_value={'identity':{'certificate':'/unlikely-missing-lsk-test.pem'}})
    def test_missing_exports_fail_cleanly(self,paths):
        with self.assertRaisesRegex(SystemExit,'Certificate export incomplete'):
            s.existing_certificates()

    @patch.object(s,'state')
    def test_plan_no_live_calls(self,state):
        with patch('sys.argv',['cmd','plan','--project',s.PROJECT]):s.main()
        state.assert_not_called()

    @patch.object(s,'pre_cutover')
    @patch.object(s,'revision',side_effect=[7,8,8])
    @patch.object(s,'helm_values',return_value={'enterpriseAccess':{'verifierOnly':True,'enabled':False}})
    @patch.object(s,'module',side_effect=[None,RuntimeError('browser failed')])
    @patch.object(s,'stream')
    def test_cutover_rollback_only_its_revision(self,stream,module,values,revision,probe):
        pw=MagicMock()
        fake=MagicMock(sync_playwright=lambda:pw)
        with patch.dict('sys.modules',{'playwright':MagicMock(),'playwright.sync_api':fake}):
            with self.assertRaises(RuntimeError):s.cutover({'namespace':'lsk-platform'},'ctx','a'*40)
        stream.assert_called_once()
        self.assertIn('rollback',stream.call_args.args)
        self.assertIn('7',stream.call_args.args)

if __name__=='__main__':unittest.main()
