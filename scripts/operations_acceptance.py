"""Independent operator milestone probes for the private GKE lab.

No tenant policies, budgets, SSO settings, cloud resources or release approvals
are changed. Only the explicitly applied trace phase invokes one synthetic case.
"""
import argparse
import inspect
import json
import math
import re
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request
from uuid import UUID

from scripts.activate_gcp_features import command
from scripts.complete_gcp_release import state, context_check, current_sha
from scripts.enterprise_lab_acceptance import PRIVATE, save, json_kube, kube
from scripts.prepare_gcp_features import DEPARTMENTS, ROOT, tenants
from scripts.configure_department_budgets import HTTP, local_url
from scripts.onboard_departments import api

def utcnow():
    return datetime.now(timezone.utc)

def quota_snapshot(payload, day):
    row = next((r for r in payload["days"] if r["day"] == day), {})
    quota = payload["quota"]
    reserved = row.get("reserved", 0)
    if type(quota) is not int or quota < 1 or type(reserved) is not int or reserved < 0:
        raise ValueError("Invalid quota response")
    return {"quota": quota, "reserved": reserved, "remaining": max(0, quota-reserved),
            "requests": row.get("requests", 0), "utc_day": day}

def quota_inventory(base, folder):
    tenants(folder, DEPARTMENTS)
    day = utcnow().date().isoformat()
    result = {}
    for slug in DEPARTMENTS:
        record = json.loads((folder/(slug+".json")).read_text())
        payload = api(base, "GET", "/v1/usage", record["admin"]["token"])
        result[slug] = quota_snapshot(payload, day)
    return result

def metric_scope(s):
    fields = {"project_id":s["project_id"],"location":s["region"],
              "cluster":s["cluster_name"],"namespace":s["namespace"]}
    if any(not re.fullmatch(r"[A-Za-z0-9_-]+", value) for value in fields.values()):
        raise ValueError("Unexpected GKE metric label")
    return "{" + ",".join(k+'="'+v+'"' for k,v in fields.items()) + "}"

def prom_query(project, token, expression):
    url = ("https://monitoring.googleapis.com/v1/projects/"+project
           +"/location/global/prometheus/api/v1/query?"+urlencode({"query":expression,"timeout":"20s"}))
    with HTTP.open(Request(url,headers={"Authorization":"Bearer "+token}),timeout=30) as response:
        data = json.load(response)
    if data.get("status") != "success" or data["data"].get("resultType") != "vector":
        raise ValueError("Unexpected Google Monitoring response")
    return data["data"]["result"]

def sample_instances(rows, max_age=120):
    """A fresh observed scrape, not a dashboard or alert-delivery guarantee."""
    result = {}
    for row in rows:
        name = row["metric"].get("instance")
        age = float(row["value"][1])
        if not name or not math.isfinite(age) or age < -5:
            raise ValueError("Invalid Prometheus sample")
        if age <= max_age:
            result[name] = round(age, 2)
    return result

def monitor(s, context):
    podmonitor = json_kube(s,context,"get","podmonitoring","lsk-platform","--ignore-not-found")
    rules = json_kube(s,context,"get","rules","lsk-platform-alerts","--ignore-not-found")
    if not podmonitor or not rules:
        raise ValueError("Managed Prometheus resources are missing")
    deployment = json_kube(s,context,"get","deployment","lsk-platform")
    expected = deployment["spec"]["replicas"]
    token = command("gcloud","auth","print-access-token").strip()
    scope = metric_scope(s)
    rows = prom_query(s["project_id"],token,"time() - max by(instance) (timestamp(platform_http_requests_total"+scope+"))")
    api_instances = sample_instances(rows)
    healthy = prom_query(s["project_id"],token,"max by(instance) (up"+scope+")")
    healthy_instances = {r["metric"].get("instance") for r in healthy if float(r["value"][1]) == 1}
    fresh_healthy = sorted(set(api_instances)&healthy_instances)
    return {"expected_api_replicas":expected,"fresh_healthy_api_instances":len(fresh_healthy),
            "max_sample_age_seconds":120,"podmonitoring_present":True,"rules_present":True,
            "metric_collection_pass":expected>=2 and len(fresh_healthy)>=expected,
            "alert_notification_delivery_verified":False,"grafana_dashboard_verified":False}

