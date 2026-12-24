"""Data-level backup, restore, failover and PITR observation of synthetic markers.
Uses temporary sandbox-only Kubernetes Jobs and existing private SQL proxy identity.
No live data, no credential output, no automatic clone deletion or certification.
"""
import argparse
import json
import re
import time
from datetime import datetime, timezone
from uuid import uuid4

from scripts.activate_gcp_features import command
from scripts.complete_gcp_release import module
from scripts.enterprise_lab_acceptance import PRIVATE, save
from scripts.provision_resilience_sandbox import require_project, outputs, SOURCE, TARGET, CLONE, REGION
from scripts.run_managed_dr_controlplane import verify_instance

PROBE = r"""
import json, os, sys, time
import psycopg

mode, marker = sys.argv[1:3]
with psycopg.connect(host="127.0.0.1",port=5432,dbname="postgres",user="postgres",
                     password=os.environ["DR_PASSWORD"],connect_timeout=15) as db:
    with db.cursor() as c:
        if mode == "seed":
            c.execute("CREATE TABLE IF NOT EXISTS public.lsk_dr_markers (id text, phase text, committed_at timestamptz DEFAULT clock_timestamp(), PRIMARY KEY(id,phase))")
            c.execute("INSERT INTO public.lsk_dr_markers(id,phase) VALUES (%s,'before')",(marker,))
            db.commit()
            c.execute("SELECT clock_timestamp()")
            point=c.fetchone()[0]
            db.commit()
            time.sleep(3)
            c.execute("INSERT INTO public.lsk_dr_markers(id,phase) VALUES (%s,'after') RETURNING committed_at",(marker,))
            after=c.fetchone()[0]
            db.commit()
            print(json.dumps({"point_in_time":point.isoformat().replace("+00:00","Z"),
                              "marker_window_seconds":(after-point).total_seconds()}))
        else:
            c.execute("SELECT phase FROM public.lsk_dr_markers WHERE id=%s ORDER BY phase",(marker,))
            print(json.dumps({"phases":[row[0] for row in c.fetchall()]}))
"""


def assert_markers(result, pitr=False):
    expected = ["before"] if pitr else ["after","before"]
    if result.get("phases") != expected:
        raise ValueError("Recovered marker set does not match expected recovery boundary")


def probe(project, ctx, pod, image, instance, marker, mode):
    if instance not in (SOURCE,TARGET,CLONE) or mode not in ("seed","check"):
        raise ValueError("Invalid probe target")
    n="lsk-dr-probe-"+uuid4().hex[:12]
    def k(*args,body=None):
        return command("kubectl","--context",ctx,"-n",SOURCE,*args,body=body)
    proxies=[c for c in pod.get("initContainers",[]) if c["name"]=="cloud-sql-proxy"]
    if len(proxies)!=1:
        raise ValueError("Missing native Cloud SQL proxy")
    proxy=proxies[0]
    old=f"{project}:{REGION}:{SOURCE}"
    if old not in proxy["args"]:
        raise ValueError("Unexpected source database connection")
    proxy={**proxy,"args":[f"{project}:{REGION}:{instance}" if a==old else a for a in proxy["args"]]}
    password=command("gcloud","secrets","versions","access","latest","--secret",SOURCE+"-db-owner","--project",project).strip()
    if not re.fullmatch(r"[a-f0-9]{64}",password):
        raise ValueError("Unexpected sandbox password")
    try:
        k("create","-f","-",body=json.dumps({"apiVersion":"v1","kind":"Secret","metadata":{"name":n},
            "type":"Opaque","stringData":{"password":password}}))
        job={"apiVersion":"batch/v1","kind":"Job","metadata":{"name":n},"spec":{
            "backoffLimit":0,"activeDeadlineSeconds":180,"ttlSecondsAfterFinished":300,
            "template":{"spec":{"serviceAccountName":"lsk-migration","automountServiceAccountToken":False,
                "restartPolicy":"Never","securityContext":{"runAsNonRoot":True,"runAsUser":10001,
                "seccompProfile":{"type":"RuntimeDefault"}},"initContainers":[proxy],"containers":[{
                    "name":"probe","image":image,"command":["python","-c",PROBE,mode,marker],
                    "env":[{"name":"DR_PASSWORD","valueFrom":{"secretKeyRef":{"name":n,"key":"password"}}}],
                    "securityContext":{"allowPrivilegeEscalation":False,"capabilities":{"drop":["ALL"]}},
                    "resources":{"requests":{"cpu":"100m","memory":"128Mi"},"limits":{"cpu":"1","memory":"512Mi"}}}]}}}}
        k("create","-f","-",body=json.dumps(job))
        k("wait","--for=condition=complete","job/"+n,"--timeout=210s")
        return json.loads(k("logs","job/"+n,"-c","probe"))
    finally:
        try:
            k("delete","job/"+n,"--ignore-not-found","--wait=true")
        finally:
            k("delete","secret/"+n,"--ignore-not-found")


