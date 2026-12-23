"""Bind explicitly approved OIDC subjects to existing department applications."""
import argparse
import json
import os
from pathlib import Path

from scripts.configure_department_budgets import local_url
from scripts.enterprise_lab_acceptance import PRIVATE, private_path, save
from scripts.onboard_departments import api
from scripts.prepare_gcp_features import DEPARTMENTS, tenants

ROLES={"tenant_admin","developer","viewer"}


def validate(rows):
    if not isinstance(rows,list) or not rows:
        raise ValueError("Provide a nonempty list of reviewed subject bindings")
    seen=set()
    for r in rows:
        if not isinstance(r,dict) or set(r)!={"department","role","subject"}:
            raise ValueError("Exactly department, role and subject required")
        subject=r["subject"]
        if r["department"] not in DEPARTMENTS or r["role"] not in ROLES or not isinstance(subject,str) or not 1<=len(subject)<=255 or subject!=subject.strip() or any(ord(c)<32 for c in subject):
            raise ValueError("Invalid subject binding")
        if subject in seen:
            raise ValueError("A subject can belong to only one tenant/role")
        seen.add(subject)
    return rows


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--mapping",type=Path,required=True)
    p.add_argument("--url",default="http://127.0.0.1:8000")
    p.add_argument("--credentials",type=Path,default=PRIVATE/"department_credentials")
    p.add_argument("--receipt",type=Path,default=PRIVATE/"oidc-binding-receipt.json")
    p.add_argument("--apply",action="store_true")
    a=p.parse_args()
    rows=validate(json.loads(private_path(a.mapping).read_text()))
    folder=private_path(a.credentials)
    tenant_ids=tenants(folder,sorted({r["department"] for r in rows}))
    base=local_url(a.url)
    if not a.apply:
        for d in sorted(tenant_ids):
            print(d+": "+str(sum(r["department"]==d for r in rows))+" reviewed bindings")
        print("Dry run; no identities changed")
        return
    bootstrap=os.getenv("BOOTSTRAP_TOKEN")
    if not bootstrap:
        p.error("BOOTSTRAP_TOKEN required")
    receipt=private_path(a.receipt)
    if receipt.exists():
        p.error("Existing receipt: review active bindings and use a new mapping/receipt for new subjects. Never blindly repeat.")
    evidence={"bindings":[]}
    save(receipt,evidence)
    for r in rows:
        department=r["department"]
        record=json.loads((folder/(department+".json")).read_text())
        admin=record["admin"]["token"]
        tenant=tenant_ids[department]
        app=record["app_id"]
        api(base,"GET","/v1/apps/"+app+"/documents",admin)
        binding=api(base,"POST","/v1/oidc-bindings",bootstrap,
                    {"tenant_id":tenant,"role":r["role"],"subject":r["subject"]})
        item={**r,"identity_id":binding["identity_id"],"application_granted":False}
        evidence["bindings"].append(item)
        save(receipt,evidence)
        if r["role"]!="tenant_admin":
            api(base,"PUT","/v1/apps/"+app+"/grants/"+item["identity_id"],admin,{})
        item["application_granted"]=True
        save(receipt,evidence)
        print(department+": "+r["role"]+" bound")
    print("Bindings created. Test actual access tokens and negative tenant checks before disabling password login.")


if __name__=="__main__":
    main()
