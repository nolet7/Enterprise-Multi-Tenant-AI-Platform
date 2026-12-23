"""Deploy private lab Grafana and sync Google Managed Prometheus credentials.

Separate from the application Helm release; never modifies application resources.
"""
import argparse
import base64
import datetime as dt
import json
import re
import random
import secrets
import shutil
import subprocess
import sys
import time
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from scripts.activate_gcp_features import command
from scripts.complete_gcp_release import context_check, state

ROOT = Path(__file__).resolve().parents[1]
NS = "lsk-observability"
NAME = "lsk-grafana"
SYNC = "lsk-grafana-syncer"
UID = "platform-prom"
GRAFANA_IMAGE = "grafana/grafana:13.4.1"
SYNC_IMAGE = "gke.gcr.io/prometheus-engine/datasource-syncer:v0.19.4-gke.0"
class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


HTTP = build_opener(ProxyHandler({}), NoRedirect())


def metric_scope(s):
    values = dict(project_id=s["project_id"], location=s["region"],
                  cluster=s["cluster_name"], namespace=s["namespace"])
    if not all(re.fullmatch(r"[A-Za-z0-9_-]+", v) for v in values.values()):
        raise ValueError("Invalid metrics scope")
    return ",".join(f'{k}="{v}"' for k, v in values.items())


def scope_expression(expr, scope):
    # The repository dashboard expressions use platform_* metrics only.
    return re.sub(r"\b(platform_[a-zA-Z0-9_]+)(?:\{([^{}]*)\})?",
                  lambda m: m[1]+"{"+scope+(","+m[2] if m[2] else "")+"}", expr)


def dashboards(s):
    result = {}
    for file in sorted((ROOT/"observability/grafana/dashboards").glob("*.json")):
        obj = json.loads(file.read_text(encoding="utf-8"))
        for panel in obj["panels"]:
            for target in panel.get("targets", []):
                target["expr"] = scope_expression(target["expr"], metric_scope(s))
        result[file.name] = json.dumps(obj)
    return result


def obj(kind, name, spec=None, api="v1", **fields):
    result = {"apiVersion": api, "kind": kind, "metadata": {"name": name, "namespace": NS}, **fields}
    if spec is not None:
        result["spec"] = spec
    return result


def manifest(s, storage_class):
    labels = {"app": NAME}
    provision = "apiVersion: 1\nproviders:\n  - name: LSK\n    folder: LSK\n    type: file\n    editable: false\n    options:\n      path: /etc/lsk-dashboards\n"
    containers = [{"name": "grafana", "image": GRAFANA_IMAGE,
        "ports": [{"containerPort": 3000, "name": "http"}],
        "env": [{"name":"GF_SECURITY_ADMIN_PASSWORD","valueFrom":{"secretKeyRef":{"name":NAME+"-admin","key":"password"}}},
                {"name":"GF_USERS_ALLOW_SIGN_UP","value":"false"},
                {"name":"GF_AUTH_ANONYMOUS_ENABLED","value":"false"},
                {"name":"GF_SECURITY_DISABLE_GRAVATAR","value":"true"},
                {"name":"GF_ANALYTICS_REPORTING_ENABLED","value":"false"}],
        "volumeMounts":[{"name":"data","mountPath":"/var/lib/grafana"},
                        {"name":"dashboards","mountPath":"/etc/lsk-dashboards","readOnly":True},
                        {"name":"provider","mountPath":"/etc/grafana/provisioning/dashboards","readOnly":True}],
        "resources":{"requests":{"cpu":"100m","memory":"256Mi"},"limits":{"cpu":"1","memory":"768Mi"}},
        "readinessProbe":{"httpGet":{"path":"/api/health","port":3000},"periodSeconds":10},
        "securityContext":{"allowPrivilegeEscalation":False,"capabilities":{"drop":["ALL"]}}}]
    # Do not reprovision the datasource after the first sync: Grafana loads file
    # provisioning on restart and may replace the synced token. Instead create by API.
    return [
        obj("ServiceAccount", NAME, automountServiceAccountToken=False),
        obj("ConfigMap", NAME+"-dashboards", data=dashboards(s)),
        obj("ConfigMap", NAME+"-provider", data={"platform.yaml":provision}),
        obj("PersistentVolumeClaim", NAME, {"accessModes":["ReadWriteOnce"],
            "storageClassName":storage_class,"resources":{"requests":{"storage":"5Gi"}}}),
        obj("Service", NAME, {"type":"ClusterIP","selector":labels,"ports":[{"port":3000,"targetPort":3000}]}),
        obj("Deployment", NAME, {"replicas":1,"strategy":{"type":"Recreate"},"selector":{"matchLabels":labels},
            "template":{"metadata":{"labels":labels},"spec":{"serviceAccountName":NAME,
                "automountServiceAccountToken":False,"securityContext":{"runAsNonRoot":True,"runAsUser":472,"fsGroup":472,
                "seccompProfile":{"type":"RuntimeDefault"}},
                "containers":containers,"volumes":[{"name":"data","persistentVolumeClaim":{"claimName":NAME}},
                    {"name":"dashboards","configMap":{"name":NAME+"-dashboards"}},
                    {"name":"provider","configMap":{"name":NAME+"-provider"}}]}}},api="apps/v1"),
    ]


