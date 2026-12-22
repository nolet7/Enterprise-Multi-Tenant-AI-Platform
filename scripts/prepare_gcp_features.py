"""Generate non-secret Terraform variables from completed department records."""
import argparse
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEPARTMENTS = tuple(json.loads((ROOT/"config/departments/lab-budgets.json").read_text())["departments"])

def tenants(directory, selected):
    mapping = {}
    for slug in selected:
        r = json.loads((directory/f"{slug}.json").read_text())
        if r.get("slug") != slug or r.get("status") != "created" or not re.fullmatch("[a-f0-9]{32}", r.get("tenant_id","")):
            raise ValueError(f"Invalid onboarding record: {slug}")
        mapping[slug] = r["tenant_id"]
    if len(set(mapping.values())) != len(mapping):
        raise ValueError("Duplicate tenant identity")
    return mapping

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--department", action="append", choices=DEPARTMENTS)
    p.add_argument("--credentials",type=Path,default=Path.home()/".lsk-ai/department_credentials")
    p.add_argument("--billing-config",type=Path)
    p.add_argument("--output",type=Path,default=Path.home()/".lsk-ai/gcp-features.tfvars.json")
    p.add_argument("--write",action="store_true")
    a=p.parse_args()
    out=a.output.expanduser().resolve()
    if out.is_relative_to(ROOT): p.error("Generated variables must remain outside Git")
    directory=a.credentials.expanduser().resolve()
    if directory.is_relative_to(ROOT): p.error("Credentials must remain outside Git")
    # Preserve previous approved configuration; do not accidentally remove workers or billing IAM.
    data=json.loads(out.read_text()) if out.exists() else {}
    current=data.get("ingestion_tenants",{})
    selected=tenants(directory,a.department or DEPARTMENTS)
    if any(k in current and current[k]!=v for k,v in selected.items()):
        p.error("Existing tenant mapping differs; review replacement manually")
    data["ingestion_tenants"]={**current,**selected}
    if a.billing_config:
        data["billing_reporting"]=json.loads(a.billing_config.read_text())
    print("Selected worker departments:", ", ".join(sorted(data["ingestion_tenants"])))
    print("Billing reporting:", "configured" if data.get("billing_reporting") else "not configured")
    if not a.write:
        print("Dry run. Add --write to generate the variables.")
        return
    out.parent.mkdir(parents=True,exist_ok=True)
    temporary=out.with_suffix(".tmp")
    temporary.write_text(json.dumps(data,indent=2)+"\n")
    temporary.replace(out)
    print("Generated:",out)

if __name__=="__main__": main()
