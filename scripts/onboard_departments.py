"""Provision the reference departments over a local API/authorized port-forward.

Run once per environment; credentials are saved outside the source tree.
No automatic retries of identity or tenant creation (API is not idempotent).
"""
import argparse
import getpass
import json
import os
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import Request, build_opener, ProxyHandler

LOCAL_HTTP = build_opener(ProxyHandler({}))

DEPARTMENTS = [
    ("hr", "Human Resources", "Employee Policy Assistant"),
    ("finance", "Finance", "Financial Analysis"),
    ("maint", "Maintenance", "Reliability Copilot"),
    ("it-sre", "IT and SRE", "Incident Management"),
    ("procure", "Procurement", "Supplier Intelligence"),
    ("legal", "Legal and Compliance", "Compliance Assistant"),
    ("support", "Customer Service", "Customer Support"),
    ("ops", "Operations", "Operations Intelligence"),
]

def api(base, method, path, token=None, data=None):
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = "Bearer " + token
    payload = json.dumps(data).encode() if data is not None else None
    try:
        with LOCAL_HTTP.open(Request(base + path, data=payload, method=method, headers=headers), timeout=30) as result:
            return json.load(result)
    except HTTPError as exc:
        raise RuntimeError(f"{method} {path}: HTTP {exc.code}") from None

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://127.0.0.1:8000")
    parser.add_argument("--output", type=Path, default=Path.home()/".lsk-ai"/"department_credentials")
    parser.add_argument("--apply", action="store_true", help="Create the eight tenants; omit for dry run")
    args = parser.parse_args()
    parsed = urlsplit(args.url)
    if parsed.scheme != "http" or parsed.hostname not in {"127.0.0.1", "localhost", "::1"} or parsed.username or parsed.password or parsed.path not in {"", "/"} or parsed.query or parsed.fragment:
        raise SystemExit("Use a trusted local API or local Kubernetes port-forward only")
    base = args.url.rstrip("/")
    out = args.output.expanduser().resolve()
    repo = Path(__file__).resolve().parent.parent
    if out.is_relative_to(repo):
        raise SystemExit("Credentials must be outside the source tree")
    for slug, name, app in DEPARTMENTS:
        print(f"{slug}: {name} -> {app}")
    if not args.apply:
        print("Dry run only; no credential or tenant was created.")
        return
    os.umask(0o077)
    if out.exists():
        raise SystemExit("Output directory already exists; inspect prior provisioning. Do not rerun blindly.")
    token = os.environ.get("BOOTSTRAP_TOKEN") or getpass.getpass("Platform bootstrap token: ")
    if not token:
        raise SystemExit("Missing bootstrap credential")
    api(base, "GET", "/readyz")
    out.mkdir(mode=0o700, parents=True, exist_ok=False)
    for slug, name, app_name in DEPARTMENTS:
        record = {"slug": slug, "department": name, "status": "creating"}
        path = out/(slug + ".json")
        def save():
            # Atomic replacement protects already recorded credentials after interruption.
            temp = path.with_suffix(".tmp")
            with temp.open("w", encoding="utf-8") as stream:
                json.dump(record, stream, indent=2)
            temp.replace(path)
        save()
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
    print(f"Completed {len(DEPARTMENTS)} departments. Credentials: {out}")
    print("Treat files as secrets; restrict filesystem permissions (NTFS ACLs on Windows).")

if __name__ == "__main__":
    main()
