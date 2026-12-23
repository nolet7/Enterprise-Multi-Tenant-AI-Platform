"""Render and optionally deploy private Keycloak behind an approved ingress.

No public load balancer, database provisioning, credential creation or platform
cutover. Requires a dedicated PostgreSQL database, verified TLS and private DNS.
"""
import argparse
import json
import re
from pathlib import Path

from scripts.activate_gcp_features import command
from scripts.complete_gcp_release import state, context_check
from scripts.run_private_identity_lab import realm

NS="lsk-identity"
NAME="lsk-keycloak"


def validate(c):
    expected={"id_host","studio_host","ingress_class","ingress_namespace","tls_secret",
              "database_secret","bootstrap_secret","image"}
    direct=expected|{"database_host"}
    proxy=expected|{"cloud_sql_connection","proxy_image","service_account"}
    if set(c) not in (direct,proxy):
        raise ValueError("Supply exact private identity prerequisites")
    for k in ("id_host","studio_host"):
        if not re.fullmatch(r"[a-z0-9][a-z0-9.-]+\.[a-z]{2,63}",c[k]) or c[k].endswith("example.com"):
            raise ValueError("Supply approved private DNS name: "+k)
    if "database_host" in c:
        if not re.fullmatch(r"[a-z0-9][a-z0-9.-]+\.[a-z0-9]+",c["database_host"]):
            raise ValueError("Supply private database certificate DNS hostname")
    else:
        if not re.fullmatch(r"[a-z][a-z0-9-]{4,28}[a-z0-9]:[a-z0-9-]+:[a-z][a-z0-9-]+",c["cloud_sql_connection"]):
            raise ValueError("Supply approved Cloud SQL connection name")
        if not re.fullmatch(r"(?:(?:gcr\.io/cloud-sql-connectors|us-docker\.pkg\.dev/cloudsql-proxy|us-docker\.pkg\.dev/cloud-sql-connectors/cloud-sql-proxy)/cloud-sql-proxy)@sha256:[0-9a-f]{64}",c["proxy_image"]):
            raise ValueError("Pin official Cloud SQL Auth Proxy image digest")
        if c["service_account"]!="lsk-keycloak":
            raise ValueError("Dedicated lsk-keycloak Kubernetes service account required")
    if c["id_host"]==c["studio_host"]:
        raise ValueError("Identity and Studio hostnames must differ")
    for k in ("ingress_class","ingress_namespace","tls_secret","database_secret","bootstrap_secret"):
        if not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?",c[k]):
            raise ValueError("Invalid Kubernetes name: "+k)
    if c["ingress_class"] in {"gce","gce-internal","nginx","traefik"}:
        raise ValueError("Use a dedicated, explicitly reviewed private ingress class, not a default controller")
    if not re.fullmatch(r"quay\.io/keycloak/keycloak@sha256:[0-9a-f]{64}",c["image"]):
        raise ValueError("Pin approved Keycloak image digest from upstream registry")
    return c


