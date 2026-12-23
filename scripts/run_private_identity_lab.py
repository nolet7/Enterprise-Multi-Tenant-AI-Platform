"""Disposable real Keycloak + platform OIDC contract probe; no ports or cloud access."""
import argparse
import base64
import hashlib
import http.cookiejar
import json
import os
import secrets
import ssl
import tempfile
import time
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlencode, urljoin, urlsplit
from urllib.request import (build_opener, HTTPRedirectHandler, HTTPSHandler,
                            HTTPCookieProcessor, ProxyHandler, Request)

from scripts.run_isolated_resilience import docker, ensure_unused, ROOT

DEPARTMENTS = ("hr", "finance", "risk", "it-sre", "procure", "legal", "support", "ops")
ROLES = ("tenant_admin", "developer", "viewer")
KEYCLOAK = "quay.io/keycloak/keycloak:26.8.4"
ISSUER = "https://keycloak:8443/realms/lsk-enterprise"
STUDIO = "https://platform:8443/"
CLIENT = "lsk-studio"
AUDIENCE = "lsk-platform"


def realm(studio, users=()):
    """No passwords or synthetic users in a production realm template."""
    if urlsplit(studio).scheme != "https" or not studio.endswith("/"):
        raise ValueError("Fixed HTTPS Studio callback required")
    origin = studio.rstrip("/")
    return {
        "realm": "lsk-enterprise", "enabled": True, "sslRequired": "all",
        "registrationAllowed": False, "resetPasswordAllowed": False,
        "accessTokenLifespan": 300, "bruteForceProtected": True,
        "groups": [{"name": d, "subGroups": [{"name": r} for r in ROLES]} for d in DEPARTMENTS],
        "clients": [{"clientId": CLIENT, "enabled": True, "protocol": "openid-connect",
                     "publicClient": True, "standardFlowEnabled": True,
                     "implicitFlowEnabled": False, "directAccessGrantsEnabled": False,
                     "serviceAccountsEnabled": False,
                     "redirectUris": [studio], "webOrigins": [origin],
                     "attributes": {"pkce.code.challenge.method": "S256"},
                     "protocolMappers": [{"name": "platform-audience", "protocol": "openid-connect",
                                          "protocolMapper": "oidc-audience-mapper",
                                          "config": {"included.custom.audience": AUDIENCE,
                                                     "access.token.claim": "true",
                                                     "id.token.claim": "false"}}]}],
        "users": list(users),
    }


def users():
    return [{"username": d+"-"+role, "enabled": True, "emailVerified": True,
             "firstName": "Synthetic", "lastName": "Fixture",
             "email": d+"-"+role+"@example.invalid",
             "groups": ["/"+d+"/"+role],
             "credentials": [{"type": "password", "value": secrets.token_urlsafe(24), "temporary": False}]}
            for d in DEPARTMENTS for role in ROLES]


def certificate_files(folder):
    # cryptography is already included by PyJWT[crypto]. The CA is unique to this run.
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.x509.oid import NameOID, ExtendedKeyUsageOID
    now = datetime.now(timezone.utc)
    ca = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Disposable LSK OIDC CA")])
    builder = x509.CertificateBuilder().subject_name(subject).issuer_name(subject).public_key(ca.public_key())
    cert = (builder.serial_number(x509.random_serial_number()).not_valid_before(now-timedelta(minutes=5))
            .not_valid_after(now+timedelta(days=1)).add_extension(x509.BasicConstraints(ca=True,path_length=0),critical=True)
            .sign(ca,hashes.SHA256()))
    (folder/"ca.pem").write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    for host in ("keycloak","platform"):
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        leaf = (x509.CertificateBuilder().subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME,host)]))
                .issuer_name(cert.subject).public_key(key.public_key()).serial_number(x509.random_serial_number())
                .not_valid_before(now-timedelta(minutes=5)).not_valid_after(now+timedelta(days=1))
                .add_extension(x509.SubjectAlternativeName([x509.DNSName(host)]),critical=False)
                .add_extension(x509.BasicConstraints(ca=False,path_length=None),critical=True)
                .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]),critical=False)
                .sign(ca,hashes.SHA256()))
        (folder/(host+".pem")).write_bytes(leaf.public_bytes(serialization.Encoding.PEM))
        (folder/(host+".key")).write_bytes(key.private_bytes(serialization.Encoding.PEM,serialization.PrivateFormat.PKCS8,serialization.NoEncryption()))
        # Non-root container UIDs need read access; host parent directory is private.
        for suffix in (".pem",".key"):
            (folder/(host+suffix)).chmod(0o644)


