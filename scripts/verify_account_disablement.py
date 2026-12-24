"""Test fresh-login disablement of one newly created disposable Keycloak user.

No existing identities or platform grants are modified. Existing bearer-token
revocation and real workforce deprovisioning require independent review.
"""
import argparse
import json
import re
import secrets
from datetime import datetime, timezone
from urllib.parse import urlencode

from scripts.complete_gcp_release import state, context_check
from scripts.enterprise_lab_acceptance import PRIVATE, save
from scripts.setup_rtellus_sso import (PROJECT, IDP, REALM, admin_token, https_session,
                                      authorize, require_release, discovery_preflight, OIDC)
from scripts.run_private_identity_lab import call, expect


def status_only(result, expected):
    if result[0]!=expected:raise ValueError("Unexpected Keycloak HTTP status: "+str(result[0]))

def run(project,sha):
    s=state(project);ctx=context_check(s);require_release(s,ctx,sha)
    discovery_preflight(json.loads(OIDC.read_text()))
    session=https_session();token=admin_token(ctx)
    root=IDP+"/admin/realms/"+REALM+"/users"
    username="lsk-disable-drill-"+secrets.token_hex(8)
    row={"username":username,"password":secrets.token_urlsafe(32)}
    query=root+"?"+urlencode({"username":username,"exact":"true"})
    result={"project":project,"release_sha":sha,"fresh_login_before_disable":False,"fresh_login_denied":False,"cleanup_pass":False,
            "scope":"New unbound synthetic Keycloak account; does not prove revocation of already-issued tokens or workforce deprovisioning"}
    endpoint=None
    created=False
    try:
        status_only(call(session,root,"POST",{"username":username,"enabled":True,"emailVerified":True,"firstName":"Synthetic","lastName":"Disablement","email":username+"@example.invalid","requiredActions":[],"credentials":[{"type":"password","value":row["password"],"temporary":False}]},token=token),201)
        created=True
        items=expect(call(session,query,token=token),200)
        if len(items)!=1 or items[0].get("username")!=username or not re.fullmatch(r"[a-fA-F0-9-]{36}",items[0].get("id","")):
            raise ValueError("Cannot uniquely identify disposable account")
        endpoint=root+"/"+items[0]["id"]
        authorize(row)
        result["fresh_login_before_disable"]=True
        status_only(call(session,endpoint,"PUT",{"enabled":False},token=token),204)
        if expect(call(session,endpoint,token=token),200).get("enabled") is not False:raise ValueError("Disablement not confirmed")
        try:authorize(row)
        except ValueError as exc:
            if str(exc)!="Unexpected authorization callback; inspect account requirements":raise
            result["fresh_login_denied"]=True
        else:raise ValueError("Disabled account received fresh authorization")
    finally:
        try:
            if endpoint:
                status_only(call(session,endpoint,"DELETE",token=token),204)
            elif created:
                # Refuse guessing an identity; keep a nonsecret name for operator cleanup.
                result["cleanup_username"]=username
            if not expect(call(session,query,token=token),200):result["cleanup_pass"]=True
        finally:
            result["observed_at"]=datetime.now(timezone.utc).isoformat()
            save(PRIVATE/"sso-disablement.json",result)
    if not all(result[k] for k in ("fresh_login_before_disable","fresh_login_denied","cleanup_pass")):raise ValueError("Incomplete disablement")
    

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("--project",default=PROJECT);p.add_argument("--release-sha",required=True)
    p.add_argument("--confirm-synthetic-account",action="store_true");a=p.parse_args()
    if a.project!=PROJECT or not a.confirm_synthetic_account or not re.fullmatch(r"[a-f0-9]{40}",a.release_sha):p.error("Confirm synthetic account and exact live release")
    run(a.project,a.release_sha)

if __name__=="__main__":main()
