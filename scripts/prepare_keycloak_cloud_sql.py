"""Provision an isolated Keycloak DB/user using the existing private Cloud SQL instance.

Opt-in: creates a dedicated connector identity, two Secret Manager credentials,
namespace/KSA, and a short-lived administrative job. Never rotates the platform
credentials, changes platform tables, or opens Cloud SQL to the public internet.
"""
import argparse
import base64
import json
import re
import secrets
from uuid import uuid4

from scripts.activate_gcp_features import command
from scripts.complete_gcp_release import state, context_check

NS="lsk-identity"
ACCOUNT="lsk-keycloak"
DB_ROLE="lsk_keycloak"

# Runs only in the temporary administrative pod. All credentials enter via env.
# SQL errors are intentionally not emitted because DDL may contain a password.
PROVISION=r'''
import os
import psycopg
from psycopg import sql

def connect(database, user, password):
    return psycopg.connect(host="127.0.0.1", port=5432, dbname=database,
                           user=user, password=password, sslmode="disable",
                           connect_timeout=10, autocommit=True)
owner=os.environ["OWNER_PASSWORD"]
password=os.environ["KEYCLOAK_PASSWORD"]
role="lsk_keycloak"
try:
    with connect("postgres","postgres",owner) as con:
        existing=con.execute("SELECT rolcanlogin,rolsuper,rolcreaterole,rolcreatedb,rolreplication,rolbypassrls FROM pg_roles WHERE rolname=%s",(role,)).fetchone()
        db=con.execute("SELECT pg_get_userbyid(datdba) FROM pg_database WHERE datname='keycloak'").fetchone()
        if db and not existing:
            raise RuntimeError("Unmanaged database already exists")
        if not existing:
            con.execute(sql.SQL("CREATE ROLE {} LOGIN NOSUPERUSER NOCREATEROLE NOCREATEDB NOREPLICATION NOBYPASSRLS PASSWORD {}").format(sql.Identifier(role),sql.Literal(password)))
        else:
            if existing!=(True,False,False,False,False,False):
                raise RuntimeError("Unexpected existing role privileges")
        memberships=con.execute("SELECT count(*) FROM pg_auth_members m JOIN pg_roles r ON r.oid=m.member WHERE r.rolname=%s",(role,)).fetchone()[0]
        if memberships: raise RuntimeError("Keycloak role must not inherit another role")
        if existing:
            # Verify password before modifying grants; never replace an existing password.
            with connect("keycloak" if db else "postgres",role,password) as probe:
                probe.execute("SELECT 1")
        if not db:
            con.execute("CREATE DATABASE keycloak")
        elif db[0]!="postgres":
            raise RuntimeError("Unexpected database owner; review manually")
        con.execute("REVOKE CONNECT,TEMP ON DATABASE keycloak FROM PUBLIC")
        con.execute("GRANT CONNECT,TEMP ON DATABASE keycloak TO lsk_keycloak")
    with connect("keycloak","postgres",owner) as con:
        con.execute("REVOKE CREATE ON SCHEMA public FROM PUBLIC")
        con.execute("GRANT USAGE,CREATE ON SCHEMA public TO lsk_keycloak")
    with connect("keycloak",role,password) as con:
        if not con.execute("SELECT has_schema_privilege(current_user,'public','CREATE')").fetchone()[0]:
            raise RuntimeError("Schema grant missing")
    with connect("platform","postgres",owner) as con:
        denied=con.execute("SELECT NOT EXISTS (SELECT 1 FROM pg_class c JOIN pg_namespace n ON c.relnamespace=n.oid WHERE n.nspname='public' AND c.relkind IN ('r','p','v','m','f') AND has_table_privilege(%s,c.oid,'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER'))",(role,)).fetchone()[0]
        if not denied or con.execute("SELECT has_schema_privilege(%s,'public','CREATE')",(role,)).fetchone()[0]:
            raise RuntimeError("Unexpected platform schema access")
    print("KEYCLOAK_DB_READY: restricted role; schema create allowed; no platform table privileges")
except Exception as e:
    print("Keycloak DB provisioning failed: "+type(e).__name__)
    raise SystemExit(1) from None
'''


