"""Collect Cloud Monitoring metrics for the exact sustained sandbox test interval."""
import argparse
import json
from datetime import datetime, timezone, timedelta
from urllib.request import Request, urlopen
from urllib.parse import urlencode
from scripts.activate_gcp_features import command
from scripts.enterprise_lab_acceptance import PRIVATE, save
from scripts.sandbox_governance import sandbox_identity
from scripts.provision_resilience_sandbox import SOURCE

METRICS={
    "sql_cpu":("cloudsql.googleapis.com/database/cpu/utilization","cloudsql_database","database_id"),
    "sql_memory":("cloudsql.googleapis.com/database/memory/utilization","cloudsql_database","database_id"),
    "container_cpu":("kubernetes.io/container/cpu/core_usage_time","k8s_container","cluster_name"),
    "container_memory":("kubernetes.io/container/memory/used_bytes","k8s_container","cluster_name"),
}

def collect(project,sha):
    ctx,_,digest=sandbox_identity(project,sha)
    folder=PRIVATE/"resilience-sandbox"/project
    receipt=json.loads((folder/"capacity.json").read_text())
    if receipt.get("project")!=project or receipt.get("release_sha")!=sha or receipt.get("digest")!=digest:raise ValueError("Exact capacity receipt required")
    end=datetime.fromisoformat(receipt["observed_at"])
    start=end-timedelta(seconds=receipt["report"]["seconds"])
    result={"project":project,"release_sha":sha,"digest":digest,"interval_start":start.isoformat(),"interval_end":end.isoformat(),"metrics":{},"scope":"Cloud Monitoring samples and end-of-test Kubernetes snapshot; independent telemetry review required"}
    token=command("gcloud","auth","print-access-token").strip()
    for name,(metric,resource,label) in METRICS.items():
        value=project+":"+SOURCE if resource=="cloudsql_database" else SOURCE
        args={"filter":f'metric.type = "{metric}" AND resource.type = "{resource}" AND resource.labels.{label} = "{value}"',
              "interval.startTime":start.isoformat().replace("+00:00","Z"),"interval.endTime":end.isoformat().replace("+00:00","Z"),"view":"FULL","pageSize":"10000"}
        try:
            with urlopen(Request(f"https://monitoring.googleapis.com/v3/projects/{project}/timeSeries?"+urlencode(args),headers={"Authorization":"Bearer "+token}),timeout=30) as r:
                data=json.load(r)
            count=sum(len(t.get("points",[])) for t in data.get("timeSeries",[]))
            result["metrics"][name]={"points":count,"truncated":bool(data.get("nextPageToken")),"series":data.get("timeSeries",[])}
        except Exception as exc:result["metrics"][name]={"error_type":type(exc).__name__}
    for name,args in (("hpa",("get","hpa","-o","json")),("pods",("top","pods","--containers"))):
        try:result[name]=command("kubectl","--context",ctx,"-n",SOURCE,*args)
        except Exception as exc:result[name]={"error_type":type(exc).__name__}
    result["samples_available"]=all(r.get("points",0)>0 and not r.get("truncated") for r in result["metrics"].values())
    result["observed_at"]=datetime.now(timezone.utc).isoformat()
    save(folder/"capacity-telemetry.json",result)
    if not result["samples_available"]:raise ValueError("Metrics incomplete; retry after Cloud Monitoring ingestion delay")

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("--project",required=True);p.add_argument("--release-sha",required=True)
    a=p.parse_args();collect(a.project,a.release_sha)

if __name__=="__main__":main()
