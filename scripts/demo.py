"""Run a real API workflow against a local instance; no paid provider required."""
import os
import uuid
import httpx

def main():
    root=os.getenv("PLATFORM_URL","http://127.0.0.1:8000")
    bootstrap=os.environ["BOOTSTRAP_TOKEN"]
    with httpx.Client(base_url=root,timeout=20,trust_env=False) as c:
        def call(method,path,token,body=None):
            result=c.request(method,path,headers={"Authorization":"Bearer "+token},json=body)
            result.raise_for_status()
            return result.json()
        a=call("POST","/v1/tenants",bootstrap,{"name":"Demo Finance"})["token"]
        b=call("POST","/v1/tenants",bootstrap,{"name":"Demo Operations"})["token"]
        dev=call("POST","/v1/identities",a,{"role":"developer"})["token"]
        aid=call("POST","/v1/apps",dev,{"name":"Finance assistant"})["id"]
        prefix="/v1/apps/"+aid
        doc=call("POST",prefix+"/documents",dev,{"title":"Synthetic travel policy","text":"Travel expenses are submitted within thirty days."})
        result=call("POST",prefix+"/query",dev,{"question":"When are travel expenses submitted?"})
        assert result["sources"][0]["document_id"]==doc["id"]
        assert c.get(prefix+"/documents",headers={"Authorization":"Bearer "+b}).status_code==404
        action=call("POST",prefix+"/actions",dev,{"title":"Investigate synthetic travel claim","idempotency_key":uuid.uuid4().hex})
        approved=call("POST","/v1/actions/"+action["id"]+"/approve",a)
        assert approved["state"]=="executed"
        print("Tenant isolation verified, evidence retrieved, approved synthetic ticket:",approved["ticket_id"])
        print("Usage:",call("GET","/v1/usage",a))
if __name__=="__main__": main()
