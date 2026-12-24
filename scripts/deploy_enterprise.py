"""Resume the enterprise deployment and acceptance pipeline without implicit approvals.

The existing signed release, identity, department and sandbox scripts remain the
authoritative mutation boundaries. This coordinator never approves a release on
behalf of a reviewer, provisions a billable sandbox implicitly, or certifies production.
"""
import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import re
import subprocess
import sys
import time
import tempfile

from scripts.activate_gcp_features import command
from scripts.complete_gcp_release import state, context_check, current_sha
from scripts.enterprise_lab_acceptance import PRIVATE, private_path, save, collect
from scripts.finalize_enterprise_milestones import status, read
from scripts.finish_enterprise_project import private_forward
from scripts.operations_acceptance import billing_discover
from scripts.prepare_gcp_features import ROOT, DEPARTMENTS

PROJECT = "ai-platform-lab-509800"
CONFIG_KEYS = {"capacity", "dr", "billing"}
SHA = r"[a-f0-9]{40}"


class Blocked(Exception):
    """Expected external dependency, not a successful check."""


def call(name, *args):
    subprocess.run([sys.executable, "-m", name, *map(str, args)], cwd=ROOT, check=True)


def load_config(path, project):
    cfg = json.loads(path.read_text(encoding="utf-8")) if path else {}
    if not isinstance(cfg, dict) or set(cfg) - CONFIG_KEYS:
        raise ValueError("Unknown automation configuration key")
    for key, row in cfg.items():
        if not isinstance(row, dict):
            raise ValueError("Configuration sections must be objects")
        if key in ("capacity", "dr"):
            if row.get("project") == project or not re.fullmatch(r"[a-z][a-z0-9-]{4,28}[a-z0-9]", row.get("project", "")):
                raise ValueError("Drills require a separate approved sandbox project")
    return cfg


def sandbox_args(row, project):
    if not row or row.get("project") == project:
        raise Blocked("Supply an independently approved disposable GKE sandbox in config")
    required = ("project", "region", "cluster", "namespace", "bootstrap_secret",
                "duration", "min_rps", "max_p95_ms", "max_p99_ms", "concurrency")
    if set(row) != set(required):
        raise ValueError("Incomplete or unexpected capacity configuration")
    for k in ("min_rps", "max_p95_ms", "max_p99_ms"):
        if type(row[k]) not in (int, float) or not math.isfinite(row[k]) or row[k] <= 0:
            raise ValueError("Capacity thresholds must be positive and finite")
    if type(row["duration"]) is not int or not 1800 <= row["duration"] <= 3600:
        raise ValueError("Capacity duration must be 30–60 minutes")
    if type(row["concurrency"]) is not int or not 1 <= row["concurrency"] <= 32:
        raise ValueError("Invalid concurrency")
    return [v for k in required for v in ("--"+k.replace("_", "-"), str(row[k]))]


def dr_args(row, project):
    if not row or row.get("project") == project:
        raise Blocked("Supply an independently approved disposable DR sandbox in config")
    if set(row) != {"project", "source", "target", "pitr_target", "point_in_time"}:
        raise ValueError("Incomplete or unexpected DR configuration")
    from scripts.run_managed_dr_controlplane import validate_targets
    from scripts.run_managed_pitr import recovery_time
    validate_targets(row["project"], row["source"], row["target"])
    validate_targets(row["project"], row["source"], row["pitr_target"])
    if row["target"] == row["pitr_target"]:
        raise ValueError("PITR clone must be distinct from restore target")
    recovery_time(row["point_in_time"])
    return ["--project", row["project"], "--source", row["source"]]