def backups(s):
    instance=command("terraform","-chdir=infra/gcp","output","-raw","sql_instance").strip()
    rows=json.loads(command("gcloud","sql","backups","list","--instance",instance,
                             "--project",s["project_id"],"--format=json"))
    success=[r for r in rows if r.get("status")=="SUCCESSFUL" and r.get("endTime")]
    latest=max((r["endTime"] for r in success),default=None)
    age=None
    if latest:
        parsed=datetime.fromisoformat(latest.replace("Z","+00:00"))
        age=round((utcnow()-parsed).total_seconds()/3600,2)
    return {"successful_backups":len(success),"latest_completed_at":latest,
            "latest_age_hours":age,"recent_backup_observed":age is not None and 0<=age<=48,
            "restore_verified":False,"pitr_verified":False,"failover_verified":False}

def provenance(s,context,release_sha):
    if not re.fullmatch(r"[a-f0-9]{40}",release_sha):
        raise ValueError("Supply a full release Git SHA")
    repo=command("terraform","-chdir=infra/gcp","output","-raw","image_repository").strip()
    from subprocess import CalledProcessError
    from scripts.verify_signed_release import pins
    items=json_kube(s,context,"get","deployments")["items"]
    candidates=[]
    for tag in (release_sha,"ci-"+release_sha):
        try:
            digest=command("gcloud","artifacts","docker","images","describe",repo+":"+tag,
                           "--project",s["project_id"],"--format=value(image_summary.digest)").strip()
        except CalledProcessError:
            continue
        if not re.fullmatch(r"sha256:[a-f0-9]{64}",digest):continue
        deployed=pins(items,repo+"@"+digest)
        candidates.append((tag,digest,deployed))
        if all(deployed.values()):break
    if not candidates:raise ValueError("Artifact Registry release or CI candidate digest missing")
    tag,digest,deployed=candidates[-1]
    return {"release_sha":release_sha,"registry_digest":digest,"registry_tag":tag,
            "deployment_pin_matches":deployed,"registry_tag_and_spec_match":all(deployed.values()),
            "signed_attestation_verified":False,"commit_specific_ci_verified":False}


def billing_discover(dataset, query_project):
    if not re.fullmatch(r"[a-z][a-z0-9-]{4,28}[a-z0-9]\.[A-Za-z0-9_]+",dataset):
        raise ValueError("Supply billing dataset as project.dataset")
    project,name=dataset.split(".")
    raw=command("bq","--format=json","ls",project+":"+name).strip()
    rows=json.loads(raw) if raw else []
    detailed=[]
    for row in rows:
        ref=row.get("tableReference",{})
        table=ref.get("tableId","")
        if ref.get("projectId")==project and ref.get("datasetId")==name and re.fullmatch(r"gcp_billing_export_resource_v1_[A-Za-z0-9_]+",table):
            detailed.append(dataset+"."+table)
    return {"dataset":dataset,"query_project":query_project,"detailed_export_tables":detailed,
            "unique_table_available":len(detailed)==1,"actual_billing_rows_verified":False}

def metadata_shape(inputs, outputs):
    return (isinstance(inputs,dict) and set(inputs)=={"source_count"}
            and type(inputs["source_count"]) is int and inputs["source_count"]>=0
            and isinstance(outputs,dict) and set(outputs)=={"success","input_tokens","output_tokens"}
            and outputs["success"] is True
            and all(type(outputs[k]) is int and outputs[k]>=0 for k in ("input_tokens","output_tokens")))

