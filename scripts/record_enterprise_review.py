"""Record explicit reviewer decisions bound to immutable artifacts outside Git.
This is an operator record, not third-party identity verification or certification.
"""
import argparse
import hashlib
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from scripts.enterprise_lab_acceptance import PRIVATE, private_path, save

GATES={
 "live_sso":("browser_login","tenant_role_mapping","cross_tenant_denial","account_disablement","trusted_tls"),
 "billing_reconciliation":("actual_export_rows","provider_invoice","variance_disposition","finance_review"),
 "gke_sustained_capacity":("sustained_cloud_load","latency_throughput_targets","noisy_tenant_isolation","database_and_autoscaling_telemetry"),
 "managed_cloud_sql_dr":("sandbox_restore","restored_data_validation","pitr","failover","rto_rpo_targets"),
 "security_review":("threat_model","dependency_container_scan","tenant_authorization","prompt_tool_controls","retention_and_residency","penetration_review"),
 "rollback_and_governance":("agent_rollback","image_rollback","migration_compatibility","knowledge_revision_governance","independent_approval"),
}


def digest(path):
    h=hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda:f.read(1024*1024),b""):h.update(block)
    return h.hexdigest()


def verify_record(record,project,sha,gate,folder):
    try:
        if record["project"]!=project or record["release_sha"]!=sha or record["gate"]!=gate or record["decision"]!="accepted":return False
        if not all(isinstance(record[k],str) and record[k].strip() for k in ("reviewer","operator","change_reference")) or record["reviewer"].strip().casefold()==record["operator"].strip().casefold():return False
        when=datetime.fromisoformat(record["reviewed_at"])
        if when.tzinfo is None or when>datetime.now(timezone.utc):return False
        checks=record["checks"]
        if set(checks)!=set(GATES[gate]):return False
        for item in checks.values():
            if not isinstance(item,dict) or set(item)!={"artifact","sha256"}:return False
            path=(folder/item["artifact"]).resolve()
            if not path.is_relative_to(folder.resolve()) or not path.is_file() or digest(path)!=item["sha256"]:return False
        return True
    except (KeyError,TypeError,ValueError,OSError):return False


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("--project",required=True);p.add_argument("--release-sha",required=True);p.add_argument("--gate",choices=GATES,required=True)
    p.add_argument("--reviewer",required=True);p.add_argument("--operator",required=True);p.add_argument("--change-reference",required=True);p.add_argument("--check",action="append",required=True,help="check_name=relative_artifact_path under ~/.lsk-ai")
    p.add_argument("--confirm-independent-review",action="store_true");a=p.parse_args()
    if not a.confirm_independent_review or not re.fullmatch(r"[a-f0-9]{40}",a.release_sha):p.error("Confirmed independent review and exact source SHA required")
    checks={}
    for pair in a.check:
        key,sep,name=pair.partition("=")
        path=(PRIVATE/name).resolve()
        if not sep or key not in GATES[a.gate] or key in checks or not path.is_relative_to(PRIVATE.resolve()) or not path.is_file():p.error("Every check requires a distinct registered name and existing private artifact")
        private_path(path)
        checks[key]={"artifact":str(path.relative_to(PRIVATE.resolve())),"sha256":digest(path)}
    record={"project":a.project,"release_sha":a.release_sha,"gate":a.gate,"decision":"accepted","reviewer":a.reviewer,"operator":a.operator,"change_reference":a.change_reference,"reviewed_at":datetime.now(timezone.utc).isoformat(),"checks":checks}
    if not verify_record(record,a.project,a.release_sha,a.gate,PRIVATE):p.error("Incomplete or invalid reviewer record; operator and reviewer must differ")
    destination=PRIVATE/"reviews"/a.release_sha/(a.gate+".json")
    if destination.exists():p.error("Review already recorded; preserve it and use a reviewed replacement procedure")
    save(destination,record)
    print("Review recorded, not independently authenticated. No production acceptance asserted.")

if __name__=="__main__":main()
