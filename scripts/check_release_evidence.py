"""Fail closed on missing documented acceptance evidence; not an evidence authenticator."""
import argparse
import json
from pathlib import Path

REQUIRED = (
    "regression_ci", "gcp_deployment", "live_identity", "provider_connector",
    "billing_reconciliation", "load_capacity", "disaster_recovery",
    "security_review", "monitoring_alerts", "rollback", "knowledge_governance",
)

def validate(record):
    errors = []
    if record.get("environment") != "production":
        errors.append("environment must be production")
    if not isinstance(record.get("release_sha"), str) or len(record["release_sha"]) != 40 or any(c not in "0123456789abcdef" for c in record["release_sha"]):
        errors.append("release_sha must be a full immutable Git SHA")
    checks = record.get("checks", {})
    if not isinstance(checks, dict):
        return errors + ["checks must be an object"]
    for name in REQUIRED:
        row = checks.get(name)
        if not isinstance(row, dict) or row.get("status") != "pass":
            errors.append(f"{name}: not passed")
        elif not all(isinstance(row.get(k), str) and row[k].strip() for k in ("evidence", "reviewer", "date")):
            errors.append(f"{name}: evidence, reviewer and date required")
    return errors

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("evidence", type=Path)
    parser.add_argument("--release-sha", required=True)
    args = parser.parse_args()
    record = json.loads(args.evidence.read_text())
    errors = validate(record)
    if record.get("release_sha") != args.release_sha:
        errors.append("evidence release SHA does not match target")
    if errors:
        print("\n".join(errors))
        raise SystemExit(1)
    print("Documented acceptance fields complete. Human verification of evidence is still mandatory.")

if __name__ == "__main__":
    main()
