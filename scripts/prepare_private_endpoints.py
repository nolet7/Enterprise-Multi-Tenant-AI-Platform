"""Converge private DNS and TLS prerequisites from an approved, out-of-Git config.
Never issues certificates, creates a public zone, or overwrites conflicting records.
"""
import argparse
import base64
import ipaddress
import json
import re
from datetime import datetime, timezone, timedelta
from pathlib import Path

from scripts.activate_gcp_features import command
from scripts.complete_gcp_release import state, context_check
from scripts.enterprise_lab_acceptance import private_path, save, PRIVATE
from scripts.deploy_private_keycloak import validate, profile


def validate_config(c):
    if set(c) != {"domain", "zone", "identity", "tls"}:
        raise ValueError("Expected domain, zone, identity and tls")
    domain=c["domain"].rstrip(".")
    if not re.fullmatch(r"[a-z0-9-]+(?:\.[a-z0-9-]+){2,}",domain) or domain.endswith("example.com"):
        raise ValueError("Use an approved dedicated DNS subdomain")
    if not re.fullmatch(r"[a-z][a-z0-9-]{0,61}",c["zone"]):
        raise ValueError("Invalid managed zone")
    identity=validate(c["identity"])
    if identity["id_host"]!="id."+domain or identity["studio_host"]!="agents."+domain:
        raise ValueError("Identity and Studio must use exact approved zone hosts")
    if identity["ingress_class"]!="lsk-private" or identity["ingress_namespace"]!="lsk-ingress":
        raise ValueError("Only the dedicated private ingress is supported")
    if set(c["tls"])!={"identity","studio"} or any(set(v)!={"certificate","key"} for v in c["tls"].values()):
        raise ValueError("Provide separate certificate/key paths for each endpoint")
    return domain


def cert_pair(entry, host):
    from cryptography import x509
    from cryptography.hazmat.primitives import serialization
    cert=private_path(Path(entry["certificate"])).read_bytes()
    key=private_path(Path(entry["key"])).read_bytes()
    leaf=x509.load_pem_x509_certificate(cert)
    private=serialization.load_pem_private_key(key,password=None)
    enc=serialization.Encoding.DER; form=serialization.PublicFormat.SubjectPublicKeyInfo
    if leaf.public_key().public_bytes(enc,form)!=private.public_key().public_bytes(enc,form):
        raise ValueError("TLS key does not match certificate")
    names=leaf.extensions.get_extension_for_class(x509.SubjectAlternativeName).value.get_values_for_type(x509.DNSName)
    if host not in names and "*."+host.split(".",1)[1] not in names:
        raise ValueError("TLS certificate does not cover "+host)
    now=datetime.now(timezone.utc)
    if leaf.not_valid_before_utc>now or leaf.not_valid_after_utc<now+timedelta(days=7):
        raise ValueError("TLS certificate is not valid for at least seven more days")
    return {"tls.crt":base64.b64encode(cert).decode(),"tls.key":base64.b64encode(key).decode()}


