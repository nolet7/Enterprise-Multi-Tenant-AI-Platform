"""Pin, render and deploy a dedicated private Traefik controller; no public listeners."""
import argparse
import ipaddress
import json
import re
from pathlib import Path
import tempfile

from scripts.activate_gcp_features import command
from scripts.complete_gcp_release import state, context_check, stream

NAME="lsk-private-ingress"
NS="lsk-ingress"
CLASS="lsk-private"
REPO="https://traefik.github.io/charts"
ANNOTATION="networking.gke.io/load-balancer-type"


def values(cidrs):
    nets=[ipaddress.ip_network(c,strict=True) for c in cidrs]
    approved=[ipaddress.ip_network(c) for c in ("10.0.0.0/8","172.16.0.0/12","192.168.0.0/16")]
    if not nets or any(n.version!=4 or not any(n.subnet_of(a) for a in approved) for n in nets):
        raise ValueError("Explicit RFC1918 VPC/client CIDRs required")
    return {"deployment":{"replicas":2},"ingressClass":{"enabled":True,"name":CLASS,"isDefaultClass":False},
            "providers":{"kubernetesCRD":{"enabled":False},"kubernetesIngress":{"enabled":True,
                "ingressClass":CLASS,"namespaces":["lsk-platform","lsk-identity"]}},
            "api":{"dashboard":False},"ingressRoute":{"dashboard":{"enabled":False}},
            "ports":{"web":{"expose":{"default":False}},"websecure":{"expose":{"default":True},
                "forwardedHeaders":{"insecure":False},"proxyProtocol":{"insecure":False}}},
            "service":{"annotations":{ANNOTATION:"Internal"},
                       "spec":{"type":"LoadBalancer","loadBalancerSourceRanges":[str(n) for n in nets]}},
            "resources":{"requests":{"cpu":"100m","memory":"128Mi"},
                         "limits":{"cpu":"1","memory":"512Mi"}}}


def validate_render(objects,cidrs):
    services=[d for d in objects if d.get("kind")=="Service"]
    if not services:
        raise ValueError("No services rendered")
    listeners=[]
    for svc in services:
        spec=svc["spec"]
        if spec.get("externalIPs") or spec.get("type")=="NodePort":
            raise ValueError("Public/NodePort service refused")
        if spec.get("type")=="LoadBalancer":
            if svc["metadata"].get("annotations",{}).get(ANNOTATION)!="Internal":
                raise ValueError("Non-internal load balancer refused")
            if set(spec.get("loadBalancerSourceRanges",[]))!=set(cidrs) or {p["port"] for p in spec["ports"]}!={443}:
                raise ValueError("Unexpected source ranges or listener ports")
            listeners.append(svc)
    if len(listeners)!=1:
        raise ValueError("Expected exactly one internal HTTPS listener")
    classes=[x for x in objects if x.get("kind")=="IngressClass"]
    if len(classes)!=1 or classes[0]["metadata"]["name"]!=CLASS or classes[0]["metadata"].get("annotations",{}).get("ingressclass.kubernetes.io/is-default-class")=="true":
        raise ValueError("Expected one dedicated non-default class")
    for d in objects:
        if d.get("kind") in ("Deployment","DaemonSet","StatefulSet"):
            spec=d["spec"]["template"]["spec"]
            if spec.get("hostNetwork") or any(p.get("hostPort") for c in spec["containers"] for p in c.get("ports",[])):
                raise ValueError("Host network/port refused")
    return listeners[0]["metadata"]["name"]


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("phase",choices=["plan","deploy"])
    p.add_argument("--project",required=True)
    p.add_argument("--chart-version",required=True)
    p.add_argument("--source-cidr",action="append",required=True)
    p.add_argument("--apply",action="store_true")
    p.add_argument("--confirm-costs",action="store_true")
    a=p.parse_args()
    if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+",a.chart_version):
        p.error("Pin a reviewed exact chart version")
    v=values(a.source_cidr)
    import yaml
    with tempfile.TemporaryDirectory() as tmp:
        f=Path(tmp)/"values.json"
        f.write_text(json.dumps(v),encoding="utf-8")
        args=["traefik","--repo",REPO,"--version",a.chart_version,"-n",NS,"-f",str(f)]
        output=command("helm","template",NAME,*args)
        service=validate_render([d for d in yaml.safe_load_all(output) if d],v["service"]["spec"]["loadBalancerSourceRanges"])
        print("Validated dedicated private HTTPS service:",service)
        if a.phase=="plan":
            print(json.dumps(v,indent=2))
            print("No resources changed. Review upstream image, chart, source ranges and recurring cloud charges.")
            return
        if not a.apply or not a.confirm_costs:
            p.error("Explicit --apply --confirm-costs required")
        s=state(a.project)
        ctx=context_check(s)
        existing=command("kubectl","--context",ctx,"get","ingressclass",CLASS,"--ignore-not-found","-o","name").strip()
        if existing:
            raise ValueError("Existing class: do not take over controller")
        stream("helm","--kube-context",ctx,"upgrade","--install",NAME,*args,
               "--create-namespace","--atomic","--wait","--timeout","10m")
        print(command("kubectl","--context",ctx,"-n",NS,"get","service",service,
                      "-o","jsonpath={.status.loadBalancer.ingress}"))
        print("Verify private IP, trusted HTTPS, DNS and client network before deploying Keycloak.")

if __name__=="__main__":
    main()
