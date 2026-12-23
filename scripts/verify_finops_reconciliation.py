"""Compare a fresh validated cloud report against finance-approved USD totals.
Invoice totals must be scoped to the same project/month and independently supplied.
"""
import argparse
import hashlib
import json
import re
from decimal import Decimal
from datetime import datetime, timezone
from pathlib import Path
from scripts.enterprise_lab_acceptance import PRIVATE,private_path,save
from scripts.activate_gcp_features import command


def amount(value):
    if not isinstance(value,str):raise ValueError("Use exact decimal strings")
    n=Decimal(value)
    if not n.is_finite():raise ValueError("Nonfinite amount")
    return n


def compare(report,expected,tolerance):
    if report.get("month")!=expected.get("month") or report.get("currency")!="USD" or expected.get("currency")!="USD":raise ValueError("Report/invoice period or currency mismatch")
    actual={}
    for row in report["by_service"]:
        name=row["provider"]
        actual[name]=actual.get(name,Decimal(0))+amount(row["net_cost_usd"])
    if not actual or "gcp" not in actual or set(actual)!=set(expected["totals"]):raise ValueError("Exact provider coverage required")
    if sum(actual.values(),Decimal(0))!=amount(report["invoice_total"]):raise ValueError("Inconsistent report total")
    rows={}
    for provider,net in actual.items():
        invoice=expected["totals"][provider]
        if set(invoice)!={"usd","reference"} or not isinstance(invoice["reference"],str) or not invoice["reference"].strip():raise ValueError("Invoice reference required")
        expected_net=amount(invoice["usd"]);variance=net-expected_net
        rows[provider]={"report_usd":str(net),"invoice_usd":str(expected_net),"variance_usd":str(variance),"within_tolerance":abs(variance)<=tolerance}
    return rows


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("--project",required=True);p.add_argument("--release-sha",required=True);p.add_argument("--invoice-totals",type=Path,required=True);p.add_argument("--tolerance-usd",default="0.01");a=p.parse_args()
    if not re.fullmatch(r"[a-f0-9]{40}",a.release_sha):p.error("Exact release SHA required")
    tol=amount(a.tolerance_usd)
    if not 0<=tol<=Decimal("1.00"):p.error("Use finance-approved tolerance up to USD 1.00")
    receipt=json.loads((PRIVATE/"billing-validation.json").read_text());expected=json.loads(private_path(a.invoice_totals).read_text())
    if receipt.get("project")!=a.project or expected.get("project")!=a.project or receipt.get("month")!=expected.get("month") or receipt.get("gcp_export_present") is not True:raise ValueError("Validated export and approved invoice project/month required")
    raw=command("gcloud","storage","cat",receipt["report_uri"],"--project",a.project)
    report=json.loads(raw)
    if report.get("validation_run_id")!=receipt.get("job") or report.get("generated_at")!=receipt.get("generated_at"):raise ValueError("Report replaced after validation; rerun billing validation")
    rows=compare(report,expected,tol)
    result={"project":a.project,"release_sha":a.release_sha,"month":expected["month"],"observed_at":datetime.now(timezone.utc).isoformat(),"provider_variances":rows,"within_tolerance":all(x["within_tolerance"] for x in rows.values()),"report_sha256":hashlib.sha256(raw.encode()).hexdigest(),"invoice_completeness_verified":False,"scope":"Arithmetic comparison of supplied scoped invoice totals; finance reviewer must independently confirm invoice completeness and disposition"}
    save(PRIVATE/"finops-reconciliation.json",result)
    if not result["within_tolerance"]:raise SystemExit(1)

if __name__=="__main__":main()
