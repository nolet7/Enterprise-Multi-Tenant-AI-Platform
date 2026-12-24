"""Set up an opt-in, tag-restricted, registry-only GitHub OIDC publisher for this lab.
No keys, public exposure, project-wide writer role, cluster access or release push.
"""
import argparse
import json
from scripts.activate_gcp_features import command

PROJECT="ai-platform-lab-509800"
REPO="nolet7/Enterprise-Multi-Tenant-AI-Platform"
ENV="signed-gcp-release"
POOL="lsk-release-pool"
PROVIDER="github-signed-release"
SA="lsk-release-publisher"
PREFIX="signed-release-*"
MAPPING={"google.subject":"assertion.sub","attribute.repository_id":"assertion.repository_id"}


def legacy_condition(repo_id,owner_id):
    if not str(repo_id).isdigit() or not str(owner_id).isdigit():raise ValueError("Numeric GitHub IDs required")
    return (f"assertion.repository_id == '{repo_id}' && assertion.repository_owner_id == '{owner_id}' && "
            f"assertion.sub == 'repo:{REPO}:environment:{ENV}' && assertion.event_name == 'push' && "
            "assertion.ref.startsWith('refs/tags/signed-release-') && "
            f"assertion.workflow_ref == '{REPO}/.github/workflows/signed-release.yml@' + assertion.ref")


def validate_provider(p,expected):
    if p.get("state")!="ACTIVE" or p.get("disabled") or p.get("oidc",{}).get("issuerUri")!="https://token.actions.githubusercontent.com" or p.get("oidc",{}).get("allowedAudiences") or p.get("attributeMapping")!=MAPPING or p.get("attributeCondition")!=expected:
        raise ValueError("Existing provider differs from restricted lab policy; inspect manually")



def condition(repo_id,owner_id):
    # GitHub now has immutable subject formats. Match dedicated signed claims
    # instead of the legacy serialized subject; keep all identity restrictions.
    return legacy_condition(repo_id,owner_id).replace(
        f"assertion.sub == 'repo:{REPO}:environment:{ENV}'",
        f"assertion.repository == '{REPO}' && assertion.environment == '{ENV}'",
    )


