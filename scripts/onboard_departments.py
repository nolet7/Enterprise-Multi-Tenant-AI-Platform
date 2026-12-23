"""Provision the reference departments over a local API/authorized port-forward.

Run once per environment or explicitly add a missing department; credentials stay outside Git.
No automatic retries of identity or tenant creation (API is not idempotent).
"""
import argparse
import getpass
import json
import os
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import Request, build_opener, ProxyHandler, HTTPRedirectHandler

class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None

LOCAL_HTTP = build_opener(ProxyHandler({}), NoRedirect())

DEPARTMENTS = [
    ("hr", "Human Resources", "Employee Policy Assistant"),
    ("finance", "Finance", "Financial Analysis"),
    ("risk", "Enterprise Risk Management", "Risk Intelligence"),
    ("it-sre", "IT and SRE", "Incident Management"),
    ("procure", "Procurement", "Supplier Intelligence"),
    ("legal", "Legal and Compliance", "Compliance Assistant"),
    ("support", "Customer Service", "Customer Support"),
    ("ops", "Operations", "Operations Intelligence"),
]

# Only known platform admission messages are exposed; never print arbitrary
# upstream response content (which may include sensitive information).
ADMISSION_DETAILS = {
    "Tenant inference rate exceeded": "tenant request rate; retry after the next UTC minute",
    "Shared provider circuit open": "provider circuit open; inspect provider health before retrying",
    "Shared provider recovery probe in progress": "provider recovery probe; wait for the advised interval",
    "Shared provider concurrency limit": "shared provider concurrency limit; wait for the advised interval",
    "Shared provider rate limit": "shared provider rate; retry after the advised interval",
    "Tenant paid-call rate limit": "tenant paid-call rate; retry after the advised interval",
    "Daily usage quota exceeded": "daily application usage quota; inspect /v1/usage and wait for the UTC day reset or obtain approved capacity",
    "Monetary AI budget exceeded": "monetary AI budget; inspect /v1/finops/summary and obtain finance approval if a change is needed",
    "Ingestion queue full": "ingestion queue capacity; wait for current jobs",
    "Department evaluation queue full": "evaluation queue capacity; wait for current jobs",
    "Too many sign-in attempts; try again in a minute": "sign-in limit; wait before retrying",
}

def admission_diagnostic(exc):
    if exc.code != 429:
        return ""
    reason = "admission reason unavailable; inspect scoped usage and budget"
    try:
        detail = json.loads(exc.read(4096)).get("detail")
        if isinstance(detail, str):
            reason = ADMISSION_DETAILS.get(detail, reason)
    except (ValueError, AttributeError, OSError):
        pass
    retry = exc.headers.get("Retry-After", "") if exc.headers else ""
    if retry.isascii() and retry.isdigit() and len(retry) <= 6:
        reason += f"; Retry-After: {retry} seconds"
    return " (" + reason + ")"

def api(base, method, path, token=None, data=None):
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = "Bearer " + token
    payload = json.dumps(data).encode() if data is not None else None
    try:
        with LOCAL_HTTP.open(Request(base + path, data=payload, method=method, headers=headers), timeout=30) as result:
            return json.load(result)
    except HTTPError as exc:
        raise RuntimeError(f"{method} {path}: HTTP {exc.code}" + admission_diagnostic(exc)) from None

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://127.0.0.1:8000")
    parser.add_argument("--output", type=Path, default=Path.home()/".lsk-ai"/"department_credentials")
    parser.add_argument("--department", action="append", choices=[d[0] for d in DEPARTMENTS], help="Explicitly add a missing department without replacing existing records")
    parser.add_argument("--apply", action="store_true", help="Create selected tenants; omit for dry run")
    args = parser.parse_args()
    parsed = urlsplit(args.url)
    if parsed.scheme != "http" or parsed.hostname not in {"127.0.0.1", "localhost", "::1"} or parsed.username or parsed.password or parsed.path not in {"", "/"} or parsed.query or parsed.fragment:
        raise SystemExit("Use a trusted local API or local Kubernetes port-forward only")
    base = args.url.rstrip("/")
    out = args.output.expanduser().resolve()
    repo = Path(__file__).resolve().parent.parent
    if out.is_relative_to(repo):
        raise SystemExit("Credentials must be outside the source tree")
    selected = [d for d in DEPARTMENTS if not args.department or d[0] in args.department]
    if args.department and len(set(args.department)) != len(args.department):
        parser.error("Duplicate department")
    for slug, name, app in selected:
        print(f"{slug}: {name} -> {app}")
    if not args.apply:
        print("Dry run only; no credential or tenant was created.")
        return
    os.umask(0o077)
    if out.exists() and not args.department:
        raise SystemExit("Output directory already exists; specify a missing --department. Do not rerun blindly.")
    if any((out/(slug+".json")).exists() or (out/(slug+".tmp")).exists() for slug,_,_ in selected):
        raise SystemExit("A selected department already has an onboarding record; inspect before retry.")
    token = os.environ.get("BOOTSTRAP_TOKEN") or getpass.getpass("Platform bootstrap token: ")
    if not token:
        raise SystemExit("Missing bootstrap credential")
    api(base, "GET", "/readyz")
    out.mkdir(mode=0o700, parents=True, exist_ok=bool(args.department))
    for slug, name, app_name in selected:
        record = {"slug": slug, "department": name, "status": "creating"}
        path = out/(slug + ".json")
        def save():
            # Atomic replacement protects already recorded credentials after interruption.
            temp = path.with_suffix(".tmp")
            with temp.open("w", encoding="utf-8") as stream:
                json.dump(record, stream, indent=2)
            temp.replace(path)
        with path.open("x", encoding="utf-8") as stream:
            json.dump(record, stream, indent=2)
        admin = api(base, "POST", "/v1/tenants", token, {"name": name, "daily_budget": 100000})
        record.update(tenant_id=admin["tenant_id"], admin=admin)
        save()
        developer = api(base, "POST", "/v1/identities", admin["token"], {"role": "developer"})
        record["developer"] = developer
        save()
        viewer = api(base, "POST", "/v1/identities", admin["token"], {"role": "viewer"})
        record["viewer"] = viewer
        save()
        app = api(base, "POST", "/v1/apps", developer["token"], {"name": app_name})
        record["app_id"] = app["id"]
        save()
        api(base, "PUT", f"/v1/apps/{app['id']}/grants/{viewer['identity_id']}", admin["token"])
        for identity in (developer, viewer):
            if not any(a["id"] == app["id"] for a in api(base, "GET", "/v1/apps", identity["token"])):
                raise RuntimeError("App not visible to its authorized member")
        record["status"] = "created"
        save()
        print(f"Created {name}; app and member grants verified.")
    print(f"Completed {len(selected)} departments. Credentials: {out}")
    print("Treat files as secrets; restrict filesystem permissions (NTFS ACLs on Windows).")

if __name__ == "__main__":
    main()
