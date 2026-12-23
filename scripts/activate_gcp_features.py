"""Opt-in GCP feature rollout preserving the current release, secrets and policies."""
import argparse
import base64
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
from urllib.request import Request

from scripts.prepare_gcp_features import ROOT, DEPARTMENTS, tenants
from scripts.configure_department_budgets import HTTP, local_url, api

def command(*args, body=None, env=None):
    exe=shutil.which(args[0])
    if not exe:
        raise RuntimeError(f"Missing {args[0]}")
    # Windows gcloud is a cmd shim; pass no credentials in arguments.
    result=subprocess.run([exe,*args[1:]],cwd=ROOT,input=body,text=True,
                          encoding="utf-8",stdout=subprocess.PIPE,check=True,env=env)
    return result.stdout

def entry(values, kind, name):
    env=values.setdefault("extraEnvFrom",[])
    ref={kind:{"name":name}}
    if ref not in env:
        env.append(ref)

def worker_values(values, outputs, worker_only=False):
    workers=values.setdefault("ingestion",{}).setdefault("workers",{})
    if worker_only and not set(DEPARTMENTS).issubset(outputs):
        raise ValueError("Worker-only requires all eight departments")
    for slug, item in outputs.items():
        if slug not in (*DEPARTMENTS, "maint") or not re.fullmatch("[a-f0-9]{32}", item["tenant_id"]):
            raise ValueError("Invalid Terraform worker output")
        old=workers.get(slug,{})
        workers[slug]={**old,"serviceAccount":item["service_account"],"subscription":item["subscription"],
                       "tokenSecret":f"lsk-worker-{slug}-token","minReplicas":old.get("minReplicas",1),
                       "maxReplicas":old.get("maxReplicas",4)}
    if worker_only:
        values["ingestion"]["workerOnly"]=True

def policy_with_trace(policy):
    if not policy.get("external_allowed"):
        raise ValueError("Tenant has not approved external data processing; leave policy unchanged")
    allowed=policy.get("allowed_models",[])
    return {"external_allowed":True,"allowed_models":list(dict.fromkeys([*allowed,"langsmith-metadata"]))}

LANGSMITH_ENDPOINTS = (
    "https://api.smith.langchain.com",
    "https://aws.api.smith.langchain.com",
    "https://eu.api.smith.langchain.com",
    "https://apac.api.smith.langchain.com",
    "https://azure.api.smith.langchain.com",
)

def langsmith_endpoint(explicit, existing):
    """Retain an approved live SaaS region; default to GCP US on new installations."""
    endpoint = explicit or existing.get("data", {}).get("LANGSMITH_ENDPOINT") or LANGSMITH_ENDPOINTS[0]
    if endpoint not in LANGSMITH_ENDPOINTS:
        raise ValueError("Unknown LangSmith SaaS endpoint; review the region before sending credentials")
    return endpoint

def configmap(name,data):
    return {"apiVersion":"v1","kind":"ConfigMap","metadata":{"name":name},"data":data}

