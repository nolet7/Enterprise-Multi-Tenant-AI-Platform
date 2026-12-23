"""Seed the already onboarded Risk workspace with synthetic policy and a draft agent."""
import argparse
import json
from pathlib import Path
from scripts.configure_department_budgets import local_url
from scripts.onboard_departments import api
from scripts.prepare_gcp_features import ROOT, tenants

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--credentials",type=Path,default=Path.home()/".lsk-ai/department_credentials")
    p.add_argument("--url",default="http://127.0.0.1:8000")
    p.add_argument("--model",choices=["local-evidence","openrouter-gemini-flash-lite"],default="local-evidence")
    p.add_argument("--evaluate",action="store_true",help="Run initial evaluation; external model calls may be billed")
    p.add_argument("--apply",action="store_true")
    a=p.parse_args()
    profile=json.loads((ROOT/"config/use-cases/enterprise-risk.json").read_text())
    print(f"{profile['application']} -> {profile['agent']} ({a.model}); fictional policy; no deployment submitted.")
    if not a.apply:
        print("Dry run only.")
        return
    folder=a.credentials.expanduser().resolve()
    if folder.is_relative_to(ROOT): p.error("Credentials must remain outside Git")
    tenants(folder,["risk"])
    r=json.loads((folder/"risk.json").read_text())
    base=local_url(a.url)
    token=r["developer"]["token"]
    root=f"/v1/apps/{r['app_id']}"
    apps=api(base,"GET","/v1/apps",token)
    if not any(x["id"]==r["app_id"] and x["name"]==profile["application"] for x in apps):
        raise ValueError("Risk application not available; verify onboarding")
    if not any(m["id"]==a.model for m in api(base,"GET","/v1/models",token)): p.error("Selected model not approved")
    if any(x["name"]==profile["agent"] for x in api(base,"GET",root+"/agents",token)):
        raise SystemExit("Risk agent already exists. Review it in Studio; no knowledge or version changed.")
    api(base,"POST",root+"/documents",token,profile["document"])
    agent=api(base,"POST",root+"/agents",token,{"name":profile["agent"],"spec":{**profile["spec"],"model":a.model}})
    if a.evaluate:
        result=api(base,"POST",root+"/agents/"+agent["id"]+"/versions/1/evaluate",token,{})
        print("Evaluation:",result["state"])
        if result["state"]!="passed": raise SystemExit("Evaluation did not pass; review in Studio before promotion.")
    print("Risk agent draft created. Use Studio to review and independently approve releases.")
if __name__=="__main__": main()
