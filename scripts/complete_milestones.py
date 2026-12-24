"""One resumable final-delivery workflow. No automatic independent approvals."""
import argparse
import ipaddress
import json
import math
import os
from pathlib import Path
import re
import subprocess
import sys

from scripts.activate_gcp_features import command
from scripts.complete_gcp_release import state, context_check
from scripts.deploy_enterprise import Pipeline, Blocked, lock, call, verify_release, local_governance, review_checklist
from scripts.enterprise_lab_acceptance import PRIVATE, private_path, save
from scripts.finalize_enterprise_milestones import status
from scripts.prepare_gcp_features import ROOT
from scripts.provision_resilience_sandbox import SOURCE, REGION, CLONE, require_project, outputs, paths
from scripts.sandbox_governance import sandbox_identity

DEFAULT=ROOT/"config/deployment/milestones.lab.json"
TASKS=("release","sso","sso_disablement","billing","security","local_governance","provision","deploy","capacity","telemetry","noisy_capacity","recovery","sandbox_governance","image_rollback")
LIVE="ai-platform-lab-509800"


def load(path):
    c=json.loads(path.read_text())
    if set(c)!={"project","release_sha","sandbox_project","max_nodes","capacity","invoice_totals"} or c["project"]!=LIVE:
        raise ValueError("Unexpected project/configuration")
    if not re.fullmatch(r"[a-f0-9]{40}",c["release_sha"]) or not re.fullmatch(r"lsk-drill-[a-z0-9-]{1,18}[a-z0-9]",c["sandbox_project"]):
        raise ValueError("Exact release SHA and separate sandbox required")
    if type(c["max_nodes"])!=int or not 2<=c["max_nodes"]<=6:raise ValueError("Sandbox node limit")
    cap=c["capacity"]
    if set(cap)!={"duration","concurrency","min_rps","max_p95_ms","max_p99_ms"}:raise ValueError("Capacity config")
    if type(cap["duration"])!=int or not 1800<=cap["duration"]<=3600 or type(cap["concurrency"])!=int or not 1<=cap["concurrency"]<=32:
        raise ValueError("Capacity bounds")
    for k in ("min_rps","max_p95_ms","max_p99_ms"):
        if type(cap[k]) not in (int,float) or not math.isfinite(cap[k]) or cap[k]<=0:raise ValueError("Invalid capacity threshold")
    private_path(Path(c["invoice_totals"]))
    return c


def approved_cidr(value):
    net=ipaddress.ip_network(value.strip(),strict=True)
    if net.version!=4 or net.prefixlen<24 or not net.is_global:
        raise ValueError("Specify a narrow, approved public workstation IPv4 CIDR")
    return str(net)


def tfvars(c,cidr=None):
    path=PRIVATE/"resilience.tfvars"
    if path.exists() and cidr is None:
        return path
    if cidr is None:
        cidr=input("Approved workstation public IPv4 CIDR: ")
    content=f'project_id = "{c["sandbox_project"]}"\nadmin_cidr = "{approved_cidr(cidr)}"\nmax_nodes = {c["max_nodes"]}\n'
    if path.exists() and path.read_text()!=content:raise Blocked("Private tfvars differs; review it rather than overwrite")
    path.parent.mkdir(parents=True,exist_ok=True)
    if not path.exists():path.write_text(content)
    return path


def confirm_plan(path):
    receipt=json.loads(path.read_text())
    proposed=receipt["plan_sha256"]
    print("Review the displayed plan and costs. Exact plan SHA256:",proposed,flush=True)
    if input("Paste approved SHA256 (or Enter to stop): ").strip()!=proposed:
        raise Blocked("Plan not approved; retained for review")
    return proposed


