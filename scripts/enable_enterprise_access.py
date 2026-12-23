"""Opt-in Helm cutover to an already configured private HTTPS ingress and real OIDC."""
import argparse
import json
import re
import tempfile
from pathlib import Path
from urllib.parse import urlsplit
from scripts.complete_gcp_release import state, context_check, stream
from scripts.activate_gcp_features import command

def validate_access(a):
    if set(a)!={"enabled","ingressClass","host","tlsSecret","oidc"} or a["enabled"] is not True:
        raise ValueError("Explicit enterprise access configuration required")
    for field in ("ingressClass","tlsSecret"):
        if not re.fullmatch(r"[a-z0-9][a-z0-9.-]{0,252}",a[field]): raise ValueError("Invalid "+field)
    if a["ingressClass"]=="internal-approved": raise ValueError("Replace example ingress class")
    host=a["host"]
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9.-]+[A-Za-z0-9]",host) or "." not in host or host.endswith("example.com"):
        raise ValueError("Provide the real private enterprise DNS hostname")
    oidc=a["oidc"]
    if set(oidc)!={"issuer","audience","jwksUrl","browserClientId","authorizationUrl","tokenUrl"}:
        raise ValueError("OIDC settings incomplete")
    for field in ("issuer","jwksUrl","authorizationUrl","tokenUrl"):
        u=urlsplit(oidc[field])
        if u.scheme!="https" or not u.hostname or u.hostname.endswith("example.com") or u.username or u.password or u.fragment or u.query:
            raise ValueError("Provide actual fixed HTTPS OIDC endpoint: "+field)
    if not all(isinstance(oidc[k],str) and oidc[k].strip() for k in ("audience","browserClientId")):
        raise ValueError("Missing OIDC audience/client")
    return a

def merge_access(values,access):
    validate_access(access)
    if not values.get("postgres",{}).get("enabled") or not values.get("cloudSql",{}).get("enabled"):
        raise ValueError("Expected enterprise Cloud SQL deployment")
    values.setdefault("scale",{})["labPasswordLogin"]=False
    values["enterpriseAccess"]=access
    return values

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--project",required=True)
    p.add_argument("--config",required=True,type=Path)
    p.add_argument("--apply",action="store_true")
    p.add_argument("--confirm-private-sso",action="store_true",
                   help="Confirm controller is private, TLS/DNS are approved, real OIDC bindings tested and rollback access exists")
    a=p.parse_args()
    access=validate_access(json.loads(a.config.expanduser().read_text()))
    if not a.apply:
        print("Valid configuration shape; no network change. Review OIDC bindings, private controller, TLS and rollback.")
        return
    if not a.confirm_private_sso: p.error("Operator must confirm private ingress and tested SSO before disabling lab login")
    s=state(a.project)
    context=context_check(s)
    ns=s["namespace"]
    command("kubectl","--context",context,"get","ingressclass",access["ingressClass"],"-o","name")
    kind=command("kubectl","--context",context,"-n",ns,"get","secret",access["tlsSecret"],"-o","jsonpath={.type}").strip()
    if kind!="kubernetes.io/tls": raise ValueError("Existing TLS Secret required")
    values=json.loads(command("helm","--kube-context",context,"--namespace",ns,"get","values","lsk-platform","-o","json"))
    merged=merge_access(values,access)
    with tempfile.TemporaryDirectory() as tmp:
        f=Path(tmp)/"values.json"
        f.write_text(json.dumps(merged),encoding="utf-8")
        stream("helm","lint","deploy/helm/lsk-platform","-f",str(f))
        stream("helm","--kube-context",context,"--namespace",ns,"upgrade","lsk-platform","deploy/helm/lsk-platform",
               "--reset-values","-f",str(f),"--atomic","--wait","--timeout","10m")
    print("Ingress and SSO configuration rolled out. Test real browser login and isolation; retain rollback access.")

if __name__=="__main__":main()