def sync_manifest(project):
    pod = {"serviceAccountName":SYNC,"restartPolicy":"Never",
           "containers":[{"name":"syncer","image":SYNC_IMAGE,
               "args":["--datasource-uids="+UID,"--grafana-api-endpoint=http://"+NAME+":3000",
                       "--grafana-api-token=$(GRAFANA_API_TOKEN)","--project-id="+project],
               "env":[{"name":"GRAFANA_API_TOKEN","valueFrom":{"secretKeyRef":{"name":SYNC,"key":"token"}}}],
               "resources":{"requests":{"cpu":"25m","memory":"32Mi"},"limits":{"cpu":"200m","memory":"128Mi"}},
               "securityContext":{"allowPrivilegeEscalation":False,"capabilities":{"drop":["ALL"]}}}]}
    return obj("CronJob",SYNC,{"schedule":"*/10 * * * *","concurrencyPolicy":"Forbid",
        "successfulJobsHistoryLimit":1,"failedJobsHistoryLimit":2,
        "jobTemplate":{"spec":{"backoffLimit":2,"activeDeadlineSeconds":180,"template":{"spec":pod}}}},api="batch/v1")


def kube(context,*args,body=None):
    return command("kubectl","--context",context,"-n",NS,*args,body=body)


def apply(context,items):
    body=json.dumps({"apiVersion":"v1","kind":"List","items":items})
    kube(context,"apply","--server-side","--field-manager=lsk-observability","-f","-",body=body)


def get(context,kind,name):
    raw=kube(context,"get",kind,name,"--ignore-not-found","-o","json").strip()
    return json.loads(raw) if raw else None


def create_secret(context,name,key,value):
    # Do not use CLI arguments or client-side apply's last-applied annotation.
    secret=obj("Secret",name,type="Opaque",data={key:base64.b64encode(value.encode()).decode()})
    kube(context,"create","-f","-",body=json.dumps(secret))


def secret_value(context,name,key):
    value=get(context,"secret",name)
    return base64.b64decode(value["data"][key]).decode() if value else None


def grafana(url,path,password,method="GET",body=None):
    p=urlsplit(url)
    if p.scheme!="http" or p.hostname!="127.0.0.1" or not p.port or p.path not in ("","/") or p.username or p.password or p.query or p.fragment:
        raise ValueError("Use a trusted local kubectl port-forward URL")
    auth=base64.b64encode(("admin:"+password).encode()).decode()
    try:
        with HTTP.open(Request(url.rstrip("/")+path,data=json.dumps(body).encode() if body is not None else None,
                     headers={"Authorization":"Basic "+auth,"Content-Type":"application/json"},method=method),timeout=20) as response:
            return json.load(response)
    except HTTPError as exc:
        raise RuntimeError(f"Grafana {method} {path.split('?')[0]}: HTTP {exc.code}") from None


