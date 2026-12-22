"""Optional OIDC verification. Identity membership comes from server-side bindings."""
import os
import jwt
from jwt import PyJWKClient
from urllib.parse import urlparse

class OIDCVerifier:
    def __init__(self, issuer, audience, jwks_url, signing_keys=None):
        self.issuer=issuer
        self.audience=audience
        if not issuer or not audience or urlparse(jwks_url).scheme!="https":
            raise ValueError("OIDC requires issuer, audience and HTTPS JWKS URL")
        self.keys=signing_keys or PyJWKClient(jwks_url,timeout=5)

    def subject(self, token):
        # Never use the token's jku, x5u or issuer to choose a key source.
        key=self.keys.get_signing_key_from_jwt(token)
        claims=jwt.decode(token,key.key,algorithms=["RS256"],issuer=self.issuer,audience=self.audience,
                          options={"require":["iss","aud","exp","sub"]})
        return claims["sub"]

    @classmethod
    def from_env(cls):
        issuer=os.getenv("OIDC_ISSUER","")
        if not issuer: return None
        return cls(issuer,os.environ["OIDC_AUDIENCE"],os.environ["OIDC_JWKS_URL"])
