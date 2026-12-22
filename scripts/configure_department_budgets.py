"""Configure lab budgets for previously onboarded tenants; no credentials in Git."""
import argparse
import json
import os
import re
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import Request, build_opener, ProxyHandler, HTTPRedirectHandler

ROOT = Path(__file__).resolve().parents[1]

class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None

HTTP = build_opener(ProxyHandler({}), NoRedirect())

def local_url(url):
    p = urlsplit(url)
    if p.scheme != "http" or p.hostname not in {"localhost", "127.0.0.1", "::1"} or p.username or p.password or p.path not in {"", "/"} or p.query or p.fragment:
        raise ValueError("Use a trusted local API or Kubernetes port-forward")
    return url.rstrip("/")

def budget_plan(config):
    t, a = (config["defaults"][k] for k in ("tenant", "application"))
    for b in (t, a):
        if set(b) != {"daily_micros", "monthly_micros"} or any(type(v) is not int or v <= 0 for v in b.values()) or b["daily_micros"] > b["monthly_micros"]:
            raise ValueError("Invalid daily/monthly budget")
    if any(a[k] > t[k] for k in a):
        raise ValueError("Application budget exceeds tenant budget")
    return t, a

def api(base, path, token=None, data=None):
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = "Bearer " + token
    method = "GET" if data is None else "PUT"
    try:
        with HTTP.open(Request(base + path, data=None if data is None else json.dumps(data).encode(), headers=headers, method=method), timeout=30) as response:
            return json.load(response)
    except HTTPError as exc:
        raise RuntimeError(f"{method} {path}: HTTP {exc.code}; inspect before retrying") from None

def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--department", action="append", help="Department slug; repeat to select multiple. Default: all.")
    p.add_argument("--approve-openrouter", action="store_true", help="Replace selected tenant external model policy with only the lab OpenRouter route")
    p.add_argument("--apply", action="store_true")
    p.add_argument("--url", default="http://127.0.0.1:8000")
    p.add_argument("--credentials", type=Path, default=Path.home()/".lsk-ai/department_credentials")
    args = p.parse_args()
    base = local_url(args.url)
    cfg = json.loads((ROOT/"config/departments/lab-budgets.json").read_text())
    t, a = budget_plan(cfg)
    slugs = args.department or cfg["departments"]
    if len(slugs) != len(set(slugs)) or not set(slugs) <= set(cfg["departments"]):
        p.error("Invalid or duplicate department")
    if args.approve_openrouter and not args.department:
        p.error("Explicit --department required to enable external transfer")
    for slug in slugs:
        print(f"{slug}: tenant {t}, application {a}; " + ("replace policy with OpenRouter only" if args.approve_openrouter else "leave existing model policy unchanged"))
    if not args.apply:
        print("Dry run; no changes.")
        return
    token = os.environ.get("BOOTSTRAP_TOKEN")
    if not token:
        p.error("Set BOOTSTRAP_TOKEN via Secret Manager")
    directory = args.credentials.expanduser().resolve()
    if directory.is_relative_to(ROOT):
        p.error("Credentials must be outside the repository")
    records = {}
    for slug in slugs:
        record = json.loads((directory/f"{slug}.json").read_text())
        if record.get("slug") != slug or record.get("status") != "created" or any(not re.fullmatch(r"[a-zA-Z0-9_-]+", str(record.get(k, ""))) for k in ("tenant_id", "app_id")):
            raise ValueError(f"Invalid or unfinished onboarding record for {slug}")
        records[slug] = record
    api(base, "/readyz")
    alias = json.loads((ROOT/"config/models/openrouter.json").read_text())["route_id"]
    for slug, record in records.items():
        prefix = f"/v1/tenants/{record['tenant_id']}"
        api(base, prefix+"/finops/budget", token, {**t, "app_id": None})
        api(base, prefix+"/finops/budget", token, {**a, "app_id": record["app_id"]})
        if args.approve_openrouter:
            api(base, prefix+"/policy", token, {"external_allowed": True, "allowed_models": [alias]})
        print(f"{slug}: budgets configured" + ("; OpenRouter approved" if args.approve_openrouter else ""))
    print("Complete. Review tenant cost ledger and validate inference separately.")

if __name__ == "__main__":
    main()