def objects(c):
    c=validate(c)
    labels={"app.kubernetes.io/name":NAME}
    def obj(api,kind,name,**kwargs):
        return {"apiVersion":api,"kind":kind,"metadata":{"name":name,"namespace":NS,"labels":labels},**kwargs}
    def secret_env(env,secret,key):
        return {"name":env,"valueFrom":{"secretKeyRef":{"name":secret,"key":key}}}
    def env(name,value):
        return {"name":name,"value":value}
    # Direct mode verifies the database hostname. Proxy mode uses only loopback,
    # with encrypted and authenticated Cloud SQL transport handled by each pod's
    # connector. Neither mode shares platform DB credentials.
    proxy_mode="cloud_sql_connection" in c
    db_env=([env("KC_DB_URL","jdbc:postgresql://127.0.0.1:5432/keycloak?sslmode=disable")] if proxy_mode else
            [env("KC_TRUSTSTORE_PATHS","/dbca/ca.crt"),
             env("KC_DB_URL","jdbc:postgresql://"+c["database_host"]+":5432/keycloak?sslmode=verify-full&sslrootcert=/dbca/ca.crt")])
    container={"name":"keycloak","image":c["image"],"args":["start","--import-realm"],
        "ports":[{"name":"http","containerPort":8080},{"name":"health","containerPort":9000}],
        "env":[env("KC_DB","postgres"),env("KC_HOSTNAME","https://"+c["id_host"]),
               env("KC_HTTP_ENABLED","true"),env("KC_PROXY_HEADERS","xforwarded"),
               env("KC_HEALTH_ENABLED","true"),env("KC_METRICS_ENABLED","true"),
               *db_env,
               secret_env("KC_DB_USERNAME",c["database_secret"],"username"),
               secret_env("KC_DB_PASSWORD",c["database_secret"],"password"),
               secret_env("KC_BOOTSTRAP_ADMIN_USERNAME",c["bootstrap_secret"],"username"),
               secret_env("KC_BOOTSTRAP_ADMIN_PASSWORD",c["bootstrap_secret"],"password")],
        "resources":{"requests":{"cpu":"250m","memory":"768Mi"},"limits":{"cpu":"2","memory":"2Gi"}},
        "securityContext":{"allowPrivilegeEscalation":False,"capabilities":{"drop":["ALL"]}},
        "volumeMounts":[{"name":"realm","mountPath":"/opt/keycloak/data/import","readOnly":True},
                        *([] if proxy_mode else [{"name":"dbca","mountPath":"/dbca","readOnly":True}])],
        "startupProbe":{"httpGet":{"path":"/health/started","port":"health"},"periodSeconds":5,"failureThreshold":60},
        "readinessProbe":{"httpGet":{"path":"/health/ready","port":"health"},"periodSeconds":10},
        "livenessProbe":{"httpGet":{"path":"/health/live","port":"health"},"periodSeconds":15}}
    sidecar={"name":"cloud-sql-proxy","image":c["proxy_image"],"restartPolicy":"Always",
             "args":["--private-ip","--structured-logs","--address=127.0.0.1","--port=5432",
                     "--health-check","--http-address=0.0.0.0","--http-port=9090",c["cloud_sql_connection"]],
             "startupProbe":{"httpGet":{"path":"/startup","port":9090},"periodSeconds":5,"failureThreshold":30},
             "securityContext":{"runAsNonRoot":True,"runAsUser":65532,"allowPrivilegeEscalation":False,"capabilities":{"drop":["ALL"]}},
             "resources":{"requests":{"cpu":"100m","memory":"128Mi"},"limits":{"cpu":"1","memory":"512Mi"}}} if proxy_mode else None
    return [
        obj("v1","ConfigMap",NAME+"-realm",data={"lsk-enterprise-realm.json":json.dumps(realm("https://"+c["studio_host"]+"/"))}),
        obj("networking.k8s.io/v1","NetworkPolicy",NAME+"-ingress",spec={
            "podSelector":{"matchLabels":labels},"policyTypes":["Ingress"],
            "ingress":[{"from":[{"namespaceSelector":{"matchLabels":{"kubernetes.io/metadata.name":c["ingress_namespace"]}}}],
                        "ports":[{"protocol":"TCP","port":8080}]},
                       {"from":[{"podSelector":{"matchLabels":labels}}],
                        "ports":[{"protocol":"TCP","port":7800},{"protocol":"TCP","port":57800}]}]}),
        obj("apps/v1","Deployment",NAME,spec={"replicas":1,"selector":{"matchLabels":labels},
            "template":{"metadata":{"labels":labels},"spec":{"automountServiceAccountToken":False,
                **({"serviceAccountName":c["service_account"],"initContainers":[sidecar]} if proxy_mode else {}),
                "securityContext":{"runAsNonRoot":True,"runAsUser":1000,"seccompProfile":{"type":"RuntimeDefault"}},
                "topologySpreadConstraints":[{"maxSkew":1,"topologyKey":"kubernetes.io/hostname",
                    "whenUnsatisfiable":"ScheduleAnyway","labelSelector":{"matchLabels":labels}}],
                "containers":[container],"volumes":[{"name":"realm","configMap":{"name":NAME+"-realm"}},
                    *([] if proxy_mode else [{"name":"dbca","secret":{"secretName":c["database_secret"],"items":[{"key":"ca.crt","path":"ca.crt"}]}}])]}}}),
        obj("policy/v1","PodDisruptionBudget",NAME,spec={"minAvailable":1,"selector":{"matchLabels":labels}}),
        obj("v1","Service",NAME,spec={"type":"ClusterIP","selector":labels,"ports":[{"port":8080,"targetPort":"http","name":"http"}]}),
        obj("networking.k8s.io/v1","Ingress",NAME,spec={"ingressClassName":c["ingress_class"],
            "tls":[{"hosts":[c["id_host"]],"secretName":c["tls_secret"]}],
            "rules":[{"host":c["id_host"],"http":{"paths":[{"path":"/","pathType":"Prefix",
                "backend":{"service":{"name":NAME,"port":{"number":8080}}}}]}}]})]


