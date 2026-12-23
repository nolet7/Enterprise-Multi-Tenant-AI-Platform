"""Deploy a reviewed signed candidate using existing migration/Helm rollout, no rebuild."""
import argparse
import json
import os
import re
import subprocess
import tempfile
from pathlib import Path
from scripts.activate_gcp_features import command
from scripts.complete_gcp_release import state,context_check,current_sha
from scripts.verify_signed_release import REPO,WORKFLOW
from scripts.verify_release_ci import verify


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("phase",choices=("plan","apply"));p.add_argument("--project",required=True);p.add_argument("--release-sha",required=True)
    p.add_argument("--confirm-digest",help="Exact reviewed sha256 digest; required for apply")
    a=p.parse_args()
    if not re.fullmatch(r"[a-f0-9]{40}",a.release_sha):p.error("Exact candidate commit SHA required")
    s=state(a.project);ctx=context_check(s)
    if current_sha()!=a.release_sha or command("git","status","--porcelain").strip():raise ValueError("Check out exact candidate commit with clean tree, including Helm and migration code")
    repo=command("terraform","-chdir=infra/gcp","output","-raw","image_repository").strip()
    if repo!="us-central1-docker.pkg.dev/"+a.project+"/lsk-ai/platform":raise ValueError("Unexpected registry")
    digest=command("gcloud","artifacts","docker","images","describe",repo+":ci-"+a.release_sha,"--project",a.project,"--format=value(image_summary.digest)").strip()
    if not re.fullmatch(r"sha256:[a-f0-9]{64}",digest):raise ValueError("Candidate digest missing")
    command("gh","attestation","verify","oci://"+repo+"@"+digest,"--repo",REPO,"--signer-workflow",WORKFLOW,"--source-digest",a.release_sha)
    if not verify(a.project,a.release_sha)["commit_specific_ci_verified"]:raise ValueError("Exact source regression CI incomplete")
    values=json.loads(command("helm","--kube-context",ctx,"--namespace",s["namespace"],"get","values","lsk-platform","-o","json"))
    if not values.get("cloudSql",{}).get("enabled") or not values.get("ingestion",{}).get("workers"):raise ValueError("Unexpected existing live Helm values")
    print("Verified signed candidate:",repo+"@"+digest)
    print("Preserving existing Helm overrides; existing reviewed migration path runs on apply. No new image build.")
    if a.phase=="plan":return
    if a.confirm_digest!=digest:p.error("Confirm the exact verified digest after reviewing migration/rollback and maintenance window")
    with tempfile.TemporaryDirectory() as tmp:
        path=Path(tmp)/"values.json";path.write_text(json.dumps(values),encoding="utf-8")
        env=os.environ.copy();env["PLATFORM_VALUES_FILE"]=str(path)
        subprocess.run(["bash","scripts/deploy_gcp.sh",digest],env=env,check=True)
    print("Rollout finished; run verify_signed_release for fresh deployment pin evidence.")

if __name__=="__main__":main()