def repair_condition(provider,repo_id,owner_id):
    """Return the replacement only for the exact previous trusted policy."""
    expected=condition(repo_id,owner_id)
    if provider.get("attributeCondition")==expected:
        validate_provider(provider,expected)
        return None
    validate_provider(provider,legacy_condition(repo_id,owner_id))
    return expected


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("phase",choices=("plan","apply","repair"));p.add_argument("--project",required=True);p.add_argument("--confirm-lab-publisher",action="store_true");a=p.parse_args()
    if a.project!=PROJECT: p.error("This lab publisher is restricted to the configured project")
    if a.phase in ("apply","repair") and not a.confirm_lab_publisher:p.error("Confirm creation of a registry-only publishing identity; does not authorize deployment")
    def gc(*args):return command("gcloud",*args,"--project",a.project)
    def gh(path,*args,body=None):return command("gh","api",path,*args,body=body)
    root="repos/"+REPO
    repo=json.loads(gh(root));
    if repo["full_name"]!=REPO or repo.get("private") or not repo.get("permissions",{}).get("admin"):raise ValueError("Expected public repository and administrator access")
    rid=str(repo["id"]);oid=str(repo["owner"]["id"]);cond=condition(rid,oid)
    number=gc("projects","describe",a.project,"--format=value(projectNumber)").strip()
    if not number.isdigit():raise ValueError("Project number unavailable")
    gc("artifacts","repositories","describe","lsk-ai","--location=us-central1","--format=value(name)")
    envs=json.loads(gh(root+"/environments?per_page=100"));
    if envs.get("total_count",0)>100:raise ValueError("Environment list truncated; review manually")
    existing=next((e for e in envs["environments"] if e["name"]==ENV),None)
    env_path=root+"/environments/"+ENV
    if existing:
        detail=json.loads(gh(env_path));policy=detail.get("deployment_branch_policy") or {}
        if policy.get("custom_branch_policies") is not True or policy.get("protected_branches") is not False:
            raise ValueError("Existing environment differs; configure selected deployment tags signed-release-* without replacing other protections")
        rules=json.loads(gh(env_path+"/deployment-branch-policies?per_page=100"))
        if rules.get("total_count",0)>1 or any(r.get("name")!=PREFIX or r.get("type")!="tag" for r in rules["branch_policies"]):raise ValueError("Existing environment has unexpected deployment policies")
    else:rules={"branch_policies":[]}
    provider_path=f"projects/{number}/locations/global/workloadIdentityPools/{POOL}/providers/{PROVIDER}"
    email=f"{SA}@{a.project}.iam.gserviceaccount.com"
    print("GitHub environment:",ENV,"exists:",bool(existing));print("Repository:",REPO,"IDs:",rid,oid)
    print("Publisher:",email);print("Provider:",provider_path);print("Scope: Artifact Registry lsk-ai writer only; no cluster or project writer role")
    if a.phase=="plan":return
    if a.phase=="repair":
        if not existing or len(rules["branch_policies"])!=1:
            raise ValueError("Existing exact release tag policy required")
        provider_args=("--location=global","--workload-identity-pool="+POOL)
        providers=json.loads(gc("iam","workload-identity-pools","providers","list",*provider_args,"--format=json"))
        if len(providers)!=1 or providers[0].get("name")!=provider_path:
            raise ValueError("Expected exactly the existing dedicated provider")
        def describe():
            return json.loads(gc("iam","workload-identity-pools","providers","describe",PROVIDER,*provider_args,"--format=json"))
        replacement=repair_condition(describe(),rid,oid)
        if replacement:
            gc("iam","workload-identity-pools","providers","update-oidc",PROVIDER,*provider_args,"--attribute-condition="+replacement)
        validate_provider(describe(),cond)
        print("Restricted publisher condition verified. No new IAM grants, tag or deployment.")
        return
    if not existing:gh(env_path,"--method","PUT","--input","-",body=json.dumps({"deployment_branch_policy":{"protected_branches":False,"custom_branch_policies":True}}))
    if not rules["branch_policies"]:gh(env_path+"/deployment-branch-policies","--method","POST","--input","-",body=json.dumps({"name":PREFIX,"type":"tag"}))
    # Verify policy before issuing credentials, preserve existing reviewers.
    rules=json.loads(gh(env_path+"/deployment-branch-policies?per_page=100"))["branch_policies"]
    if len(rules)!=1 or rules[0].get("name")!=PREFIX or rules[0].get("type")!="tag":raise ValueError("Tag restriction not confirmed")
    gc("services","enable","iam.googleapis.com","iamcredentials.googleapis.com","sts.googleapis.com","cloudresourcemanager.googleapis.com")
    accounts=json.loads(gc("iam","service-accounts","list","--format=json"))
    if not any(x.get("email")==email for x in accounts):gc("iam","service-accounts","create",SA,"--display-name=LSK signed release registry publisher")
    project_policy=json.loads(gc("projects","get-iam-policy",a.project,"--format=json"))
    if any("serviceAccount:"+email in b.get("members",[]) for b in project_policy.get("bindings",[])):
        raise ValueError("Publisher already has project-level roles; review before proceeding")
    pools=json.loads(gc("iam","workload-identity-pools","list","--location=global","--format=json"))
    if not any(x.get("name","").endswith("/"+POOL) for x in pools):gc("iam","workload-identity-pools","create",POOL,"--location=global","--display-name=LSK signed release pool")
    providers=json.loads(gc("iam","workload-identity-pools","providers","list","--location=global","--workload-identity-pool="+POOL,"--format=json"))
    if any(x.get("name")!=provider_path for x in providers):raise ValueError("Dedicated pool contains unrelated provider; refuse to grant impersonation")
    if not providers:
        gc("iam","workload-identity-pools","providers","create-oidc",PROVIDER,"--location=global","--workload-identity-pool="+POOL,"--issuer-uri=https://token.actions.githubusercontent.com","--attribute-mapping="+",".join(k+"="+v for k,v in MAPPING.items()),"--attribute-condition="+cond)
    provider=json.loads(gc("iam","workload-identity-pools","providers","describe",PROVIDER,"--location=global","--workload-identity-pool="+POOL,"--format=json"));validate_provider(provider,cond)
    principal=f"principalSet://iam.googleapis.com/projects/{number}/locations/global/workloadIdentityPools/{POOL}/attribute.repository_id/{rid}"
    # Dedicated account: never silently bless broad existing impersonation or other IAM roles.
    policy=json.loads(gc("iam","service-accounts","get-iam-policy",email,"--format=json"))
    if any(b.get("role")!="roles/iam.workloadIdentityUser" or b.get("condition") or set(b.get("members",[]))!={principal} for b in policy.get("bindings",[])):raise ValueError("Existing publisher impersonation policy differs")
    gc("iam","service-accounts","add-iam-policy-binding",email,"--member="+principal,"--role=roles/iam.workloadIdentityUser","--condition=None","--quiet")
    gc("artifacts","repositories","add-iam-policy-binding","lsk-ai","--location=us-central1","--member=serviceAccount:"+email,"--role=roles/artifactregistry.writer","--condition=None","--quiet")
    variables=json.loads(command("gh","variable","list","--env",ENV,"--repo",REPO,"--json","name,value"))
    known={v["name"]:v["value"] for v in variables}
    for key,value in {"GCP_RELEASE_WIF_PROVIDER":provider_path,"GCP_RELEASE_SERVICE_ACCOUNT":email}.items():
        if key in known and known[key]!=value:raise ValueError("Existing environment variable differs: "+key)
        if key not in known:command("gh","variable","set",key,"--env",ENV,"--repo",REPO,"--body",value)
    print("Publisher configured. Allow IAM propagation. Review release-tag protections and CI before initiating a signed build; no tag pushed or deployment performed.")

if __name__=="__main__":main()