def verified_ip(service, rules, region):
    if service["spec"].get("type")!="LoadBalancer" or service["metadata"].get("annotations",{}).get("networking.gke.io/load-balancer-type")!="Internal":
        raise ValueError("Expected controller-managed internal LoadBalancer")
    ips=[v.get("ip") for v in service.get("status",{}).get("loadBalancer",{}).get("ingress",[])]
    if len(ips)!=1 or not ips[0] or not ipaddress.IPv4Address(ips[0]).is_private:
        raise ValueError("Expected one private IPv4 address")
    matches=[r for r in rules if r.get("IPAddress")==ips[0] and r.get("loadBalancingScheme")=="INTERNAL" and r.get("region","").endswith("/"+region)]
    if len(matches)!=1:
        raise ValueError("Internal regional forwarding rule not confirmed")
    return ips[0]


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("phase",choices=("plan","apply")); p.add_argument("--project",required=True)
    p.add_argument("--config",type=Path,required=True); p.add_argument("--confirm-domain-and-tls",action="store_true")
    a=p.parse_args(); c=json.loads(private_path(a.config).read_text()); domain=validate_config(c)
    if a.phase=="apply" and not a.confirm_domain_and_tls:
        p.error("Confirm authority over dedicated DNS subdomain, trusted certificate chains and cost")
    s=state(a.project); ctx=context_check(s)
    def gc(*args): return command("gcloud",*args,"--project",a.project)
    def kub(*args,body=None): return command("kubectl","--context",ctx,*args,body=body)
    service=json.loads(kub("-n","lsk-ingress","get","service","lsk-private-ingress-traefik","-o","json"))
    rules=json.loads(gc("compute","forwarding-rules","list","--filter=loadBalancingScheme=INTERNAL","--format=json"))
    ip=verified_ip(service,rules,s["region"])
    cluster=json.loads(gc("container","clusters","describe",s["cluster_name"],"--region",s["region"],"--format=json"))
    network=cluster.get("network","").split("/")[-1]
    if network!="lsk-ai": raise ValueError("Unexpected private network")
    ns=s["namespace"]; i=c["identity"]
    pairs=[("lsk-identity",i["tls_secret"],i["id_host"],c["tls"]["identity"]),(ns,"lsk-platform-tls",i["studio_host"],c["tls"]["studio"])]
    prepared=[(n,secret,host,cert_pair(entry,host)) for n,secret,host,entry in pairs]
    # Verify zone/network ownership and records without overwriting other DNS data.
    zones=json.loads(gc("dns","managed-zones","list","--format=json")); same=[z for z in zones if z["name"]==c["zone"]]
    if any(z.get("dnsName")==domain+"." and z["name"]!=c["zone"] for z in zones): raise ValueError("Conflicting zone exists")
    if same:
        z=json.loads(gc("dns","managed-zones","describe",c["zone"],"--format=json"))
        networks=[n["networkUrl"].split("/")[-1] for n in z.get("privateVisibilityConfig",{}).get("networks",[])]
        if z.get("visibility")!="private" or z.get("dnsName")!=domain+"." or networks!=[network]: raise ValueError("Existing zone differs from approved private scope")
        records=json.loads(gc("dns","record-sets","list","--zone",c["zone"],"--format=json"))
    else: records=[]
    create=[]
    for _,_,host,_ in prepared:
        matching=[r for r in records if r["name"]==host+"." and r["type"] in ("A","AAAA","CNAME")]
        if matching and not (len(matching)==1 and matching[0]["type"]=="A" and matching[0]["rrdatas"]==[ip]): raise ValueError("Conflicting DNS record: "+host)
        if not matching: create.append(host)
    missing=[]
    for n,secret,host,data in prepared:
        old=kub("-n",n,"get","secret",secret,"--ignore-not-found","-o","json").strip()
        if old:
            existing=json.loads(old)
            if existing.get("type")!="kubernetes.io/tls" or existing.get("data")!=data: raise ValueError("Existing TLS differs; use separately reviewed rotation: "+host)
        else: missing.append({"apiVersion":"v1","kind":"Secret","metadata":{"name":secret,"namespace":n},"type":"kubernetes.io/tls","data":data})
    print("Verified internal ingress IP:",ip,"; zone:",domain,"; missing records:",len(create),"; missing TLS secrets:",len(missing))
    if a.phase=="plan": return
    if not same: gc("dns","managed-zones","create",c["zone"],"--description=LSK private enterprise access","--dns-name="+domain+".","--networks="+network,"--visibility=private")
    for host in create: gc("dns","record-sets","create",host+".","--zone="+c["zone"],"--type=A","--ttl=300","--rrdatas="+ip)
    for doc in missing: kub("create","-f","-",body=json.dumps(doc))
    save(PRIVATE/"keycloak-private.json",i); save(PRIVATE/"private-oidc.json",profile(i))
    save(PRIVATE/"private-endpoints.json",{"project":a.project,"ip":ip,"domain":domain,"private_records_configured":True,"tls_secrets_configured":True,"live_tls_verified":False})
    print("Private DNS and TLS Secrets configured; actual trust and connectivity still require live verification.")

if __name__=="__main__": main()
