"""Provision a reviewed, disposable GKE/Cloud SQL resilience environment.

Never provisions the production project or imports its data. Requires an existing
billing-enabled, labeled sandbox project. Explicit saved plan approvals and
a separate deployment step; no implicit teardown.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
from urllib.request import Request, urlopen

from scripts.activate_gcp_features import command
from scripts.complete_gcp_release import stream, current_sha
from scripts.enterprise_lab_acceptance import PRIVATE, private_path, save
from scripts.prepare_gcp_features import ROOT
from scripts.verify_signed_release import REPO, WORKFLOW

TF_DIR = "infra/sandboxes/resilience"
LIVE = "ai-platform-lab-509800"
SOURCE = "lsk-drill-capacity"
TARGET = "lsk-drill-target"
CLONE = "lsk-drill-pitr"
REGION = "us-central1"


def require_project(project):
    if project == LIVE or not re.fullmatch(r"lsk-drill-[a-z0-9-]{1,18}[a-z0-9]", project):
        raise ValueError("Use an approved dedicated lsk-drill-* sandbox project")
    row = json.loads(command("gcloud","projects","describe",project,"--format=json"))
    if row.get("projectId") != project or row.get("labels",{}).get("lsk-purpose") != "disposable-resilience":
        raise ValueError("Sandbox project identity or explicit disposable-resilience label missing")


def tf(*args):
    return command("terraform","-chdir="+TF_DIR,*args)


def tf_stream(*args):
    stream("terraform","-chdir="+TF_DIR,*args)


def validate_plan(plan, project, destroy=False):
    if project == LIVE or not re.fullmatch(r"lsk-drill-[a-z0-9-]{1,18}[a-z0-9]", project):
        raise ValueError("Invalid sandbox plan project")
    if plan.get("variables",{}).get("project_id",{}).get("value") != project:
        raise ValueError("Saved plan belongs to a different project")
    if plan.get("errored") or plan.get("complete") is False:
        raise ValueError("Incomplete Terraform plan")
    allowed = {("no-op",),("delete",)} if destroy else {("no-op",),("create",),("update",)}
    changes = []
    for row in plan.get("resource_changes",[]):
        if row.get("mode") != "managed":
            continue
        change = row["change"]
        actions = tuple(change["actions"])
        if actions not in allowed:
            raise ValueError("Disallowed Terraform action: "+row["address"])
        for side in ("before","after"):
            values = change.get(side) or {}
            if values.get("project") not in (None,project):
                raise ValueError("Cross-project Terraform resource")
        if actions != ("no-op",):
            changes.append((row["address"],actions))
    return changes


def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def paths(project, destroy):
    folder = PRIVATE/"resilience-sandbox"/project
    prefix = "destroy" if destroy else "create"
    return folder/(prefix+".tfplan"), folder/(prefix+".json")


def outputs(project):
    rows = json.loads(tf("output","-json"))
    result = {k:v["value"] for k,v in rows.items()}
    if (result.get("project_id"),result.get("cluster_name"),result.get("namespace"),
            result.get("sql_instance"),result.get("restore_target")) != (project,SOURCE,SOURCE,SOURCE,TARGET):
        raise ValueError("Sandbox Terraform state does not match approved scope")
    if result.get("image_repository") != f"{REGION}-docker.pkg.dev/{project}/{SOURCE}/platform":
        raise ValueError("Unexpected sandbox image repository")
    if result.get("sql_connection_name") != f"{project}:{REGION}:{SOURCE}":
        raise ValueError("Unexpected Cloud SQL connection")
    if result.get("secret_ids") != {k:SOURCE+"-"+k for k in ("db-owner","db-app","bootstrap")}:
        raise ValueError("Unexpected secret identifiers")
    return result


def no_unmanaged_clones(project):
    rows = json.loads(command("gcloud","sql","instances","list","--project",project,"--format=json"))
    others = [r["name"] for r in rows if r["name"] not in (SOURCE,TARGET)]
    if others:
        raise ValueError("Unmanaged Cloud SQL instances exist; inspect and remove only authorized disposable clones before destroy")


def prepare_plan(project, varsfile, destroy):
    plan, manifest = paths(project,destroy)
    os.umask(0o077)
    plan.parent.mkdir(parents=True,exist_ok=True)
    tf_stream("init","-input=false")
    # One active sandbox per checkout; never repoint an existing state.
    existing = json.loads(tf("output","-json"))
    if existing and existing.get("project_id",{}).get("value") != project:
        raise ValueError("Existing sandbox state belongs to another project")
    if destroy:
        outputs(project)
        no_unmanaged_clones(project)
    # Local plan files outside the source tree, no secrets in tfvars.
    args = ["plan","-input=false","-var-file="+str(varsfile),"-out="+str(plan)]
    if destroy:
        args.append("-destroy")
    tf_stream(*args)
    changes = validate_plan(json.loads(tf("show","-json",str(plan))),project,destroy)
    receipt = {"project":project,"destroy":destroy,"plan_sha256":sha256(plan),
               "operator_sha":current_sha(),"changes":[[name,list(actions)] for name,actions in changes]}
    save(manifest,receipt)
    print("Review Terraform plan and approved charges before apply:",plan)
    print("Exact plan SHA256:",receipt["plan_sha256"])


def apply_plan(project, digest, destroy):
    plan, manifest = paths(project,destroy)
    record=json.loads(manifest.read_text())
    if record.get("project")!=project or record.get("destroy") is not destroy or record.get("operator_sha")!=current_sha():
        raise ValueError("Plan identity/source changed; replan")
    if digest != record.get("plan_sha256") or digest != sha256(plan):
        raise ValueError("Confirm exact reviewed saved plan digest")
    validate_plan(json.loads(tf("show","-json",str(plan))),project,destroy)
    if destroy:
        outputs(project)
        no_unmanaged_clones(project)
    tf_stream("apply","-input=false",str(plan))
    if not destroy:
        outputs(project)


def secret_version(project, secret_id):
    rows=json.loads(command("gcloud","secrets","versions","list",secret_id,"--project",project,"--format=json"))
    if not rows:
        value=secrets.token_hex(32)
        command("gcloud","secrets","versions","add",secret_id,"--project",project,"--data-file=-","--quiet",body=value)
        return value
    enabled=[r for r in rows if r.get("state")=="ENABLED"]
    if len(rows)!=1 or len(enabled)!=1:
        raise ValueError("Unexpected sandbox secret history; review manually")
    value=command("gcloud","secrets","versions","access",enabled[0]["name"].rsplit("/",1)[-1],
                  "--secret",secret_id,"--project",project).strip()
    if not re.fullmatch(r"[a-f0-9]{64}",value):
        raise ValueError("Sandbox secret must be fresh random hex")
    return value


def set_owner_password(project, value):
    # Cloud SQL Admin REST: credentials in HTTPS body only, never CLI arguments,
    # stdout, Terraform state or receipt. Do not log API error bodies.
    token=command("gcloud","auth","print-access-token").strip()
    req=Request(f"https://sqladmin.googleapis.com/v1/projects/{project}/instances/{SOURCE}/users?name=postgres",
                data=json.dumps({"name":"postgres","password":value}).encode(),
                headers={"Authorization":"Bearer "+token,"Content-Type":"application/json"},method="PUT")
    with urlopen(req,timeout=60) as response:
        name=json.load(response)["name"]
    if not re.fullmatch(r"[a-zA-Z0-9-]+",name):
        raise ValueError("Unexpected SQL operation identifier")
    stream("gcloud","sql","operations","wait",name,"--project",project,"--timeout=300")


def copy_signed_image(sha, out):
    src=f"{REGION}-docker.pkg.dev/{LIVE}/lsk-ai/platform"
    tag="ci-"+sha
    digest=command("crane","digest",src+":"+tag).strip()
    if not re.fullmatch(r"sha256:[a-f0-9]{64}",digest):
        raise ValueError("Cannot resolve signed candidate digest")
    command("gh","attestation","verify","oci://"+src+"@"+digest,"--repo",REPO,
            "--signer-workflow",WORKFLOW,"--source-digest",sha)
    dst=out["image_repository"]+":"+tag
    try:
        existing=command("crane","digest",dst).strip()
    except subprocess.CalledProcessError:
        existing=None
    if existing is None:
        stream("crane","copy","--no-clobber",src+"@"+digest,dst)
    if command("crane","digest",dst).strip()!=digest:
        raise ValueError("Digest changed during image copy")
    return digest


def deploy(project, sha):
    out=outputs(project)
    # The tested image and chart must be compatible: refuse an operator chart
    # change relative to the signed source commit.
    if command("git","diff",sha,"--","deploy/helm/lsk-platform","deploy/gcp/values.yaml").strip():
        raise ValueError("Chart differs from signed source; review before sandbox deploy")
    if command("git","status","--porcelain","--","deploy/helm/lsk-platform","deploy/gcp/values.yaml").strip():
        raise ValueError("Uncommitted or untracked chart changes")
    previous=command("kubectl","config","current-context").strip()
    ctx=f"gke_{project}_{REGION}_{SOURCE}"
    try:
        stream("gcloud","container","clusters","get-credentials",SOURCE,"--project",project,"--region",REGION)
        if command("kubectl","config","current-context").strip()!=ctx:
            raise ValueError("Unexpected sandbox context")
        row=json.loads(command("gcloud","container","clusters","describe",SOURCE,"--project",project,"--region",REGION,"--format=json"))
        if row.get("resourceLabels",{}).get("lsk-purpose")!="disposable-capacity":
            raise ValueError("Sandbox cluster label missing")
        digest=copy_signed_image(sha,out)
        dep=command("kubectl","--context",ctx,"-n",SOURCE,"get","deployment","lsk-platform",
                    "--ignore-not-found","-o","json").strip()
        if dep:
            pod=json.loads(dep)["spec"]["template"]["spec"]
            if [c["image"] for c in pod["containers"] if c["name"]=="platform"] != [out["image_repository"]+"@"+digest]:
                raise ValueError("Existing sandbox release differs; review before replacing")
            if not any(out["sql_connection_name"] in c.get("args",[]) for c in pod.get("initContainers",[]) if c["name"]=="cloud-sql-proxy"):
                raise ValueError("Existing sandbox does not use its own database")
            stream("kubectl","--context",ctx,"-n",SOURCE,"rollout","status","deployment/lsk-platform","--timeout=300s")
        else:
            # Initial password only; no rotations on existing deployments.
            owner=secret_version(project,out["secret_ids"]["db-owner"])
            secret_version(project,out["secret_ids"]["db-app"])
            secret_version(project,out["secret_ids"]["bootstrap"])
            set_owner_password(project,owner)
            env={k:v for k,v in os.environ.items() if k!="PLATFORM_VALUES_FILE"}
            stream("bash","scripts/deploy_gcp.sh",digest,"--sandbox",env=env)
        # Generate actual names for the existing coordinator; never fabricate
        # a recovery point or assumed SLO. Operator approves chosen thresholds.
        save(PRIVATE/"resilience-sandbox"/project/"deployment.json",{
            "project":project,"release_sha":sha,"digest":digest,"cluster":SOURCE,
            "namespace":SOURCE,"region":REGION,"bootstrap_secret":out["secret_ids"]["bootstrap"],
            "source":SOURCE,"target":TARGET,"pitr_target":CLONE,
            "scope":"Synthetic disposable sandbox; data recovery and sustained load still required"})
    finally:
        if command("kubectl","config","current-context").strip()==ctx and previous!=ctx:
            stream("kubectl","config","use-context",previous)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("phase",choices=("plan","apply","deploy","destroy-plan","destroy-apply"))
    p.add_argument("--project",required=True)
    p.add_argument("--tfvars",type=Path)
    p.add_argument("--confirm-plan-sha256")
    p.add_argument("--release-sha")
    p.add_argument("--confirm-sandbox-costs",action="store_true")
    a=p.parse_args()
    require_project(a.project)
    if a.phase in ("plan","destroy-plan"):
        if not a.tfvars:p.error("Supply private tfvars")
        prepare_plan(a.project,private_path(a.tfvars),a.phase=="destroy-plan")
    elif a.phase in ("apply","destroy-apply"):
        if not a.confirm_sandbox_costs or not re.fullmatch(r"[a-f0-9]{64}",a.confirm_plan_sha256 or ""):
            p.error("Approve costs/teardown and exact reviewed saved plan hash")
        apply_plan(a.project,a.confirm_plan_sha256,a.phase=="destroy-apply")
    else:
        if not a.confirm_sandbox_costs or not re.fullmatch(r"[a-f0-9]{40}",a.release_sha or ""):
            p.error("Approve sandbox costs and exact signed release")
        deploy(a.project,a.release_sha)


if __name__=="__main__":
    main()