def deploy(s,context,storage_class):
    command("kubectl","--context",context,"get","storageclass",storage_class)
    # Create only our isolated namespace and scoped resources.
    ns={"apiVersion":"v1","kind":"Namespace","metadata":{"name":NS}}
    kube(context,"apply","--server-side","-f","-",body=json.dumps(ns))
    if not get(context,"secret",NAME+"-admin"):
        create_secret(context,NAME+"-admin","password",secrets.token_urlsafe(32))
    apply(context,manifest(s,storage_class))
    kube(context,"rollout","status","deployment/"+NAME,"--timeout=300s")


def iam_binding(*args, sleep=time.sleep, jitter=random.uniform):
    """Retry only explicit quota throttles on idempotent IAM binding upserts."""
    if "add-iam-policy-binding" not in args:
        raise ValueError("IAM retry is limited to binding upserts")
    exe=shutil.which("gcloud")
    if not exe:
        raise RuntimeError("Missing gcloud")
    for attempt in range(4):
        result=subprocess.run([exe,*args],cwd=ROOT,text=True,encoding="utf-8",
                              errors="replace",stdout=subprocess.PIPE,stderr=subprocess.PIPE)
        if result.returncode==0:
            return
        diagnostic=result.stderr or ""
        # The CLI reports HTTP 429 as either JSON or its HTTP response status.
        quota=(bool(re.search(r"""(?i)(?:['"]?(?:code|status)['"]?\s*:\s*['"]?429\b|\bHTTP(?:Error)?\s*429\b)""",diagnostic))
               or "RATE_LIMIT_EXCEEDED" in diagnostic)
        if not quota or attempt==3:
            print(diagnostic,file=sys.stderr)
            if quota:
                raise RuntimeError("IAM rate limit persists after four attempts; wait and rerun connect. Existing resources are retained.")
            raise RuntimeError("IAM binding failed; inspect the reported error before rerunning connect.")
        delay=min(120,65*(2**attempt))+jitter(0,5)
        print(f"IAM API throttled; retrying binding in {delay:.0f}s ({attempt+2}/4).",flush=True)
        sleep(delay)


def validate_identity_link(s,context):
    """Read back the precise identity link, without granting broader roles."""
    project=s["project_id"]
    email=SYNC+"@"+project+".iam.gserviceaccount.com"
    pool=command("gcloud","container","clusters","describe",s["cluster_name"],
                 "--region",s["region"],"--project",project,
                 "--format=value(workloadIdentityConfig.workloadPool)").strip()
    if pool!=project+".svc.id.goog":
        raise ValueError("Cluster workload identity pool does not match expected project")
    ksa=get(context,"serviceaccount",SYNC)
    if not ksa or ksa["metadata"].get("annotations",{}).get("iam.gke.io/gcp-service-account")!=email:
        raise ValueError("Kubernetes service account is missing its expected GSA annotation; rerun connect")
    policy=json.loads(command("gcloud","iam","service-accounts","get-iam-policy",email,
                              "--project",project,"--format=json"))
    member="serviceAccount:"+pool+"["+NS+"/"+SYNC+"]"
    if not any(b.get("role")=="roles/iam.workloadIdentityUser" and member in b.get("members",[])
               and not b.get("condition") for b in policy.get("bindings",[])):
        raise ValueError("Missing exact Workload Identity User binding; rerun connect")
    print("Verified workload pool, KSA annotation and GSA IAM binding.",flush=True)


def wait_sync_job(context,name,*,sleep=time.sleep,clock=time.monotonic):
    """Return on Complete or Failed; do not wait 240s on a failed Job."""
    deadline=clock()+240
    while clock()<deadline:
        job=get(context,"job",name)
        if not job:
            raise RuntimeError("Sync Job disappeared before terminal status was observed: "+name)
        for condition in job.get("status",{}).get("conditions",[]):
            if condition.get("status")=="True":
                if condition.get("type")=="Complete":
                    return True
                if condition.get("type")=="Failed":
                    return False
        sleep(5)
    raise RuntimeError("Sync Job still not terminal; inspect job "+name+" before retrying")


