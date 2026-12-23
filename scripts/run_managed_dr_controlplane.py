"""Opt-in managed Cloud SQL backup/restore/failover control-plane drill.
Only explicitly labeled disposable instances in a separate project are permitted.
This does not verify recovered rows or PITR/RPO; independent data validation required.
"""
import argparse
import json
import re
import time
from datetime import datetime, timezone
from scripts.activate_gcp_features import command
from scripts.enterprise_lab_acceptance import PRIVATE, save


def validate_targets(project,source,target):
    if project=="ai-platform-lab-509800" or not re.fullmatch(r"[a-z][a-z0-9-]{4,28}[a-z0-9]",project): raise ValueError("Use a separate approved sandbox project")
    if source==target or any(not re.fullmatch(r"lsk-drill-[a-z0-9-]+",x) for x in (source,target)): raise ValueError("Require distinct disposable instance names")


def verify_instance(instance,role):
    settings=instance.get("settings",{}); ip=settings.get("ipConfiguration",{})
    if instance.get("state")!="RUNNABLE" or instance.get("databaseVersion")!="POSTGRES_16" or settings.get("availabilityType")!="REGIONAL": raise ValueError("Expected running regional PostgreSQL 16 sandbox")
    if settings.get("userLabels",{}).get("lsk-purpose")!="disposable-dr-"+role: raise ValueError("Missing explicit disposable DR label")
    if ip.get("ipv4Enabled") is not False or not ip.get("privateNetwork") or ip.get("sslMode")!="ENCRYPTED_ONLY": raise ValueError("Expected private encrypted DB")
    if instance.get("replicaNames") or instance.get("masterInstanceName"): raise ValueError("Do not drill replication topology")
    if not settings.get("backupConfiguration",{}).get("enabled") or not settings.get("backupConfiguration",{}).get("pointInTimeRecoveryEnabled"): raise ValueError("Backups and PITR must be enabled")
    return ip["privateNetwork"]


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("phase",choices=("plan","run"));p.add_argument("--project",required=True);p.add_argument("--source",required=True);p.add_argument("--target",required=True);p.add_argument("--confirm-overwrite-disposable-target")
    a=p.parse_args();validate_targets(a.project,a.source,a.target)
    def gc(*args):return command("gcloud",*args,"--project",a.project)
    def instance(name):return json.loads(gc("sql","instances","describe",name,"--format=json"))
    if verify_instance(instance(a.source),"source")!=verify_instance(instance(a.target),"target"):raise ValueError("Review different network boundaries manually")
    print("Approved sandbox only:",a.source,"->",a.target,"(target data overwritten)")
    if a.phase=="plan":return
    if a.confirm_overwrite_disposable_target!=a.target:p.error("Confirm exact disposable target; restore overwrites it and operations incur cloud charges")
    result={"project":a.project,"source":a.source,"target":a.target,"started_at":datetime.now(timezone.utc).isoformat(),"backup_created":False,"restore_operation_pass":False,"failover_operation_pass":False,"data_verified":False,"pitr_verified":False,"rto_rpo_verified":False}
    tag="lsk-drill-"+datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
    try:
        gc("sql","backups","create","--instance",a.source,"--description",tag)
        rows=json.loads(gc("sql","backups","list","--instance",a.source,"--format=json"))
        matches=[x for x in rows if x.get("description")==tag and x.get("status")=="SUCCESSFUL"]
        if len(matches)!=1:raise ValueError("Fresh backup not uniquely confirmed")
        result.update(backup_created=True,backup_id=str(matches[0]["id"]))
        verify_instance(instance(a.target),"target")
        started=time.monotonic()
        gc("sql","backups","restore",result["backup_id"],"--backup-instance",a.source,"--restore-instance",a.target,"--quiet")
        result.update(restore_operation_pass=True,restore_controlplane_seconds=round(time.monotonic()-started,2))
        verify_instance(instance(a.target),"target")
        started=time.monotonic()
        gc("sql","instances","failover",a.target,"--quiet")
        verify_instance(instance(a.target),"target")
        result.update(failover_operation_pass=True,failover_controlplane_seconds=round(time.monotonic()-started,2))
    finally:
        result["scope"]="Control-plane observations only; no row recovery, PITR or application RTO/RPO certification. Sandbox resources retained for review/cleanup."
        save(PRIVATE/"managed-dr-controlplane.json",result)

if __name__=="__main__":main()
