import unittest
from types import SimpleNamespace
from platform_app.browser_sso import browser_config,csp_connect

class BrowserSSOTests(unittest.TestCase):
    def test_config_has_explicit_https_and_no_secret(self):
        env={"OIDC_BROWSER_CLIENT_ID":"studio","OIDC_BROWSER_AUTH_URL":"https://id.example/authorize","OIDC_BROWSER_TOKEN_URL":"https://id.example/token","OIDC_BROWSER_REDIRECT_URI":"https://studio.example/"}
        v=SimpleNamespace(issuer="https://id.example")
        c=browser_config(v,env)
        self.assertEqual(csp_connect(c),"'self' https://id.example")
        self.assertNotIn("client_secret",c)
        for bad in ["http://id.example/token","https://user@id.example/token","https://id.example/token#fragment","https://id.example/token?x=1"]:
            with self.assertRaises(ValueError):browser_config(v,{**env,"OIDC_BROWSER_TOKEN_URL":bad})
        with self.assertRaises(ValueError):browser_config(None,env)
        self.assertEqual(browser_config(None,{}),{"enabled":False})