def config(project, folder, bootstrap):
    def mount(file, destination):
        return {"type":"bind","source":str(folder/file),"target":destination,"read_only":True}
    endpoints = ISSUER+"/protocol/openid-connect"
    env = {"BOOTSTRAP_TOKEN":bootstrap,"APP_ACCESS_MODE":"explicit","LAB_PASSWORD_LOGIN":"0",
           "LANGSMITH_TRACING":"false","PLATFORM_LANGSMITH_METADATA":"0","SSL_CERT_FILE":"/certs/ca.pem",
           "OIDC_ISSUER":ISSUER,"OIDC_AUDIENCE":AUDIENCE,"OIDC_JWKS_URL":endpoints+"/certs",
           "OIDC_BROWSER_CLIENT_ID":CLIENT,"OIDC_BROWSER_AUTH_URL":endpoints+"/auth",
           "OIDC_BROWSER_TOKEN_URL":endpoints+"/token","OIDC_BROWSER_REDIRECT_URI":STUDIO}
    return {"networks":{"lab":{"internal":True}},
            "services":{
                "keycloak":{"image":KEYCLOAK,"networks":["lab"],
                            "mem_limit":"2g",
                            "command":["start-dev","--import-realm","--hostname=https://keycloak:8443","--http-enabled=false",
                                       "--https-certificate-file=/certs/server.pem","--https-certificate-key-file=/certs/server.key"],
                            "volumes":[mount("realm.json","/opt/keycloak/data/import/lsk-enterprise-realm.json"),
                                       mount("keycloak.pem","/certs/server.pem"),mount("keycloak.key","/certs/server.key")]},
                "platform":{"image":project+":lab","build":{"context":str(ROOT)},"networks":["lab"],
                            "environment":env,"cap_drop":["ALL"],"security_opt":["no-new-privileges:true"],
                            "command":["uvicorn","platform_app.main:app","--host","0.0.0.0","--port","8443",
                                       "--ssl-certfile","/certs/server.pem","--ssl-keyfile","/certs/server.key"],
                            "volumes":[mount("ca.pem","/certs/ca.pem"),mount("platform.pem","/certs/server.pem"),
                                       mount("platform.key","/certs/server.key"),mount("realm.json","/fixtures/realm.json")],
                            "healthcheck":{"test":["CMD","python","-c","import urllib.request; urllib.request.urlopen('https://platform:8443/readyz', timeout=3).close()"],
                                           "interval":"3s","timeout":"5s","retries":30}}}}


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):
        return None


class LoginForm(HTMLParser):
    def __init__(self):
        super().__init__()
        self.action = None
    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "form" and a.get("id") == "kc-form-login":
            self.action = a.get("action")


def opener():
    return build_opener(ProxyHandler({}), NoRedirect(), HTTPCookieProcessor(http.cookiejar.CookieJar()),
                        HTTPSHandler(context=ssl.create_default_context(cafile="/certs/ca.pem")))


def call(http, url, method="GET", data=None, token=None, form=False, origin=None):
    headers = {}
    if data is not None:
        headers["Content-Type"] = "application/x-www-form-urlencoded" if form else "application/json"
        data = (urlencode(data) if form else json.dumps(data)).encode()
    if token:
        headers["Authorization"] = "Bearer "+token
    if origin:
        headers["Origin"] = origin
    try:
        response = http.open(Request(url, data=data, headers=headers, method=method),timeout=15)
    except HTTPError as e:
        response = e
    with response:
        return response.code, response.headers, response.read(1024*1024)


def expect(result, status):
    if result[0] != status:
        raise RuntimeError("Unexpected response status: "+str(result[0])+" expected "+str(status))
    return json.loads(result[2])