def paid_probe_budget(summary, day):
    """Require currently configured finite tenant limits; server enforces exact reservation."""
    today, totals = summary["today"], summary["totals"]
    if today.get("period")!=day or summary.get("month")!=day[:7]:
        raise ValueError("FinOps summary must match current UTC day/month")
    def remaining(row, key):
        limit=row.get(key)
        values=[row.get(k) for k in ("estimated","held","reconciled")]
        if type(limit) is not int or limit<=0 or any(type(v) is not int or v<0 for v in values):
            raise ValueError("Paid trace requires configured tenant monetary budgets")
        headroom=limit-sum(values)
        if headroom<=0:
            raise ValueError("Paid trace blocked: monetary budget exhausted")
        return headroom
    return {"daily_remaining_micros":remaining(today,"daily_budget_micros"),
            "monthly_remaining_micros":remaining(totals,"monthly_budget_micros")}

def trace(s,context,base,folder,department,allow_paid_inference=False):
    from scripts.automate_department_delivery import make_clients
    from scripts.release_department_agents import active
    from scripts.advance_risk_release import verify_result
    client=make_clients(folder,[department],base)[department]
    if not client.find():
        raise ValueError("Department agent missing")
    details=client.details()
    prod=active(details,"production")
    if not prod or prod["knowledge_revision"]!=details["knowledge_revision"]:
        raise ValueError("Production is not current")
    version=prod["version"]
    spec=client.version(version)["spec"]
    model=spec["model"]
    paid=model!="local-evidence"
    if paid and not allow_paid_inference:
        raise ValueError("Paid release: explicitly add --allow-paid-inference to authorize one budget-controlled trace probe")
    if paid and model!="openrouter-gemini-flash-lite":
        raise ValueError("Paid probe route is not the supported lab OpenRouter route")
    case=next((c for c in spec["tests"] if c["expect_sources"]),None)
    if not case:
        raise ValueError("No positive synthetic case")
    # Read-only quota check before invoking exactly one case; no automatic retries.
    usage=quota_snapshot(client.call("GET","/v1/usage",role="admin"),utcnow().date().isoformat())
    if usage["remaining"]<10000:
        raise ValueError("Insufficient conservative quota headroom; wait for UTC reset or select authorized department")
    budget=None
    if paid:
        budget=paid_probe_budget(client.call("GET","/v1/finops/summary",role="admin"),utcnow().date().isoformat())
        print("One approved paid inference may incur provider charges; tenant and configured app limits remain enforced.")
    result=client.call("POST",client.path+"/run",{"environment":"production","question":case["question"]},role="viewer")
    verify_result(result,version,case)
    ref=result["result"].get("metadata_trace")
    if not ref or ref.get("state")!="queued":
        raise ValueError("No queued trace handle: deploy updated image and check tenant tracing permission")
    trace_id=str(UUID(ref["id"]))
    started=datetime.fromisoformat(ref["started_at"])
    if started.tzinfo is None or abs((utcnow()-started).total_seconds())>120:
        raise ValueError("Unexpected trace start time")
    # Read the exact run using the existing in-pod API key; print only safe evidence.
    # Retry read visibility only; never rerun the user query.
    reader=inspect.getsource(metadata_shape)+"""
import json,os,sys,time
from datetime import datetime
from langsmith import Client
from langsmith.utils import LangSmithNotFoundError
run_id,started=sys.argv[1:3]
client=Client(auto_batch_tracing=False,timeout_ms=5000)
project=client.read_project(project_name=os.environ["LANGSMITH_PROJECT"])
for attempt in range(12):
    try:
        run=client.read_run(run_id,project_id=project.id,start_time=datetime.fromisoformat(started))
    except LangSmithNotFoundError:
        time.sleep(5)
        continue
    if str(run.id)!=run_id or run.name!="grounded-query" or run.run_type!="chain":
        raise SystemExit("Unexpected trace identity")
    if run.end_time is None:
        time.sleep(5)
        continue
    if not metadata_shape(run.inputs,run.outputs):
        raise SystemExit("Trace payload schema not metadata-only or successful")
    print(json.dumps({"trace_id":run_id,"metadata_only":True,"delivered":True}))
    break
else:
    raise SystemExit("Trace not visible within the bounded wait")
"""
    found=json.loads(kube(s,context,"exec","deployment/lsk-platform","-c","platform","--","python","-c",reader,trace_id,started.isoformat()))
    if found!={"trace_id":trace_id,"metadata_only":True,"delivered":True}:
        raise ValueError("Unexpected trace proof")
    return {"department":department,"agent_version":version,"model":model,"paid_inference_authorized":paid,
            "budget_headroom_before_probe":budget,"synthetic_runtime_passed":True,**found,
            "trace_scope":"exact run ID; verified fixed input/output schema; not a review of all SaaS metadata"}

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("phase",choices=("inventory","monitor","backups","provenance","billing-discover","trace"))
    p.add_argument("--project",required=True)
    p.add_argument("--url",default="http://127.0.0.1:8000")
    p.add_argument("--credentials",type=Path,default=PRIVATE/"department_credentials")
    p.add_argument("--output",type=Path)
    p.add_argument("--department",choices=DEPARTMENTS,default="risk")
    p.add_argument("--release-sha")
    p.add_argument("--dataset")
    p.add_argument("--apply",action="store_true",help="Authorize exactly one synthetic trace probe")
    p.add_argument("--allow-paid-inference",action="store_true",help="Explicitly authorize one paid OpenRouter trace, subject to existing limits")
    a=p.parse_args()
    if a.allow_paid_inference and (a.phase!="trace" or not a.apply): p.error("--allow-paid-inference requires trace --apply")
    if a.phase=="trace" and not a.apply: p.error("Explicit --apply required for the synthetic query")
    if a.phase=="provenance" and not a.release_sha: p.error("--release-sha required")
    if a.phase=="billing-discover":
        result=billing_discover(a.dataset or a.project+".billing_export",a.project)
        print(json.dumps(result,indent=2))
        if not result["unique_table_available"]:
            print("Pending: enable detailed usage export at the billing account, then wait for the actual table.")
            raise SystemExit(2)
        return
    s=state(a.project)
    context=context_check(s)
    base=local_url(a.url)
    folder=a.credentials.expanduser().resolve()
    if folder.is_relative_to(ROOT): p.error("Credentials must remain outside Git")
    tasks={"monitor":lambda:monitor(s,context),"backups":lambda:backups(s),
           "provenance":lambda:provenance(s,context,a.release_sha),
           "trace":lambda:trace(s,context,base,folder,a.department,a.allow_paid_inference)}
    if a.phase=="inventory":
        tasks={"quota_headroom":lambda:quota_inventory(base,folder),"monitor":tasks["monitor"],"backups":tasks["backups"]}
        if a.release_sha: tasks["provenance"]=lambda:provenance(s,context,a.release_sha)
    else:
        tasks={a.phase:tasks[a.phase]}
    report={"observed_at":utcnow().isoformat(),"project":s["project_id"],"context":context,
            "operator_git_sha":current_sha(),"observations":{},
            "scope":"Operator evidence only; does not certify production readiness."}
    failures=0
    for name,task in tasks.items():
        try:
            result=task()
            report["observations"][name]=result
            if any(result.get(k) is False for k in ("metric_collection_pass","recent_backup_observed","registry_tag_and_spec_match")):
                failures+=1
        except Exception as exc:
            failures+=1
            # Avoid including arbitrary cloud response content or secrets in an evidence file.
            print(name+": "+type(exc).__name__+": "+(str(exc) if type(exc) is ValueError else "operation failed; inspect the targeted command"))
            report["observations"][name]={"status":"failed_or_unavailable","error_type":type(exc).__name__}
    print(json.dumps(report,indent=2))
    save(a.output or PRIVATE/("operations-"+a.phase+".json"),report)
    if failures: raise SystemExit(1)

if __name__=="__main__":
    main()