def token_permission_failure(context,name):
    """Classify only the known metadata-token error; never print raw logs."""
    pods=json.loads(kube(context,"get","pods","-l","job-name="+name,"-o","json"))
    observed=[]
    for pod in pods.get("items",[]):
        try:
            log=kube(context,"logs",pod["metadata"]["name"],"-c","syncer","--tail=30")
        except subprocess.CalledProcessError:
            return False
        if log.strip():
            observed.append("iam.serviceAccounts.getAccessToken" in log
                            and ("403" in log or "permission_denied" in log.lower()))
    return bool(observed) and all(observed)


def run_sync(s,context,*,sleep=time.sleep):
    validate_identity_link(s,context)
    cron=get(context,"cronjob",SYNC)
    if not cron or cron["spec"].get("suspend") or cron["spec"]["jobTemplate"]["spec"]["template"]["spec"].get("serviceAccountName")!=SYNC:
        raise ValueError("Sync CronJob missing, suspended, or not using the expected KSA; rerun connect")
    if not get(context,"secret",SYNC):
        raise ValueError("Sync secret missing; rerun connect")
    for attempt in range(3):
        name=SYNC+"-"+secrets.token_hex(4)
        kube(context,"create","job",name,"--from=cronjob/"+SYNC)
        if wait_sync_job(context,name):
            kube(context,"delete","job",name,"--wait=false")
            print("Grafana datasource sync succeeded.",flush=True)
            return
        if not token_permission_failure(context,name):
            raise RuntimeError("Sync Job failed for a different reason; inspect job "+name)
        if attempt==2:
            raise RuntimeError("Metadata access-token permission still denied after propagation retries; inspect IAM policy and GKE Workload Identity. Last job: "+name)
        delay=(120,300)[attempt]
        print(f"Metadata token denied despite exact IAM binding. Waiting {delay}s for propagation ({attempt+2}/3).",flush=True)
        sleep(delay)


def connect(s,context,url,rotate_token=False):
    project=s["project_id"]
    password=secret_value(context,NAME+"-admin","password")
    if not password:
        raise ValueError("Deploy Grafana first")
    call=lambda path,method="GET",body=None:grafana(url,path,password,method,body)
    sources=call("/api/datasources")
    existing=next((x for x in sources if x["uid"]==UID),None)
    endpoint="https://monitoring.googleapis.com/v1/projects/"+project+"/location/global/prometheus"
    if existing and (existing["type"]!="prometheus" or existing["url"].rstrip("/")!=endpoint):
        raise ValueError("Unexpected existing datasource; inspect before proceeding")
    if not existing:
        call("/api/datasources","POST",{"name":"Google Managed Prometheus","type":"prometheus",
             "uid":UID,"access":"proxy","url":endpoint,"isDefault":True})
    # Dedicated GSA and KSA; no service account keys or changes to runtime identities.
    email=SYNC+"@"+project+".iam.gserviceaccount.com"
    accounts=json.loads(command("gcloud","iam","service-accounts","list","--project",project,"--format=json"))
    if not any(a["email"]==email for a in accounts):
        command("gcloud","iam","service-accounts","create",SYNC,"--project",project)
    iam_binding("projects","add-iam-policy-binding",project,"--member=serviceAccount:"+email,
            "--role=roles/monitoring.viewer","--condition=None","--quiet")
    iam_binding("iam","service-accounts","add-iam-policy-binding",email,"--project",project,
            "--member=serviceAccount:"+project+".svc.id.goog["+NS+"/"+SYNC+"]",
            "--role=roles/iam.workloadIdentityUser","--condition=None","--quiet")
    # Token creation permission is limited to this read-only monitoring GSA itself.
    iam_binding("iam","service-accounts","add-iam-policy-binding",email,"--project",project,
            "--member=serviceAccount:"+email,"--role=roles/iam.serviceAccountTokenCreator",
            "--condition=None","--quiet")
    ksa=obj("ServiceAccount",SYNC)
    ksa["metadata"]["annotations"]={"iam.gke.io/gcp-service-account":email}
    apply(context,[ksa])
    old_secret=get(context,"secret",SYNC)
    if not old_secret or rotate_token:
        matches=call("/api/serviceaccounts/search?"+urlencode({"query":SYNC})).get("serviceAccounts",[])
        account=next((a for a in matches if a["name"]==SYNC),None)
        if not account:
            account=call("/api/serviceaccounts","POST",{"name":SYNC,"role":"Admin"})
        token=call(f"/api/serviceaccounts/{account['id']}/tokens","POST",
                   {"name":"lsk-"+secrets.token_hex(6),"secondsToLive":90*86400})["key"]
        if old_secret:
            old_secret["data"]["token"]=base64.b64encode(token.encode()).decode()
            kube(context,"replace","-f","-",body=json.dumps(old_secret))
        else:
            create_secret(context,SYNC,"token",token)
    apply(context,[sync_manifest(project)])
    run_sync(s,context)