def provision(c,a):
    project=c["sandbox_project"];require_project(project)
    b=json.loads(command("gcloud","billing","projects","describe",project,"--format=json"))
    if b.get("billingEnabled") is not True:raise Blocked("Sandbox billing not enabled")
    if not a.confirm_sandbox_costs:raise Blocked("Explicit sandbox costs approval required")
    # Always use a fresh reviewed plan, even if resources already exist.
    f=tfvars(c,a.admin_cidr)
    args=("--project",project)
    call("scripts.provision_resilience_sandbox","plan",*args,"--tfvars",f)
    _,receipt=paths(project,False)
    sha=confirm_plan(receipt)
    call("scripts.provision_resilience_sandbox","apply",*args,"--confirm-plan-sha256",sha,"--confirm-sandbox-costs")


def deploy(c,a):
    if not a.confirm_sandbox_costs:raise Blocked("Explicit sandbox costs approval required")
    call("scripts.provision_resilience_sandbox","deploy","--project",c["sandbox_project"],"--release-sha",c["release_sha"],"--confirm-sandbox-costs")


def capacity(c,a,noisy=False):
    if not a.confirm_sandbox_costs:raise Blocked("Explicit sandbox costs approval required")
    project=c["sandbox_project"];ctx,out,digest=sandbox_identity(project,c["release_sha"])
    if noisy and not a.confirm_noisy_load:raise Blocked("Optional additional 30-minute noisy tenant load requires approval")
    old=command("kubectl","config","current-context").strip()
    args=[v for k,value in c["capacity"].items() for v in ("--"+k.replace("_","-"),str(value))]
    if noisy:args.extend(["--noisy-share","0.7"])
    try:
        command("kubectl","config","use-context",ctx)
        call("scripts.run_cloud_capacity","--project",project,"--region",REGION,"--cluster",SOURCE,"--namespace",SOURCE,"--bootstrap-secret",out["secret_ids"]["bootstrap"],*args,"--confirm-disposable-and-costs")
    finally:
        if old!=ctx and command("kubectl","config","current-context").strip()==ctx:
            command("kubectl","config","use-context",old)
    r=json.loads((PRIVATE/"cloud-capacity.json").read_text())
    if r.get("project")!=project or r.get("load_pass") is not True or r.get("report",{}).get("seconds",0)<1799:
        raise ValueError("Incomplete capacity receipt")
    r.update(release_sha=c["release_sha"],digest=digest,thresholds=c["capacity"])
    save(PRIVATE/"resilience-sandbox"/project/("noisy-capacity.json" if noisy else "capacity.json"),r)


def recovery(c,a):
    if not a.confirm_sandbox_costs:raise Blocked("Approve disposable restore overwrite and new PITR clone costs")
    sandbox_identity(c["sandbox_project"],c["release_sha"])
    call("scripts.run_sandbox_recovery","--project",c["sandbox_project"],"--release-sha",c["release_sha"],"--confirm-sandbox-overwrite-and-clone-costs")


def governance(c,a):
    if not a.confirm_sandbox_costs:raise Blocked("Approve synthetic sandbox fixtures")
    call("scripts.sandbox_governance","--project",c["sandbox_project"],"--release-sha",c["release_sha"],"--confirm-synthetic-governance")


def billing(c,a):
    from scripts.operations_acceptance import billing_discover
    project=c["project"];sha=c["release_sha"]
    if len(billing_discover(project+".billing_export",project)["detailed_export_tables"])!=1:
        raise Blocked("Enable actual detailed billing export at billing account; wait for one table")
    s=state(project);ctx=context_check(s)
    call("scripts.configure_milestone_billing","discover","--release-sha",sha)
    cron=command("kubectl","--context",ctx,"-n",s["namespace"],"get","cronjob","lsk-platform-finops-report","--ignore-not-found","-o","name").strip()
    if not cron:
        if not a.enable_billing_reporter:raise Blocked("Reporter absent; opt in with --enable-billing-reporter for reviewed live Helm/IAM change")
        call("scripts.configure_milestone_billing","plan","--release-sha",sha)
        choice=confirm_plan(PRIVATE/"finops-only-plan.json")
        call("scripts.configure_milestone_billing","apply","--release-sha",sha,"--confirm-plan-sha256",choice)
    invoice=private_path(Path(c["invoice_totals"]))
    if not a.confirm_billing_query or not invoice.is_file():
        raise Blocked("Supply actual scoped invoice totals and --confirm-billing-query")
    from datetime import datetime,timezone
    from scripts.verify_finops_reconciliation import amount
    expected=json.loads(invoice.read_text())
    if expected.get("project")!=project or expected.get("month")!=datetime.now(timezone.utc).strftime("%Y-%m") or expected.get("currency")!="USD" or "gcp" not in expected.get("totals",{}):
        raise Blocked("Invoice must match current UTC report month, project, currency")
    for v in expected["totals"].values():
        amount(v["usd"])
        if not v.get("reference"):raise Blocked("Invoice reference required")
    call("scripts.enterprise_lab_acceptance","billing-run","--project",project,"--apply")
    call("scripts.verify_finops_reconciliation","--project",project,"--release-sha",sha,"--invoice-totals",invoice)