def secret(name,namespace,values):
    return {"apiVersion":"v1","kind":"Secret","metadata":{"name":name,"namespace":namespace},
            "type":"Opaque","data":{k:base64.b64encode(v.encode()).decode() for k,v in values.items()}}


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("phase",choices=["plan","apply"])
    p.add_argument("--project",required=True)
    p.add_argument("--confirm-db-admin",action="store_true")
    a=p.parse_args()
    s=state(a.project)
    ctx=context_check(s)
    conn=command("terraform","-chdir=infra/gcp","output","-raw","sql_connection_name").strip()
    if conn!=a.project+":"+s["region"]+":"+s["cluster_name"]:
        raise ValueError("Expected the current lab's matching SQL instance; review divergent names manually")
    instance=json.loads(command("gcloud","sql","instances","describe",s["cluster_name"],"--project",a.project,"--format=json"))
    ipconf=instance["settings"]["ipConfiguration"]
    if instance.get("connectionName")!=conn or instance.get("state")!="RUNNABLE" or ipconf.get("ipv4Enabled") is not False or not ipconf.get("privateNetwork"):
        raise ValueError("Expected a running private-only Cloud SQL instance")
    cluster=json.loads(command("gcloud","container","clusters","describe",s["cluster_name"],"--region",s["region"],"--project",a.project,"--format=json"))
    if cluster.get("workloadIdentityConfig",{}).get("workloadPool")!=a.project+".svc.id.goog":
        raise ValueError("Expected project Workload Identity pool")
    print("Existing Cloud SQL:",conn)
    print("New database: keycloak; role: "+DB_ROLE+"; namespace: "+NS+"; GSA: "+ACCOUNT)
    print("Temporary migration job only; existing DB configuration and platform credentials unchanged.")
    if a.phase=="plan":
        return
    if not a.confirm_db_admin:
        p.error("Confirm one-time existing PostgreSQL admin connection and creation of separate role/database")
    project=a.project
    gsa=ACCOUNT+"@"+project+".iam.gserviceaccount.com"
    def gc(*args,body=None):
        return command("gcloud",*args,"--project",project,body=body)
    def kub(*args,body=None):
        return command("kubectl","--context",ctx,*args,body=body)
    def apply(doc):
        return kub("apply","-f","-",body=json.dumps(doc))
    # Reuse the current proven immutable app/proxy images for this one-time job.
    live=json.loads(kub("-n",s["namespace"],"get","deployment","lsk-platform","-o","json"))
    pod=live["spec"]["template"]["spec"]
    image=next(c["image"] for c in pod["containers"] if c["name"]=="platform")
    if not re.search(r"@sha256:[a-f0-9]{64}$",image):
        raise ValueError("Existing release is not digest-pinned")
    proxy=next(c for c in pod["initContainers"] if c["name"]=="cloud-sql-proxy")
    if proxy.get("restartPolicy")!="Always" or "--private-ip" not in proxy["args"] or conn not in proxy["args"] or any(x.startswith("--address") and x!="--address=127.0.0.1" for x in proxy["args"]):
        raise ValueError("Unexpected existing private proxy setup")
    kub("-n",s["namespace"],"get","serviceaccount","lsk-migration")
    # Generate credentials once, store in Secret Manager, and never overwrite existing ones.
    def credential(name,initial):
        rows=gc("secrets","list","--filter=name="+name,"--format=value(name)").splitlines()
        exact=[r for r in rows if r.strip().split("/")[-1]==name]
        if not exact:
            gc("secrets","create",name,"--replication-policy=automatic","--data-file=-",body=json.dumps(initial))
        record=json.loads(gc("secrets","versions","access","latest","--secret="+name))
        if set(record)!={"username","password"} or record["username"]!=initial["username"] or len(record["password"])<24:
            raise ValueError("Unexpected stored credential schema")
        return record
    db=credential("lsk-ai-keycloak-db",{"username":DB_ROLE,"password":secrets.token_urlsafe(32)})
    admin=credential("lsk-ai-keycloak-bootstrap",{"username":"lsk-admin","password":secrets.token_urlsafe(32)})
    owner=gc("secrets","versions","access","latest","--secret=lsk-ai-db-owner").strip()
    if not owner:
        raise ValueError("Existing DB admin secret missing")
    apply({"apiVersion":"v1","kind":"Namespace","metadata":{"name":NS}})
    identities=gc("iam","service-accounts","list","--filter=email="+gsa,"--format=value(email)").splitlines()
    if gsa not in [x.strip() for x in identities]:
        gc("iam","service-accounts","create",ACCOUNT,"--display-name=Keycloak Cloud SQL connector")
    gc("projects","add-iam-policy-binding",project,"--member=serviceAccount:"+gsa,"--role=roles/cloudsql.client","--condition=None","--quiet")
    gc("iam","service-accounts","add-iam-policy-binding",gsa,
       "--member=serviceAccount:"+project+".svc.id.goog["+NS+"/"+ACCOUNT+"]",
       "--role=roles/iam.workloadIdentityUser","--condition=None","--quiet")
    apply({"apiVersion":"v1","kind":"ServiceAccount","metadata":{"name":ACCOUNT,"namespace":NS,"annotations":{"iam.gke.io/gcp-service-account":gsa}},"automountServiceAccountToken":False})
    name="lsk-keycloak-db-init-"+uuid4().hex[:8]
    temporary=secret(name,s["namespace"],{"owner":owner,"keycloak":db["password"]})
    job={"apiVersion":"batch/v1","kind":"Job","metadata":{"name":name,"namespace":s["namespace"]},
         "spec":{"backoffLimit":0,"activeDeadlineSeconds":240,"ttlSecondsAfterFinished":600,
                 "template":{"spec":{"serviceAccountName":"lsk-migration","automountServiceAccountToken":False,
                    "restartPolicy":"Never","securityContext":{"runAsNonRoot":True,"runAsUser":10001,"seccompProfile":{"type":"RuntimeDefault"}},
                    "initContainers":[proxy],"containers":[{"name":"provision","image":image,
                    "command":["python","-c",PROVISION],"securityContext":{"allowPrivilegeEscalation":False,"capabilities":{"drop":["ALL"]}},
                    "env":[{"name":env,"valueFrom":{"secretKeyRef":{"name":name,"key":key}}} for env,key in
                           [("OWNER_PASSWORD","owner"),("KEYCLOAK_PASSWORD","keycloak")]]}]}}}}
    try:
        kub("create","-f","-",body=json.dumps(temporary))
        kub("create","-f","-",body=json.dumps(job))
        kub("-n",s["namespace"],"wait","--for=condition=complete","job/"+name,"--timeout=270s")
        log=kub("-n",s["namespace"],"logs","job/"+name,"-c","provision")
        if "KEYCLOAK_DB_READY" not in log:
            raise ValueError("Database verification marker absent")
    finally:
        try:
            kub("-n",s["namespace"],"delete","job",name,"--ignore-not-found","--wait=true")
        finally:
            kub("-n",s["namespace"],"delete","secret",name,"--ignore-not-found")
    for n,record in (("keycloak-db",db),("keycloak-bootstrap",admin)):
        doc=secret(n,NS,record)
        old=kub("-n",NS,"get","secret",n,"--ignore-not-found","-o","json").strip()
        if old and json.loads(old).get("data")!=doc["data"]:
            raise ValueError("Existing namespace credentials differ; refusing overwrite")
        if not old:
            kub("create","-f","-",body=json.dumps(doc))
    print("Keycloak database/role, connector identity and namespace credentials ready. No passwords printed.")

if __name__=="__main__":
    main()
