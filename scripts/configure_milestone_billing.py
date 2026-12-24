"""Plan and enable only the live FinOps reporter, preserving the signed runtime.

No billing export is fabricated. No build, migration, agent approval or inference.
The plan must contain only the six FinOps IAM resources, and the Helm render
must differ from the existing release only by addition of the FinOps CronJob.
"""
import argparse
import json
import re
import tempfile
import sys
from pathlib import Path

from scripts.activate_gcp_features import command
from scripts.complete_gcp_release import state, context_check, current_sha, stream, digest_file
from scripts.enterprise_lab_acceptance import PRIVATE, save, billing_config
from scripts.operations_acceptance import billing_discover
from scripts.verify_signed_release import REPO, WORKFLOW, pins
from scripts.enterprise_lab_acceptance import json_kube
from scripts.prepare_gcp_features import ROOT

PROJECT="ai-platform-lab-509800"
ALLOWED={"google_service_account.finops","google_service_account_iam_member.finops_identity",
         "google_project_iam_member.finops_jobs","google_bigquery_dataset_iam_member.finops_export",
         "google_storage_bucket_iam_member.finops_invoice","google_storage_bucket_iam_member.finops_report"}


def validate(plan):
    if plan.get("variables",{}).get("project_id",{}).get("value")!=PROJECT or plan.get("errored") or plan.get("complete") is False:
        raise ValueError("Wrong or incomplete live plan")
    for row in plan.get("resource_changes",[]):
        if row.get("mode")!="managed":continue
        actions=row["change"]["actions"]
        if actions==["no-op"]:continue
        if actions not in (["create"],["update"]) or row["address"].removesuffix("[0]") not in ALLOWED:
            raise ValueError("Non-FinOps or destructive change: "+row["address"])


def manifests(data):
    import yaml
    result={}
    for obj in yaml.safe_load_all(data):
        if not obj:continue
        key=(obj["kind"],obj["metadata"]["name"])
        if key in result:raise ValueError("Duplicate Helm manifest identity")
        result[key]=obj
    return result


def verify_render(old,new):
    key=("CronJob","lsk-platform-finops-report")
    if key in old or set(new)-set(old)!={key} or any(new.get(k)!=v for k,v in old.items()):
        raise ValueError("Helm render changes more than the new FinOps CronJob; review manually")


def config():
    rows=billing_discover(PROJECT+".billing_export",PROJECT)["detailed_export_tables"]
    if len(rows)!=1:raise ValueError("Billing administrator must enable detailed export and wait for one real table")
    cfg=billing_config(PROJECT,rows[0],PROJECT+"-finops-invoices",PROJECT+"-finops-reports",10_000_000_000)
    for name in ("invoice_bucket","report_bucket"):
        command("gcloud","storage","buckets","describe","gs://"+cfg[name],"--project",PROJECT,"--format=value(name)")
    path=PRIVATE/"billing.json"
    if path.exists() and json.loads(path.read_text())!=cfg:raise ValueError("Existing billing configuration differs")
    if not path.exists():save(path,cfg)
    return cfg


def tf(*args):
    return command("terraform","-chdir=infra/gcp",*args)