def secret(name,key,value,labels=None):
    if not value or any(c.isspace() for c in value):
        raise ValueError("Secret missing or malformed")
    return {"apiVersion":"v1","kind":"Secret","metadata":{"name":name,"labels":labels or {}},
            "type":"Opaque","data":{key:base64.b64encode(value.encode()).decode()}}

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--workers",action="store_true")
    p.add_argument("--worker-only",action="store_true")
    p.add_argument("--langsmith",action="store_true")
    p.add_argument("--trace-department",action="append",choices=DEPARTMENTS,default=[])
    p.add_argument("--langsmith-project",default="lsk-platform-metadata")
    p.add_argument("--langsmith-endpoint",choices=LANGSMITH_ENDPOINTS,help="Select an approved SaaS region; defaults to existing ConfigMap or GCP US")
    p.add_argument("--billing",action="store_true")
    p.add_argument("--digest",help="New image digest with migrated schema")
    p.add_argument("--apply",action="store_true")
    p.add_argument("--url",default="http://127.0.0.1:8000")
    p.add_argument("--credentials",type=Path,default=Path.home()/".lsk-ai/department_credentials")
    a=p.parse_args()
    if not any((a.workers,a.langsmith,a.billing)): p.error("Select at least one feature")
    if a.worker_only and not a.workers: p.error("--worker-only requires --workers")
    if a.trace_department and not a.langsmith: p.error("Tracing opt-in requires --langsmith")
    if a.langsmith_endpoint and not a.langsmith: p.error("--langsmith-endpoint requires --langsmith")
    if not a.apply:
        print("Dry run: preserve live Helm overrides; configure selected features; deploy digest; no public ingress or tenant-wide approvals.")
        print("Workers:",a.workers,"LangSmith:",a.langsmith,"Billing:",a.billing,"Trace tenants:",a.trace_department)
        return
    if not re.fullmatch(r"sha256:[0-9a-f]{64}",a.digest or ""): p.error("--apply requires a reviewed image digest")
    base=local_url(a.url)
    directory=a.credentials.expanduser().resolve()
    if directory.is_relative_to(ROOT): p.error("Credentials must be outside Git")
    tf=json.loads(command("terraform","-chdir=infra/gcp","output","-json"))
    def val(key,default=None): return tf.get(key,{}).get("value",default)
    project,region,cluster,ns=[val(k) for k in ("project_id","region","cluster_name","namespace")]
    context=f"gke_{project}_{region}_{cluster}"
    if command("kubectl","config","current-context").strip()!=context:
        raise ValueError("Unexpected current Kubernetes context")
    def k(*args,body=None): return command("kubectl","--context",context,"-n",ns,*args,body=body)
    def apply(obj):
        k("apply","--server-side","-f","-",body=json.dumps(obj))
    def get_secret(name): return command("gcloud","secrets","versions","access","latest","--project",project,"--secret",name).strip()
    values=json.loads(command("helm","--kube-context",context,"--namespace",ns,"get","values","lsk-platform","-o","json"))
    if not values.get("cloudSql",{}).get("enabled"):
        raise ValueError("Expected existing Cloud SQL Helm release")
    # Validate planned infrastructure and credentials before creating resources.
    outputs=val("ingestion_workers",{}) or {}
    records={}
    if a.workers:
        if not outputs: raise ValueError("Apply the reviewed worker Terraform plan first")
        mapping=tenants(directory,outputs)
        if any(mapping[s]!=x["tenant_id"] for s,x in outputs.items()): raise ValueError("Worker tenant mapping mismatch")
        worker_values(values,outputs,a.worker_only)
        records={s:json.loads((directory/f"{s}.json").read_text()) for s in outputs}
    billing=val("billing_report_config")
    if a.billing and not billing: raise ValueError("Apply the reviewed billing Terraform plan first")
    endpoint=None
    if a.langsmith:
        existing=k("get","configmap","lsk-ai-langsmith-config","--ignore-not-found","-o","json").strip()
        endpoint=langsmith_endpoint(a.langsmith_endpoint,json.loads(existing) if existing else {})
        print("LangSmith SaaS endpoint:",endpoint)
    langkey=get_secret("lsk-ai-langsmith") if a.langsmith else None
    trace_token=get_secret(val("secret_ids")["bootstrap"]) if a.trace_department else None
    trace_mapping=tenants(directory,a.trace_department)
    # Worker credentials are separate tenant-scoped identities, never platform bootstrap.
    for slug, record in records.items():
        name=f"lsk-worker-{slug}-token"
        label=k("get","secret",name,"--ignore-not-found","-o","jsonpath={.metadata.labels.lsk-tenant}").strip()
        exists=k("get","secret",name,"--ignore-not-found","-o","name").strip()
        if exists:
            if label!=record["tenant_id"]: raise ValueError(f"Unverified existing worker secret: {name}")
            continue
        req=Request(base+"/v1/identities",data=b'{"role":"tenant_admin"}',method="POST",
                    headers={"Authorization":"Bearer "+record["admin"]["token"],"Content-Type":"application/json"})
        with HTTP.open(req,timeout=30) as response: identity=json.load(response)
        if identity.get("tenant_id")!=record["tenant_id"]: raise ValueError("Worker identity tenant mismatch")
        try:
            apply(secret(name,"token",identity["token"],{"lsk-tenant":record["tenant_id"],"lsk-identity":identity["identity_id"]}))
        except Exception:
            # No silent retry of identity creation; operator can revoke if K8s write failed.
            print(f"Review worker identity {identity['identity_id']} for {slug} before retry.")
            raise
    if a.langsmith:
        apply(secret("lsk-ai-langsmith","LANGSMITH_API_KEY",langkey))
        apply(configmap("lsk-ai-langsmith-config",{"LANGSMITH_TRACING":"false","PLATFORM_LANGSMITH_METADATA":"1","LANGSMITH_PROJECT":a.langsmith_project,"LANGSMITH_ENDPOINT":endpoint}))
        entry(values,"secretRef","lsk-ai-langsmith")
        entry(values,"configMapRef","lsk-ai-langsmith-config")
    if a.billing:
        apply({"apiVersion":"v1","kind":"ServiceAccount","metadata":{"name":"lsk-finops","annotations":{"iam.gke.io/gcp-service-account":billing["service_account"]}}})
        apply(configmap("lsk-finops-config",billing["env"]))
        values.setdefault("finopsReport",{}).update(enabled=True,serviceAccount="lsk-finops",configMap="lsk-finops-config")
    with tempfile.TemporaryDirectory() as tmp:
        path=Path(tmp)/"values.json"
        path.write_text(json.dumps(values),encoding="utf-8")
        env={**os.environ,"PLATFORM_VALUES_FILE":str(path)}
        # Stream rollout output and retain nonzero exit status.
        subprocess.run([shutil.which("bash") or "bash","scripts/deploy_gcp.sh",a.digest],cwd=ROOT,env=env,check=True)
    # Rollout can interrupt the port-forward; enable trace policy separately if necessary.
    if a.trace_department:
        for slug,tid in trace_mapping.items():
            current=api(base,f"/v1/tenants/{tid}/policy",trace_token)
            api(base,f"/v1/tenants/{tid}/policy",trace_token,policy_with_trace(current))
            print(f"Metadata tracing approved: {slug}")
    print("Selected features deployed; verify workers, tracing, billing and release evidence.")

if __name__=="__main__": main()
