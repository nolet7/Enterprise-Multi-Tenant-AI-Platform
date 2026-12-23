"""Read-only evidence index and safe next-step planner for the enterprise GKE lab."""
import argparse
import json
from datetime import datetime, timezone
from pathlib import Path

from scripts.enterprise_lab_acceptance import PRIVATE, save
from scripts.operations_acceptance import billing_discover


def read(folder, name):
    try:
        data = json.loads((folder/name).read_text(encoding="utf-8"))
        return data if isinstance(data,dict) else {}
    except (OSError, ValueError):
        return {}


def status(folder, project, release_sha):
    def cloud(name):
        data=read(folder,name)
        return data if data.get("project")==project else {}
    def operation(file,key):
        data=cloud(file).get("observations",{})
        return data.get(key,{}) if isinstance(data,dict) else {}
    inventory=cloud("enterprise-lab-inventory.json")
    prov=operation("operations-provenance.json","provenance")
    trace=operation("operations-trace.json","trace")
    monitor=operation("operations-monitor.json","monitor") or operation("operations-inventory.json","monitor")
    grafana=cloud("grafana-verification.json")
    alert=cloud("alert-notification-receipt.json")
    local=read(folder,"resilience-local.json")
    identity=read(folder,"identity-local.json")
    matches=prov.get("release_sha")==release_sha and prov.get("registry_tag_and_spec_match") is True
    gates={}
    def record(name,passed,source,scope):
        gates[name]={"status":"observed" if passed else "pending","source":source,"scope":scope}
    record("gke_inventory",inventory.get("inventory_pass") is True,"enterprise-lab-inventory.json","recorded API/worker/DB readiness; not re-probed")
    record("image_digest",matches,"operations-provenance.json","target release SHA and deployment pins")
    record("langsmith_trace",trace.get("delivered") is True and trace.get("metadata_only") is True,"operations-trace.json","recorded exact run; not current release certification")
    record("prometheus",monitor.get("metric_collection_pass") is True,"operations-monitor.json or operations-inventory.json","recorded scraper health")
    record("grafana",grafana.get("datasource_query_pass") is True and bool(grafana.get("dashboard_definitions_match")) and all(v is True for v in grafana["dashboard_definitions_match"].values()),"grafana-verification.json","query and definitions only")
    record("alert_receipt",alert.get("alert_notification_delivery_verified") is True and alert.get("test_policy_removed") is True,"alert-notification-receipt.json","operator receipt attestation")
    record("local_resilience",all(local.get(k) is True for k in ("load_pass","logical_restore_pass","cleanup_pass")),"resilience-local.json","local synthetic load and logical restore only")
    record("local_oidc",all(identity.get(k) is True for k in ("identity_probe_pass","cleanup_pass","tls_verified","wrong_pkce_rejected")) and identity.get("cross_tenant_denials")==56,"identity-local.json","synthetic real provider HTTP contract; not live SSO")
    signed=cloud("signed-release-verification.json")
    record("signed_deployed_spec",signed.get("release_sha")==release_sha and signed.get("attestation_verified") is True and signed.get("signed_deployed_spec_verified") is True,"signed-release-verification.json","verified signature plus exact deployment spec; independent CI still required")
    # Exact source release: CI and verified attestation are independent observations.
    ci=cloud("release-ci-verification.json")
    ci_ok=ci.get("release_sha")==release_sha and ci.get("commit_specific_ci_verified") is True and all(ci.get("workflows",{}).get(w) for w in ("ci.yml","gcp-validation.yml"))
    record("signed_provenance",ci_ok and signed.get("release_sha")==release_sha and signed.get("attestation_verified") is True,"release-ci-verification.json + signed-release-verification.json","exact source CI and cryptographic artifact attestation; deployment is separate")
    if ci_ok:gates["signed_provenance"]["technical_evidence"]="release-ci-verification.json (commit CI passed; signed artifact still separate)"
    live=cloud("live-sso-verification.json")
    live_ok=(live.get("release_sha")==release_sha and all(live.get(k) is True for k in ("browser_login_pass","tls_verified","password_login_disabled")) and live.get("tenant_role_matches")==24 and live.get("cross_tenant_denials")==56)
    from scripts.record_enterprise_review import verify_record
    scopes={"live_sso":"real private browser and 24 role/56 document-denial checks; independent disablement review required", "billing_reconciliation":"actual export rows, provider invoice and independent reconciliation", "gke_sustained_capacity":"approved isolated cloud workload and telemetry review", "managed_cloud_sql_dr":"isolated managed recovery and failover with measured RTO/RPO", "security_review":"independent security and tenant boundary review", "rollback_and_governance":"reviewed rollback and knowledge governance exercise"}
    for name,scope in scopes.items():
        record(name,False,None,scope)
        receipt=folder/"reviews"/release_sha/(name+".json")
        if verify_record(read(receipt.parent,receipt.name),project,release_sha,name,folder):
            gates[name].update(status="review_recorded",source=str(receipt.relative_to(folder)))
        # Machine evidence is useful before a reviewer signs, but not equivalent.
        if name=="live_sso" and live_ok:
            gates[name]["technical_evidence"]="live-sso-verification.json"
            if gates[name]["status"]=="pending":gates[name]["status"]="technical_observed"
    billing=cloud("billing-validation.json")
    if billing.get("gcp_export_present") is True:
        gates["billing_reconciliation"]["technical_evidence"]="billing-validation.json (export delivery only)"
    recon=cloud("finops-reconciliation.json")
    if recon.get("release_sha")==release_sha and recon.get("within_tolerance") is True:
        gates["billing_reconciliation"]["technical_evidence"]="finops-reconciliation.json (arithmetic comparison; finance review required)"
    cap=read(folder,"cloud-capacity.json")
    if cap.get("load_pass") is True and cap.get("project")!=project and cap.get("report",{}).get("seconds",0)>=1799:
        gates["gke_sustained_capacity"]["technical_evidence"]="cloud-capacity.json (sandbox observation; release scope and telemetry require review)"
    dr=read(folder,"managed-dr-controlplane.json")
    if dr.get("project")!=project and all(dr.get(k) is True for k in ("restore_operation_pass","failover_operation_pass")):
        gates["managed_cloud_sql_dr"]["technical_evidence"]="managed-dr-controlplane.json (control-plane only; data and PITR unverified)"
    pitr=read(folder,"managed-pitr-controlplane.json")
    if pitr.get("project")!=project and pitr.get("pitr_controlplane_pass") is True:
        gates["managed_cloud_sql_dr"]["pitr_technical_evidence"]="managed-pitr-controlplane.json (clone only; recovered data and RPO unverified)"
    return {"observed_at":datetime.now(timezone.utc).isoformat(),"project":project,
            "release_sha":release_sha,"gates":gates,"production_certified":False,
            "scope":"Local evidence index; files are untrusted operator observations, not signed proof or fresh checks."}


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("phase",choices=["status","billing"])
    p.add_argument("--project",required=True)
    p.add_argument("--release-sha")
    p.add_argument("--evidence-dir",type=Path,default=PRIVATE)
    p.add_argument("--output",type=Path)
    a=p.parse_args()
    if a.phase=="billing":
        result=billing_discover(a.project+".billing_export",a.project)
        tables=result["detailed_export_tables"]
        print("Detailed export tables:",len(tables))
        if len(tables)!=1:
            print("PENDING: billing administrator must enable detailed export; no resources changed.")
            return
        print("Export table:",tables[0])
        print("Use enterprise_lab_acceptance billing-config with this exact table and reviewed buckets, then reviewed release plan and billing-run.")
        return
    import re
    if not a.release_sha or not re.fullmatch(r"[a-f0-9]{40}",a.release_sha):
        p.error("Supply deployed release SHA, not a newer operator-only commit")
    result=status(a.evidence_dir.expanduser(),a.project,a.release_sha)
    for name,row in result["gates"].items():
        print(name+": "+row["status"])
    save(a.output or PRIVATE/"milestone-index.json",result)


if __name__=="__main__":
    main()
