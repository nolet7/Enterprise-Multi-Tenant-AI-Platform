"""Authorized local/sandbox-only HTTP load smoke. Creates synthetic tenants and data."""
import argparse
import asyncio
import json
import math
import os
import statistics
import time
from collections import Counter
from urllib.parse import urlparse
import httpx

def acceptance_failures(report, args):
    failures = []
    for argument, key, minimum in (("min_duration", "seconds", True), ("min_rps", "requests_per_second", True),
                                    ("max_p95_ms", "p95_ms", False), ("max_p99_ms", "p99_ms", False)):
        limit = getattr(args, argument, None)
        if limit is not None and (report[key] is None or (report[key] < limit if minimum else report[key] > limit)):
            failures.append(argument)
    return failures

async def run(args):
    if any(urlparse(url).hostname not in ("localhost","127.0.0.1","::1") for url in [args.url,args.secondary_url or args.url]):
        raise SystemExit("Use an authorized disposable lab via local port-forward. Live endpoints are disabled.")
    sustained=getattr(args,"confirm_sustained",False)
    for name in ("min_duration", "min_rps", "max_p95_ms", "max_p99_ms"):
        value = getattr(args, name, None)
        if value is not None and (not math.isfinite(value) or value <= 0):
            raise SystemExit("Acceptance thresholds must be finite and positive")
    if getattr(args,"min_duration",None) and (not args.duration or args.min_duration > args.duration):
        raise SystemExit("Minimum duration requires a sufficient --duration")
    if not 1 <= args.tenants <= 100 or not 1 <= args.concurrency <= 100 or not 1 <= args.requests <= (1000000 if sustained else 100000):
        raise SystemExit("Invalid load limits")
    if args.noisy_share and args.tenants<2: raise SystemExit("Noisy scenario needs at least two tenants")
    if not 0<=args.noisy_share<1 or args.duration<0 or args.duration>(3600 if sustained else 300): raise SystemExit("Invalid scenario")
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
        quiet_codes=Counter(); noisy_codes=Counter()
        evidence_errors=0
        tasks=iter(range(args.requests))
        start=time.perf_counter()
        async def worker():
            nonlocal evidence_errors
            for i in tasks:
                if args.duration and time.perf_counter()-start>=args.duration: break
                noisy=bool(args.noisy_share and ((i*7919)%1000)/1000<args.noisy_share)
                index=0 if noisy else (1+i%(len(fixtures)-1) if args.noisy_share and len(fixtures)>1 else i%len(fixtures))
                token,path,document=fixtures[index]
                replica=args.secondary_url if args.secondary_url and i%2 else args.url
                scenario_codes=noisy_codes if noisy else quiet_codes
                request_start=time.perf_counter()
                try:
                    r=await client.post(replica.rstrip("/")+path+"/query",headers={"Authorization":"Bearer "+token},json={"question":"When are travel claims filed?","max_tokens":64})
                    codes[str(r.status_code)]+=1
                    scenario_codes[str(r.status_code)]+=1
                    if r.status_code==200 and document not in [s["document_id"] for s in r.json()["sources"]]:
                        evidence_errors+=1
                except httpx.HTTPError:
                    codes["network_error"]+=1
                    scenario_codes["network_error"]+=1
                finally:
                    latencies.append((time.perf_counter()-request_start)*1000)
        start=time.perf_counter()
        await asyncio.gather(*(worker() for _ in range(args.concurrency)))
        duration=time.perf_counter()-start
        sorted_ms=sorted(latencies)
        def percentile(p): return round(sorted_ms[min(len(sorted_ms)-1,int((len(sorted_ms)-1)*p))],2) if sorted_ms else None
        report={"tenants":args.tenants,"requests":len(latencies),"concurrency":args.concurrency,
                "responses":dict(codes),"quiet_responses":dict(quiet_codes),"noisy_responses":dict(noisy_codes),"evidence_errors":evidence_errors,"seconds":round(duration,3),
                "requests_per_second":round(len(latencies)/duration,2),"p50_ms":percentile(.5),"p95_ms":percentile(.95),"p99_ms":percentile(.99)}
        report["acceptance_threshold_failures"] = acceptance_failures(report, args)
        print(json.dumps(report,indent=2))
        if report["acceptance_threshold_failures"] or not latencies or evidence_errors or (args.noisy_share and (quiet_codes.get("200",0)!=sum(quiet_codes.values()) or any(k not in ("200","429") for k in noisy_codes) or noisy_codes.get("429",0)==0)) or (not args.noisy_share and codes.get("200")!=len(latencies)):
            raise SystemExit(1)

if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--url",default="http://127.0.0.1:8000")
    parser.add_argument("--secondary-url")
    parser.add_argument("--confirm-sustained",action="store_true",help="Confirm a disposable authorized lab for up to 60 minutes and 1M requests")
    parser.add_argument("--duration",type=float,default=0,help="stop after seconds or request cap")
    parser.add_argument("--min-duration",type=float,help="Fail if measured duration is shorter than this many seconds")
    parser.add_argument("--min-rps",type=float,help="Fail below approved minimum requests/sec")
    parser.add_argument("--max-p95-ms",type=float,help="Fail above approved p95 latency")
    parser.add_argument("--max-p99-ms",type=float,help="Fail above approved p99 latency")
    parser.add_argument("--noisy-share",type=float,default=0,help="fraction of traffic aimed at tenant zero; expects 429s only there")
    parser.add_argument("--tenants",type=int,default=20)
    parser.add_argument("--requests",type=int,default=500)
    parser.add_argument("--concurrency",type=int,default=20)
    asyncio.run(run(parser.parse_args()))
