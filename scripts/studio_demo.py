"""Provision a disposable local departmental studio, and show one-time demo credentials."""
import os
from urllib.parse import urlparse
import httpx

def main():
    url=os.getenv("PLATFORM_URL","http://127.0.0.1:8000")
    if urlparse(url).hostname not in {"127.0.0.1","localhost","::1"}: raise SystemExit("Local disposable instance only")
    with httpx.Client(base_url=url,timeout=30,trust_env=False) as client:
        def call(method,path,token,data=None):
            r=client.request(method,path,headers={"Authorization":"Bearer "+token},json=data)
            r.raise_for_status()
            return r.json()
        admin=call("POST","/v1/tenants",os.environ["BOOTSTRAP_TOKEN"],{"name":"Demo Enterprise Risk","daily_budget":1000000})["token"]
        dev=call("POST","/v1/identities",admin,{"role":"developer"})
        viewer=call("POST","/v1/identities",admin,{"role":"viewer"})
        aid=call("POST","/v1/apps",dev["token"],{"name":"Risk Intelligence"})["id"]
        root="/v1/apps/"+aid
        call("PUT",root+"/grants/"+viewer["identity_id"],admin)
        call("POST",root+"/documents",dev["token"],{"title":"Synthetic operational risk policy","text":"An operational risk incident must be reported to the Enterprise Risk team within one business day. Escalate suspected material incidents for human review."})
        agent=call("POST",root+"/agents",dev["token"],{"name":"Enterprise Risk Copilot","spec":{"description":"Synthetic operational risk policy assistant","instructions":"Answer concisely using approved risk policy evidence.","model":"local-evidence","workflow":"ticket_proposal","max_tokens":512,"tests":[{"question":"Operational risk incident reporting deadline","expect_sources":True,"answer_contains":"one business day"},{"question":"Astronomy telescope galaxy","expect_sources":False}]}})
        path=root+"/agents/"+agent["id"]
        ev=call("POST",path+"/versions/1/evaluate",dev["token"])
        if ev["state"]!="passed": raise RuntimeError("Demo evaluation failed")
        for env in ("development","staging","production"):
            release=call("POST",path+"/releases",dev["token"],{"version":1,"environment":env,"expected_revision":0})
        call("POST",path+"/releases/"+release["id"]+"/review",admin,{"decision":"approve"})
        print("Open",url,"and use one of these local demo credentials. Keep them private; never commit them.")
        print("Department administrator:",admin)
        print("Agent developer:",dev["token"])
        print("Agent consumer:",viewer["token"])
if __name__=="__main__":main()
