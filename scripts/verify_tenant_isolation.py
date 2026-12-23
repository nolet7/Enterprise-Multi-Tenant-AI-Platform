"""Read-only cross-tenant document-list authorization matrix for reference departments."""
import argparse
import json
from pathlib import Path
import re

from scripts.configure_department_budgets import local_url
from scripts.ingest_policy_library import APPLICATIONS
from scripts.onboard_departments import api
from scripts.prepare_gcp_features import ROOT, tenants


def matrix(base, records, request=api):
    passed = failed = 0
    for source, record in records.items():
        token = record["viewer"]["token"]
        # A bad/expired token must not masquerade as an isolation pass.
        request(base, "GET", f"/v1/apps/{record['app_id']}/documents", token)
        for target, other in records.items():
            if target == source:
                continue
            try:
                request(base, "GET", f"/v1/apps/{other['app_id']}/documents", token)
            except RuntimeError as exc:
                if not re.search(r"HTTP (403|404)$", str(exc)):
                    raise
                print(f"PASS: {source} -> {target}: access blocked")
                passed += 1
            else:
                print(f"FAIL: {source} -> {target}: unauthorized access")
                failed += 1
    return passed, failed


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--url", default="http://127.0.0.1:8000")
    p.add_argument("--credentials", type=Path, default=Path.home()/".lsk-ai/department_credentials")
    a = p.parse_args()
    folder = a.credentials.expanduser().resolve()
    if folder.is_relative_to(ROOT):
        p.error("Credentials must remain outside Git")
    tenants(folder, APPLICATIONS)
    records = {d: json.loads((folder/(d+".json")).read_text(encoding="utf-8")) for d in APPLICATIONS}
    passed, failed = matrix(local_url(a.url), records)
    print(f"Passed: {passed}\nFailed: {failed}\nTotal: {passed+failed}")
    if failed:
        raise SystemExit("Cross-tenant document-list isolation failed")


if __name__ == "__main__":
    main()
