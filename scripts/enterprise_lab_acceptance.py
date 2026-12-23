"""Collect lab acceptance evidence and validate actual cloud billing output.

No SSO cutover, load test, failover, release approval or Terraform apply is implicit.
"""
import argparse
import json
import os
import re
import subprocess
from datetime import datetime, timezone, timedelta
from pathlib import Path
from uuid import uuid4

from scripts.activate_gcp_features import command
from scripts.complete_gcp_release import state, context_check, module, current_sha
from scripts.prepare_gcp_features import ROOT, DEPARTMENTS
from scripts.configure_department_budgets import api, local_url

PRIVATE = Path.home()/".lsk-ai"
CRON = "lsk-platform-finops-report"

def now():
    return datetime.now(timezone.utc)

def private_path(path):
    path = path.expanduser().resolve()
    if path.is_relative_to(ROOT):
        raise ValueError("Evidence and finance configuration must stay outside Git")
    return path

def save(path, record):
    path = private_path(path)
    os.umask(0o077)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name+"."+uuid4().hex+".tmp")
    with temp.open("x", encoding="utf-8") as f:
        json.dump(record, f, indent=2)
        f.write("\n")
    temp.replace(path)
    print("Saved:", path)

def billing_config(query_project, export_table, invoice_bucket, report_bucket, max_bytes):
    if not re.fullmatch(r"[a-z][a-z0-9-]{4,28}[a-z0-9]", query_project):
        raise ValueError("Provide a real query project ID")
    if not re.fullmatch(r"[a-z][a-z0-9-]{4,28}[a-z0-9]\.[A-Za-z0-9_]+\.gcp_billing_export_(?:resource_)?v1_[A-Za-z0-9_]+", export_table):
        raise ValueError("Provide the actual standard or detailed billing export table ID")
    for bucket in (invoice_bucket, report_bucket):
        if not re.fullmatch(r"[a-z0-9][a-z0-9-]{1,61}[a-z0-9]", bucket):
            raise ValueError("Provide an existing bucket name without gs://")
    if invoice_bucket == report_bucket:
        raise ValueError("Invoice and report buckets must differ")
    if not 1 <= max_bytes <= 100_000_000_000:
        raise ValueError("Maximum billed bytes must be positive and at most 100 GB")
    return dict(query_project=query_project, export_table=export_table, invoice_bucket=invoice_bucket,
                report_bucket=report_bucket, max_bytes=max_bytes)

def kube(s, context, *args):
    return command("kubectl", "--context", context, "-n", s["namespace"], *args)

def json_kube(s, context, *args):
    raw = kube(s, context, *args, "-o", "json").strip()
    return json.loads(raw) if raw else None

def deployment_status(items):
    records = {d["metadata"]["name"]: d for d in items}
    result = {}
    for name in ["lsk-platform", *["lsk-worker-"+d for d in DEPARTMENTS]]:
        item = records.get(name, {})
        spec, status = item.get("spec", {}), item.get("status", {})
        desired = spec.get("replicas", 0)
        result[name] = {"desired": desired, "available": status.get("availableReplicas", 0),
                        "ready": bool(item) and desired >= (2 if name == "lsk-platform" else 1)
                        and status.get("availableReplicas", 0) >= desired
                        and status.get("updatedReplicas", 0) >= desired
                        and status.get("observedGeneration") == item["metadata"].get("generation")}
    return result

def collect(s, context, base):
    deployments = deployment_status(json_kube(s, context, "get", "deployments")["items"])
    db_name = command("terraform", "-chdir=infra/gcp", "output", "-raw", "sql_instance").strip()
    db = json.loads(command("gcloud","sql","instances","describe",db_name,"--project",s["project_id"],"--format=json"))
    settings = db.get("settings", {})
    backups = settings.get("backupConfiguration", {})
    db_ok = (db.get("state") == "RUNNABLE" and settings.get("availabilityType") == "REGIONAL"
             and backups.get("enabled") is True and backups.get("pointInTimeRecoveryEnabled") is True)
    cron = json_kube(s, context, "get", "cronjob", CRON, "--ignore-not-found") or {}
    trace = json_kube(s, context, "get", "configmap", "lsk-ai-langsmith-config", "--ignore-not-found") or {}
    readiness = api(base, "/readyz").get("status") == "ready"
    inventory = readiness and db_ok and all(x["ready"] for x in deployments.values())
    return {"observed_at": now().isoformat(), "operator_git_sha": current_sha(),
            "project": s["project_id"], "context": context, "namespace": s["namespace"],
            "api_ready": readiness, "deployments": deployments,
            "database": {"state": db.get("state"), "availability": settings.get("availabilityType"),
                         "backup_enabled": backups.get("enabled"), "pitr_enabled": backups.get("pointInTimeRecoveryEnabled")},
            "inventory_pass": inventory,
            "billing": {"cronjob_present": bool(cron), "suspended": cron.get("spec", {}).get("suspend"),
                        "last_success": cron.get("status", {}).get("lastSuccessfulTime")},
            "langsmith_metadata_configured": trace.get("data", {}).get("PLATFORM_LANGSMITH_METADATA") == "1",
            "pending_independent_evidence": ["deployed image provenance and regression CI", "live OIDC and security review",
                "actual LangSmith traces and alert delivery", "real provider connector and invoice reconciliation",
                "approved sustained load and capacity", "isolated Cloud SQL restore/failover and RTO/RPO", "rollback and knowledge governance"]}

