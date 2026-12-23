"""Orchestrate the existing GCP release with a reviewed, non-destructive Terraform plan.

Run as an authorized operator on the workstation with Terraform state, Docker, gcloud,
and the private port-forward. No live operation is executed without a selected phase.
"""
import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

from scripts.activate_gcp_features import command
from scripts.prepare_gcp_features import ROOT, DEPARTMENTS, tenants
from scripts.configure_department_budgets import api, local_url

PRIVATE = Path.home()/".lsk-ai"

def digest_file(path):
    h=hashlib.sha256()
    with path.open("rb") as f:
        for data in iter(lambda:f.read(1024*1024),b""): h.update(data)
    return h.hexdigest()

def validate_plan(plan):
    changes=[]
    for item in plan.get("resource_changes",[]):
        actions=item.get("change",{}).get("actions",[])
        if "delete" in actions:
            raise ValueError("Destructive Terraform action rejected: "+item["address"])
        if actions!=["no-op"] and item.get("mode")=="managed":
            changes.append((item["address"],actions))
    if plan.get("errored") or plan.get("complete") is False:
        raise ValueError("Terraform plan is not complete")
    return changes

def stream(*args,env=None):
    exe=shutil.which(args[0])
    if not exe: raise RuntimeError("Missing "+args[0])
    subprocess.run([exe,*args[1:]],cwd=ROOT,env=env,check=True)

def module(name,*args,env=None):
    stream(sys.executable,"-m",name,*args,env=env)

def tf(*args):
    return command("terraform","-chdir=infra/gcp",*args)

def state(project):
    config={k:tf("output","-raw",k).strip() for k in ("project_id","region","cluster_name","namespace")}
    if config["project_id"]!=project:
        raise ValueError("Requested project differs from Terraform state")
    return config

def context_check(s):
    want=f"gke_{s['project_id']}_{s['region']}_{s['cluster_name']}"
    if command("kubectl","config","current-context").strip()!=want:
        raise ValueError("Select the correct GKE context before applying")
    return want

def current_sha():
    return command("git","rev-parse","HEAD").strip()

def preflight(s, url):
    context_check(s)
    if api(url,"/readyz").get("status")!="ready":
        raise ValueError("Private API not ready")
    if command("git","status","--porcelain").strip():
        raise ValueError("Commit or remove untracked local source changes before building")

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("phase",choices=["plan","apply","verify"])
    p.add_argument("--project",required=True)
    p.add_argument("--langsmith",action="store_true",help="Include the existing LangSmith secret in the planned rollout")
    p.add_argument("--billing-config",type=Path,help="Actual finance-approved JSON configuration for the plan")
    p.add_argument("--url",default="http://127.0.0.1:8000")
    p.add_argument("--confirm-plan",action="store_true",help="Required for applying the reviewed saved plan")
    p.add_argument("--billing",action="store_true",help="Verify optional billing CronJob")
    a=p.parse_args()
    os.umask(0o077)
    PRIVATE.mkdir(exist_ok=True)
    url=local_url(a.url)
    s=state(a.project)
    plan=PRIVATE/"lsk-completion.tfplan"
    manifest=PRIVATE/"lsk-completion-plan.json"
    if a.phase=="plan":
        tenants(PRIVATE/"department_credentials",DEPARTMENTS)
        args=["--write"]
        if a.billing_config: args+=["--billing-config",str(a.billing_config.expanduser().resolve())]
        module("scripts.prepare_gcp_features",*args)
        varsfile=PRIVATE/"gcp-features.tfvars.json"
        cfg=json.loads(varsfile.read_text())
        stream("terraform","-chdir=infra/gcp","init")
        stream("terraform","-chdir=infra/gcp","plan",f"-var-file={varsfile}",f"-out={plan}")
        changes=validate_plan(json.loads(tf("show","-json",str(plan))))
        # Never persist terraform show -json: it may contain sensitive state.
        manifest.write_text(json.dumps({"sha":current_sha(),"plan_sha256":digest_file(plan),
                                         "project":a.project,"langsmith":a.langsmith,
                                         "billing":bool(cfg.get("billing_reporting"))},indent=2))
        print("Review the saved plan before apply. Non-destructive managed changes:",len(changes))
        for address,actions in changes: print(address,",".join(actions))
        print("Plan:",plan)
        return
    if a.phase=="apply":
        if not a.confirm_plan: p.error("Review the saved plan; then add --confirm-plan to apply")
        m=json.loads(manifest.read_text())
        if m.get("project")!=a.project or m.get("sha")!=current_sha() or m.get("plan_sha256")!=digest_file(plan):
            raise ValueError("Saved plan is not bound to this project/commit; plan again")
        validate_plan(json.loads(tf("show","-json",str(plan))))
        preflight(s,url)
        # Confirm the key before provisioning extra resources; do not print or persist it.
        if m["langsmith"]:
            key=command("gcloud","secrets","versions","access","latest","--project",a.project,"--secret","lsk-ai-langsmith").strip()
            if not key: raise ValueError("LangSmith secret is empty")
            del key
        stream("bash","scripts/build_gcp_image.sh","--apply")
        digest=(PRIVATE/"release-digest").read_text().strip()
        if not re.fullmatch(r"sha256:[0-9a-f]{64}",digest): raise ValueError("Invalid published digest")
        stream("terraform","-chdir=infra/gcp","apply",str(plan))
        args=["--workers","--digest",digest,"--url",url,"--apply"]
        if m["langsmith"]: args+=["--langsmith"]
        if m["billing"]: args+=["--billing"]
        module("scripts.activate_gcp_features",*args)
        print("Rollout finished. Reconnect port-forward, then run verify. Keep production acceptance separate.")
        return
    # Read-only inventory plus explicit live API readiness.
    context_check(s)
    args=["--workers"]
    if a.billing: args+=["--billing"]
    module("scripts.verify_gcp_release",*args)
    ready=api(url,"/readyz")
    if ready.get("status")!="ready": raise ValueError("Private API not ready")
    print("API readiness verified. This is not evidence of load, DR, SSO, or invoice reconciliation.")

if __name__=="__main__": main()
