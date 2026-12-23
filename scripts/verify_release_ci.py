"""Check exact source commit CI independently of the deployed image attestation."""
import argparse
import json
import re
from datetime import datetime,timezone
from scripts.activate_gcp_features import command
from scripts.enterprise_lab_acceptance import PRIVATE,save

REPO="nolet7/Enterprise-Multi-Tenant-AI-Platform"
WORKFLOWS=("ci.yml","gcp-validation.yml")


def successful_run(rows,sha):
    # Check latest push run (including failed/in-progress reruns), not any older success.
    matching=[r for r in rows if r.get("headSha")==sha and r.get("event")=="push"]
    if not matching:return None
    latest=max(matching,key=lambda r:(r.get("createdAt",""),r.get("databaseId",0),r.get("attempt",0)))
    if latest.get("status")!="completed" or latest.get("conclusion")!="success":return None
    return {k:latest[k] for k in ("databaseId","attempt","url","headSha")}


def verify(project,sha):
    if not re.fullmatch(r"[a-f0-9]{40}",sha):raise ValueError("Exact source SHA required")
    runs={}
    for workflow in WORKFLOWS:
        rows=json.loads(command("gh","run","list","--repo",REPO,"--workflow",workflow,"--commit",sha,"--event","push","--limit","100","--json","databaseId,attempt,createdAt,headSha,event,status,conclusion,url"))
        runs[workflow]=successful_run(rows,sha)
    result={"project":project,"release_sha":sha,"observed_at":datetime.now(timezone.utc).isoformat(),"workflows":runs,"commit_specific_ci_verified":all(runs.values())}
    save(PRIVATE/"release-ci-verification.json",result)
    return result


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("--project",required=True);p.add_argument("--release-sha",required=True);a=p.parse_args()
    r=verify(a.project,a.release_sha);print(json.dumps(r,indent=2));
    if not r["commit_specific_ci_verified"]:raise SystemExit(1)

if __name__=="__main__":main()
