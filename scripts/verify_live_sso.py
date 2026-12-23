"""Exercise the real private Studio/Keycloak browser flow for approved lab accounts.
No provisioning, token printing, paid inference, role changes or credential storage.
"""
import argparse
from contextlib import closing
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit
from scripts.enterprise_lab_acceptance import PRIVATE, private_path, save
from scripts.enable_enterprise_access import validate_access, discovery_preflight
from scripts.prepare_gcp_features import DEPARTMENTS, tenants
from scripts.complete_gcp_release import state, context_check
from scripts.operations_acceptance import provenance

ROLES=("tenant_admin","developer","viewer")


def validate_accounts(rows):
    expected={(d,r) for d in DEPARTMENTS for r in ROLES}
    if not isinstance(rows,list) or len(rows)!=len(expected): raise ValueError("Exactly 24 approved lab identities required")
    seen=set();names=set()
    for row in rows:
        if set(row)!={"department","role","username","password"} or not all(isinstance(v,str) and v.strip() for v in row.values()): raise ValueError("Invalid account record")
        item=(row["department"],row["role"])
        if item not in expected or item in seen or row["username"] in names: raise ValueError("Duplicate/invalid department-role or account")
        seen.add(item);names.add(row["username"])
    return rows


def origin(url):
    u=urlsplit(url)
    return u.scheme+"://"+u.netloc


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("--project",required=True);p.add_argument("--release-sha",required=True)
    p.add_argument("--config",type=Path,default=PRIVATE/"private-oidc.json");p.add_argument("--accounts",type=Path,required=True)
    p.add_argument("--confirm-approved-lab-identities",action="store_true")
    a=p.parse_args()
    if not a.confirm_approved_lab_identities or not re.fullmatch(r"[a-f0-9]{40}",a.release_sha):p.error("Confirm approved lab accounts and exact deployed source SHA")
    cfg=validate_access(json.loads(private_path(a.config).read_text()));accounts=validate_accounts(json.loads(private_path(a.accounts).read_text()))
    folder=PRIVATE/"department_credentials";ids=tenants(folder,DEPARTMENTS)
    apps={d:json.loads((folder/(d+".json")).read_text())["app_id"] for d in DEPARTMENTS}
    s=state(a.project); ctx=context_check(s)
    if not provenance(s,ctx,a.release_sha).get("registry_tag_and_spec_match"):
        raise ValueError("Live source release does not match all runtime image pins")
    discovery_preflight(cfg);studio="https://"+cfg["host"];idp=origin(cfg["oidc"]["issuer"])
    allowed={studio,idp}; count=0; denied=0
    from playwright.sync_api import sync_playwright
    result={"project":a.project,"release_sha":a.release_sha,"observed_at":datetime.now(timezone.utc).isoformat(),"browser_login_pass":False,"tenant_role_matches":0,"cross_tenant_denials":0,"tls_verified":False,"password_login_disabled":False,"scope":"Approved live lab browser accounts and read-only document-list ACLs; not logout/disablement or penetration testing"}
    try:
        with sync_playwright() as p:
            browser=p.chromium.launch(headless=True)
            try:
                for row in accounts:
                    d,r=row["department"],row["role"]
                    with closing(browser.new_context(ignore_https_errors=False)) as context:
                        context.route("**/*",lambda route:route.continue_() if origin(route.request.url) in allowed else route.abort())
                        page=context.new_page(); page.goto(studio+"/",wait_until="domcontentloaded")
                        password_cfg=page.request.get(studio+"/v1/studio/password-config",max_redirects=0)
                        if not password_cfg.ok or password_cfg.json().get("enabled") is not False:raise ValueError("Password login still enabled")
                        page.locator("#enterpriseSSO").click();page.wait_for_url(idp+"/**")
                        if origin(page.url)!=idp:raise ValueError("Unexpected IdP login destination")
                        page.locator("#username").fill(row["username"]);page.locator("#password").fill(row["password"])
                        with page.expect_response(lambda response:response.url==studio+"/v1/me",timeout=30000) as pending:
                            page.locator("#kc-login").click()
                        response=pending.value
                        if not response.ok:raise ValueError("OIDC credential rejected")
                        me=response.json()
                        if me.get("tenant")!=ids[d] or me.get("role")!=r:raise ValueError("Unexpected tenant or role")
                        page.locator("#shell").wait_for(state="visible")
                        auth=response.request.all_headers().get("authorization","")
                        if not auth.startswith("Bearer "):raise ValueError("Browser access token unavailable")
                        def docs(app):return page.request.get(studio+"/v1/apps/"+app+"/documents",headers={"Authorization":auth},max_redirects=0)
                        if not docs(apps[d]).ok:raise ValueError("Own application inaccessible")
                        count+=1
                        if r=="viewer":
                            for other,app in apps.items():
                                if other!=d:
                                    if docs(app).status not in (403,404):raise ValueError("Cross-tenant denial failed")
                                    denied+=1
            finally:browser.close()
        result.update(browser_login_pass=count==24 and denied==56,tenant_role_matches=count,cross_tenant_denials=denied,tls_verified=True,password_login_disabled=True)
    except Exception as exc:
        result.update(tenant_role_matches=count,cross_tenant_denials=denied,error_type=type(exc).__name__)
        raise SystemExit("Live SSO verification failed: "+type(exc).__name__) from None
    finally:save(PRIVATE/"live-sso-verification.json",result)

if __name__=="__main__":main()
