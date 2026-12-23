"""Correlate future ledger entries with authoritative OpenRouter generation charges."""
import argparse
import json
import os
import re
from datetime import datetime, timezone
from decimal import Decimal, ROUND_UP
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request
from urllib.error import HTTPError, URLError
from scripts.configure_department_budgets import HTTP, local_url, api
from scripts.prepare_gcp_features import ROOT, DEPARTMENTS, tenants

def confirmed_micros(event, generation):
    if generation.get("id") != event["generation_id"] or generation.get("model") != event["model"]:
        raise ValueError("Provider identity/model mismatch")
    value=generation.get("total_cost")
    if isinstance(value,bool) or value is None:
        raise ValueError("Missing provider cost")
    amount=Decimal(str(value))
    if not amount.is_finite() or not 0<=amount<=Decimal("1000000000"):
        raise ValueError("Invalid provider cost")
    return int((amount*1000000).to_integral_value(rounding=ROUND_UP))

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--department",required=True,choices=(*DEPARTMENTS,"maint"))
    p.add_argument("--month",default=datetime.now(timezone.utc).strftime("%Y-%m"))
    p.add_argument("--credentials",type=Path,default=Path.home()/".lsk-ai/department_credentials")
    p.add_argument("--url",default="http://127.0.0.1:8000")
    p.add_argument("--apply",action="store_true")
    a=p.parse_args()
    if not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])",a.month): p.error("Invalid month")
    directory=a.credentials.expanduser().resolve()
    if directory.is_relative_to(ROOT): p.error("Credentials must remain outside Git")
    tenant=tenants(directory,[a.department])[a.department]
    record=json.loads((directory/f"{a.department}.json").read_text())
    provider_key=os.environ.get("OPENROUTER_API_KEY")
    bootstrap=os.environ.get("BOOTSTRAP_TOKEN")
    if not provider_key or (a.apply and not bootstrap): p.error("Read required keys securely from Secret Manager")
    base=local_url(a.url)
    after=""
    events=[]
    while True:
        batch=api(base,"/v1/finops/events?"+urlencode({"month":a.month,"after":after,"limit":100}),record["admin"]["token"])
        events.extend(batch)
        if len(batch)<100: break
        after=batch[-1]["id"]
        if len(events)>=10000: p.error("Too many events for one run; use a narrower scope or reviewed batch job")
    seen={}
    for e in events:
        gen=e.get("generation_id")
        if gen: seen[gen]=seen.get(gen,0)+1
    matched=skipped=0
    for e in events:
        if e["route"]!="openrouter-gemini-flash-lite" or e["state"]=="reconciled": continue
        gen=e.get("generation_id")
        if e["state"]=="reserved" or not isinstance(gen,str) or not re.fullmatch(r"gen-[A-Za-z0-9_-]{1,90}",gen) or seen[gen]!=1:
            skipped+=1
            continue
        try:
            request=Request("https://openrouter.ai/api/v1/generation?"+urlencode({"id":gen}),
                            headers={"Authorization":"Bearer "+provider_key})
            with HTTP.open(request,timeout=30) as response:
                data=json.load(response,parse_float=Decimal)["data"]
            amount=confirmed_micros(e,data)
        except (HTTPError,URLError,ValueError,KeyError,ArithmeticError,TimeoutError):
            skipped+=1
            continue
        if a.apply:
            path=f"/v1/tenants/{tenant}/finops/events/{e['id']}/reconcile"
            request=Request(base+path,method="POST",headers={"Authorization":"Bearer "+bootstrap,"Content-Type":"application/json"},
                            data=json.dumps({"confirmed_micros":amount,"reference":gen}).encode())
            with HTTP.open(request,timeout=30) as response: json.load(response)
        matched+=1
        print(f"{e['id']}: {amount} microUSD; "+("reconciled" if a.apply else "preview"))
    print(f"Matched {matched}; left {skipped} untouched. Provider lookup is not a monthly invoice.")

if __name__=="__main__": main()
