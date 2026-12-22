"""Optional public-client OAuth authorization-code + PKCE configuration."""
import os
import re
from urllib.parse import urlparse

def browser_config(verifier, env=os.environ):
    client=env.get("OIDC_BROWSER_CLIENT_ID","")
    if not client: return {"enabled":False}
    if not verifier: raise ValueError("Browser SSO requires configured token verification")
    auth=env.get("OIDC_BROWSER_AUTH_URL","")
    token=env.get("OIDC_BROWSER_TOKEN_URL","")
    redirect=env.get("OIDC_BROWSER_REDIRECT_URI","")
    for value in (auth,token,redirect):
        p=urlparse(value)
        if p.scheme!="https" or not p.hostname or not re.fullmatch(r"[A-Za-z0-9.-]+(?::[0-9]{1,5})?",p.netloc) or p.username or p.password or p.fragment or p.query:
            raise ValueError("Browser SSO requires fixed HTTPS endpoint URLs without credentials or fragments")
    if urlparse(redirect).path!="/": raise ValueError("Browser SSO callback must be the Studio root")
    return {"enabled":True,"client_id":client,"authorization_endpoint":auth,"token_endpoint":token,
            "redirect_uri":redirect,"scope":env.get("OIDC_BROWSER_SCOPE","openid profile"),"issuer":verifier.issuer}

def csp_connect(config):
    if not config["enabled"]: return "'self'"
    url=urlparse(config["token_endpoint"])
    return "'self' "+url.scheme+"://"+url.netloc
