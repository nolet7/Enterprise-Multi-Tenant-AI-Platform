"""Verify GitHub build provenance and whether the GKE deployment uses the exact digest."""
import argparse
import json
import re
import subprocess
from datetime import datetime, timezone

from scripts.activate_gcp_features import command
from scripts.complete_gcp_release import state, context_check
from scripts.enterprise_lab_acceptance import PRIVATE, save, json_kube
from scripts.prepare_gcp_features import DEPARTMENTS

REPO="nolet7/Enterprise-Multi-Tenant-AI-Platform"
WORKFLOW=REPO+"/.github/workflows/signed-release.yml"


def pins(items,image):
    expected={"lsk-platform":"platform",**{"lsk-worker-"+d:"worker" for d in DEPARTMENTS}}
    found={}
    for item in items:
        name=item["metadata"]["name"]
        if name in expected:
            containers=item["spec"]["template"]["spec"]["containers"]
            found[name]=[c["image"] for c in containers if c["name"]==expected[name]]==[image]
    return {name:found.get(name,False) for name in expected}


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--project",required=True)
    p.add_argument("--release-sha",required=True)
    a=p.parse_args()
    if not re.fullmatch(r"[a-f0-9]{40}",a.release_sha):
        p.error("Exact source Git SHA required")
    s=state(a.project)
    context=context_check(s)
    repo=command("terraform","-chdir=infra/gcp","output","-raw","image_repository").strip()
    want="us-central1-docker.pkg.dev/"+a.project+"/lsk-ai/platform"
    if repo!=want:
        raise ValueError("Unexpected Artifact Registry repository")
    try:
        digest=command("gcloud","artifacts","docker","images","describe",repo+":ci-"+a.release_sha,
                       "--project",a.project,"--format=value(image_summary.digest)").strip()
    except subprocess.CalledProcessError:
        raise SystemExit("Cannot resolve signed candidate image. Check the exact signed-release.yml run "
                         "and registry access before retrying verification.") from None
    if not re.fullmatch(r"sha256:[a-f0-9]{64}",digest):
        raise ValueError("Candidate digest missing")
    image=repo+"@"+digest
    command("gh","attestation","verify","oci://"+image,"--repo",REPO,"--signer-workflow",WORKFLOW,
            "--source-digest",a.release_sha)
    matched=pins(json_kube(s,context,"get","deployments")["items"],image)
    result={"observed_at":datetime.now(timezone.utc).isoformat(),"project":a.project,
            "release_sha":a.release_sha,"image":image,"registry_digest":digest,
            "attestation_verified":True,"deployment_pin_matches":matched,
            "signed_deployed_spec_verified":all(matched.values()),
            "scope":"GH provenance exact source and immutable image; deployment spec only, not independent CI/security or runtime certification"}
    save(PRIVATE/"signed-release-verification.json",result)
    print(json.dumps(result,indent=2))
    if not result["signed_deployed_spec_verified"]:
        print("Signed candidate verified; reviewed digest-pinned deployment still pending.")

if __name__=="__main__":
    main()