def sso(c):
    receipt=PRIVATE/"live-sso-verification.json"
    if receipt.exists():
        r=json.loads(receipt.read_text())
        if r.get("project")==c["project"] and r.get("release_sha")==c["release_sha"] and r.get("browser_login_pass") is True and r.get("tenant_role_matches")==24 and r.get("cross_tenant_denials")==56 and r.get("tls_verified") is True and r.get("password_login_disabled") is True:
            return {"scope":"Existing exact-release technical SSO evidence retained; independent disablement review pending"}
    call("scripts.setup_rtellus_sso","verify","--project",c["project"],"--release-sha",c["release_sha"])


def cleanup(c,a):
    project=c["sandbox_project"];require_project(project);outputs(project)
    if not a.confirm_sandbox_costs:raise Blocked("Explicit cleanup authorization required")
    existing=json.loads(command("gcloud","sql","instances","list","--project",project,"--format=json"))
    clone=next((r for r in existing if r["name"]==CLONE),None)
    if clone:
        evidence=json.loads((PRIVATE/"managed-pitr-controlplane.json").read_text())
        if evidence.get("project")!=project or evidence.get("target")!=CLONE or not evidence.get("pitr_controlplane_pass"):
            raise Blocked("Clone identity not confirmed by receipt; review manually")
        if input("Confirm delete disposable clone by typing "+CLONE+": ").strip()!=CLONE:raise Blocked("Clone retained")
        command("gcloud","sql","instances","delete",CLONE,"--project",project,"--quiet")
    f=tfvars(c)
    call("scripts.provision_resilience_sandbox","destroy-plan","--project",project,"--tfvars",f)
    _,receipt=paths(project,True)
    choice=confirm_plan(receipt)
    call("scripts.provision_resilience_sandbox","destroy-apply","--project",project,"--confirm-plan-sha256",choice,"--confirm-sandbox-costs")


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("phase",choices=("plan","run","status","cleanup"))
    p.add_argument("--config",type=Path,default=DEFAULT)
    p.add_argument("--only",action="append",choices=TASKS)
    p.add_argument("--retry-task",action="append",choices=(*TASKS,"cleanup"),default=[])
    p.add_argument("--admin-cidr")
    p.add_argument("--apply",action="store_true")
    p.add_argument("--confirm-sandbox-costs",action="store_true")
    p.add_argument("--enable-billing-reporter",action="store_true")
    p.add_argument("--confirm-billing-query",action="store_true")
    p.add_argument("--confirm-sso-disablement",action="store_true")
    p.add_argument("--confirm-noisy-load",action="store_true")
    p.add_argument("--alternate-release-sha",help="Independently reviewed schema-compatible signed candidate for sandbox rollback")
    a=p.parse_args();c=load(a.config.expanduser())
    project,sha=c["project"],c["release_sha"]
    tasks=[t for t in TASKS if not a.only or t in a.only]
    if a.alternate_release_sha and not re.fullmatch(r"[a-f0-9]{40}",a.alternate_release_sha):p.error("Invalid alternate SHA")
    if a.phase=="plan":
        print(json.dumps({"config":c,"tasks":tasks,"scope":"No changes; run requires explicit approvals and external evidence"},indent=2));return
    pipe=Pipeline(project,sha,PRIVATE/"milestones")
    if a.phase=="status":
        print(json.dumps({"tasks":pipe.rows,"gates":status(PRIVATE,project,sha)["gates"]},indent=2));return
    if not a.apply:p.error("--apply required; no operations performed")
    os.umask(0o077)
    with lock(PRIVATE/"enterprise-deployment.lock"):
        pipe=Pipeline(project,sha,PRIVATE/"milestones")
        if a.phase=="cleanup":tasks=["cleanup"]
        for task in a.retry_task:
            if task not in tasks or task not in pipe.rows:p.error("Retry task must exist and be selected")
            if pipe.rows[task]["status"] not in ("failed_or_unavailable","running","blocked"):p.error("Only incomplete tasks may be retried")
            old=pipe.rows.pop(task)
            from uuid import uuid4
            save(pipe.path.parent/"attempts"/(task+"-"+uuid4().hex+".json"),old)
        pipe.checkpoint()
        if a.phase=="cleanup":
            if not pipe.step("cleanup",lambda:cleanup(c,a),once=c):raise SystemExit(1)
            return
        def disablement():
            if not a.confirm_sso_disablement:raise Blocked("Explicit synthetic Keycloak account approval required")
            call("scripts.verify_account_disablement","--project",project,"--release-sha",sha,"--confirm-synthetic-account")
        def image_rollback():
            if not a.confirm_sandbox_costs or not a.alternate_release_sha:raise Blocked("Supply reviewed schema-compatible alternate signed release and approve sandbox costs")
            call("scripts.sandbox_image_rollback","--project",c["sandbox_project"],"--release-sha",sha,"--alternate-sha",a.alternate_release_sha,"--confirm-schema-compatible-sandbox-rollback")
        funcs={"release":lambda:verify_release(project,sha),"sso":lambda:sso(c),"billing":lambda:billing(c,a),
               "security":lambda:call("scripts.enterprise_security_evidence","--project",project,"--release-sha",sha),
               "local_governance":lambda:local_governance(project,sha),"provision":lambda:provision(c,a),
               "deploy":lambda:deploy(c,a),"capacity":lambda:capacity(c,a),"noisy_capacity":lambda:capacity(c,a,True),"recovery":lambda:recovery(c,a),"sandbox_governance":lambda:governance(c,a),"telemetry":lambda:call("scripts.collect_sandbox_telemetry","--project",c["sandbox_project"],"--release-sha",sha),"sso_disablement":disablement,"image_rollback":image_rollback}
        requirements={"deploy":"provision","capacity":"deploy","telemetry":"capacity","noisy_capacity":"capacity","recovery":"deploy","sandbox_governance":"deploy","image_rollback":"deploy","sso_disablement":"sso"}
        results=[]
        for task in tasks:
            dependency=requirements.get(task)
            if dependency and pipe.rows.get(dependency,{}).get("status")!="observed":
                print(task+": blocked (complete "+dependency+" first)");results.append(False);continue
            if task in ("provision","deploy","capacity","noisy_capacity","recovery","sandbox_governance","image_rollback") and pipe.rows.get("cleanup",{}).get("status")=="observed":
                print(task+": sandbox was destroyed; start a separately reviewed drill");results.append(False);continue
            # Non-idempotent steps only once per config. Read checks can refresh.
            once={**c,"alternate_sha":a.alternate_release_sha} if task=="image_rollback" else c if task in ("provision","deploy","capacity","noisy_capacity","recovery","sandbox_governance","billing","sso_disablement") else None
            results.append(pipe.step(task,funcs[task],once=once))
        review_checklist(project,sha)
        print("Review status: python -m scripts.complete_milestones status")
        if not all(results):raise SystemExit(1)

if __name__=="__main__":
    main()
