"""Load the fictional policy library into one existing tenant application via async ingestion."""
import argparse
import json
from pathlib import Path

from scripts.configure_department_budgets import local_url
from scripts.onboard_departments import api, DEPARTMENTS
from scripts.prepare_gcp_features import ROOT, tenants

LIBRARY = ROOT / "knowledge" / "policies"
APPLICATIONS = {slug: app for slug, _, app in DEPARTMENTS}


def load_bundle(slug, root=ROOT):
    manifest = json.loads((root / "knowledge/policies/manifest.json").read_text(encoding="utf-8"))
    if manifest["schema_version"] != 1 or manifest["classification"] != "synthetic-public-demo":
        raise ValueError("Unsupported policy manifest")
    if set(manifest["departments"]) != set(APPLICATIONS):
        raise ValueError("Unexpected department set")
    bundle = manifest["departments"][slug]
    if bundle["application"] != APPLICATIONS[slug]:
        raise ValueError("Application mapping mismatch")
    folder = (root / "knowledge" / "policies" / slug).resolve()
    docs = []
    for item in bundle["documents"]:
        path = (root / item["path"]).resolve()
        if path.parent != folder or path.suffix != ".md":
            raise ValueError("Policy path outside departmental folder")
        body = path.read_text(encoding="utf-8")
        title = item["title"]
        if not 0 < len(title) <= 200 or not 0 < len(body) <= 50000:
            raise ValueError("Document exceeds ingestion limits")
        if not body.startswith("# " + title + "\n") or "SYNTHETIC DEMONSTRATION ONLY" not in body:
            raise ValueError("Unexpected policy title or classification")
        test = item["test"]
        if not test["expect_sources"] or not test["answer_contains"].casefold() in body.casefold():
            raise ValueError("Invalid expected answer in policy " + title)
        docs.append({"title": title, "text": body})
    if not 1 <= len(docs) <= 10 or len({d["title"] for d in docs}) != len(docs):
        raise ValueError("Invalid or duplicate policy titles")
    return bundle, docs


def classify(docs, existing, jobs):
    """Conservatively reconcile title/version; never auto-retry failed writes."""
    planned = []
    for doc in docs:
        title = doc["title"]
        matches = [d for d in existing if d["title"] == title]
        history = [j for j in jobs if j["title"] == title]
        active = [j for j in history if j["status"] in ("queued", "running")]
        if len(matches) > 1 or len(active) > 1 or (matches and active):
            state = "conflict"
        elif matches:
            state = "present"
        elif active:
            state = active[0]["status"]
        elif history:
            state = "review-required"
        else:
            state = "missing"
        planned.append((doc, state))
    return planned


def existing_documents(base, token, prefix):
    found = []
    after = ""
    while True:
        chunk = api(base, "GET", prefix + "/documents?limit=200&after=" + after, token)
        found.extend(chunk)
        if len(chunk) < 200:
            return found
        cursor = chunk[-1]["id"]
        if cursor <= after or len(found) >= 10000:
            raise ValueError("Document inventory too large or pagination failed; review manually")
        after = cursor


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--department", required=True, choices=APPLICATIONS)
    p.add_argument("--credentials", type=Path, default=Path.home()/".lsk-ai/department_credentials")
    p.add_argument("--url", default="http://127.0.0.1:8000")
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--apply", action="store_true", help="Queue missing documents")
    mode.add_argument("--status", action="store_true", help="Read live document/job status")
    p.add_argument("--allow-knowledge-change", action="store_true",
                   help="Explicitly permit a knowledge revision change in an application with agents")
    a = p.parse_args()
    bundle, docs = load_bundle(a.department)
    print(f"{a.department}: {bundle['application']}")
    for doc in docs:
        print("Policy:", doc["title"])
    if not a.apply and not a.status:
        print("Dry run only. No API call or knowledge change.")
        return
    folder = a.credentials.expanduser().resolve()
    if folder.is_relative_to(ROOT):
        p.error("Credentials must remain outside Git")
    tenants(folder, [a.department])
    record = json.loads((folder/(a.department + ".json")).read_text(encoding="utf-8"))
    base = local_url(a.url)
    token = record["developer"]["token"]
    apps = api(base, "GET", "/v1/apps", token)
    if not any(x["id"] == record["app_id"] and x["name"] == bundle["application"] for x in apps):
        raise ValueError("Onboarded application not accessible; no write performed")
    prefix = "/v1/apps/" + record["app_id"]
    existing = existing_documents(base, token, prefix)
    all_jobs = api(base, "GET", "/v1/ingestion-jobs", token)
    if len(all_jobs) >= 200:
        raise ValueError("Job list may be truncated; reconcile inventory manually")
    jobs = [j for j in all_jobs if j["app"] == record["app_id"]]
    planned = classify(docs, existing, jobs)
    for doc, state in planned:
        print(state + ": " + doc["title"])
    if a.status:
        return
    if any(state in ("conflict", "review-required") for _, state in planned):
        raise ValueError("Review failed or conflicting ingestion history before retrying")
    pending = [doc for doc, state in planned if state == "missing"]
    if not pending:
        print("Nothing to queue; use --status to review existing jobs/documents.")
        return
    if api(base, "GET", prefix + "/agents", token) and not a.allow_knowledge_change:
        raise ValueError("Application contains agents; knowledge change may interrupt a release. Review and explicitly authorize first.")
    result = api(base, "POST", prefix + "/ingestion-batches", token, {"documents": pending})
    returned = result.get("jobs", [])
    if len(returned) != len(pending) or any(j["status"] != "queued" for j in returned):
        raise ValueError("Unexpected batch result; inspect status before retrying")
    for doc, job in zip(pending, returned):
        print("Queued:", doc["title"], "Job:", job["id"])
    print("Submission accepted, not yet completed. Run --status; no agent release changed.")


if __name__ == "__main__":
    main()