def check_report(report, month, started, run_id):
    if report.get("validation_run_id") != run_id:
        raise ValueError("Report does not belong to this validation job")
    if report.get("month") != month or report.get("currency") != "USD":
        raise ValueError("Unexpected report month or currency")
    generated = datetime.fromisoformat(report["generated_at"].replace("Z", "+00:00"))
    if generated.tzinfo is None or generated < started or generated > now()+timedelta(minutes=2):
        raise ValueError("Report was not freshly generated by this validation window")
    if not any(row.get("provider") == "gcp" for row in report.get("by_service", [])):
        raise ValueError("No GCP billing export data for the requested project/month")
    return {"generated_at": report["generated_at"], "month": month,
            "invoice_files": report.get("invoice_files", 0), "invoice_total_usd": report["invoice_total"],
            "gcp_export_present": True, "invoice_completeness_verified": False}

def run_billing(s, context):
    cron = json_kube(s, context, "get", "cronjob", CRON)
    if cron["spec"].get("suspend") or cron.get("status", {}).get("active"):
        raise ValueError("Billing CronJob suspended or already active")
    cfg = json_kube(s, context, "get", "configmap", "lsk-finops-config")["data"]
    if cfg.get("BILLING_PLATFORM_PROJECT") != s["project_id"]:
        raise ValueError("Billing report project mismatch")
    billing_config(cfg["BILLING_QUERY_PROJECT"], cfg["BILLING_EXPORT_TABLE"],
                   cfg["BILLING_INVOICE_BUCKET"], cfg["BILLING_REPORT_BUCKET"], int(cfg["BILLING_MAX_BYTES"]))
    started = now()
    month = started.strftime("%Y-%m")
    # The CronJob uses the current UTC invoice month. Avoid crossing its boundary.
    if (started+timedelta(minutes=15)).strftime("%Y-%m") != month:
        raise ValueError("Retry after the UTC month boundary")
    name = "lsk-finops-check-"+started.strftime("%Y%m%d%H%M%S")+"-"+uuid4().hex[:6]
    print("Creating billable validation job:", name, flush=True)
    job = json_kube(s, context, "create", "job", "--from=cronjob/"+CRON, name, "--dry-run=client")
    containers = job["spec"]["template"]["spec"]["containers"]
    report_container = next(c for c in containers if c["name"] == "report")
    report_container.setdefault("env", []).append({"name": "BILLING_VALIDATION_RUN_ID", "value": name})
    command("kubectl", "--context", context, "-n", s["namespace"], "create", "-f", "-", body=json.dumps(job))
    kube(s, context, "wait", "--for=condition=complete", "job/"+name, "--timeout=650s")
    print(kube(s, context, "logs", "job/"+name))
    # Read using the operator's own approved GCS access; no extra IAM is granted.
    uri = "gs://"+cfg["BILLING_REPORT_BUCKET"]+"/reports/"+month+".json"
    report = json.loads(command("gcloud","storage","cat",uri,"--project",s["project_id"]))
    return {"job": name, "report_uri": uri, **check_report(report, month, started, name)}

def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("phase", choices=("status","verify","billing-config","billing-run"))
    p.add_argument("--project", required=True)
    p.add_argument("--url", default="http://127.0.0.1:8000")
    p.add_argument("--output", type=Path)
    p.add_argument("--apply", action="store_true")
    p.add_argument("--export-table")
    p.add_argument("--query-project")
    p.add_argument("--invoice-bucket")
    p.add_argument("--report-bucket")
    p.add_argument("--max-bytes", type=int, default=10_000_000_000)
    a = p.parse_args()
    if a.phase == "billing-config":
        if not all((a.export_table, a.invoice_bucket, a.report_bucket)):
            p.error("Provide actual export table and distinct existing buckets")
        cfg = billing_config(a.query_project or a.project, a.export_table, a.invoice_bucket, a.report_bucket, a.max_bytes)
        path = a.output or PRIVATE/"billing.json"
        print(json.dumps(cfg, indent=2))
        if a.apply:
            if path.expanduser().exists():
                p.error("Configuration exists; choose a new output file and review it")
            save(path, cfg)
        else:
            print("Preview only; use --apply to save approved configuration")
        return
    if a.phase in ("verify","billing-run") and not a.apply:
        p.error("--apply required for runtime calls or billable job")
    s = state(a.project)
    context = context_check(s)
    base = local_url(a.url)
    if a.phase == "billing-run":
        record = {"project":a.project, **run_billing(s, context)}
        print(json.dumps(record, indent=2))
        save(a.output or PRIVATE/"billing-validation.json", record)
        print("Report delivery verified; finance must still reconcile invoices and review completeness.")
        return
    record = collect(s, context, base)
    print(json.dumps(record, indent=2))
    if a.phase == "verify" and record["inventory_pass"]:
        try:
            module("scripts.automate_department_delivery","verify","--url",base,"--apply")
        except subprocess.CalledProcessError:
            record["department_runtime_and_document_list_isolation"] = "failed_or_incomplete"
            save(a.output or PRIVATE/"enterprise-lab-inventory.json", record)
            raise SystemExit("Runtime verification incomplete; inspect the specific department error above. No acceptance pass recorded.") from None
        record["department_runtime_and_document_list_isolation"] = "passed"
    if a.phase == "verify":
        save(a.output or PRIVATE/"enterprise-lab-inventory.json", record)
    elif a.output:
        save(a.output, record)
    if not record["inventory_pass"]:
        raise SystemExit("Infrastructure inventory failed")
    print("Lab inventory verified; NOT enterprise production acceptance.")

if __name__ == "__main__":
    main()
