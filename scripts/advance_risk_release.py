"""Promote an evaluated Risk agent through development/staging and request production.

Never approves production. A distinct administrator reviews the exact pending release.
"""
import argparse
import json
from pathlib import Path
from scripts.prepare_gcp_features import ROOT, tenants
from scripts.onboard_departments import api
from scripts.configure_department_budgets import local_url

def next_action(deployment, version, knowledge):
    if deployment is None: return {"operation":"promote","expected_revision":0}
    if deployment["version"]>version: raise ValueError("Refusing downgrade; use the reviewed rollback workflow")
    if deployment["version"]==version:
        if deployment.get("knowledge_revision")==knowledge: return None
        return {"operation":"refresh","expected_revision":deployment["revision"]}
    return {"operation":"promote","expected_revision":deployment["revision"]}

def verify_result(run,version,case):
    result=run["result"]
    if run["version"]!=version or bool(result["sources"])!=case["expect_sources"]:
        raise ValueError("Runtime version/evidence check failed")
    phrase=case.get("answer_contains")
    if phrase and phrase.casefold() not in result["answer"].casefold():
        raise ValueError("Runtime phrase check failed")

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--version",type=int,required=True)
    p.add_argument("--url",default="http://127.0.0.1:8000")
    p.add_argument("--phase",choices=["submit","verify"],default="submit")
    p.add_argument("--apply",action="store_true",help="Approve dev/staging changes and synthetic paid smoke calls; no production approval")
    p.add_argument("--credentials",type=Path,default=Path.home()/".lsk-ai/department_credentials")
    a=p.parse_args()
    folder=a.credentials.expanduser().resolve()
    if folder.is_relative_to(ROOT): p.error("Credentials must remain outside Git")
    tenants(folder,["risk"])
    record=json.loads((folder/"risk.json").read_text())
    base=local_url(a.url)
    token=record["developer"]["token"]
    root=f"/v1/apps/{record['app_id']}/agents"
    agents=[x for x in api(base,"GET",root,token) if x["name"]=="Enterprise Risk Copilot"]
    if len(agents)!=1: raise ValueError("Expected one Enterprise Risk Copilot")
    path=root+"/"+agents[0]["id"]
    version=api(base,"GET",path+f"/versions/{a.version}",token)
    details=api(base,"GET",path,token)
    ev=version.get("evaluation")
    knowledge=details["knowledge_revision"]
    if not ev or ev["state"]!="passed" or ev["knowledge_revision"]!=knowledge:
        raise ValueError("Evaluate the selected version against current knowledge first")
    def smoke(environment,credential):
        for case in version["spec"]["tests"]:
            result=api(base,"POST",path+"/run",credential,{"question":case["question"],"environment":environment})
            verify_result(result,a.version,case)
        print(environment+": runtime cases passed")
    if a.phase=="verify":
        active=next((x for x in details["deployments"] if x["environment"]=="production"),None)
        if not active or next_action(active,a.version,knowledge) is not None:
            raise ValueError("Production is not the requested current version")
        if not a.apply:
            print("Production release present; use --apply for actual viewer smoke calls")
            return
        smoke("production",record["viewer"]["token"])
        return
    for env in ("development","staging","production"):
        # Refresh revision before each write; preserve existing pending review.
        details=api(base,"GET",path,token)
        pending=[x for x in details["releases"] if x["environment"]==env and x["state"]=="pending"]
        if pending:
            if env=="production" and len(pending)==1 and pending[0]["version"]==a.version:
                print("Production review already pending:",pending[0]["id"])
                return
            raise ValueError("Conflicting pending release; review through Studio")
        active=next((x for x in details["deployments"] if x["environment"]==env),None)
        action=next_action(active,a.version,knowledge)
        if not a.apply:
            print(env+": "+(str(action) if action else "already active"))
            continue
        if action:
            r=api(base,"POST",path+"/releases",token,{"version":a.version,"environment":env,**action})
            expected="pending" if env=="production" else "deployed"
            if r["state"]!=expected: raise ValueError("Unexpected release state")
            print(env+": "+r["state"]+" "+r["id"])
        if env!="production":
            smoke(env,token)
        else:
            print("Independent administrator review required if pending. No automatic approval.")

if __name__=="__main__": main()
