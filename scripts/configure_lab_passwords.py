"""Bind existing departmental identities to private-lab username/password accounts."""
import argparse
import getpass
import json
import os
import secrets
from pathlib import Path
from urllib.request import Request, build_opener, ProxyHandler, HTTPRedirectHandler
from urllib.error import HTTPError
from urllib.parse import urlsplit

class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):
        return None

DEPARTMENTS = json.loads((Path(__file__).resolve().parents[1]/"config/departments/lab-budgets.json").read_text())["departments"]

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--credentials", type=Path, default=Path.home()/".lsk-ai"/"department_credentials")
    p.add_argument("--department",action="append",choices=DEPARTMENTS,help="Limit bindings to selected departments; default: completed active departments")
    p.add_argument("--url", default="http://127.0.0.1:8000")
    a=p.parse_args()
    url=urlsplit(a.url)
    if url.scheme!="http" or url.hostname not in {"127.0.0.1","localhost","::1"} or url.username or url.password or url.path not in {"","/"} or url.query or url.fragment:
        raise SystemExit("Use a local trusted port-forward")
    folder=a.credentials.expanduser().resolve()
    if folder.is_relative_to(Path(__file__).resolve().parent.parent):
        raise SystemExit("Credentials must remain outside the source tree")
    selected=a.department or DEPARTMENTS
    if len(set(selected))!=len(selected): p.error("Duplicate department")
    records=[]
    for slug in selected:
        f=folder/(slug+".json")
        if not f.exists() and not a.department: continue
        r=json.loads(f.read_text())
        if r.get("slug")!=slug or r.get("status")!="created":
            if a.department: p.error("Unfinished or mismatched department record: "+slug)
            continue
        records.append(r)
    if not records:
        raise SystemExit("No completed department records")
    bootstrap=os.environ.get("BOOTSTRAP_TOKEN") or getpass.getpass("Bootstrap token: ")
    password=os.environ.get("LAB_USER_PASSWORD") or getpass.getpass("Initial lab developer/viewer password: ")
    if not 8<=len(password)<=128:
        raise SystemExit("Password must be 8–128 characters")
    opener=build_opener(ProxyHandler({}),NoRedirect())
    with opener.open(a.url.rstrip("/")+"/v1/studio/password-config",timeout=10) as resp:
        if not json.load(resp).get("enabled"):
            raise SystemExit("Lab password login is disabled. Deploy the optional Helm profile first.")
    os.umask(0o077)
    adminfile=folder/"lab_admin_passwords.json"
    admins=json.loads(adminfile.read_text()) if adminfile.exists() else {}
    for r in records:
        name=r["slug"]+"-admin"
        if name not in admins:
            admins[name]=secrets.token_urlsafe(24)
    tmp=adminfile.with_suffix(".tmp")
    tmp.write_text(json.dumps(admins,indent=2))
    tmp.replace(adminfile)
    for r in records:
        for role in ("admin","developer","viewer"):
            name=r["slug"]+"-"+role
            body={"tenant_id":r["tenant_id"],"identity_id":r[role]["identity_id"],"username":name,"password":admins[name] if role=="admin" else password}
            request=Request(a.url.rstrip("/")+"/v1/studio/password-bindings",data=json.dumps(body).encode(),method="POST",headers={"Authorization":"Bearer "+bootstrap,"Content-Type":"application/json"})
            try:
                with opener.open(request,timeout=30) as response:
                    if not json.load(response).get("bound"):
                        raise RuntimeError("Binding not confirmed")
            except HTTPError as exc:
                raise SystemExit(f"Could not bind {name}: HTTP {exc.code}") from None
            print("Configured:",name)
    print("Private lab credentials configured. Unique administrator passwords saved privately in:",adminfile)
    print("Keep this file private; do not commit it. Rerunning this tool resets sessions.")

if __name__=="__main__":
    main()
