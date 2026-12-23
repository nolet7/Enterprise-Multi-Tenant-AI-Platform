"""Reconcile department releases, generate an exact review plan, and verify production.

The developer phase never approves production. Review is an explicit separate
phase using saved department administrator credentials. No unattended approvals.
"""
import argparse
import hashlib
import json
import os
import time
from pathlib import Path

from scripts.configure_department_budgets import local_url
from scripts.ingest_policy_library import APPLICATIONS, load_bundle
from scripts.prepare_gcp_features import ROOT, tenants
from scripts.release_department_agents import DepartmentRelease, active, current_eval
from scripts.verify_tenant_isolation import matrix

DEFAULT_PLAN = Path.home()/".lsk-ai"/"department-release-review.json"
PLAN_TTL_SECONDS = 1800


def fingerprint(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def reconcile(client):
    """Restore current production behavior without silently promoting draft edits."""
    if not client.find():
        client.preflight("local-evidence")
        client.submit("local-evidence")
        return
    details = client.details()
    pending = [r for r in details["releases"] if r["state"] == "pending"]
    if pending:
        # Never reevaluate a pending release: doing so would invalidate its evaluation pin.
        if len(pending) != 1 or pending[0]["environment"] != "production":
            raise ValueError("Conflicting pending release requires manual review")
        print("Existing pending production request preserved:", pending[0]["id"])
        return
    prod = active(details, "production")
    if not prod:
        # A different preexisting draft is not silently replaced.
        client.preflight("local-evidence")
        client.submit("local-evidence")
        return
    if prod.get("knowledge_revision") == details["knowledge_revision"]:
        print(f"Production v{prod['version']} already current; no changes")
        return
    source = client.version(prod["version"])["spec"]
    if len(source["tests"]) > 5:
        raise ValueError("Production suite requires queued evaluation; review manually")
    if not any(m["id"] == source["model"] for m in client.call("GET", "/v1/models")):
        raise ValueError("Previously approved production model is no longer permitted")
    print(f"Stale production v{prod['version']}: preserve exact production specification, evaluate current knowledge, promote forward")
    client.submit_spec(source, update_existing=True)


def review_snapshot(client):
    """Resolve only one exact, currently eligible production request."""
    if not client.find(role="admin"):
        return None
    details = client.details(role="admin")
    pending = [r for r in details["releases"] if r["state"] == "pending"]
    if not pending:
        return None
    if len(pending) != 1 or pending[0]["environment"] != "production":
        raise ValueError("Conflicting pending release")
    r = pending[0]
    record = client.record
    if r["requester"] != record["developer"]["identity_id"] or r["requester"] == record["admin"]["identity_id"]:
        raise ValueError("Requester is not the configured independent developer")
    version = client.version(r["version"], role="admin")
    if not current_eval(version, details):
        raise ValueError("Pending release evaluation is stale")
    for env in ("development", "staging"):
        a = active(details, env)
        if not a or a["version"] != r["version"] or a["knowledge_revision"] != details["knowledge_revision"]:
            raise ValueError("Prior environment is not current")
    prod = active(details, "production")
    if (prod["revision"] if prod else 0) != r["expected_revision"]:
        raise ValueError("Production revision changed since submission")
    return {
        "agent": client.bundle["agent"],
        "app_id": record["app_id"],
        "tenant_id": record["tenant_id"],
        "release_id": r["id"],
        "version": r["version"],
        "operation": r["operation"],
        "knowledge_revision": details["knowledge_revision"],
        "evaluation_seq": version["evaluation"]["seq"],
        "spec_sha256": fingerprint(version["spec"]),
        "specification": version["spec"],
        "evaluation_results": version["evaluation"]["results"],
        "model": version["spec"]["model"],
        "expected_revision": r["expected_revision"],
        "requester": r["requester"],
        "administrator": record["admin"]["identity_id"],
    }


def build_plan(base, clients, now=None):
    rows = {}
    for department, client in clients.items():
        candidate = review_snapshot(client)
        if candidate:
            rows[department] = candidate
    return {"schema": 1, "url": base, "created_epoch": int(time.time() if now is None else now),
            "releases": rows}


def validate_plan(base, plan, clients, now=None):
    tick = int(time.time() if now is None else now)
    created = plan.get("created_epoch")
    if (plan.get("schema") != 1 or plan.get("url") != base or type(created) is not int
            or not 0 <= tick-created <= PLAN_TTL_SECONDS):
        raise ValueError("Review plan is expired or belongs to a different API; generate a fresh plan")
    rows = plan.get("releases")
    if not isinstance(rows, dict) or set(rows) != set(clients):
        raise ValueError("Missing or mismatched reviewed departments")
    for department, client in clients.items():
        if review_snapshot(client) != rows[department]:
            raise ValueError(f"Pending release changed for {department}; generate and review a new plan")
    return rows


def approve_plan(base, plan, clients, now=None):
    # Validate the whole batch before the first write, then recheck each entry immediately before its write.
    rows = validate_plan(base, plan, clients, now)
    if not rows:
        print("No pending production releases; nothing to approve. Success (no changes).")
        return
    for department, entry in rows.items():
        client = clients[department]
        if review_snapshot(client) != entry:
            raise ValueError(f"Pending release changed for {department}; inspect already-approved entries")
        print("Administrator review:", department)
        client.review(entry["release_id"], entry["version"])
    print("Reviewed approvals complete. Run verify for production runtime evidence.")


def make_clients(folder, departments, base):
    if folder.is_relative_to(ROOT):
        raise ValueError("Credentials must remain outside Git")
    tenants(folder, departments)
    result = {}
    for slug in departments:
        bundle, docs = load_bundle(slug)
        record = json.loads((folder/(slug+".json")).read_text(encoding="utf-8"))
        result[slug] = DepartmentRelease(base, record, bundle, docs)
    return result


def save_plan(path, plan):
    os.umask(0o077)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(".tmp")
    # O_EXCL avoids silently replacing an interrupted or symlinked temporary file.
    with temp.open("x", encoding="utf-8") as f:
        json.dump(plan, f, indent=2)
        f.write("\n")
    temp.replace(path)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("phase", choices=("prepare", "review-plan", "approve", "verify"))
    p.add_argument("--department", action="append", choices=APPLICATIONS)
    p.add_argument("--apply", action="store_true", help="Authorize developer changes, reviewed approvals, or real viewer calls")
    p.add_argument("--plan", type=Path, default=DEFAULT_PLAN)
    p.add_argument("--url", default="http://127.0.0.1:8000")
    p.add_argument("--credentials", type=Path, default=Path.home()/".lsk-ai/department_credentials")
    a = p.parse_args()
    if a.phase in ("prepare", "approve", "verify") and not a.apply:
        p.error("Explicit --apply required")
    if a.department and len(set(a.department)) != len(a.department):
        p.error("Duplicate department")
    if a.phase == "approve" and a.department:
        p.error("Approval departments are bound to the saved review plan")
    base = local_url(a.url)
    folder = a.credentials.expanduser().resolve()
    plan_path = a.plan.expanduser().resolve()
    if plan_path.is_relative_to(ROOT):
        p.error("Review plan must remain outside Git")
    if a.phase == "approve":
        plan = json.loads(plan_path.read_text(encoding="utf-8"))
        rows = plan.get("releases")
        if not isinstance(rows, dict) or not set(rows) <= set(APPLICATIONS):
            p.error("Invalid reviewed release plan")
        departments = list(rows)
        clients = make_clients(folder, departments, base) if departments else {}
        approve_plan(base, plan, clients)
        return
    departments = a.department or list(APPLICATIONS)
    clients = make_clients(folder, departments, base)
    if a.phase == "review-plan":
        plan = build_plan(base, clients)
        for department, row in plan["releases"].items():
            print(f"{department}: v{row['version']} {row['operation']} {row['release_id']} | knowledge {row['knowledge_revision']} | evaluation {row['evaluation_seq']} | model {row['model']}")
        save_plan(plan_path, plan)
        print("Saved administrator review plan:", plan_path)
        if not plan["releases"]:
            print("No pending production releases; nothing to approve.")
        else:
            print("Review each exact release and its saved specification/evaluation before approving. Plan expires in 30 minutes.")
        return
    for department, client in clients.items():
        print("\nDepartment:", department)
        if a.phase == "prepare":
            reconcile(client)
        else:
            client.verify()
    if a.phase == "verify":
        passed, failed = matrix(base, {slug: c.record for slug,c in clients.items()})
        print(f"Cross-department document-list isolation: {passed} passed, {failed} failed")
        if failed:
            raise SystemExit("Isolation checks failed")


if __name__ == "__main__":
    main()