def rollout(s,ctx,sha):
    repo=f"us-central1-docker.pkg.dev/{PROJECT}/lsk-ai/platform"
    digest=command("crane","digest",repo+":ci-"+sha).strip()
    if not re.fullmatch(r"sha256:[a-f0-9]{64}",digest):raise ValueError("Missing digest")
    image=repo+"@"+digest
    command("gh","attestation","verify","oci://"+image,"--repo",REPO,"--signer-workflow",WORKFLOW,"--source-digest",sha)
    if not all(pins(json_kube(s,ctx,"get","deployments")["items"],image).values()):
        raise ValueError("Live workload digest mismatch")
    out=json.loads(tf("output","-json"))["billing_report_config"]["value"]
    cfg=config()
    if out["service_account"]!=f"lsk-ai-finops@{PROJECT}.iam.gserviceaccount.com" or out["env"]!={"BILLING_QUERY_PROJECT":PROJECT,"BILLING_PLATFORM_PROJECT":PROJECT,"BILLING_EXPORT_TABLE":cfg["export_table"],"BILLING_MAX_BYTES":str(cfg["max_bytes"]),"BILLING_INVOICE_BUCKET":cfg["invoice_bucket"],"BILLING_REPORT_BUCKET":cfg["report_bucket"]}:
        raise ValueError("FinOps state does not match configuration")
    def h(*args):return command("helm","--kube-context",ctx,"-n",s["namespace"],*args)
    def k(*args,body=None):return command("kubectl","--context",ctx,"-n",s["namespace"],*args,body=body)
    old=manifests(h("get","manifest","lsk-platform"))
    values=json.loads(h("get","values","lsk-platform","--all","-o","json"))
    if ("CronJob","lsk-platform-finops-report") in old:
        raise ValueError("Reporter already present; use billing validation rather than reinstall")
    if command("git","status","--porcelain","--","deploy/helm/lsk-platform").strip():
        raise ValueError("Dirty chart")
    values.setdefault("finopsReport",{}).update(enabled=True,serviceAccount="lsk-finops",configMap="lsk-finops-config")
    chart="deploy/helm/lsk-platform"
    with tempfile.TemporaryDirectory() as tmp:
        f=Path(tmp)/"values.json";f.write_text(json.dumps(values))
        new=manifests(h("template","lsk-platform",chart,"--is-upgrade","-f",str(f)))
        verify_render(old,new)
        cron=new[("CronJob","lsk-platform-finops-report")]
        if cron["spec"]["jobTemplate"]["spec"]["template"]["spec"]["containers"][0]["image"]!=image:
            raise ValueError("FinOps image differs")
        # These are the existing project's dedicated Helm-adjacent objects.
        for obj in ({"apiVersion":"v1","kind":"ServiceAccount","metadata":{"name":"lsk-finops","annotations":{"iam.gke.io/gcp-service-account":out["service_account"]}}},
                    {"apiVersion":"v1","kind":"ConfigMap","metadata":{"name":"lsk-finops-config"},"data":out["env"]}):
            k("apply","--server-side","-f","-",body=json.dumps(obj))
        stream("helm","--kube-context",ctx,"-n",s["namespace"],"upgrade","lsk-platform",chart,"--reset-values","-f",str(f),"--atomic","--wait","--timeout","10m")
    if not all(pins(json_kube(s,ctx,"get","deployments")["items"],image).values()):
        raise ValueError("Unexpected deployment change")
    k("get","cronjob","lsk-platform-finops-report")
    save(PRIVATE/"billing-deployment.json",{"project":PROJECT,"release_sha":sha,"digest":digest,"reporter_present":True})


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("phase",choices=("discover","plan","apply"))
    p.add_argument("--release-sha",required=True);p.add_argument("--confirm-plan-sha256")
    a=p.parse_args()
    if not re.fullmatch(r"[a-f0-9]{40}",a.release_sha):p.error("Exact release SHA required")
    cfg=config()
    if a.phase=="discover":return
    s=state(PROJECT);ctx=context_check(s)
    plan=PRIVATE/"finops-only.tfplan"; receipt=PRIVATE/"finops-only-plan.json"
    if a.phase=="plan":
        stream(sys.executable,"-m","scripts.prepare_gcp_features","--write","--billing-config",str(PRIVATE/"billing.json"))
        stream("terraform","-chdir=infra/gcp","init","-input=false")
        stream("terraform","-chdir=infra/gcp","plan","-input=false","-var-file="+str(PRIVATE/"gcp-features.tfvars.json"),"-out="+str(plan))
        validate(json.loads(tf("show","-json",str(plan))))
        record={"project":PROJECT,"release_sha":a.release_sha,"operator_sha":current_sha(),"plan_sha256":digest_file(plan)}
        save(receipt,record);print("Review plan and exact SHA256:",record["plan_sha256"])
        return
    record=json.loads(receipt.read_text())
    if (record["project"],record["release_sha"],record["operator_sha"],record["plan_sha256"])!=(PROJECT,a.release_sha,current_sha(),a.confirm_plan_sha256) or digest_file(plan)!=a.confirm_plan_sha256:
        p.error("Exact reviewed saved plan required")
    validate(json.loads(tf("show","-json",str(plan))))
    stream("terraform","-chdir=infra/gcp","apply","-input=false",str(plan))
    rollout(s,ctx,a.release_sha)

if __name__=="__main__":main()
