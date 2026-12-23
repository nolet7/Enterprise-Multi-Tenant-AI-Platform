"""Opt-in disposable local Docker lab: two API processes, load smoke and logical DR.

No cloud credentials, production URLs, host ports or persistent external volumes.
The generated Compose project is always different from the working platform.
"""
import argparse
import datetime as dt
import json
import math
import re
import secrets
import subprocess
import tempfile
import time
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
TABLES=("tenants","documents","document_chunks","workflow_runs","workflow_checkpoints",
        "action_outbox","cost_events","provider_call_details","cost_periods","ingestion_jobs","audit",
        "studio_agents","studio_versions","studio_knowledge_revisions","studio_evaluations",
        "studio_deployments","studio_releases","studio_runs","studio_release_pins","studio_eval_jobs",
        "provider_circuits")

def config(project,owner,runtime,bootstrap):
    image=project+":lab"
    db_env={"POSTGRES_USER":"platform_owner","POSTGRES_DB":"platform","POSTGRES_PASSWORD":owner}
    app_env={"DATABASE_URL":"postgresql://lsk_app:"+runtime+"@postgres:5432/platform",
             "BOOTSTRAP_TOKEN":bootstrap,"FINOPS_ENFORCE":"1","APP_ACCESS_MODE":"explicit",
             "LANGSMITH_TRACING":"false","PLATFORM_LANGSMITH_METADATA":"0","TENANT_REQUESTS_PER_MINUTE":"100000",
             "DB_POOL_MAX":"8","MAX_ACTIVE_REQUESTS":"64","MODEL_NAME":"local-evidence"}
    return {"services":{
        "postgres":{"image":"pgvector/pgvector:pg16","environment":db_env,"networks":["lab"],
            "volumes":["pg:/var/lib/postgresql/data"],"healthcheck":{"test":["CMD-SHELL","pg_isready -U platform_owner -d platform"],"interval":"3s","timeout":"3s","retries":30}},
        "migrate":{"image":image,"command":["python","scripts/migrate.py"],"networks":["lab"],
            "environment":{"MIGRATION_DATABASE_URL":"postgresql://platform_owner:"+owner+"@postgres:5432/platform",
                           "DATABASE_APP_ROLE":"lsk_app","DATABASE_APP_PASSWORD":runtime}},
        "api":{"image":image,"build":{"context":str(ROOT)},"networks":["lab"],"environment":app_env,
            "command":["sh","-c","uvicorn platform_app.main:app --host 127.0.0.1 --port 8765 & uvicorn platform_app.main:app --host 127.0.0.1 --port 8766 & wait"],
            "cap_drop":["ALL"],"security_opt":["no-new-privileges:true"],
            "healthcheck":{"test":["CMD","python","-c","import urllib.request; [urllib.request.urlopen('http://127.0.0.1:'+str(p)+'/readyz',timeout=3).close() for p in (8765,8766)]"],
                           "interval":"3s","timeout":"8s","retries":30}}},
        "networks":{"lab":{"internal":True}},"volumes":{"pg":{}}}

def docker(*args, capture=False):
    result=subprocess.run(["docker",*args],check=True,stdout=subprocess.PIPE if capture else None,
                          text=True,encoding="utf-8",errors="replace")
    return result.stdout if capture else None

def ensure_unused(project):
    if not re.fullmatch(r"lskdrill[a-f0-9]{12}",project):
        raise ValueError("Invalid disposable project")
    label="label=com.docker.compose.project="+project
    for args in [("ps","-a","-q"),("volume","ls","-q"),("network","ls","-q")]:
        if docker(*args,"--filter",label,capture=True).strip():
            raise ValueError("Disposable project unexpectedly already exists")

def compare_counts(before,after):
    return set(before)==set(TABLES) and before==after and before.get("tenants",0)>0 and before.get("documents",0)>0

