"""Collect read-only exact-release vulnerability and static scanning evidence."""
import argparse
import json
import re
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from scripts.activate_gcp_features import command
from scripts.enterprise_lab_acceptance import PRIVATE, save
from scripts.prepare_gcp_features import ROOT
from scripts.record_enterprise_review import digest
from scripts.verify_signed_release import REPO, WORKFLOW

PROJECT="ai-platform-lab-509800"


def scan(project,sha):
    if project!=PROJECT or not re.fullmatch(r"[a-f0-9]{40}",sha):
        raise ValueError("Exact enterprise project and source required")
    repository=f"us-central1-docker.pkg.dev/{project}/lsk-ai/platform"
    image_digest=command("crane","digest",repository+":ci-"+sha).strip()
    if not re.fullmatch(r"sha256:[a-f0-9]{64}",image_digest):raise ValueError("Invalid image digest")
    image=repository+"@"+image_digest
    command("gh","attestation","verify","oci://"+image,"--repo",REPO,"--signer-workflow",WORKFLOW,"--source-digest",sha)
    folder=PRIVATE/"security"/sha
    folder.mkdir(parents=True,exist_ok=True)
    result={"project":project,"release_sha":sha,"image_digest":image_digest,"scans":{},"scope":"Scanner evidence only; independent threat model, penetration review and disposition required"}
    with tempfile.TemporaryDirectory() as temp:
        # A Git worktree is unnecessary: scan an archive of exactly the signed source.
        archive=Path(temp)/"source.zip"
        tree=Path(temp)/"tree"
        command("git","archive","--format=zip","--output="+str(archive),sha)
        shutil.unpack_archive(str(archive),str(tree))
        tasks={
          "dependency":[sys.executable,"-m","pip_audit","-r",str(tree/"requirements.txt"),"--format","json"],
          "static":[sys.executable,"-m","bandit","-r",str(tree/"platform_app"),"-ll","-f","json"],
          "iac":["checkov","-d",str(tree/"infra/gcp"),"--framework","terraform","-o","json"],
          "container":["trivy","image","--severity","HIGH,CRITICAL","--format","json","--exit-code","1",image]
        }
        for name,args in tasks.items():
            report=folder/(name+".json")
            row={"status":"unavailable"}
            if not shutil.which(args[0]):
                result["scans"][name]=row
                continue
            try:
                # Reports only; never persist stderr or arbitrary credential-bearing diagnostics.
                r=subprocess.run(args,cwd=ROOT,capture_output=True,text=True,encoding="utf-8",timeout=900,check=False)
                parsed=json.loads(r.stdout)
                if not isinstance(parsed,(dict,list)):raise ValueError("Invalid scanner report")
                save(report,parsed)
                row={"status":"passed" if r.returncode==0 else "findings_or_error","exit_code":r.returncode,
                     "artifact":str(report.relative_to(PRIVATE)),"sha256":digest(report)}
            except (OSError,ValueError,subprocess.TimeoutExpired) as exc:
                row={"status":"unavailable","error_type":type(exc).__name__}
            result["scans"][name]=row
    result["all_scans_passed"]=len(result["scans"])==4 and all(r["status"]=="passed" for r in result["scans"].values())
    result["observed_at"]=datetime.now(timezone.utc).isoformat()
    save(folder/"security-summary.json",result)
    return result


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("--project",default=PROJECT)
    p.add_argument("--release-sha",required=True);a=p.parse_args()
    if not scan(a.project,a.release_sha)["all_scans_passed"]:raise SystemExit(1)

if __name__=="__main__":main()