def verify(s,context,url):
    password=secret_value(context,NAME+"-admin","password")
    if not password:
        raise ValueError("Grafana not deployed")
    call=lambda p:grafana(url,p,password)
    ds=call("/api/datasources/uid/"+UID)
    endpoint="https://monitoring.googleapis.com/v1/projects/"+s["project_id"]+"/location/global/prometheus"
    if ds["url"].rstrip("/")!=endpoint:
        raise ValueError("Datasource endpoint does not match intended metrics scope")
    scope=metric_scope(s)
    result=call("/api/datasources/proxy/uid/"+UID+"/api/v1/query?"+urlencode({"query":"up{"+scope+"}"}))
    samples=result.get("data",{}).get("result",[])
    if result.get("status")!="success" or not any(float(row["value"][1])==1 for row in samples):
        raise ValueError("No healthy scoped live Prometheus samples via Grafana")
    checks={}
    for raw in dashboards(s).values():
        want=json.loads(raw)
        saved=call("/api/dashboards/uid/"+want["uid"])["dashboard"]
        expected={p["id"]:[t["expr"] for t in p.get("targets",[])] for p in want["panels"]}
        actual={p["id"]:[t["expr"] for t in p.get("targets",[])] for p in saved["panels"]}
        checks[want["uid"]]=expected==actual
    cron=get(context,"cronjob",SYNC)
    report={"project":s["project_id"],"observed_at":dt.datetime.now(dt.timezone.utc).isoformat(),
        "datasource_query_pass":True,"healthy_samples":sum(float(r["value"][1])==1 for r in samples),
        "dashboard_definitions_match":checks,"sync_cronjob_present":bool(cron and not cron["spec"].get("suspend")),
        "all_dashboard_panels_rendered":False,"alert_notification_delivery_verified":False}
    path=Path.home()/".lsk-ai"/"grafana-verification.json"
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps(report,indent=2),encoding="utf-8")
    print(json.dumps(report,indent=2))
    if not all(checks.values()) or not report["sync_cronjob_present"]:
        raise ValueError("Grafana verification incomplete")


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("phase",choices=["plan","deploy","connect","resume","verify"])
    p.add_argument("--project",required=True)
    p.add_argument("--storage-class",default="standard-rwo")
    p.add_argument("--url",default="http://127.0.0.1:3001")
    p.add_argument("--apply",action="store_true")
    p.add_argument("--rotate-token",action="store_true",help="Issue a new 90-day Grafana token during connect")
    a=p.parse_args()
    if a.rotate_token and a.phase!="connect":
        p.error("--rotate-token is only supported with connect")
    s=state(a.project)
    context=context_check(s)
    if a.phase=="plan":
        print(json.dumps({"namespace":NS,"context":context,"grafana_image":GRAFANA_IMAGE,
                          "syncer_image":SYNC_IMAGE,"storage":"5Gi "+a.storage_class,
                          "service":"ClusterIP only","gsa_role":"roles/monitoring.viewer; self-only token creator",
                          "grafana_token":"Admin in dedicated operator-only Grafana; expires after 90 days",
                          "dashboard_uids":[json.loads(v)["uid"] for v in dashboards(s).values()],
                          "application_release_modified":False},indent=2))
    elif a.phase in ("deploy","connect","resume"):
        if not a.apply:
            p.error("Explicit --apply required; review plan first")
        if a.phase=="deploy":
            deploy(s,context,a.storage_class)
        elif a.phase=="connect":
            connect(s,context,a.url,a.rotate_token)
        else:
            run_sync(s,context)
    else:
        verify(s,context,a.url)


if __name__=="__main__":
    main()