def profile(c):
    root="https://"+c["id_host"]+"/realms/lsk-enterprise"
    return {"enabled":True,"ingressClass":c["ingress_class"],"host":c["studio_host"],"tlsSecret":"lsk-platform-tls",
            "oidc":{"issuer":root,"audience":"lsk-platform","jwksUrl":root+"/protocol/openid-connect/certs",
                    "browserClientId":"lsk-studio","authorizationUrl":root+"/protocol/openid-connect/auth",
                    "tokenUrl":root+"/protocol/openid-connect/token"}}


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("phase",choices=["plan","deploy"])
    p.add_argument("--project",required=True)
    p.add_argument("--config",type=Path,required=True)
    p.add_argument("--confirm-private-prerequisites",action="store_true")
    p.add_argument("--apply",action="store_true")
    a=p.parse_args()
    c=validate(json.loads(a.config.expanduser().read_text()))
    manifests={"apiVersion":"v1","kind":"List","items":objects(c)}
    if a.phase=="plan":
        print(json.dumps({"manifests":manifests,"suggested_platform_profile":profile(c)},indent=2))
        return
    if not a.apply or not a.confirm_private_prerequisites:
        p.error("Confirm dedicated TLS database, private controller/DNS/TLS, secret ACLs and costs before deployment")
    s=state(a.project)
    ctx=context_check(s)
    def kub(*args,body=None):
        return command("kubectl","--context",ctx,*args,body=body)
    cluster=json.loads(command("gcloud","container","clusters","describe",s["cluster_name"],"--region",s["region"],"--project",a.project,"--format=json"))
    if not (cluster.get("networkPolicy",{}).get("enabled") or cluster.get("networkConfig",{}).get("datapathProvider")=="ADVANCED_DATAPATH"):
        raise ValueError("NetworkPolicy enforcement is required")
    kub("get","namespace",NS)
    kub("get","namespace",c["ingress_namespace"])
    kub("get","ingressclass",c["ingress_class"])
    if "cloud_sql_connection" in c:
        expected=command("terraform","-chdir=infra/gcp","output","-raw","sql_connection_name").strip()
        if c["cloud_sql_connection"]!=expected or not expected.startswith(a.project+":"):
            raise ValueError("Cloud SQL target differs from approved Terraform instance")
        account=json.loads(kub("-n",NS,"get","serviceaccount",c["service_account"],"-o","json"))
        if account["metadata"].get("annotations",{}).get("iam.gke.io/gcp-service-account")!="lsk-keycloak@"+a.project+".iam.gserviceaccount.com":
            raise ValueError("Dedicated Keycloak Workload Identity binding required")
    for key in ("tls_secret","database_secret","bootstrap_secret"):
        # Check type/metadata only; never print secret data.
        kind=kub("-n",NS,"get","secret",c[key],"-o","jsonpath={.type}").strip()
        if key=="tls_secret" and kind!="kubernetes.io/tls":
            raise ValueError("Identity TLS Secret missing or invalid")
    # Do not update or take over a running realm/deployment.
    existing=kub("-n",NS,"get","deployment",NAME,"--ignore-not-found","-o","name").strip()
    if existing:
        raise ValueError("Existing Keycloak deployment: use separately reviewed upgrade, not initial provisioning")
    payload=json.dumps(manifests)
    kub("apply","--dry-run=server","-f","-",body=payload)
    print(kub("apply","-f","-",body=payload))
    print(kub("-n",NS,"rollout","status","deployment/"+NAME,"--timeout=8m"))
    print(kub("-n",NS,"scale","deployment/"+NAME,"--replicas=2"))
    print(kub("-n",NS,"rollout","status","deployment/"+NAME,"--timeout=8m"))
    print("Deployment readiness only. Verify discovery and actual browser SSO before platform cutover.")


if __name__=="__main__":
    main()
