"""Exercise a reviewed alternate signed image and restore the baseline on the sandbox.

No migrations: alternate must be reviewed for the CURRENT database schema.
"""
import argparse
import json
import re
import time
from datetime import datetime, timezone

from scripts.activate_gcp_features import command
from scripts.enterprise_lab_acceptance import PRIVATE, save
from scripts.finish_enterprise_project import private_forward
from scripts.onboard_departments import api
from scripts.provision_resilience_sandbox import copy_signed_image, SOURCE
from scripts.sandbox_governance import sandbox_identity

def run(project,sha,alternate):
    if sha==alternate:raise ValueError("Distinct signed image required")
    ctx,out,digest=sandbox_identity(project,sha)
    candidate=copy_signed_image(alternate,out)
    if candidate==digest:raise ValueError("Alternate digest must be different")
    repo=out["image_repository"]
    def k(*args):return command("kubectl","--context",ctx,"-n",SOURCE,*args)
    def set_image(image):
        k("set","image","deployment/lsk-platform","platform="+image)
        k("rollout","status","deployment/lsk-platform","--timeout=300s")
        if k("get","deployment","lsk-platform","-o","jsonpath={.spec.template.spec.containers[?(@.name=='platform')].image}").strip()!=image:
            raise ValueError("Image pin mismatch")
        with private_forward(ctx,SOURCE) as base:
            if api(base,"GET","/readyz").get("status")!="ready":raise ValueError("API not ready")
    record={"project":project,"release_sha":sha,"alternate_sha":alternate,"baseline_digest":digest,
            "alternate_digest":candidate,"alternate_ready":False,"baseline_restored":False,
            "scope":"Sandbox image and API readiness rollback only; not migration or production recovery certification"}
    try:
        set_image(repo+"@"+candidate)
        record["alternate_ready"]=True
    finally:
        started=time.monotonic()
        try:
            set_image(repo+"@"+digest)
            record.update(baseline_restored=True,rollback_elapsed_seconds=round(time.monotonic()-started,2))
        finally:
            record["observed_at"]=datetime.now(timezone.utc).isoformat()
            save(PRIVATE/"resilience-sandbox"/project/"image-rollback.json",record)

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("--project",required=True);p.add_argument("--release-sha",required=True);p.add_argument("--alternate-sha",required=True)
    p.add_argument("--confirm-schema-compatible-sandbox-rollback",action="store_true");a=p.parse_args()
    if not a.confirm_schema_compatible_sandbox_rollback or any(not re.fullmatch(r"[a-f0-9]{40}",s) for s in (a.release_sha,a.alternate_sha)):
        p.error("Review alternate release compatibility and confirm exact distinct SHAs")
    run(a.project,a.release_sha,a.alternate_sha)

if __name__=="__main__":main()
