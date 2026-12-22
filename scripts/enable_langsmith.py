"""Preserve existing tenant routes while opting into metadata-only LangSmith."""
import argparse
import os
from pathlib import Path
from scripts.prepare_gcp_features import DEPARTMENTS, ROOT, tenants
from scripts.activate_gcp_features import policy_with_trace
from scripts.configure_department_budgets import api, local_url

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--department",action="append",required=True,choices=DEPARTMENTS)
    p.add_argument("--url",default="http://127.0.0.1:8000")
    p.add_argument("--credentials",type=Path,default=Path.home()/".lsk-ai/department_credentials")
    p.add_argument("--apply",action="store_true")
    a=p.parse_args()
    d=a.credentials.expanduser().resolve()
    if d.is_relative_to(ROOT): p.error("Credentials must remain outside Git")
    mapping=tenants(d,a.department)
    if not a.apply:
        print("Dry run: add langsmith-metadata to existing approved model policy for",", ".join(mapping))
        return
    token=os.environ.get("BOOTSTRAP_TOKEN")
    if not token: p.error("Set BOOTSTRAP_TOKEN from Secret Manager")
    base=local_url(a.url)
    planned={}
    for slug,tid in mapping.items():
        path=f"/v1/tenants/{tid}/policy"
        planned[slug]=(path,policy_with_trace(api(base,path,token)))
    for slug,(path,policy) in planned.items():
        api(base,path,token,policy)
        print("Enabled metadata tracing:",slug)

if __name__=="__main__": main()
