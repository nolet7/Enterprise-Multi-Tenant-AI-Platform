"""Manage operator-approved Cloud Monitoring email alert policies for the GKE lab.

Does not modify Helm Rules, IAM, application releases or Alertmanager. Cloud
Monitoring policies are a separate notification path for the existing rules.
"""
import argparse
import datetime as dt
import json
import re
import time
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from scripts.activate_gcp_features import command
from scripts.complete_gcp_release import state, context_check
from scripts.deploy_grafana_gcp import scope_expression, metric_scope

OWNER = "lsk-alert-automation"
TEST = "LSK notification delivery test"
ROOT = "https://monitoring.googleapis.com/v3/"
ALERTS = {"LSKPlatformHighErrorRate","LSKPlatformLatency","LSKFinOpsUncertainCharge",
          "LSKFinOpsBudget","LSKProviderThrottled"}

class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):
        return None

HTTP = build_opener(ProxyHandler({}),NoRedirect())

def api(token,method,path,body=None):
    if not path.startswith("projects/") or ".." in path:
        raise ValueError("Invalid Monitoring resource path")
    try:
        with HTTP.open(Request(ROOT+path,method=method,
                     data=json.dumps(body).encode() if body is not None else None,
                     headers={"Authorization":"Bearer "+token,"Content-Type":"application/json"}),timeout=40) as r:
            return json.load(r)
    except HTTPError as e:
        raise RuntimeError(f"Cloud Monitoring {method} {path.split('?')[0]}: HTTP {e.code}") from None

def collection(call,path,field):
    result=[]
    next_token=None
    while True:
        page=call("GET",path+("?"+urlencode({"pageToken":next_token}) if next_token else ""))
        result.extend(page.get(field,[]))
        next_token=page.get("nextPageToken")
        if not next_token:
            return result

def duration(value):
    match=re.fullmatch(r"(\d+)([smh])",value)
    if not match:
        raise ValueError("Unsupported alert duration: "+value)
    return str(int(match[1])*{"s":1,"m":60,"h":3600}[match[2]])+"s"

def labels(s,kind):
    return {"managed_by":OWNER,"cluster":s["cluster_name"],"kind":kind}

def policy(s,name,expr,period,hold,severity,summary,channel,kind="runtime"):
    return {"displayName":s["cluster_name"]+" "+name,"enabled":True,"combiner":"OR",
            "userLabels":labels(s,kind),
            "documentation":{"content":summary,"mimeType":"text/markdown"},
            "notificationChannels":[channel],
            "conditions":[{"displayName":name,"conditionPrometheusQueryLanguage":{
                "query":expr,"duration":hold,"evaluationInterval":period,
                "labels":{"severity":severity},"ruleGroup":"lsk-platform","alertRule":name.replace(" ","_")}}]}

def desired(s,rules,channel):
    result=[]
    scope=metric_scope(s)
    for group in rules["spec"]["groups"]:
        for rule in group["rules"]:
            name=rule.get("alert")
            if name not in ALERTS:
                raise ValueError("Unexpected rule: "+str(name))
            expr=scope_expression(rule["expr"],scope)
            if expr==rule["expr"]:
                raise ValueError("No recognized platform metric in "+name)
            result.append(policy(s,name,expr,duration(group["interval"]),duration(rule.get("for","0s")),
                                 rule["labels"]["severity"],rule["annotations"]["summary"],channel))
    if len(result)!=len(ALERTS) or {p["conditions"][0]["displayName"] for p in result}!=ALERTS:
        raise ValueError("Unexpected managed rule inventory")
    return result

def test_policy(s,channel,now=None):
    # A normal healthy scrape triggers a clearly labeled test, only within five minutes.
    deadline=int(time.time() if now is None else now)+300
    expr="(sum(up{"+metric_scope(s)+"} == 1) > 0) and on() (vector(time()) < "+str(deadline)+")"
    p=policy(s,TEST,expr,"30s","0s","info",
             "Intentional operator notification test, not a platform outage. Condition expires automatically after five minutes.",
             channel,"test")
    return p

def exact_match(existing,want):
    if any(existing.get(k)!=want[k] for k in ("displayName","enabled","combiner","userLabels","notificationChannels")):
        return False
    actual=existing.get("conditions",[])
    if len(actual)!=1:
        return False
    a=actual[0].get("conditionPrometheusQueryLanguage",{})
    b=want["conditions"][0]["conditionPrometheusQueryLanguage"]
    # REST may omit a default zero duration.
    return all(a.get(k,"0s" if k=="duration" else None)==v for k,v in b.items())

def find_owned(items,s,kind):
    return [x for x in items if x.get("userLabels",{})==labels(s,kind)]

