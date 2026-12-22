"""Authorized local/sandbox-only HTTP load smoke. Creates synthetic tenants and data."""
import argparse
import asyncio
import json
import os
import statistics
import time
from collections import Counter
from urllib.parse import urlparse
import httpx

async def run(args):
    if urlparse(args.url).hostname not in ("localhost","127.0.0.1","::1"):
        raise SystemExit("Use an authorized disposable lab via local port-forward. Live endpoints are disabled.")
    if not 1 <= args.tenants <= 100 or not 1 <= args.concurrency <= 100 or not 1 <= args.requests <= 100000:
        raise SystemExit("Invalid load limits")
    bootstrap=os.environ["BOOTSTRAP_TOKEN"]
    async with httpx.AsyncClient(base_url=args.url,timeout=20,trust_env=False,limits=httpx.Limits(max_connections=args.concurrency,max_keepalive_connections=args.concurrency)) as client:
        async def post(path,token,body):
            response=await client.post(path,headers={"Authorization":"Bearer "+token},json=body)
            response.raise_for_status()
            return response.json()
        fixtures=[]
        for i in range(args.tenants):
            t=await post("/v1/tenants",bootstrap,{"name":f"Load smoke {i}","daily_budget":100000000})
            token=t["token"]
            a=await post("/v1/apps",token,{"name":"Synthetic policy"})
            path="/v1/apps/"+a["id"]
            d=await post(path+"/documents",token,{"title":"Travel policy","text":f"Travel claims must be filed within thirty days. Synthetic record {i}."})
            fixtures.append((token,path,d["id"]))
        if len(fixtures)>1:
            denied=await client.post(fixtures[0][1]+"/query",headers={"Authorization":"Bearer "+fixtures[1][0]},json={"question":"travel"})
            assert denied.status_code==404
        latencies=[]
        codes=Counter()
        evidence_errors=0
        tasks=iter(range(args.requests))
        async def worker():
            nonlocal evidence_errors
            for i in tasks:
                token,path,document=fixtures[i%len(fixtures)]
                start=time.perf_counter()
                try:
                    r=await client.post(path+"/query",headers={"Authorization":"Bearer "+token},json={"question":"When are travel claims filed?","max_tokens":64})
                    codes[str(r.status_code)]+=1
                    if r.status_code==200 and document not in [s["document_id"] for s in r.json()["sources"]]:
                        evidence_errors+=1
                except httpx.HTTPError:
                    codes["network_error"]+=1
                finally:
                    latencies.append((time.perf_counter()-start)*1000)
        start=time.perf_counter()
        await asyncio.gather(*(worker() for _ in range(args.concurrency)))
        duration=time.perf_counter()-start
        sorted_ms=sorted(latencies)
        def percentile(p): return round(sorted_ms[min(len(sorted_ms)-1,int((len(sorted_ms)-1)*p))],2)
        report={"tenants":args.tenants,"requests":args.requests,"concurrency":args.concurrency,
                "responses":dict(codes),"evidence_errors":evidence_errors,"seconds":round(duration,3),
                "requests_per_second":round(args.requests/duration,2),"p50_ms":percentile(.5),"p95_ms":percentile(.95),"p99_ms":percentile(.99)}
        print(json.dumps(report,indent=2))
        if codes.get("200")!=args.requests or evidence_errors:
            raise SystemExit(1)

if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--url",default="http://127.0.0.1:8000")
    parser.add_argument("--tenants",type=int,default=20)
    parser.add_argument("--requests",type=int,default=500)
    parser.add_argument("--concurrency",type=int,default=20)
    asyncio.run(run(parser.parse_args()))