def authorize(meta, user, wrong=False):
    http = opener()
    verifier = secrets.token_urlsafe(48)
    state = secrets.token_urlsafe(24)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    url = meta["authorization_endpoint"]+"?"+urlencode({
        "client_id":CLIENT,"redirect_uri":STUDIO,"response_type":"code","scope":"openid profile",
        "state":state,"code_challenge":challenge,"code_challenge_method":"S256"})
    status, _, html = call(http,url)
    if status != 200:
        raise RuntimeError("Authorization page unavailable")
    parser = LoginForm()
    parser.feed(html.decode())
    action = urljoin(url,parser.action or "")
    if not parser.action or not action.startswith(ISSUER+"/login-actions/"):
        raise RuntimeError("Unexpected login form target")
    status, headers, _ = call(http,action,"POST",{"username":user["username"],"password":user["credentials"][0]["value"],
                                                  "credentialId":""},form=True)
    target = urlsplit(headers.get("Location",""))
    callback = urlsplit(STUDIO)
    if status not in (302,303) or (target.scheme,target.netloc,target.path)!=(callback.scheme,callback.netloc,callback.path):
        raise RuntimeError("Unexpected authorization callback")
    query = parse_qs(target.query)
    if query.get("state") != [state] or not query.get("code") or len(query["code"]) != 1:
        raise RuntimeError("Authorization state or code missing")
    result = call(http,meta["token_endpoint"],"POST",{
        "grant_type":"authorization_code","client_id":CLIENT,"redirect_uri":STUDIO,
        "code":query["code"][0],"code_verifier":secrets.token_urlsafe(48) if wrong else verifier},
        form=True,origin=STUDIO.rstrip("/"))
    if wrong:
        if result[0] not in (400,401):
            raise RuntimeError("Incorrect PKCE verifier was accepted")
        return None
    tokens = expect(result,200)
    if result[1].get("Access-Control-Allow-Origin") != STUDIO.rstrip("/"):
        raise RuntimeError("Token response lacks exact Studio CORS origin")
    return tokens["access_token"]


def probe():
    from platform_app.auth import OIDCVerifier
    http = opener()
    for _ in range(60):
        try:
            meta = expect(call(http,ISSUER+"/.well-known/openid-configuration"),200)
            break
        except (OSError, RuntimeError):
            time.sleep(3)
    else:
        raise RuntimeError("Keycloak discovery did not become ready")
    endpoint = ISSUER+"/protocol/openid-connect"
    if any(meta.get(k)!=v for k,v in {"issuer":ISSUER,"authorization_endpoint":endpoint+"/auth",
                                      "token_endpoint":endpoint+"/token","jwks_uri":endpoint+"/certs"}.items()):
        raise RuntimeError("Unexpected discovery endpoints")
    if "S256" not in meta.get("code_challenge_methods_supported",[]):
        raise RuntimeError("S256 absent")
    def api(path, method="GET", body=None, token=None):
        return call(http,STUDIO.rstrip("/")+path,method,body,token)
    if expect(api("/v1/studio/password-config"),200)["enabled"]:
        raise RuntimeError("Password login unexpectedly enabled")
    if not expect(api("/v1/studio/sso-config"),200)["enabled"]:
        raise RuntimeError("SSO config disabled")
    fixtures = json.loads(Path("/fixtures/realm.json").read_text())["users"]
    authorize(meta,fixtures[0],wrong=True)
    verifier = OIDCVerifier(ISSUER,AUDIENCE,meta["jwks_uri"])
    bootstrap = os.environ["BOOTSTRAP_TOKEN"]
    records = {}
    for d in DEPARTMENTS:
        tenant = expect(api("/v1/tenants","POST",{"name":"Synthetic "+d},bootstrap),201)
        app = expect(api("/v1/apps","POST",{"name":"Synthetic "+d},tenant["token"]),201)
        records[d] = {"tenant":tenant,"app":app["id"],"identities":{}}
        for role in ROLES:
            user = next(u for u in fixtures if u["username"]==d+"-"+role)
            token = authorize(meta,user)
            subject = verifier.subject(token)
            if api("/v1/me",token=token)[0] != 401:
                raise RuntimeError("Unbound subject accepted")
            binding = expect(api("/v1/oidc-bindings","POST",{"tenant_id":tenant["tenant_id"],
                                                           "subject":subject,"role":role},bootstrap),201)
            if role != "tenant_admin":
                expect(api("/v1/apps/"+app["id"]+"/grants/"+binding["identity_id"],"PUT",token=tenant["token"]),200)
            me = expect(api("/v1/me",token=token),200)
            if (me["tenant"],me["role"],me["id"]) != (tenant["tenant_id"],role,binding["identity_id"]):
                raise RuntimeError("Incorrect registered subject mapping")
            expect(api("/v1/apps/"+app["id"]+"/documents",token=token),200)
            records[d]["identities"][role] = (token,binding["identity_id"])
    denied = 0
    for d, record in records.items():
        viewer = record["identities"]["viewer"][0]
        if api("/v1/apps","POST",{"name":"Forbidden"},viewer)[0]!=403:
            raise RuntimeError("Viewer write permitted")
        for target, other in records.items():
            if d != target:
                if api("/v1/apps/"+other["app"]+"/documents",token=viewer)[0] not in (403,404):
                    raise RuntimeError("Cross-tenant document access permitted")
                denied += 1
        admin = record["identities"]["tenant_admin"][0]
        expect(api("/v1/identities/"+record["identities"]["viewer"][1],"DELETE",token=admin),200)
        if api("/v1/me",token=viewer)[0] != 401:
            raise RuntimeError("Revoked subject still accepted")
    return {"identity_probe_pass":True,"real_oidc_provider":"Keycloak","tls_verified":True,
            "authorization_code_pkce_pass":True,"wrong_pkce_rejected":True,"token_cors_pass":True,
            "tenant_role_bindings":24,"unbound_subjects_rejected":24,"cross_tenant_denials":denied,
            "viewer_write_denials":8,"platform_binding_revocations":8,"browser_ui_verified":False,
            "idp_session_revocation_verified":False,"database_scope":"isolated SQLite platform fixture"}


