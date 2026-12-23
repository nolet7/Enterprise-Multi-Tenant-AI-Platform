"""Scheduled, read-only billing extraction + atomic report publication.
External invoices must be finance-approved normalized CSVs, not AI estimates.
"""
import argparse
import csv
import hashlib
import io
import json
import os
import re
from datetime import datetime, timezone
from scripts.cloud_cost_report import report

def billing_sql(table):
    if not re.fullmatch(r"[A-Za-z0-9_-]+\.[A-Za-z0-9_]+\.[A-Za-z0-9_]+",table):
        raise ValueError("Invalid BigQuery table ID")
    return f"""SELECT service.description AS service, currency,
      SUM(CAST(cost AS NUMERIC) + IFNULL((SELECT SUM(CAST(c.amount AS NUMERIC)) FROM UNNEST(credits) c),0)) AS net_cost_usd
      FROM `{table}` WHERE invoice.month=@invoice_month AND project.id=@project
      GROUP BY service,currency ORDER BY service,currency"""

def cloud_category(service):
    mapping={"Kubernetes Engine":"infrastructure","Compute Engine":"infrastructure","Cloud SQL":"infrastructure","Cloud Storage":"infrastructure","Cloud Logging":"observability","Cloud Monitoring":"observability","Vertex AI":"model","BigQuery":"infrastructure"}
    return mapping.get(service,"other")

def gcp_rows(rows,month):
    for row in rows:
        service=row["service"]
        # Explicitly leave cloud ownership unallocated rather than guessing.
        line_id=hashlib.sha256(f'{month}:{service}:{row["currency"]}'.encode()).hexdigest()
        yield dict(provider="gcp",line_id=line_id,month=month,service=service,category=cloud_category(service),currency=row["currency"],net_cost_usd=str(row["net_cost_usd"]),tenant="",app="")

def invoice_rows(files,month):
    for name,content in files:
        if not name.endswith(".csv"): continue
        for row in csv.DictReader(io.StringIO(content)):
            if row["month"]!=month or row["provider"].strip().lower() in {"gcp","google","google cloud","google_cloud","vertex","vertex ai"}:
                raise ValueError("Invoice month mismatch or overlapping GCP cost")
            yield row

def combine(billing, invoices,month):
    result=report([*gcp_rows(billing,month),*invoice_rows(invoices,month)],month)
    result["cloud_scope"]="One explicitly configured GCP project; invoice month"
    result["source"]="Cloud billing export plus approved non-GCP invoice files; estimates excluded"
    return result

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--month",default=datetime.now(timezone.utc).strftime("%Y-%m"))
    args=parser.parse_args()
    month=args.month
    if not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])",month): raise ValueError("Invalid month")
    from google.cloud import bigquery,storage
    bq=bigquery.Client(project=os.environ["BILLING_QUERY_PROJECT"])
    config=bigquery.QueryJobConfig(query_parameters=[
        bigquery.ScalarQueryParameter("invoice_month","STRING",month.replace("-","")),
        bigquery.ScalarQueryParameter("project","STRING",os.environ["BILLING_PLATFORM_PROJECT"])],
        maximum_bytes_billed=int(os.getenv("BILLING_MAX_BYTES","10000000000")))
    rows=list(bq.query(billing_sql(os.environ["BILLING_EXPORT_TABLE"]),job_config=config).result(timeout=180))
    if not rows:
        raise ValueError("No GCP billing export rows for the configured project and invoice month; retry after export arrives")
    gcs=storage.Client()
    files=[]
    for blob in gcs.list_blobs(os.environ["BILLING_INVOICE_BUCKET"],prefix=f"approved/{month}/"):
        if blob.name.endswith(".csv"):
            if len(files)>=100 or (blob.size or 0)>5_000_000: raise ValueError("Invoice batch exceeds limits")
            files.append((blob.name,blob.download_as_text(if_generation_match=blob.generation,timeout=30)))
    result=combine(rows,files,month)
    result["generated_at"]=datetime.now(timezone.utc).isoformat()
    result["invoice_files"]=len(files)
    result["gcp_service_currency_rows"]=len(rows)
    result["invoice_completeness_verified"]=False
    if os.getenv("BILLING_VALIDATION_RUN_ID"):
        result["validation_run_id"]=os.environ["BILLING_VALIDATION_RUN_ID"]
    target=gcs.bucket(os.environ["BILLING_REPORT_BUCKET"]).blob(f"reports/{month}.json")
    target.upload_from_string(json.dumps(result,indent=2),content_type="application/json",timeout=60)
    print("Billing report published for",month)
if __name__=="__main__": main()
