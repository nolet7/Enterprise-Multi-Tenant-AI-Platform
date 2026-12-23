"""One resumable operator entry point. Live checks are not independent signoffs.
Default run refreshes non-mutating inventory; opt-in identity preparation and billing
configuration do not deploy paid features, disable passwords, or change production approvals.
"""
import argparse
import json
import re
import subprocess
import queue
import shutil
import threading
from contextlib import contextmanager
import sys
from datetime import datetime, timezone
from pathlib import Path

from scripts.activate_gcp_features import command
from scripts.complete_gcp_release import state, context_check
from scripts.enterprise_lab_acceptance import PRIVATE, save, collect, billing_config, private_path
from scripts.finalize_enterprise_milestones import status, read
from scripts.operations_acceptance import billing_discover
from scripts.configure_department_budgets import local_url


def build_report(project, sha, rows):
    evidence=status(PRIVATE,project,sha)
    return {"observed_at":datetime.now(timezone.utc).isoformat(),"project":project,"release_sha":sha,
            "tasks":rows,"gates":evidence["gates"],"production_certified":False,
            "scope":"Resumable operator workflow. External prerequisites and independent acceptance are never inferred."}


def run_module(name,*args):
    subprocess.run([sys.executable,"-m",name,*map(str,args)],check=True)


@contextmanager
def private_forward(context, namespace):
    exe=shutil.which("kubectl")
    if not exe: raise ValueError("kubectl missing")
    proc=subprocess.Popen([exe,"--context",context,"-n",namespace,"port-forward","--address=127.0.0.1","svc/lsk-platform",":8000"],stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True)
    lines=queue.Queue()
    def receive():
        for line in proc.stdout: lines.put(line)
    threading.Thread(target=receive,daemon=True).start()
    try:
        for _ in range(10):
            line=lines.get(timeout=10)
            m=re.search(r"Forwarding from 127\.0\.0\.1:(\d+) -> 8000",line)
            if m:
                yield "http://127.0.0.1:"+m.group(1)
                return
        raise ValueError("Private port-forward unavailable")
    finally:
        proc.terminate()
        try: proc.wait(timeout=10)
        except subprocess.TimeoutExpired: proc.kill(); proc.wait()


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("phase",choices=("status","run")); p.add_argument("--project",required=True)
    p.add_argument("--release-sha",required=True); p.add_argument("--url",help="Existing trusted loopback forward; defaults to fresh temporary port-forward")
    p.add_argument("--identity-config",type=Path,default=PRIVATE/"private-endpoints-config.json")
    p.add_argument("--prepare-identity",action="store_true",help="Opt in to approved DNS/TLS and Keycloak deployment; never cut over Studio")
    p.add_argument("--configure-billing",action="store_true",help="Save billing config only if actual unique export table exists")
    p.add_argument("--verify-agents",action="store_true",help="Explicitly re-run live tests; may consume quotas/provider budget")
    p.add_argument("--verify-ci",action="store_true",help="Query exact deployed source GitHub workflow runs (read-only)")
    p.add_argument("--verify-signed",action="store_true",help="Verify prebuilt attested image and deployment pins")
    p.add_argument("--apply",action="store_true")
    a=p.parse_args()
    if not re.fullmatch(r"[a-f0-9]{40}",a.release_sha): p.error("Exact deployed release SHA required")
    if a.phase=="status":
        r=build_report(a.project,a.release_sha,[])
        for k,v in r["gates"].items(): print(k+": "+v["status"])
        return
    if any((a.prepare_identity,a.configure_billing,a.verify_agents)) and not a.apply: p.error("Explicit --apply required for selected operations")
    s=state(a.project); ctx=context_check(s)
    if a.url:
        execute(a,local_url(a.url),s,ctx)
    else:
        with private_forward(ctx,s["namespace"]) as base:
            execute(a,base,s,ctx)