def run():
    project = "lskdrill"+secrets.token_hex(6)
    ensure_unused(project)
    evidence = {"observed_at":datetime.now(timezone.utc).isoformat(),"compose_project":project,
                "scope":"real Keycloak TLS authorization-code HTTP contract; disposable synthetic local lab, not live GKE or browser UI",
                "identity_probe_pass":False,"cleanup_pass":False}
    destination = Path.home()/".lsk-ai"/"identity-local.json"
    with tempfile.TemporaryDirectory(prefix=project+"-") as tmp:
        folder = Path(tmp)
        certificate_files(folder)
        (folder/"realm.json").write_text(json.dumps(realm(STUDIO,users())),encoding="utf-8")
        (folder/"realm.json").chmod(0o644)
        file = folder/"compose.json"
        file.write_text(json.dumps(config(project,folder,secrets.token_urlsafe(32))),encoding="utf-8")
        def dc(*args,capture=False):
            return docker("compose","--project-name",project,"--project-directory",tmp,"-f",str(file),*args,capture=capture)
        try:
            dc("build","platform")
            dc("up","-d","keycloak")
            dc("up","-d","--wait","--wait-timeout","150","platform")
            evidence.update(json.loads(dc("exec","-T","platform","python","-m","scripts.run_private_identity_lab","probe",capture=True)))
        finally:
            try:
                dc("down","--volumes","--remove-orphans","--timeout","15")
                if docker("image","ls","-q","--filter","reference="+project+":lab",capture=True).strip():
                    docker("image","rm",project+":lab")
                ensure_unused(project)
                evidence["cleanup_pass"]=True
            finally:
                destination.parent.mkdir(exist_ok=True)
                destination.write_text(json.dumps(evidence,indent=2),encoding="utf-8")
                print(json.dumps(evidence,indent=2))
                print("Evidence:",destination)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase",choices=["plan","run","probe"])
    parser.add_argument("--apply",action="store_true")
    a=parser.parse_args()
    if a.phase=="plan":
        print("Disposable Keycloak HTTPS + platform lab: 8 tenants, 24 subjects, 56 cross-tenant checks; no host ports.")
    elif a.phase=="run":
        if not a.apply:
            parser.error("Explicit --apply required")
        run()
    else:
        if not Path("/fixtures/realm.json").exists() or os.getenv("OIDC_ISSUER")!=ISSUER:
            parser.error("Probe runs only inside disposable lab")
        try:
            print(json.dumps(probe()))
        except Exception as exc:
            # Do not display URLs containing authorization codes or credentials.
            raise SystemExit("Identity probe failed: "+type(exc).__name__) from None


if __name__=="__main__":
    main()