def run(duration,requests,concurrency,tenants,min_rps,max_p95,max_p99):
    project="lskdrill"+secrets.token_hex(6)
    ensure_unused(project)
    output=Path.home()/".lsk-ai"/"resilience-local.json"
    report={"observed_at":dt.datetime.now(dt.timezone.utc).isoformat(),"compose_project":project,
            "scope":"disposable local Docker network; synthetic data and local-evidence; not GKE capacity or managed Cloud SQL DR",
            "load_pass":False,"logical_restore_pass":False,"cleanup_pass":False}
    with tempfile.TemporaryDirectory(prefix=project+"-") as tmp:
        compose=Path(tmp)/"compose.json"
        # Random credentials exist only in the transient config and disposable Docker metadata.
        compose.write_text(json.dumps(config(project,*[secrets.token_hex(24) for _ in range(3)])),encoding="utf-8")
        def dc(*args,capture=False):
            return docker("compose","--project-name",project,"--project-directory",tmp,"-f",str(compose),*args,capture=capture)
        try:
            dc("build","api")
            dc("up","-d","--wait","--wait-timeout","120","postgres")
            dc("run","--rm","--no-deps","migrate")
            dc("up","-d","--wait","--wait-timeout","180","api")
            args=["exec","-T","api","python","scripts/load_smoke.py","--url","http://127.0.0.1:8765",
                  "--secondary-url","http://127.0.0.1:8766","--duration",str(duration),
                  "--min-duration",str(duration),"--requests",str(requests),"--concurrency",str(concurrency),
                  "--tenants",str(tenants),"--min-rps",str(min_rps),"--max-p95-ms",str(max_p95),"--max-p99-ms",str(max_p99)]
            try:
                raw=dc(*args,capture=True)
            except subprocess.CalledProcessError as exc:
                raw=exc.stdout or ""
                try: report["load"]=json.loads(raw)
                except ValueError: pass
                raise RuntimeError("Isolated load test failed; see saved evidence") from None
            report["load"]=json.loads(raw)
            report["load_pass"]=True
            dc("stop","api")
            def sql(db,query):
                return dc("exec","-T","postgres","sh","-c",
                    'export PGPASSWORD="$POSTGRES_PASSWORD"; exec psql -X -qAt -v ON_ERROR_STOP=1 -U platform_owner -d "$1" -c "$2"',
                    "sh",db,query,capture=True).strip()
            count_sql="SELECT json_build_object("+",".join("'"+t+"',(SELECT count(*) FROM public."+t+")" for t in TABLES)+")"
            before=json.loads(sql("platform",count_sql))
            if before.get("tenants",0)==0 or before.get("documents",0)==0:
                raise RuntimeError("Synthetic fixtures missing")
            start=time.monotonic()
            dc("exec","-T","postgres","sh","-c",
               'export PGPASSWORD="$POSTGRES_PASSWORD"; pg_dump -U platform_owner -Fc -f /tmp/lsk-restore.dump platform && createdb -U platform_owner lsk_dr_recovered && pg_restore -U platform_owner --exit-on-error -d lsk_dr_recovered /tmp/lsk-restore.dump')
            elapsed=round(time.monotonic()-start,3)
            after=json.loads(sql("lsk_dr_recovered",count_sql))
            rls=sql("lsk_dr_recovered","SELECT relrowsecurity AND relforcerowsecurity FROM pg_class WHERE oid='public.workflow_checkpoints'::regclass;")=="t"
            tenant=sql("lsk_dr_recovered","SELECT id FROM public.tenants ORDER BY id LIMIT 1;")
            if not re.fullmatch(r"[a-f0-9]{32}",tenant):
                raise RuntimeError("Invalid restored synthetic tenant identifier")
            values=sql("lsk_dr_recovered","BEGIN; SET LOCAL ROLE lsk_app; SELECT count(*) FROM public.tenants; SELECT set_config('app.tenant','"+tenant+"',true); SELECT count(*) FROM public.tenants; ROLLBACK;").splitlines()
            isolation=values==["0",tenant,"1"]
            report["logical_restore"]={"source_counts":before,"recovered_counts":after,
                "logical_restore_seconds":elapsed,"table_counts_match":compare_counts(before,after),
                "forced_rls":rls,"scoped_read_matches":isolation,"rpo_scope":"quiesced logical snapshot only"}
            report["logical_restore_pass"]=compare_counts(before,after) and rls and isolation
            if not report["logical_restore_pass"]:
                raise RuntimeError("Logical restore acceptance failed")
        finally:
            # Only this randomly named lab is removed, never existing Compose or cloud resources.
            try:
                dc("down","--volumes","--remove-orphans","--timeout","15")
                if docker("image","ls","-q","--filter","reference="+project+":lab",capture=True).strip():
                    docker("image","rm",project+":lab")
                report["cleanup_pass"]=True
            finally:
                output.parent.mkdir(exist_ok=True)
                output.write_text(json.dumps(report,indent=2),encoding="utf-8")
                print(json.dumps(report,indent=2))
                print("Evidence:",output)

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("phase",choices=["plan","run"])
    p.add_argument("--apply",action="store_true")
    p.add_argument("--duration",type=int,default=30)
    p.add_argument("--requests",type=int,default=100000)
    p.add_argument("--concurrency",type=int,default=8)
    p.add_argument("--tenants",type=int,default=20)
    p.add_argument("--min-rps",type=float,default=5)
    p.add_argument("--max-p95-ms",type=float,default=1000)
    p.add_argument("--max-p99-ms",type=float,default=2000)
    a=p.parse_args()
    if not 10<=a.duration<=300 or not 1<=a.requests<=100000 or not 1<=a.concurrency<=32 or not 2<=a.tenants<=100:
        p.error("Invalid bounded local lab limits")
    if not all(math.isfinite(v) and v>0 for v in (a.min_rps,a.max_p95_ms,a.max_p99_ms)):
        p.error("Thresholds must be finite and positive")
    if a.phase=="plan":
        print(json.dumps({"duration_seconds":a.duration,"request_cap":a.requests,"concurrency":a.concurrency,
                          "tenants":a.tenants,"min_rps":a.min_rps,"max_p95_ms":a.max_p95_ms,"max_p99_ms":a.max_p99_ms,
                          "two_api_processes":True,"external_network":False,"host_ports":False,
                          "cleanup":"only new randomly named Compose project and its DB volume"},indent=2))
        return
    if not a.apply:
        p.error("Explicit --apply required")
    run(a.duration,a.requests,a.concurrency,a.tenants,a.min_rps,a.max_p95_ms,a.max_p99_ms)

if __name__=="__main__":
    main()
