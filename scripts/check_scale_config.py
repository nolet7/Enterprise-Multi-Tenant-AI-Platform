"""Validate decimal integer environment values in a rendered scale ConfigMap.

Uses only the standard library so deploy_gcp.sh can run this before migration.
"""
import re
import sys

KEYS = ["DB_POOL_MAX","DB_POOL_TIMEOUT","FINOPS_ENFORCE","MAX_ACTIVE_REQUESTS","MODEL_MAX_CONCURRENT","PROVIDER_RPM","PROVIDER_TPM","PROVIDER_CONCURRENCY","PROVIDER_CIRCUIT_FAILURES","PROVIDER_CIRCUIT_COOLDOWN_SECONDS","TENANT_PAID_RPM"]

def check(rendered):
    for key in KEYS:
        matches = re.findall(r"^  " + key + r':\s*"([0-9]+)"\s*$', rendered, re.MULTILINE)
        if len(matches) != 1 or int(matches[0]) < 1:
            raise ValueError(f"{key} must be one positive quoted decimal integer")
    return True

if __name__ == "__main__":
    try:
        check(sys.stdin.read())
    except ValueError as exc:
        raise SystemExit(str(exc))
    print("Scale ConfigMap integer preflight passed.")