def channel_for(call,base,s,email=None,create=False):
    channels=collection(call,base+"/notificationChannels","notificationChannels")
    owned=find_owned(channels,s,"email")
    if len(owned)>1:
        raise ValueError("Multiple managed email channels; inspect before proceeding")
    if not owned:
        if not create:
            raise ValueError("No managed email channel; run apply first")
        if not email or not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+",email):
            raise ValueError("Supply a valid approved recipient")
        channel=call("POST",base+"/notificationChannels",{"type":"email",
            "displayName":s["cluster_name"]+" LSK operator email","labels":{"email_address":email},
            "userLabels":labels(s,"email"),"enabled":True})
    else:
        channel=owned[0]
        if email and channel.get("labels",{}).get("email_address")!=email:
            raise ValueError("Existing managed channel has a different address; inspect manually")
    if not channel.get("enabled",True) or channel.get("type")!="email":
        raise ValueError("Managed channel not enabled or not email")
    if channel.get("verificationStatus")=="UNVERIFIED":
        raise ValueError("Verify channel in Cloud Monitoring before attaching policies")
    return channel["name"]

def report(s,checks):
    evidence={"observed_at":dt.datetime.now(dt.timezone.utc).isoformat(),"project":s["project_id"],**checks}
    filename="alert-notification-receipt.json" if "test_policy_removed" in checks else "alert-verification.json"
    p=Path.home()/".lsk-ai"/filename
    p.parent.mkdir(exist_ok=True)
    p.write_text(json.dumps(evidence,indent=2),encoding="utf-8")
    print(json.dumps(evidence,indent=2))

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("phase",choices=["plan","apply","verify","test","finish-test"])
    p.add_argument("--project",required=True)
    p.add_argument("--apply",action="store_true",help="Explicitly authorize this cloud mutation (may send alert emails)")
    p.add_argument("--received",action="store_true",help="Operator independently received the test notification")
    a=p.parse_args()
    if a.phase in ("apply","test","finish-test") and not a.apply:
        p.error("Explicit --apply required")
    if a.received and a.phase!="finish-test":
        p.error("--received is only accepted for finish-test")
    s=state(a.project)
    ctx=context_check(s)
    rules=json.loads(command("kubectl","--context",ctx,"-n",s["namespace"],"get","rules","lsk-platform-alerts","-o","json"))
    if a.phase=="plan":
        print(json.dumps({"project":a.project,"policies":desired(s,rules,"APPROVED_EMAIL_CHANNEL"),
                          "existing_helm_rules_unchanged":True,"notification_delivery_verified":False},indent=2))
        return
    token=command("gcloud","auth","print-access-token").strip()
    call=lambda method,path,body=None:api(token,method,path,body)
    base="projects/"+a.project
    path=base+"/alertPolicies"
    items=collection(call,path,"alertPolicies")
    if a.phase=="finish-test":
        found=find_owned(items,s,"test")
        if len(found)!=1 or found[0]["displayName"]!=s["cluster_name"]+" "+TEST:
            raise ValueError("Expected exactly one managed test policy; inspect manually")
        policy_id=found[0]["name"]
        call("DELETE",policy_id)
        report(s,{"test_policy_removed":True,"test_policy_id":policy_id,
                  "alert_notification_delivery_verified":bool(a.received),
                  "evidence_type":"operator receipt attestation; not API delivery proof"})
        return
    email=input("Approved on-call email address (used for real notifications): ").strip() if a.phase=="apply" else None
    if a.phase=="apply" and not email:
        raise ValueError("An explicitly approved email address is required")
    channel=channel_for(call,base,s,email=email,create=a.phase=="apply")
    want=desired(s,rules,channel)
    existing=find_owned(items,s,"runtime")
    if len({x["displayName"] for x in existing})!=len(existing):
        raise ValueError("Duplicate managed policies; inspect before proceeding")
    found={x["displayName"]:x for x in existing}
    if set(found)-{x["displayName"] for x in want}:
        raise ValueError("Unexpected managed policies; inspect before proceeding")
    # Check drift before any policy creation; never silently change existing routing.
    for obj in want:
        old=found.get(obj["displayName"])
        if old and not exact_match(old,obj):
            raise ValueError("Managed policy drift: "+obj["displayName"])
    if a.phase=="apply":
        for obj in want:
            if obj["displayName"] not in found:
                call("POST",path,obj)
                print("Created "+obj["displayName"])
        print("Configured notification channel and five scoped policies. Run verify next.")
        return
    if len(found)!=len(want):
        raise ValueError("Managed alert policies incomplete; run apply")
    if a.phase=="test":
        tests=find_owned(items,s,"test")
        if tests:
            raise ValueError("A managed test already exists; finish-test before another")
        new=call("POST",path,test_policy(s,channel))
        print("Intentional test policy created:",new["name"])
        print("Wait for email. Condition expires after five minutes; run finish-test to remove it.")
        return
    report(s,{"notification_channel_configured":True,"runtime_policies_match":len(want),
              "alert_notification_delivery_verified":False,
              "scope":"configuration checks only; actual email receipt requires finish-test --received"})

if __name__=="__main__":
    main()