@contextmanager
def lock(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        raise Blocked("Deployment lock exists; confirm no automation is running before removing it")
    try:
        with os.fdopen(fd, "w") as f:
            f.write(str(os.getpid()))
        yield
    finally:
        path.unlink(missing_ok=True)


class Pipeline:
    def __init__(self, project, sha, folder=PRIVATE):
        self.project, self.sha, self.folder = project, sha, folder
        self.path = folder/"deployment-runs"/project/sha/"journal.json"
        self.rows = {}
        if self.path.exists():
            doc = json.loads(self.path.read_text(encoding="utf-8"))
            if (doc.get("project"), doc.get("release_sha")) != (project, sha):
                raise ValueError("Journal project/release mismatch")
            self.rows = doc["tasks"]
        if not isinstance(self.rows, dict):
            raise ValueError("Invalid journal; review manually")

    def checkpoint(self):
        save(self.path, {"project": self.project, "release_sha": self.sha,
                         "updated_at": datetime.now(timezone.utc).isoformat(),
                         "tasks": self.rows, "production_certified": False})

    def step(self, name, fn, *, once=None):
        # Expensive/non-idempotent actions are not retried blindly. A changed
        # config is a new operation requiring explicit review of the old journal.
        prior = self.rows.get(name, {})
        if once is not None:
            fingerprint = hashlib.sha256(json.dumps(once, sort_keys=True).encode()).hexdigest()
            if prior.get("fingerprint"):
                if prior["fingerprint"] == fingerprint and prior["status"] == "observed":
                    print(name+": already executed; retained evidence (not a fresh check)")
                    return True
                if prior["status"] != "blocked":
                    print(name+": previous attempt or changed configuration requires review")
                    return False
            self.rows[name] = {"status": "running", "fingerprint": fingerprint}
        else:
            self.rows[name] = {"status": "running"}
        self.checkpoint()
        try:
            detail = fn() or {}
            self.rows[name].update(detail)
            self.rows[name]["status"] = "observed"
        except Blocked as exc:
            self.rows[name].update(status="blocked", reason=str(exc))
        except Exception as exc:
            self.rows[name].update(status="failed_or_unavailable", error_type=type(exc).__name__)
        finally:
            self.checkpoint()
        print(name+": "+self.rows[name]["status"], flush=True)
        return self.rows[name]["status"] == "observed"


def verify_release(project, sha):
    args = ("--project", project, "--release-sha", sha)
    call("scripts.verify_release_ci", *args)
    call("scripts.verify_signed_release", *args)
    receipt = read(PRIVATE, "signed-release-verification.json")
    if (receipt.get("project"), receipt.get("release_sha")) != (project, sha) or not all(
            receipt.get(k) is True for k in ("attestation_verified", "signed_deployed_spec_verified")):
        raise ValueError("Exact signed image is not deployed")


def inventory(s, ctx):
    with private_forward(ctx, s["namespace"]) as base:
        r = collect(s, ctx, base)
        save(PRIVATE/"enterprise-lab-inventory.json", r)
        if not r.get("inventory_pass"):
            raise ValueError("Inventory failed")
        call("scripts.operations_acceptance", "inventory", "--project", s["project_id"], "--url", base)


def sso(a, s, ctx):
    from scripts.setup_rtellus_sso import helm_values
    args = ("--project", a.project, "--release-sha", a.release_sha)
    if helm_values(ctx, s).get("enterpriseAccess", {}).get("enabled"):
        call("scripts.setup_rtellus_sso", "verify", *args)
    elif a.sso_cutover:
        call("scripts.setup_rtellus_sso", "stage", *args, "--confirm-synthetic-admins")
        call("scripts.setup_rtellus_sso", "cutover", *args, "--confirm-cutover")
    else:
        raise Blocked("Private SSO not enabled; reviewed --sso-cutover required")


def policy_ready(base, slug):
    from scripts.ingest_policy_library import load_bundle, classify, existing_documents
    from scripts.onboard_departments import api
    _, docs = load_bundle(slug)
    record = read(PRIVATE/"department_credentials", slug+".json")
    token = record["developer"]["token"]
    prefix = "/v1/apps/"+record["app_id"]
    existing = existing_documents(base, token, prefix)
    jobs = api(base, "GET", "/v1/ingestion-jobs", token)
    if len(jobs) >= 200:
        raise ValueError("Ingestion history may be truncated")
    rows = classify(docs, existing, [j for j in jobs if j["app"] == record["app_id"]])
    if any(st in ("conflict", "review-required", "missing") for _, st in rows):
        raise ValueError("Policy ingestion requires review")
    return all(st == "present" for _, st in rows)


def prepare_agents(s, ctx):
    from scripts.prepare_gcp_features import tenants
    tenants(PRIVATE/"department_credentials", DEPARTMENTS)
    with private_forward(ctx, s["namespace"]) as base:
        for slug in DEPARTMENTS:
            # Existing script refuses changing knowledge in an app with agents.
            call("scripts.ingest_policy_library", "--department", slug, "--url", base, "--apply")
        deadline = time.monotonic()+600
        while True:
            states = [policy_ready(base, slug) for slug in DEPARTMENTS]
            if all(states):
                break
            if time.monotonic() > deadline:
                raise Blocked("Ingestion still queued; resume when workers complete")
            time.sleep(10)
        call("scripts.automate_department_delivery", "prepare", "--url", base, "--apply")
    return {"scope": "Development/staging and pending production requests only; separate admin review required"}


def billing(a, s, ctx, cfg):
    result = billing_discover(a.project+".billing_export", a.project)
    if len(result["detailed_export_tables"]) != 1:
        raise Blocked("Billing administrator must enable detailed export and actual table must appear")
    table = result["detailed_export_tables"][0]
    if not a.billing_run:
        return {"export_table": table, "scope": "Discovery only; report and invoice not verified"}
    if set(cfg) != {"invoice_totals"} or not cfg["invoice_totals"]:
        raise Blocked("Supply actual private finance-approved invoice totals")
    invoice = private_path(Path(cfg["invoice_totals"]))
    if not invoice.is_file():
        raise Blocked("Invoice totals file not found")
    expected = json.loads(invoice.read_text(encoding="utf-8"))
    if expected.get("project") != a.project or expected.get("month") != datetime.now(timezone.utc).strftime("%Y-%m") or expected.get("currency") != "USD":
        raise Blocked("Invoice totals must match current UTC report month, project and USD")
    if not isinstance(expected.get("totals"),dict) or "gcp" not in expected["totals"]:
        raise Blocked("Actual GCP invoice totals required before running billable job")
    cron = command("kubectl", "--context", ctx, "-n", s["namespace"], "get", "cronjob",
                   "lsk-platform-finops-report", "--ignore-not-found", "-o", "name").strip()
    if not cron:
        raise Blocked("Billing CronJob absent; configure actual export and apply reviewed Terraform/Helm billing plan")
    live_cfg=json.loads(command("kubectl","--context",ctx,"-n",s["namespace"],"get","configmap",
                                "lsk-finops-config","-o","json"))["data"]
    if live_cfg.get("BILLING_EXPORT_TABLE") != table:
        raise Blocked("Deployed billing config does not match discovered table")
    call("scripts.enterprise_lab_acceptance", "billing-run", "--project", a.project, "--apply")
    call("scripts.verify_finops_reconciliation", "--project", a.project, "--release-sha",
         a.release_sha, "--invoice-totals", invoice)


def capacity(a, cfg, live_ctx):
    args = sandbox_args(cfg, a.project)
    # Explicit context required by underlying script. Restore the original even
    # on failure; never switch the project used for subsequent live operations.
    sandbox = f"gke_{cfg['project']}_{cfg['region']}_{cfg['cluster']}"
    receipt = read(PRIVATE, "signed-release-verification.json")
    digest = receipt.get("registry_digest", "")
    if not re.fullmatch(r"sha256:[a-f0-9]{64}", digest):
        raise ValueError("Missing exact release digest")
    dep = json.loads(command("kubectl", "--context", sandbox, "-n", cfg["namespace"],
                             "get", "deployment", "lsk-platform", "-o", "json"))
    images = [c["image"] for c in dep["spec"]["template"]["spec"]["containers"] if c["name"]=="platform"]
    if len(images)!=1 or not images[0].endswith("@"+digest):
        raise ValueError("Sandbox must run the exact verified release digest")
    if command("kubectl", "config", "current-context").strip() != live_ctx:
        raise ValueError("Context changed concurrently")
    try:
        command("kubectl", "config", "use-context", sandbox)
        call("scripts.run_cloud_capacity", *args, "--confirm-disposable-and-costs")
    finally:
        if command("kubectl", "config", "current-context").strip() == sandbox:
            command("kubectl", "config", "use-context", live_ctx)


def dr(a, cfg, phase):
    args = dr_args(cfg, a.project)
    if phase == "restore":
        name = "scripts.run_managed_dr_controlplane"
        extra = ["--target", cfg["target"]]
        confirm = ["--confirm-overwrite-disposable-target", cfg["target"]]
    else:
        name = "scripts.run_managed_pitr"
        extra = ["--target", cfg["pitr_target"], "--point-in-time", cfg["point_in_time"]]
        confirm = ["--confirm-new-billable-clone", cfg["pitr_target"]]
    call(name, "plan", *args, *extra)
    call(name, "run", *args, *extra, *confirm)


def governance_environment(source):
    # Windows uses APPDATA for its per-user Python site-packages directory.
    # Preserve OS paths (including a configured Python user base), but never
    # inherit provider credentials, DB URLs, PYTHONPATH or application config.
    carry = {"PATH","PATHEXT","SYSTEMROOT","WINDIR","COMSPEC","TEMP","TMP",
             "HOME","USERPROFILE","HOMEDRIVE","HOMEPATH","APPDATA","LOCALAPPDATA",
             "LANG","LC_ALL","SYSTEMDRIVE","PYTHONUSERBASE","PYTHONNOUSERSITE"}
    return {k:v for k,v in source.items() if k.upper() in carry}


def local_governance(project, release_sha):
    # No production credentials or database URLs inherited. These tests are
    # synthetic code-level evidence, not a production rollback exercise.
    if command("git","status","--porcelain").strip():
        raise ValueError("Use a clean source checkout for governance regression evidence")
    tested = current_sha()
    suites = ("test_studio.py", "test_oidc.py", "test_enterprise.py")
    env = governance_environment(os.environ)
    result = {"project":project,"release_sha":release_sha,"tested_source_sha":tested,
              "exact_release":tested==release_sha,"suites":{},
              "scope":"Isolated synthetic code regression; not live rollback or independent security acceptance"}
    with tempfile.TemporaryDirectory() as tmp:
        env.update(DB_PATH=str(Path(tmp)/"synthetic.db"),BOOTSTRAP_TOKEN="local-regression-only")
        try:
            for suite in suites:
                r = subprocess.run([sys.executable,"-m","unittest","discover","-s","tests","-p",suite],
                                   cwd=ROOT,env=env,check=False)
                result["suites"][suite]=r.returncode==0
                if r.returncode:
                    raise ValueError("Governance regression failed")
        finally:
            result["passed"]=len(result["suites"])==len(suites) and all(result["suites"].values())
            result["observed_at"]=datetime.now(timezone.utc).isoformat()
            save(PRIVATE/"governance-regressions.json",result)


def review_checklist(project, sha):
    from scripts.record_enterprise_review import GATES
    data = status(PRIVATE,project,sha)["gates"]
    path = PRIVATE/"deployment-runs"/project/sha/"review-checklist.json"
    save(path, {"project":project,"release_sha":sha,"gates":{
        k:{"status":data[k]["status"],"required_artifacts":list(checks),
           "technical_evidence":data[k].get("technical_evidence")}
        for k,checks in GATES.items()},
        "scope":"Checklist only. No reviewer approval or evidence is fabricated."})


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("phase", choices=("plan", "run", "status", "governance"))
    p.add_argument("--project", default=PROJECT, choices=(PROJECT,))
    p.add_argument("--release-sha", required=True)
    p.add_argument("--config", type=Path, help="Private config outside Git")
    p.add_argument("--apply", action="store_true")
    p.add_argument("--deploy-digest", help="Reviewed signed candidate digest; exact clean candidate checkout required")
    p.add_argument("--prepare-agents", action="store_true", help="Queue missing policies, evaluate, submit; never approve")
    p.add_argument("--verify-agents", action="store_true", help="Runtime checks can consume quota and provider budget")
    p.add_argument("--prepare-identity", action="store_true", help="Provision approved private DNS/TLS/Keycloak from existing prerequisites")
    p.add_argument("--sso-cutover", action="store_true", help="Approve synthetic admin creation and disablement of legacy password login")
    p.add_argument("--verify-sso", action="store_true")
    p.add_argument("--local-governance", action="store_true", help="Run isolated rollback, knowledge and authorization regression suites")
    p.add_argument("--billing-run", action="store_true", help="Authorize billable report and reconciliation")
    p.add_argument("--capacity", action="store_true", help="Authorize sustained disposable sandbox load and charges")
    p.add_argument("--dr", action="store_true", help="Authorize disposable restore overwrite, failover and new billable PITR clone")
    a = p.parse_args()
    if not re.fullmatch(SHA, a.release_sha):
        p.error("Exact source SHA required")
    if a.deploy_digest and not re.fullmatch(r"sha256:[a-f0-9]{64}", a.deploy_digest):
        p.error("Invalid reviewed image digest")
    cfg = load_config(private_path(a.config) if a.config else None, a.project)
    mutations = any((a.deploy_digest, a.prepare_agents, a.verify_agents, a.prepare_identity, a.sso_cutover,
                     a.billing_run, a.capacity, a.dr))
    pipeline = Pipeline(a.project, a.release_sha)
    if a.phase == "status":
        for k,v in status(PRIVATE, a.project, a.release_sha)["gates"].items():
            print(k+": "+v["status"])
        print(json.dumps(pipeline.rows, indent=2))
        return
    if a.phase == "governance":
        if mutations or a.verify_sso or a.local_governance or a.apply or a.config:
            p.error("Governance-only phase takes project and release SHA only")
        os.umask(0o077)
        with lock(PRIVATE/"enterprise-deployment.lock"):
            pipeline = Pipeline(a.project,a.release_sha,PRIVATE)
            passed = pipeline.step("governance_regressions",lambda:local_governance(a.project,a.release_sha))
            review_checklist(a.project,a.release_sha)
        if not passed:
            raise SystemExit(1)
        return
    if a.phase == "plan":
        print(json.dumps({"project": a.project, "release_sha": a.release_sha,
                          "always": ["verify signed deployed release", "inventory/provenance", "billing discovery"],
                          "requested": [k for k in ("deploy_digest", "prepare_agents", "verify_agents", "prepare_identity", "sso_cutover",
                           "verify_sso", "local_governance", "billing_run", "capacity", "dr") if getattr(a,k)],
                          "external": ["private connectivity / certificates / IdP prerequisites",
                           "approved sandbox resources and recovery markers", "actual invoices/export",
                           "independent disablement/security/rollback/finance/capacity/DR review"]}, indent=2))
        return
    if a.capacity and cfg.get("capacity"):
        sandbox_args(cfg["capacity"],a.project)
    if a.dr and cfg.get("dr"):
        dr_args(cfg["dr"],a.project)
    if mutations and not a.apply:
        p.error("Explicit --apply required for selected changes/costs")
    os.umask(0o077)
    with lock(PRIVATE/"enterprise-deployment.lock"):
        pipeline = Pipeline(a.project, a.release_sha)
        s = state(a.project)
        ctx = context_check(s)
        if a.deploy_digest:
            def deploy():
                args = ("--project", a.project, "--release-sha", a.release_sha)
                from scripts.verify_signed_release import pins
                from scripts.enterprise_lab_acceptance import json_kube
                repo = command("terraform","-chdir=infra/gcp","output","-raw","image_repository").strip()
                if all(pins(json_kube(s,ctx,"get","deployments")["items"],repo+"@"+a.deploy_digest).values()):
                    verify_release(a.project,a.release_sha)
                    return {"scope":"Exact signed digest already deployed; no migration"}
                call("scripts.deploy_signed_candidate", "plan", *args)
                call("scripts.deploy_signed_candidate", "apply", *args, "--confirm-digest", a.deploy_digest)
            # Do not re-run a migration after an interrupted or successful deployment.
            if not pipeline.step("deploy", deploy, once={"digest":a.deploy_digest}):
                raise SystemExit(1)
        if not pipeline.step("signed_release", lambda:verify_release(a.project,a.release_sha)):
            raise SystemExit(1)
        if not pipeline.step("inventory", lambda:inventory(s,ctx)):
            raise SystemExit(1)
        if not pipeline.step("provenance", lambda:call("scripts.operations_acceptance","provenance",
                                "--project",a.project,"--release-sha",a.release_sha)):
            raise SystemExit(1)
        passed = True
        agents_ready = True
        if a.prepare_agents:
            agents_ready = pipeline.step("prepare_agents", lambda:prepare_agents(s,ctx))
            passed = agents_ready and passed
        if a.verify_agents:
            def runtime():
                with private_forward(ctx,s["namespace"]) as base:
                    call("scripts.automate_department_delivery","verify","--url",base,"--apply")
            passed = pipeline.step("department_runtime", runtime) and passed
        identity_ready = True
        if a.prepare_identity:
            identity_ready = pipeline.step("prepare_identity", lambda:call(
                "scripts.setup_rtellus_sso","prepare","--project",a.project,"--confirm-private-deployment"))
            passed = identity_ready and passed
        if identity_ready and agents_ready and (a.sso_cutover or a.verify_sso):
            passed = pipeline.step("sso", lambda:sso(a,s,ctx)) and passed
        # Discovery is always safe; only approved job runs can spend query budget.
        if a.billing_run:
            passed = pipeline.step("billing_run", lambda:billing(a,s,ctx,cfg.get("billing",{})),
                                   once=cfg.get("billing",{})) and passed
        else:
            passed = pipeline.step("billing_discovery", lambda:billing(a,s,ctx,{})) and passed
        if a.local_governance:
            passed = pipeline.step("governance_regressions", lambda:local_governance(a.project,a.release_sha)) and passed
        if a.capacity:
            passed = pipeline.step("capacity", lambda:capacity(a,cfg.get("capacity",{}),ctx),
                                   once=cfg.get("capacity",{})) and passed
        if a.dr:
            restore = pipeline.step("dr_restore", lambda:dr(a,cfg.get("dr",{}),"restore"), once=cfg.get("dr",{}))
            passed = restore and passed
            if restore:
                passed = pipeline.step("dr_pitr", lambda:dr(a,cfg.get("dr",{}),"pitr"), once=cfg.get("dr",{})) and passed
        review_checklist(a.project,a.release_sha)
        for k,v in status(PRIVATE,a.project,a.release_sha)["gates"].items():
            print(k+": "+v["status"])
        print("No automatic production approval. Review evidence and remaining prerequisites.")
        if not passed:
            raise SystemExit(1)


if __name__ == "__main__":
    main()