def run(project, sha):
    require_project(project)
    out=outputs(project)
    ctx=f"gke_{project}_{REGION}_{SOURCE}"
    def gc(*args):
        return command("gcloud",*args,"--project",project)
    src=json.loads(gc("sql","instances","describe",SOURCE,"--format=json"))
    dst=json.loads(gc("sql","instances","describe",TARGET,"--format=json"))
    if verify_instance(src,"source")!=verify_instance(dst,"target"):
        raise ValueError("Sandbox source and target network mismatch")
    if any(x["name"]==CLONE for x in json.loads(gc("sql","instances","list","--format=json"))):
        raise ValueError("PITR clone already exists; inspect previous exercise before retry")
    receipt=json.loads((PRIVATE/"resilience-sandbox"/project/"deployment.json").read_text())
    if receipt.get("project")!=project or receipt.get("release_sha")!=sha or not re.fullmatch(r"sha256:[a-f0-9]{64}",receipt.get("digest","")):
        raise ValueError("Exact sandbox deployment receipt required")
    image=out["image_repository"]+"@"+receipt["digest"]
    def k(*args):
        return command("kubectl","--context",ctx,*args)
    ns=json.loads(k("get","namespace",SOURCE,"-o","json"))
    if ns["metadata"].get("labels",{}).get("lsk-purpose")!="disposable-capacity":
        raise ValueError("Missing explicit sandbox namespace label")
    pod=json.loads(k("-n",SOURCE,"get","deployment","lsk-platform","-o","json"))["spec"]["template"]["spec"]
    if [c["image"] for c in pod["containers"] if c["name"]=="platform"]!=[image]:
        raise ValueError("Sandbox image changed")
    marker=uuid4().hex
    result={"project":project,"release_sha":sha,"digest":receipt["digest"],"marker":marker,"restore_data_pass":False,
            "pitr_data_pass":False,"scope":"Synthetic marker recovery; elapsed exercise times, not application downtime/RTO or comprehensive data-loss/RPO certification"}
    path=PRIVATE/"resilience-sandbox"/project/"recovery-data.json"
    try:
        seed=probe(project,ctx,pod,image,SOURCE,marker,"seed")
        result.update(seed)
        args=["--project",project,"--source",SOURCE]
        started=time.monotonic()
        module("scripts.run_managed_dr_controlplane","run",*args,"--target",TARGET,"--confirm-overwrite-disposable-target",TARGET)
        assert_markers(probe(project,ctx,pod,image,TARGET,marker,"check"))
        result.update(restore_data_pass=True,restore_and_failover_plus_probe_seconds=round(time.monotonic()-started,2))
        save(path,result)
        started=time.monotonic()
        module("scripts.run_managed_pitr","run",*args,"--target",CLONE,"--point-in-time",seed["point_in_time"],
               "--confirm-new-billable-clone",CLONE)
        assert_markers(probe(project,ctx,pod,image,CLONE,marker,"check"),pitr=True)
        result.update(pitr_data_pass=True,pitr_plus_probe_seconds=round(time.monotonic()-started,2))
    finally:
        result["observed_at"]=datetime.now(timezone.utc).isoformat()
        save(path,result)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--project",required=True)
    p.add_argument("--release-sha",required=True)
    p.add_argument("--confirm-sandbox-overwrite-and-clone-costs",action="store_true")
    a=p.parse_args()
    if not a.confirm_sandbox_overwrite_and_clone_costs or not re.fullmatch(r"[a-f0-9]{40}",a.release_sha):
        p.error("Approve disposable target overwrite, clone charges and exact signed SHA")
    run(a.project,a.release_sha)


if __name__=="__main__":
    main()
