"""Exercise immutable releases and rollback on a signed disposable sandbox only."""
import argparse
import json
import re
from datetime import datetime, timezone
from uuid import uuid4

from scripts.activate_gcp_features import command
from scripts.enterprise_lab_acceptance import PRIVATE, save
from scripts.finish_enterprise_project import private_forward
from scripts.onboard_departments import api
from scripts.provision_resilience_sandbox import require_project, outputs, SOURCE, REGION


def expect_denial(fn, code):
    try:
        fn()
    except RuntimeError as exc:
        if re.search(r"HTTP "+str(code)+r"(?:\b|$)", str(exc)):
            return
        raise
    raise ValueError("Expected denial did not occur")


def sandbox_identity(project, sha):
    require_project(project)
    out=outputs(project)
    ctx=f"gke_{project}_{REGION}_{SOURCE}"
    receipt=json.loads((PRIVATE/"resilience-sandbox"/project/"deployment.json").read_text())
    digest=receipt.get("digest","")
    if receipt.get("project")!=project or receipt.get("release_sha")!=sha or not re.fullmatch(r"sha256:[a-f0-9]{64}", digest):
        raise ValueError("Exact sandbox receipt required")
    cluster=json.loads(command("gcloud","container","clusters","describe",SOURCE,"--project",project,"--region",REGION,"--format=json"))
    ns=json.loads(command("kubectl","--context",ctx,"get","namespace",SOURCE,"-o","json"))
    if cluster.get("resourceLabels",{}).get("lsk-purpose")!="disposable-capacity" or ns["metadata"].get("labels",{}).get("lsk-purpose")!="disposable-capacity":
        raise ValueError("Sandbox labels missing")
    dep=json.loads(command("kubectl","--context",ctx,"-n",SOURCE,"get","deployment","lsk-platform","-o","json"))
    pod=dep["spec"]["template"]["spec"]
    if [c["image"] for c in pod["containers"] if c["name"]=="platform"] != [out["image_repository"]+"@"+digest]:
        raise ValueError("Sandbox image differs")
    if not any(out["sql_connection_name"] in c.get("args",[]) for c in pod.get("initContainers",[]) if c["name"]=="cloud-sql-proxy"):
        raise ValueError("Sandbox database differs")
    return ctx,out,digest


def exercise(base, bootstrap, result):
    def post(path, token, data):
        return api(base,"POST",path,token,data)
    suffix=uuid4().hex[:12]
    admin=post("/v1/tenants",bootstrap,{"name":"Synthetic governance "+suffix,"daily_budget":10000000})["token"]
    dev=post("/v1/identities",admin,{"role":"developer"})["token"]
    other=post("/v1/tenants",bootstrap,{"name":"Synthetic unrelated "+suffix,"daily_budget":10000000})["token"]
    app=post("/v1/apps",dev,{"name":"Synthetic governance"})["id"]
    root="/v1/apps/"+app
    post(root+"/documents",dev,{"title":"Synthetic policy","text":"Travel claims must be filed within thirty days."})
    spec={"description":"Synthetic rollback drill","instructions":"Answer concisely.","model":"local-evidence","max_tokens":256,"workflow":"grounded_qa","tests":[{"question":"Travel claims deadline","expect_sources":True,"answer_contains":"thirty days"},{"question":"astronomy telescope galaxy","expect_sources":False}]}
    agent=root+"/agents/"+post(root+"/agents",dev,{"name":"Synthetic rollback","spec":spec})["id"]
    def release(n, env, rev, operation="promote"):
        return post(agent+"/releases",dev,{"version":n,"environment":env,"expected_revision":rev,"operation":operation})
    def promote(n,rev):
        if post(agent+f"/versions/{n}/evaluate",dev,{})["state"]!="passed":
            raise ValueError("Evaluation failed")
        release(n,"development",rev); release(n,"staging",rev)
        pending=release(n,"production",rev)
        if pending["state"]!="pending": raise ValueError("Expected pending review")
        review=agent+"/releases/"+pending["id"]+"/review"
        expect_denial(lambda:post(review,dev,{"decision":"approve"}),403)
        post(review,admin,{"decision":"approve"})
    def runtime(n):
        answer=post(agent+"/run",admin,{"question":"Travel claims deadline","environment":"production"})
        if answer["version"]!=n or "thirty days" not in answer["result"]["answer"]:
            raise ValueError("Runtime version or evidence mismatch")
    expect_denial(lambda:api(base,"GET",agent,other),404)
    result["cross_tenant_denial"]=True
    expect_denial(lambda:release(1,"development",0),409)
    promote(1,0);runtime(1)
    if post(agent+"/versions",dev,{**spec,"instructions":"Return a concise answer."})["version"]!=2:
        raise ValueError("Immutable version not created")
    promote(2,1);runtime(2)
    expect_denial(lambda:release(1,"production",1,"rollback"),409)
    pending=release(1,"production",2,"rollback")
    if pending["state"]!="pending":raise ValueError("Rollback was not pending review")
    post(agent+"/releases/"+pending["id"]+"/review",admin,{"decision":"approve"})
    runtime(1)
    result["agent_rollback_pass"]=True
    post(root+"/documents",dev,{"title":"Synthetic parking","text":"Parking is free."})
    expect_denial(lambda:release(2,"development",2),409)
    result["stale_knowledge_denial"]=True


def run(project,sha):
    ctx,out,digest=sandbox_identity(project,sha)
    result={"project":project,"release_sha":sha,"digest":digest,"agent_rollback_pass":False,
            "stale_knowledge_denial":False,"cross_tenant_denial":False,
            "scope":"Synthetic sandbox, automated separate test identities; not independent reviewer or image rollback evidence"}
    try:
        bootstrap=command("gcloud","secrets","versions","access","latest","--secret",out["secret_ids"]["bootstrap"],"--project",project).strip()
        with private_forward(ctx,SOURCE) as base:
            exercise(base,bootstrap,result)
    finally:
        result["observed_at"]=datetime.now(timezone.utc).isoformat()
        save(PRIVATE/"resilience-sandbox"/project/"governance.json",result)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--project",required=True);p.add_argument("--release-sha",required=True)
    p.add_argument("--confirm-synthetic-governance",action="store_true")
    a=p.parse_args()
    if not a.confirm_synthetic_governance or not re.fullmatch(r"[a-f0-9]{40}",a.release_sha):
        p.error("Confirm synthetic sandbox exercise and exact release")
    run(a.project,a.release_sha)

if __name__=="__main__":
    main()
