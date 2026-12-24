"""Run a bounded sustained synthetic load test against a separately approved GKE sandbox.
Creates synthetic fixtures that remain in the disposable sandbox. Never targets lsk-ai.
"""
import argparse
import json
import os
import queue
import re
import shutil
import subprocess
import sys
import threading
from pathlib import Path
from datetime import datetime, timezone

from scripts.activate_gcp_features import command
from scripts.enterprise_lab_acceptance import PRIVATE, save

LIVE_PROJECT="ai-platform-lab-509800"


def validate(project,cluster,namespace):
    if project==LIVE_PROJECT or not re.fullmatch(r"[a-z][a-z0-9-]{4,28}[a-z0-9]",project): raise ValueError("Use a separate approved sandbox project")
    if not cluster.startswith("lsk-drill-") or not namespace.startswith("lsk-drill-"): raise ValueError("Use dedicated lsk-drill-* cluster and namespace")


def main():
    p=argparse.ArgumentParser(description=__doc__); p.add_argument("--project",required=True); p.add_argument("--cluster",required=True)
    p.add_argument("--region",required=True); p.add_argument("--namespace",required=True); p.add_argument("--bootstrap-secret",required=True)
    p.add_argument("--duration",type=int,default=1800); p.add_argument("--min-rps",type=float,required=True); p.add_argument("--max-p95-ms",type=float,required=True); p.add_argument("--max-p99-ms",type=float,required=True)
    p.add_argument("--noisy-share",type=float,default=0);p.add_argument("--concurrency",type=int,default=8); p.add_argument("--confirm-disposable-and-costs",action="store_true")
    a=p.parse_args(); validate(a.project,a.cluster,a.namespace)
    if not a.confirm_disposable_and_costs or not 1800<=a.duration<=3600 or not 1<=a.concurrency<=32 or not 0<=a.noisy_share<1: p.error("Approve disposable cloud costs and a 30–60 minute test")
    ctx=f"gke_{a.project}_{a.region}_{a.cluster}"
    if command("kubectl","config","current-context").strip()!=ctx: raise ValueError("Select sandbox context")
    cluster=json.loads(command("gcloud","container","clusters","describe",a.cluster,"--project",a.project,"--region",a.region,"--format=json"))
    if cluster.get("resourceLabels",{}).get("lsk-purpose")!="disposable-capacity": raise ValueError("Missing explicit disposable-capacity cluster label")
    ns=json.loads(command("kubectl","--context",ctx,"get","namespace",a.namespace,"-o","json"))
    if ns["metadata"].get("labels",{}).get("lsk-purpose")!="disposable-capacity": raise ValueError("Missing disposable namespace label")
    dep=json.loads(command("kubectl","--context",ctx,"-n",a.namespace,"get","deployment","lsk-platform","-o","json"))
    pod=dep["spec"]["template"]["spec"]
    proxies=[c for c in pod.get("initContainers",[]) if c["name"]=="cloud-sql-proxy"]
    if len(proxies)!=1 or not any(x.startswith(a.project+":"+a.region+":lsk-drill-") for x in proxies[0].get("args",[])):
        raise ValueError("Sandbox API must use its own disposable Cloud SQL proxy")
    exe=shutil.which("kubectl")
    proc=subprocess.Popen([exe,"--context",ctx,"-n",a.namespace,"port-forward","--address=127.0.0.1","svc/lsk-platform",":8000"],stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True)
    lines=queue.Queue()
    def receive():
        for line in proc.stdout: lines.put(line)
    threading.Thread(target=receive,daemon=True).start()
    try:
        port=None
        for _ in range(10):
            line=lines.get(timeout=10); m=re.search(r"Forwarding from 127\.0\.0\.1:(\d+) -> 8000",line)
            if m: port=m.group(1); break
        if not port: raise ValueError("Private sandbox port-forward failed")
        env=os.environ.copy();env["BOOTSTRAP_TOKEN"]=command("gcloud","secrets","versions","access","latest","--secret",a.bootstrap_secret,"--project",a.project).strip()
        if not env["BOOTSTRAP_TOKEN"]:raise ValueError("Sandbox bootstrap credential missing")
        result=subprocess.run([sys.executable,"-m","scripts.load_smoke","--url","http://127.0.0.1:"+port,"--confirm-sustained","--duration",str(a.duration),"--min-duration",str(a.duration-1),"--min-rps",str(a.min_rps),"--max-p95-ms",str(a.max_p95_ms),"--max-p99-ms",str(a.max_p99_ms),"--concurrency",str(a.concurrency),"--requests","1000000","--noisy-share",str(a.noisy_share)],env=env,capture_output=True,text=True)
        report=json.loads(result.stdout)
        save(PRIVATE/"cloud-capacity.json",{"project":a.project,"cluster":a.cluster,"namespace":a.namespace,"observed_at":datetime.now(timezone.utc).isoformat(),"load_pass":result.returncode==0,"report":report,"scope":"Synthetic sandbox; independent capacity and telemetry review required; fixtures remain in sandbox"})
        if result.returncode: raise SystemExit(1)
    finally:
        proc.terminate()
        try: proc.wait(timeout=10)
        except subprocess.TimeoutExpired: proc.kill(); proc.wait()

if __name__=="__main__":main()

