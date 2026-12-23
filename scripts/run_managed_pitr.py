"""Create an isolated Cloud SQL PITR clone from a synthetic, labeled sandbox source.
No production source allowed. Cloud charges apply; target retained for data checks.
"""
import argparse
import json
import re
import time
from datetime import datetime,timezone
from scripts.activate_gcp_features import command
from scripts.enterprise_lab_acceptance import PRIVATE,save
from scripts.run_managed_dr_controlplane import validate_targets,verify_instance


def recovery_time(value):
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?Z",value):raise ValueError("Use RFC3339 UTC timestamp ending Z")
    d=datetime.fromisoformat(value.replace("Z","+00:00"))
    if d>=datetime.now(timezone.utc):raise ValueError("Recovery time must be in the past")
    return d


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("phase",choices=("plan","run"));p.add_argument("--project",required=True);p.add_argument("--source",required=True);p.add_argument("--target",required=True);p.add_argument("--point-in-time",required=True);p.add_argument("--confirm-new-billable-clone")
    a=p.parse_args();validate_targets(a.project,a.source,a.target);recovery_time(a.point_in_time)
    def gc(*args):return command("gcloud",*args,"--project",a.project)
    def describe(name):return json.loads(gc("sql","instances","describe",name,"--format=json"))
    source=describe(a.source);network=verify_instance(source,"source")
    names=json.loads(gc("sql","instances","list","--format=json"))
    if any(row.get("name")==a.target for row in names):raise ValueError("PITR must create a new disposable target; existing names refused")
    print("Private sandbox clone:",a.source,"->",a.target,"at",a.point_in_time)
    if a.phase=="plan":return
    if a.confirm_new_billable_clone!=a.target:p.error("Explicitly confirm exact new billable clone name")
    r={"project":a.project,"source":a.source,"target":a.target,"point_in_time":a.point_in_time,"observed_at":datetime.now(timezone.utc).isoformat(),"pitr_controlplane_pass":False,"data_verified":False,"rpo_verified":False,"scope":"Sandbox PITR clone creation only; independently verify pre/post recovery markers and delete clone after review"}
    try:
        started=time.monotonic();gc("sql","instances","clone",a.source,a.target,"--point-in-time="+a.point_in_time,"--quiet")
        child=describe(a.target);settings=child.get("settings",{});ip=settings.get("ipConfiguration",{})
        if child.get("state")!="RUNNABLE" or ip.get("ipv4Enabled") is not False or ip.get("privateNetwork")!=network or ip.get("sslMode")!="ENCRYPTED_ONLY":raise ValueError("Unexpected clone private-network or TLS configuration; inspect immediately")
        r.update(pitr_controlplane_pass=True,clone_seconds=round(time.monotonic()-started,2))
    finally:save(PRIVATE/"managed-pitr-controlplane.json",r)

if __name__=="__main__":main()