def execute(a,base,s,ctx):
    rows=[]
    def task(name,fn):
        try:
            outcome=fn() or {}; rows.append({"task":name,"status":"observed",**outcome})
        except Exception as exc:
            # No arbitrary error body, tokens, or other secrets in receipt.
            rows.append({"task":name,"status":"failed_or_unavailable","error_type":type(exc).__name__})
        print(name+": "+rows[-1]["status"],flush=True)
        save(PRIVATE/"enterprise-completion.json",build_report(a.project,a.release_sha,rows))
    def inventory():
        r=collect(s,ctx,base)
        save(PRIVATE/"enterprise-lab-inventory.json",r)
        if not r["inventory_pass"]: raise ValueError("Inventory not ready")
    task("inventory",inventory)
    task("image_digest",lambda:run_module("scripts.operations_acceptance","provenance","--project",a.project,"--release-sha",a.release_sha))
    task("monitoring",lambda:run_module("scripts.operations_acceptance","inventory","--project",a.project,"--url",base))
    def identity():
        # Recognize an existing deployment but never take over or overwrite it.
        def kub(*args):return command("kubectl","--context",ctx,*args)
        dep=kub("-n","lsk-identity","get","deployment","lsk-keycloak","--ignore-not-found","-o","name").strip()
        db=kub("-n","lsk-identity","get","secret","keycloak-db","--ignore-not-found","-o","name").strip()
        if not db:return {"status":"blocked","reason":"Run reviewed prepare_keycloak_cloud_sql apply first"}
        if not a.prepare_identity:
            return {"status":"pending","database_secret_present":True,"deployment_present":bool(dep),"reason":"Live DNS/TLS and browser SSO remain separate"}
        cfg=private_path(a.identity_config)
        if not cfg.is_file():return {"status":"blocked","reason":"Approved private endpoint configuration and certificates required"}
        run_module("scripts.prepare_private_endpoints","apply","--project",a.project,"--config",cfg,"--confirm-domain-and-tls")
        if not dep:
            run_module("scripts.deploy_private_keycloak","deploy","--project",a.project,"--config",PRIVATE/"keycloak-private.json","--apply","--confirm-private-prerequisites")
        else:
            kub("-n","lsk-identity","rollout","status","deployment/lsk-keycloak","--timeout=120s")
        return {"status":"prepared","reason":"OIDC verifier staging, actual user binding/tests and reviewed cutover still required"}
    task("private_identity",identity)
    def billing():
        result=billing_discover(a.project+".billing_export",a.project)
        tables=result["detailed_export_tables"]
        if len(tables)!=1:return {"status":"blocked","reason":"Billing administrator must enable detailed export; wait for real table"}
        table=tables[0]
        if not a.configure_billing:return {"status":"available","table":table,"reason":"Reviewed billing-config/plan and invoice reconciliation required"}
        cfg=billing_config(a.project,table,a.project+"-finops-invoices",a.project+"-finops-reports",10_000_000_000)
        for bucket in (cfg["invoice_bucket"],cfg["report_bucket"]):
            command("gcloud","storage","buckets","describe","gs://"+bucket,"--project",a.project,"--format=value(name)")
        path=PRIVATE/"billing.json"
        if path.exists() and read(PRIVATE,"billing.json")!=cfg:raise ValueError("Existing billing config differs; review manually")
        if not path.exists():save(path,cfg)
        return {"status":"prepared","table":table,"reason":"Use reviewed Terraform plan and billing-run; invoice completeness separate"}
    task("billing",billing)
    if a.verify_ci or a.verify_signed:
        task("release_ci",lambda:run_module("scripts.verify_release_ci","--project",a.project,"--release-sha",a.release_sha))
    if a.verify_signed:
        task("signed_release",lambda:run_module("scripts.verify_signed_release","--project",a.project,"--release-sha",a.release_sha))
    if a.verify_agents:
        task("department_runtime",lambda:run_module("scripts.automate_department_delivery","verify","--url",base,"--apply"))
    save(PRIVATE/"enterprise-completion.json",build_report(a.project,a.release_sha,rows))
    print("Remaining gates:")
    for k,v in status(PRIVATE,a.project,a.release_sha)["gates"].items():
        if v["status"] not in ("observed","review_recorded"): print("-",k+":",v["scope"])
    print("No production readiness certification; inspect receipt for blocked or incomplete work.")
    if any(r["status"]=="failed_or_unavailable" for r in rows): raise SystemExit(1)

if __name__=="__main__":main()
