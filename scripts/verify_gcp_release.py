"""Read-only GCP inventory; not a production readiness certification."""
import argparse
import json
from scripts.activate_gcp_features import command

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--workers",action="store_true")
    p.add_argument("--billing",action="store_true")
    a=p.parse_args()
    tf=json.loads(command("terraform","-chdir=infra/gcp","output","-json"))
    def val(k,default=None): return tf.get(k,{}).get("value",default)
    project,region,cluster,ns,sql=[val(k) for k in ("project_id","region","cluster_name","namespace","sql_instance")]
    context=f"gke_{project}_{region}_{cluster}"
    def k(*args): return json.loads(command("kubectl","--context",context,"-n",ns,*args,"-o","json"))
    deployments=k("get","deployments")["items"]
    expected=["lsk-platform"]+[f"lsk-worker-{s}" for s in (val("ingestion_workers",{}) or {}) if a.workers]
    status={}
    for d in deployments:
        name=d["metadata"]["name"]
        if name not in expected: continue
        want=d["spec"].get("replicas",1)
        status[name]={"desired":want,"available":d.get("status",{}).get("availableReplicas",0),
                      "observed":d.get("status",{}).get("observedGeneration")==d["metadata"].get("generation")}
    db=json.loads(command("gcloud","sql","instances","describe",sql,"--project",project,"--format=json"))
    settings=db.get("settings",{})
    backup=settings.get("backupConfiguration",{})
    result={"project":project,"cluster":cluster,"deployments":status,"database":{
          "state":db.get("state"),"availability":settings.get("availabilityType"),
          "backup_enabled":backup.get("enabled"),"pitr_enabled":backup.get("pointInTimeRecoveryEnabled")},
          "billing_cronjob_present":None}
    if a.billing:
        result["billing_cronjob_present"]=any(c["metadata"]["name"]=="lsk-platform-finops-report" for c in k("get","cronjobs")["items"])
    result["inventory_pass"]=(not a.workers or bool(val("ingestion_workers",{}))) and all(name in status and status[name]["desired"]>0 and
         status[name]["available"]>=status[name]["desired"] and status[name]["observed"] for name in expected) and (
         result["database"]["state"]=="RUNNABLE" and result["database"]["backup_enabled"] is True and
         result["database"]["pitr_enabled"] is True and (not a.billing or result["billing_cronjob_present"]))
    print(json.dumps(result,indent=2))
    if not result["inventory_pass"]: raise SystemExit(1)

if __name__=="__main__": main()
