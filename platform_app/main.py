import hashlib
import json
import base64
import io
import logging
import sqlite3
import jwt
import httpx
import os
import secrets
import time
import uuid
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal
from fastapi import FastAPI, Depends, HTTPException, Header, Request
from fastapi.responses import FileResponse, PlainTextResponse
from pydantic import BaseModel, Field
from .db import open_database, DatabaseBusy
from .guard import AdmissionGuard
from .distributed import DistributedLimiter, RateDenied
from .queue_notify import QueueNotifier
from .finops import FinOps, FinanceError, TENANT_SCOPE
from .ai_telemetry import MetadataTracer, TRACE_PERMISSION
from langsmith import tracing_context
from contextlib import asynccontextmanager
from fastapi.responses import JSONResponse
from .auth import OIDCVerifier
from .password_login import LabPasswords, PasswordError
from .browser_sso import browser_config, csp_connect
from .provider import ModelProvider, ProviderError, grounded_messages
from .studio import register_studio
from .retrieval import retrieve, chunks, Embedder, hybrid_search
from .workflows import build_workflow
from prometheus_client import CollectorRegistry, Counter, Histogram, Gauge, generate_latest
from opentelemetry import trace
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor, ConsoleSpanExporter

def digest(value): return hashlib.sha256(value.encode()).hexdigest()
def uid(): return uuid.uuid4().hex
def fail(status, detail): raise HTTPException(status,detail)
def audit(con, p, event, resource):
    con.execute("INSERT INTO audit(tenant,actor,event,resource) VALUES(?,?,?,?)",(p["tenant"],p["id"],event,resource))

class MoneyBudgetIn(BaseModel):
    app_id: str | None = Field(default=None,max_length=64)
    daily_micros: int = Field(ge=0,le=10**15)
    monthly_micros: int = Field(ge=0,le=10**15)

class ReconcileIn(BaseModel):
    confirmed_micros: int = Field(ge=0,le=10**15)
    reference: str = Field(min_length=1,max_length=100)

class TenantIn(BaseModel):
    name: str = Field(min_length=1,max_length=100)
    daily_budget: int = Field(default=50000,ge=1,le=100000000)
class IdentityIn(BaseModel):
    role: Literal["tenant_admin","developer","viewer"]
class OIDCBinding(BaseModel):
    tenant_id: str = Field(min_length=1,max_length=64)
    subject: str = Field(min_length=1,max_length=255)
    role: Literal["tenant_admin","developer","viewer"]
class PasswordLoginIn(BaseModel):
    username: str = Field(min_length=1,max_length=64)
    password: str = Field(min_length=1,max_length=128)
class PasswordBindIn(PasswordLoginIn):
    tenant_id: str = Field(min_length=1,max_length=64)
    identity_id: str = Field(min_length=1,max_length=64)
class AppIn(BaseModel):
    name: str = Field(min_length=1,max_length=100)
class DocIn(BaseModel):
    title: str = Field(min_length=1,max_length=200)
    text: str = Field(min_length=1,max_length=50000)
class BatchIn(BaseModel):
    documents: list[DocIn] = Field(min_length=1,max_length=10)
class QueryIn(BaseModel):
    question: str = Field(min_length=1,max_length=2000)
    max_tokens: int = Field(default=512,ge=32,le=2048)
    model: str = Field(default="local-evidence",max_length=100)
class PolicyIn(BaseModel):
    external_allowed: bool = False
    allowed_models: list[str] = Field(default_factory=list,max_length=30)
class UploadIn(BaseModel):
    title: str = Field(min_length=1,max_length=200)
    format: Literal["pdf","markdown","csv","text"]
    content_base64: str = Field(min_length=1,max_length=500000)
class WorkflowIn(BaseModel):
    question: str = Field(min_length=1,max_length=2000)
    ticket_title: str = Field(default="",max_length=200)
    idempotency_key: str = Field(min_length=8,max_length=100)
    model: str = Field(default="local-evidence",max_length=100)
class StudioWorkflowIn(WorkflowIn):
    agent_instructions: str = Field(max_length=2000)
    max_tokens: int = Field(ge=32,le=2048)
    agent_version: int = Field(ge=1)
    knowledge_revision: int | None = Field(default=None,ge=0)

class ActionIn(BaseModel):
    title: str = Field(min_length=1,max_length=200)
    idempotency_key: str = Field(min_length=8,max_length=100)

def create_app(path=None, bootstrap=None, provider=None, verifier=None, requests_per_minute=None, metadata_tracer=None):
    db = open_database(path)
    bootstrap = bootstrap if bootstrap is not None else os.getenv("BOOTSTRAP_TOKEN","")
    provider = provider or ModelProvider()
    finops=FinOps(db)
    limiter=DistributedLimiter(db)
    notifier=QueueNotifier()
    verifier = verifier or OIDCVerifier.from_env()
    sso=browser_config(verifier)
    passwords=LabPasswords(db,os.getenv("LAB_PASSWORD_LOGIN","0")=="1")
    mode=os.getenv("APP_ACCESS_MODE","tenant")
    if mode not in ("tenant","explicit"): raise ValueError("Invalid APP_ACCESS_MODE")
    strict_apps = mode == "explicit"
    rpm = requests_per_minute if requests_per_minute is not None else int(os.getenv("TENANT_REQUESTS_PER_MINUTE","60"))
    if rpm < 1: raise ValueError("TENANT_REQUESTS_PER_MINUTE must be positive")
    metadata_tracer = metadata_tracer or MetadataTracer()
    @asynccontextmanager
    async def lifespan(_app):
        try:
            yield
        finally:
            metadata_tracer.close()
            if hasattr(db,"close"): db.close()
    app = FastAPI(title="LSK Enterprise AI Platform", version="1.2.0", lifespan=lifespan)
    @app.exception_handler(DatabaseBusy)
    async def database_busy(_request, _exc):
        return JSONResponse({"detail":"Database temporarily busy"},status_code=503,headers={"Retry-After":"1"})
    registry=CollectorRegistry()
    counter=Counter("platform_http_requests_total","HTTP requests",["method","status"],registry=registry)
    rejected=Counter("platform_admission_rejections_total","Requests rejected before application dispatch",["status"],registry=registry)
    finops_events=Counter("platform_finops_events_total","FinOps operational events (not invoice totals)",["outcome"],registry=registry)
    estimated_cost=Counter("platform_finops_estimated_usd_total","Provider usage estimated USD, process counter",["operation"],registry=registry)
    distributed_denials=Counter("platform_distributed_rate_denials_total","Shared provider and tenant paid admission denials",registry=registry)
    @app.exception_handler(RateDenied)
    async def rate_denied(_request, exc):
        distributed_denials.inc()
        return JSONResponse({"detail":str(exc)},status_code=429,headers={"Retry-After":"60"})
    @app.exception_handler(FinanceError)
    async def finance_error(_request,exc):
        return JSONResponse({"detail":exc.message},status_code=exc.status)
    errors=Counter("platform_http_errors_total","HTTP 5xx errors",registry=registry)
    latency=Histogram("platform_http_request_duration_seconds","HTTP request latency",["method"],registry=registry)
    model_latency=Histogram("platform_model_duration_seconds","Model completion latency",["outcome"],registry=registry)
    pool_gauge=Gauge("platform_db_pool_connections","Database pool connection counts",["state"],registry=registry)
    tracer_provider=TracerProvider()
    if os.getenv("OTEL_CONSOLE_EXPORT")=="1":
        tracer_provider.add_span_processor(BatchSpanProcessor(ConsoleSpanExporter()))
    tracer=tracer_provider.get_tracer("lsk.platform")
    logger=logging.getLogger("lsk.platform")
    local_embedder=Embedder()
    external_embedder=Embedder(os.getenv("EMBEDDING_BASE_URL",""),os.getenv("EMBEDDING_API_KEY",""),os.getenv("EMBEDDING_MODEL","external-embedding"))
    is_pg=hasattr(db,"dsn")

    def get_policy(con,p):
        row=con.execute("SELECT external_allowed,allowed_models FROM tenant_policies WHERE tenant=?",(p["tenant"],)).fetchone()
        return {"external_allowed":bool(row["external_allowed"]),"allowed_models":json.loads(row["allowed_models"])} if row else {"external_allowed":False,"allowed_models":[]}

    def embedding_for(policy):
        if external_embedder.url and policy["external_allowed"] and external_embedder.model in policy["allowed_models"]: return external_embedder
        return local_embedder

    def reserve_paid(con,p,aid,operation,route,provider_type,model,inputs,outputs):
        try:
            eid,warning=finops.reserve(con,p["tenant"],aid,operation,route,provider_type,model,inputs,outputs)
        except FinanceError as exc:
            finops_events.labels("budget_denied" if exc.status==429 else "configuration_denied").inc()
            raise
        # Shared pool by provider type (not tenant or route alias). Operators may
        # group independently contracted accounts in a future configuration.
        limiter.acquire(con,p["tenant"],provider_type,eid,inputs+outputs)
        if warning: finops_events.labels("budget_warning").inc()
        return eid

    def settle_paid(p,eid,operation,inputs=None,outputs=None,success=True,generation_id=None,error_kind=None):
        if not eid: return
        limiter.release(eid,success)
        settled=finops.settle(p["tenant"],eid,inputs,outputs,generation_id,error_kind)
        if settled:
            finops_events.labels(settled["state"]).inc()
            if settled["over_reservation"]: finops_events.labels("reservation_exceeded").inc()
            estimated_cost.labels(operation).inc(settled["estimated_micros"]/1000000)

    def encode_tracked(embedder,texts,aid,p,operation):
        if not embedder.url:
            return embedder.encode(texts)
        with db.write(p["tenant"]) as con:
            app_exists(con,p,aid)
            policy=get_policy(con,p)
            if not policy["external_allowed"] or embedder.model not in policy["allowed_models"]:
                fail(403,"Embedding model not permitted")
            eid=reserve_paid(con,p,aid,operation,embedder.model,"embedding-compatible",embedder.model,
                             sum(len(t.encode("utf-8")) for t in texts)+64*len(texts),0)
        try:
            vectors,tokens=embedder.encode_with_usage(texts)
        except Exception:
            settle_paid(p,eid,operation,success=False)
            raise
        settle_paid(p,eid,operation,tokens,0 if tokens is not None else None)
        return vectors

    @app.middleware("http")
    async def observe(request: Request, call_next):
        request_id=uid()
        started=time.monotonic()
        status=500
        with tracer.start_as_current_span("http.request") as span:
            span.set_attribute("http.request.method",request.method)
            try:
                with tracing_context(enabled=False):
                    response=await call_next(request)
                status=response.status_code
                response.headers["X-Request-ID"]=request_id
                response.headers["Cache-Control"]="no-store"
                response.headers["X-Content-Type-Options"]="nosniff"
                response.headers["Referrer-Policy"]="no-referrer"
                return response
            finally:
                counter.labels(request.method,str(status)).inc()
                latency.labels(request.method).observe(time.monotonic()-started)
                if status>=500: errors.inc()
                span.set_attribute("http.response.status_code",status)
                logger.info("request_id=%s method=%s status=%s duration_ms=%d",request_id,request.method,status,int((time.monotonic()-started)*1000))

    def identity(authorization: str = Header(default="")):
        scheme, _, token=authorization.partition(" ")
        if scheme.lower()!="bearer" or not token: fail(401,"Bearer credential required")
        with db.connect(credential=digest(token)) as con:
            row=con.execute("SELECT id,tenant,role FROM identities WHERE token_hash=?",(digest(token),)).fetchone()
        if not row:
            row=passwords.resolve(token)
        if not row and verifier and token.count(".")==2:
            try: subject=verifier.subject(token)
            except jwt.PyJWTError: fail(401,"Invalid OIDC credential")
            with db.connect(subject=subject) as con:
                row=con.execute("SELECT id,tenant,role FROM identities WHERE subject=?",(subject,)).fetchone()
        if not row: fail(401,"Invalid credential")
        return dict(row)

    def require(p,*roles):
        if p["role"] not in roles: fail(403,"Permission denied")

    def app_exists(con,p,app_id):
        if not con.execute("SELECT 1 FROM applications WHERE tenant=? AND id=?",(p["tenant"],app_id)).fetchone(): fail(404,"Application not found")
        if strict_apps and p["role"]!="tenant_admin":
            if not con.execute("SELECT 1 FROM application_grants WHERE tenant=? AND app=? AND identity=?",(p["tenant"],app_id,p["id"])).fetchone():
                fail(404,"Application not found")

    def new_identity(con,tenant,role):
        ident, raw=uid(),secrets.token_urlsafe(32)
        con.execute("INSERT INTO identities(id,tenant,role,token_hash) VALUES(?,?,?,?)",(ident,tenant,role,digest(raw)))
        return {"identity_id":ident,"token":raw,"role":role,"tenant_id":tenant}

    @app.get("/", include_in_schema=False)
    def portal():
        return FileResponse(Path(__file__).with_name("studio.html"),headers={"Content-Security-Policy":"default-src 'self'; script-src 'self'; style-src 'self'; connect-src "+csp_connect(sso)+"; object-src 'none'; base-uri 'none'; frame-ancestors 'none'","Cache-Control":"no-store"})

    @app.get("/v1/studio/password-config")
    def password_config(): return {"enabled":passwords.enabled}

    @app.post("/v1/studio/password-login")
    def password_login(body:PasswordLoginIn):
        try: return passwords.login(body.username,body.password)
        except PasswordError as exc: fail(exc.status,str(exc))

    @app.post("/v1/studio/password-bindings")
    def password_bind(body:PasswordBindIn, authorization:str=Header(default="")):
        if not bootstrap or not secrets.compare_digest(authorization,"Bearer "+bootstrap): fail(403,"Bootstrap authorization required")
        try: passwords.bind(body.tenant_id,body.identity_id,body.username,body.password)
        except PasswordError as exc: fail(exc.status,str(exc))
        return {"bound":True}

    @app.post("/v1/studio/password-logout")
    def password_logout(authorization:str=Header(default=""),p=Depends(identity)):
        passwords.logout(p["tenant"],p["id"],authorization.partition(" ")[2])
        return {"signed_out":True}

    @app.get("/v1/studio/sso-config")
    def studio_sso_config(): return sso

    @app.get("/workspace", include_in_schema=False)
    def legacy_portal():
        return FileResponse(Path(__file__).with_name("portal.html"),headers={"Content-Security-Policy":"default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'"})

    @app.get("/studio.js", include_in_schema=False)
    def studio_script():
        return FileResponse(Path(__file__).with_name("studio.js"),media_type="application/javascript")

    @app.get("/studio.css", include_in_schema=False)
    def studio_styles():
        return FileResponse(Path(__file__).with_name("studio.css"),media_type="text/css")

    @app.get("/healthz")
    def health(): return {"status":"ok"}

    @app.get("/readyz")
    def ready():
        with db.connect() as con: con.execute("SELECT 1")
        return {"status":"ready"}

    @app.get("/metrics",response_class=PlainTextResponse)
    def metrics():
        if is_pg:
            stats=db.pool.get_stats()
            pool_gauge.labels("size").set(stats.get("pool_size",0))
            pool_gauge.labels("available").set(stats.get("pool_available",0))
            pool_gauge.labels("waiting").set(stats.get("requests_waiting",0))
        return generate_latest(registry).decode()

    @app.post("/v1/tenants",status_code=201)
    def create_tenant(body:TenantIn, authorization:str=Header(default="")):
        if not bootstrap or not secrets.compare_digest(authorization,"Bearer "+bootstrap): fail(403,"Bootstrap authorization required")
        tenant=uid()
        with db.write(tenant) as con:
            con.execute("INSERT INTO tenants VALUES(?,?,?)",(tenant,body.name,body.daily_budget))
            result=new_identity(con,tenant,"tenant_admin")
            audit(con,{"tenant":tenant,"id":"bootstrap"},"tenant.created",tenant)
        return result

    @app.post("/v1/oidc-bindings",status_code=201)
    def bind_oidc(body:OIDCBinding,authorization:str=Header(default="")):
        if not verifier: fail(503,"OIDC not configured")
        if not bootstrap or not secrets.compare_digest(authorization,"Bearer "+bootstrap): fail(403,"Bootstrap authorization required")
        ident=uid()
        with db.write(body.tenant_id) as con:
            if not con.execute("SELECT 1 FROM tenants WHERE id=?",(body.tenant_id,)).fetchone(): fail(404,"Tenant not found")
            try: con.execute("INSERT INTO identities(id,tenant,role,subject) VALUES(?,?,?,?)",(ident,body.tenant_id,body.role,body.subject))
            except (sqlite3.IntegrityError, getattr(db,"integrity_error",sqlite3.IntegrityError)): fail(409,"OIDC subject already bound")
            audit(con,{"tenant":body.tenant_id,"id":"bootstrap"},"oidc.bound",ident)
        return {"identity_id":ident,"role":body.role}

    @app.get("/v1/me")
    def me(p=Depends(identity)): return p

    @app.post("/v1/identities",status_code=201)
    def add_identity(body:IdentityIn,p=Depends(identity)):
        require(p,"tenant_admin")
        with db.write(p["tenant"]) as con:
            result=new_identity(con,p["tenant"],body.role)
            audit(con,p,"identity.created",result["identity_id"])
        return result

    @app.delete("/v1/identities/{target}")
    def revoke(target:str,p=Depends(identity)):
        require(p,"tenant_admin")
        if target==p["id"]: fail(400,"Cannot revoke own credential")
        with db.write(p["tenant"]) as con:
            if not con.execute("UPDATE identities SET token_hash=NULL,subject=NULL WHERE tenant=? AND id=? AND (token_hash IS NOT NULL OR subject IS NOT NULL)",(p["tenant"],target)).rowcount: fail(404,"Identity not found")
            audit(con,p,"identity.revoked",target)
        return {"revoked":True}

    @app.post("/v1/apps",status_code=201)
    def register(body:AppIn,p=Depends(identity)):
        require(p,"tenant_admin","developer")
        aid=uid()
        with db.write(p["tenant"]) as con:
            con.execute("INSERT INTO applications VALUES(?,?,?)",(p["tenant"],aid,body.name))
            con.execute("INSERT INTO application_grants VALUES(?,?,?)",(p["tenant"],aid,p["id"]))
            audit(con,p,"application.created",aid)
        return {"id":aid,"name":body.name}

    @app.get("/v1/apps")
    def apps(after:str="",limit:int=100,p=Depends(identity)):
        if not 1 <= limit <= 200: fail(400,"Invalid page size")
        with db.connect(p["tenant"]) as con:
            if strict_apps and p["role"]!="tenant_admin":
                return [dict(r) for r in con.execute("SELECT a.id,a.name FROM applications a JOIN application_grants g ON (a.tenant,a.id)=(g.tenant,g.app) WHERE a.tenant=? AND g.identity=? AND a.id>? ORDER BY a.id LIMIT ?",(p["tenant"],p["id"],after,limit))]
            return [dict(r) for r in con.execute("SELECT id,name FROM applications WHERE tenant=? AND id>? ORDER BY id LIMIT ?",(p["tenant"],after,limit))]

    @app.put("/v1/apps/{aid}/grants/{identity_id}")
    def grant_app(aid:str,identity_id:str,p=Depends(identity)):
        require(p,"tenant_admin")
        with db.write(p["tenant"]) as con:
            app_exists(con,p,aid)
            if not con.execute("SELECT id FROM identities WHERE tenant=? AND id=? AND (token_hash IS NOT NULL OR subject IS NOT NULL)",(p["tenant"],identity_id)).fetchone():
                fail(404,"Identity not found")
            con.execute("INSERT OR IGNORE INTO application_grants VALUES(?,?,?)",(p["tenant"],aid,identity_id))
            audit(con,p,"application.granted",aid)
        return {"granted":True}

    @app.delete("/v1/apps/{aid}/grants/{identity_id}")
    def revoke_app(aid:str,identity_id:str,p=Depends(identity)):
        require(p,"tenant_admin")
        with db.write(p["tenant"]) as con:
            app_exists(con,p,aid)
            con.execute("DELETE FROM application_grants WHERE tenant=? AND app=? AND identity=?",(p["tenant"],aid,identity_id))
            audit(con,p,"application.grant_revoked",aid)
        return {"revoked":True}

    @app.get("/v1/identities")
    def list_identities(p=Depends(identity)):
        require(p,"tenant_admin")
        with db.connect(p["tenant"]) as con:
            return [dict(r) for r in con.execute("SELECT id,role,CASE WHEN token_hash IS NULL AND subject IS NULL THEN 0 ELSE 1 END AS active FROM identities WHERE tenant=? ORDER BY id LIMIT 200",(p["tenant"],))]

    @app.get("/v1/apps/{aid}/grants")
    def list_grants(aid:str,p=Depends(identity)):
        require(p,"tenant_admin")
        with db.connect(p["tenant"]) as con:
            app_exists(con,p,aid)
            return [dict(r) for r in con.execute("SELECT identity FROM application_grants WHERE tenant=? AND app=? ORDER BY identity LIMIT 200",(p["tenant"],aid))]

    @app.get("/v1/models")
    def catalog(p=Depends(identity)):
        with db.connect(p["tenant"]) as con: policy=get_policy(con,p)
        return [r for r in provider.catalog() if not r["external"] or (policy["external_allowed"] and r["id"] in policy["allowed_models"])] if hasattr(provider,"catalog") else []

    @app.get("/v1/tenants/{tenant}/policy")
    def read_policy(tenant:str,authorization:str=Header(default="")):
        if not bootstrap or not secrets.compare_digest(authorization,"Bearer "+bootstrap): fail(403,"Platform policy administrator required")
        with db.connect(tenant) as con:
            if not con.execute("SELECT 1 FROM tenants WHERE id=?",(tenant,)).fetchone(): fail(404,"Tenant not found")
            return get_policy(con,{"tenant":tenant})

    @app.put("/v1/tenants/{tenant}/policy")
    def set_policy(tenant:str,body:PolicyIn,authorization:str=Header(default="")):
        if not bootstrap or not secrets.compare_digest(authorization,"Bearer "+bootstrap): fail(403,"Platform policy administrator required")
        permitted=set(getattr(provider,"routes",{}))|{external_embedder.model,TRACE_PERMISSION}
        if not set(body.allowed_models)<=permitted: fail(400,"Unknown model")
        with db.write(tenant) as con:
            if not con.execute("SELECT 1 FROM tenants WHERE id=?",(tenant,)).fetchone(): fail(404,"Tenant not found")
            con.execute("INSERT INTO tenant_policies(tenant,external_allowed,allowed_models) VALUES(?,?,?) ON CONFLICT(tenant) DO UPDATE SET external_allowed=excluded.external_allowed,allowed_models=excluded.allowed_models",(tenant,int(body.external_allowed),json.dumps(body.allowed_models)))
            audit(con,{"tenant":tenant,"id":"bootstrap"},"policy.changed",tenant)
        return body.model_dump()

    @app.post("/v1/apps/{aid}/documents",status_code=201)
    def ingest(aid:str,body:DocIn,p=Depends(identity)):
        require(p,"tenant_admin","developer")
        did=uid()
        with db.connect(p["tenant"]) as con:
            app_exists(con,p,aid)
            embedder=embedding_for(get_policy(con,p))
            existing=con.execute("SELECT id FROM documents WHERE tenant=? AND app=? AND digest=?",(p["tenant"],aid,digest(body.text))).fetchone()
            if existing: return {"id":existing["id"],"duplicate":True}
        if embedder.url:
            today=datetime.now(timezone.utc).date().isoformat()
            cost=len(body.text.encode())
            with db.write(p["tenant"]) as con:
                quota=con.execute("SELECT quota FROM tenants WHERE id=?",(p["tenant"],)).fetchone()["quota"]
                con.execute("INSERT OR IGNORE INTO usage(tenant,day) VALUES(?,?)",(p["tenant"],today))
                if not con.execute("UPDATE usage SET reserved=reserved+? WHERE tenant=? AND day=? AND reserved+?<=?",(cost,p["tenant"],today,cost,quota)).rowcount:
                    fail(429,"Daily usage quota exceeded")
        parts=list(chunks(body.text))
        try: vectors=encode_tracked(embedder,[part for _,part in parts],aid,p,"embedding_ingestion")
        except (ValueError,httpx.HTTPError,KeyError,TypeError): fail(503,"Embedding provider unavailable")
        with db.write(p["tenant"]) as con:
            app_exists(con,p,aid)
            existing=con.execute("SELECT id FROM documents WHERE tenant=? AND app=? AND digest=?",(p["tenant"],aid,digest(body.text))).fetchone()
            if existing: return {"id":existing["id"],"duplicate":True}
            con.execute("INSERT INTO documents VALUES(?,?,?,?,?,?)",(p["tenant"],aid,did,body.title,body.text,digest(body.text)))
            for (offset,part),vec in zip(parts,vectors):
                con.execute("INSERT INTO document_chunks(tenant,app,doc,chunk_offset,text,embedding,model) VALUES(?,?,?,?,?,?,?)",(p["tenant"],aid,did,offset,part,json.dumps(vec),embedder.model))
            con.execute("INSERT INTO studio_knowledge_revisions VALUES(?,?,1) ON CONFLICT(tenant,app) DO UPDATE SET revision=studio_knowledge_revisions.revision+1",(p["tenant"],aid))
            audit(con,p,"document.ingested",did)
        return {"id":did,"duplicate":False}

    @app.post("/v1/apps/{aid}/upload",status_code=201)
    def upload(aid:str,body:UploadIn,p=Depends(identity)):
        require(p,"tenant_admin","developer")
        with db.connect(p["tenant"]) as con: app_exists(con,p,aid)
        try:
            raw=base64.b64decode(body.content_base64,validate=True)
            if body.format=="pdf":
                from pypdf import PdfReader
                reader=PdfReader(io.BytesIO(raw))
                if len(reader.pages)>30: fail(400,"PDF exceeds 30-page limit")
                text="\n".join(page.extract_text() or "" for page in reader.pages)
            else: text=raw.decode("utf-8")
        except HTTPException: raise
        except Exception: fail(400,"Invalid document encoding or format")
        if not text.strip() or len(text)>50000: fail(400,"Extracted text is empty or exceeds limit")
        return ingest(aid,DocIn(title=body.title,text=text),p)

    def enqueue_documents(aid,docs,p):
        require(p,"tenant_admin","developer")
        ids=[uid() for _ in docs]
        with db.write(p["tenant"]) as con:
            app_exists(con,p,aid)
            active=con.execute("SELECT count(*) AS n FROM ingestion_jobs WHERE tenant=? AND status IN ('queued','running')",(p["tenant"],)).fetchone()["n"]
            if active+len(docs)>100: fail(429,"Ingestion queue full")
            for jid,body in zip(ids,docs):
                con.execute("INSERT INTO ingestion_jobs(tenant,app,id,requester,title,body,status) VALUES(?,?,?,?,?,?,'queued')",(p["tenant"],aid,jid,p["id"],body.title,body.text))
                audit(con,p,"ingestion.queued",jid)
        for jid in ids: notifier.notify(p["tenant"],jid)
        return [{"id":jid,"status":"queued"} for jid in ids]

    @app.post("/v1/apps/{aid}/ingestion-jobs",status_code=202)
    def queue_ingest(aid:str,body:DocIn,p=Depends(identity)):
        return enqueue_documents(aid,[body],p)[0]

    @app.post("/v1/apps/{aid}/ingestion-batches",status_code=202)
    def queue_batch(aid:str,body:BatchIn,p=Depends(identity)):
        return {"jobs":enqueue_documents(aid,body.documents,p)}

    @app.get("/v1/ingestion-jobs")
    def ingestion_jobs(p=Depends(identity)):
        require(p,"tenant_admin","developer")
        with db.connect(p["tenant"]) as con:
            if strict_apps and p["role"]!="tenant_admin":
                return [dict(r) for r in con.execute("SELECT j.id,j.app,j.title,j.status,j.attempts,j.document_id FROM ingestion_jobs j JOIN application_grants g ON (j.tenant,j.app)=(g.tenant,g.app) WHERE j.tenant=? AND g.identity=? ORDER BY j.id LIMIT 200",(p["tenant"],p["id"]))]
            return [dict(r) for r in con.execute("SELECT id,app,title,status,attempts,document_id FROM ingestion_jobs WHERE tenant=? ORDER BY id LIMIT 200",(p["tenant"],))]

    def process_ingestion(p,job_id=None):
        require(p,"tenant_admin")
        now=int(time.time()); lease=uid()
        with db.write(p["tenant"]) as con:
            con.execute("UPDATE ingestion_jobs SET status='failed',body='' WHERE tenant=? AND status='running' AND lease_until<? AND attempts>=3",(p["tenant"],now))
            if job_id:
                row=con.execute("SELECT * FROM ingestion_jobs WHERE tenant=? AND attempts<3 AND status IN ('queued','running') AND lease_until<=? AND id=? ORDER BY id LIMIT 1",(p["tenant"],now,job_id)).fetchone()
            else:
                row=con.execute("SELECT * FROM ingestion_jobs WHERE tenant=? AND attempts<3 AND status IN ('queued','running') AND lease_until<=? ORDER BY id LIMIT 1",(p["tenant"],now)).fetchone()
            if not row: return {"status":"idle"}
            con.execute("UPDATE ingestion_jobs SET status='running',attempts=attempts+1,lease_until=?,lease_token=? WHERE tenant=? AND id=?",(now+120,lease,p["tenant"],row["id"]))
        try:
            with db.connect(p["tenant"]) as con:
                requester=con.execute("SELECT id,tenant,role FROM identities WHERE tenant=? AND id=? AND (token_hash IS NOT NULL OR subject IS NOT NULL)",(p["tenant"],row["requester"])).fetchone()
                if not requester: fail(403,"Requester revoked")
            result=ingest(row["app"],DocIn(title=row["title"],text=row["body"]),dict(requester))
        except Exception:
            with db.write(p["tenant"]) as con:
                con.execute("UPDATE ingestion_jobs SET status=CASE WHEN attempts>=3 THEN 'failed' ELSE 'queued' END, body=CASE WHEN attempts>=3 THEN '' ELSE body END,lease_until=? WHERE tenant=? AND id=? AND lease_token=?",(int(time.time())+min(300,2**(row["attempts"]+1)*5),p["tenant"],row["id"],lease))
                audit(con,p,"ingestion.failed_attempt",row["id"])
            return {"id":row["id"],"status":"retry_or_failed"}
        with db.write(p["tenant"]) as con:
            if not con.execute("UPDATE ingestion_jobs SET status='completed',document_id=?,body='' WHERE tenant=? AND id=? AND lease_token=?",(result["id"],p["tenant"],row["id"],lease)).rowcount: return {"id":row["id"],"status":"lease_lost"}
            audit(con,p,"ingestion.completed",row["id"])
        return {"id":row["id"],"status":"completed","document_id":result["id"]}

    @app.post("/v1/ingestion-jobs/process")
    def process_ingestion_http(p=Depends(identity)):
        if os.getenv("INGESTION_WORKER_ONLY","0")=="1": fail(403,"Dedicated worker required")
        return process_ingestion(p)

    app.state.process_ingestion=lambda token,job=None:process_ingestion(identity("Bearer "+token),job)
    app.state.close_worker=lambda: (metadata_tracer.close(),db.close() if hasattr(db,"close") else None)

    @app.get("/v1/apps/{aid}/documents")
    def list_docs(aid:str,after:str="",limit:int=100,p=Depends(identity)):
        if not 1 <= limit <= 200: fail(400,"Invalid page size")
        with db.connect(p["tenant"]) as con:
            app_exists(con,p,aid)
            return [dict(r) for r in con.execute("SELECT id,title FROM documents WHERE tenant=? AND app=? AND id>? ORDER BY id LIMIT ?",(p["tenant"],aid,after,limit))]

    @app.delete("/v1/apps/{aid}/documents/{did}")
    def delete_doc(aid:str,did:str,p=Depends(identity)):
        require(p,"tenant_admin","developer")
        with db.write(p["tenant"]) as con:
            app_exists(con,p,aid)
            if not con.execute("DELETE FROM documents WHERE tenant=? AND app=? AND id=?",(p["tenant"],aid,did)).rowcount: fail(404,"Document not found")
            con.execute("INSERT INTO studio_knowledge_revisions VALUES(?,?,1) ON CONFLICT(tenant,app) DO UPDATE SET revision=studio_knowledge_revisions.revision+1",(p["tenant"],aid))
            audit(con,p,"document.deleted",did)
        return {"deleted":True}

    @app.post("/v1/apps/{aid}/query")
    def query(aid:str,body:QueryIn,p=Depends(identity)):
        if p["role"]=="viewer":
            with db.connect(p["tenant"]) as con:
                app_exists(con,p,aid)
                if con.execute("SELECT 1 FROM studio_agents WHERE tenant=? AND app=? LIMIT 1",(p["tenant"],aid)).fetchone():
                    fail(403,"Use a deployed production agent")
        return execute_query(aid,body,p)

    def check_knowledge(con,p,aid,expected):
        if expected is None: return
        row=con.execute("SELECT revision FROM studio_knowledge_revisions WHERE tenant=? AND app=?",(p["tenant"],aid)).fetchone()
        if (row["revision"] if row else 0)!=expected: fail(409,"Deployment knowledge changed; refresh release")

    def execute_query(aid,body,p,agent_instructions="",knowledge_revision=None):
        today=datetime.now(timezone.utc).date().isoformat()
        with db.connect(p["tenant"]) as con:
            app_exists(con,p,aid)
            check_knowledge(con,p,aid,knowledge_revision)
            policy=get_policy(con,p)
            if body.model!="local-evidence" and (not policy["external_allowed"] or body.model not in policy["allowed_models"]): fail(403,"Model not permitted for tenant")
            embedder=embedding_for(policy)
        with db.write(p["tenant"]) as con:
            app_exists(con,p,aid)
            minute=int(time.time())//60
            con.execute("INSERT OR IGNORE INTO request_windows VALUES(?,?,0)",(p["tenant"],minute))
            if not con.execute("UPDATE request_windows SET requests=requests+1 WHERE tenant=? AND minute=? AND requests<?",(p["tenant"],minute,rpm)).rowcount: fail(429,"Tenant inference rate exceeded")
            con.execute("DELETE FROM request_windows WHERE minute<?",(minute-60,))
            quota=con.execute("SELECT quota FROM tenants WHERE id=?",(p["tenant"],)).fetchone()["quota"]
            con.execute("INSERT OR IGNORE INTO usage(tenant,day) VALUES(?,?)",(p["tenant"],today))
            if not con.execute("UPDATE usage SET reserved=reserved+?,requests=requests+1 WHERE tenant=? AND day=? AND reserved+?<=?",(len(body.question.encode())+len(agent_instructions.encode())+body.max_tokens,p["tenant"],today,len(body.question.encode())+len(agent_instructions.encode())+body.max_tokens,quota)).rowcount: fail(429,"Daily usage quota exceeded")
        try: vector=encode_tracked(embedder,[body.question],aid,p,"embedding_query")[0]
        except (ValueError,httpx.HTTPError,KeyError,TypeError): fail(503,"Embedding provider unavailable")
        with db.connect(p["tenant"]) as con:
            app_exists(con,p,aid)
            check_knowledge(con,p,aid,knowledge_revision)
            evidence=hybrid_search(con,p["tenant"],aid,body.question,vector,embedder.model,is_pg)
            if not evidence and not is_pg:
                evidence=retrieve(con.execute("SELECT id,title,body FROM documents WHERE tenant=? AND app=? ORDER BY id LIMIT 200",(p["tenant"],aid)),body.question)
        cost_event=None
        with db.write(p["tenant"]) as con:
            app_exists(con,p,aid)
            check_knowledge(con,p,aid,knowledge_revision)
            # Recheck external model permission before inference (policy may have changed).
            current_policy=get_policy(con,p)
            if body.model!="local-evidence" and (not current_policy["external_allowed"] or body.model not in current_policy["allowed_models"]):
                fail(403,"Model not permitted for tenant")
            # Conservative application quota units, not provider billed tokens.
            units=len(body.question.encode())+len(agent_instructions.encode())+sum(len(e["text"].encode()) for e in evidence)+body.max_tokens
            quota=con.execute("SELECT quota FROM tenants WHERE id=?",(p["tenant"],)).fetchone()["quota"]
            con.execute("INSERT OR IGNORE INTO usage(tenant,day) VALUES(?,?)",(p["tenant"],today))
            extra=units-len(body.question.encode())-len(agent_instructions.encode())-body.max_tokens
            if not con.execute("UPDATE usage SET reserved=reserved+? WHERE tenant=? AND day=? AND reserved+?<=?",(extra,p["tenant"],today,extra,quota)).rowcount: fail(429,"Daily usage quota exceeded")
            audit(con,p,"query.reserved",aid)
            if body.model!="local-evidence" and evidence:
                cfg=getattr(provider,"routes",{}).get(body.model)
                if not cfg: fail(400,"Unknown provider route")
                messages=grounded_messages(body.question,evidence,agent_instructions)
                bound=sum(len(m.content.encode("utf-8")) for m in messages)+256
                cost_event=reserve_paid(con,p,aid,"inference",body.model,cfg["type"],cfg["model"],bound,body.max_tokens)
        inference_started=datetime.now(timezone.utc)
        inference_clock=time.monotonic()
        try:
            if hasattr(provider,"complete"):
                completion=provider.complete(body.model,body.question,evidence,body.max_tokens,agent_instructions=agent_instructions) if agent_instructions else provider.complete(body.model,body.question,evidence,body.max_tokens)
                answer=completion.answer
            else:
                completion=None
                answer=provider.answer(body.question,evidence,body.max_tokens)
        except ProviderError as exc:
            settle_paid(p,cost_event,"inference",success=False,generation_id=getattr(exc,"generation_id",None),error_kind=getattr(exc,"kind","provider_error"))
            model_latency.labels("failed").observe(time.monotonic()-inference_clock)
            metadata_tracer.emit(current_policy,inference_started,len(evidence),0,0,False)
            with db.write(p["tenant"]) as con: audit(con,p,"query.provider_failed",aid)
            fail(503,"Model provider unavailable")
        settle_paid(p,cost_event,"inference",
                    completion.input_tokens if completion and getattr(completion,"usage_reported",False) else None,
                    completion.output_tokens if completion and getattr(completion,"usage_reported",False) else None,
                    generation_id=getattr(completion,"generation_id",None),
                    error_kind="missing_usage" if cost_event and not getattr(completion,"usage_reported",False) else None)
        with db.write(p["tenant"]) as con:
            audit(con,p,"query.completed",aid)
            if completion:
                con.execute("INSERT INTO provider_usage VALUES(?,?,?,?,?,1) ON CONFLICT(tenant,day,model) DO UPDATE SET input_tokens=provider_usage.input_tokens+excluded.input_tokens,output_tokens=provider_usage.output_tokens+excluded.output_tokens,calls=provider_usage.calls+1",(p["tenant"],today,completion.model,completion.input_tokens,completion.output_tokens))
        model_latency.labels("success").observe(time.monotonic()-inference_clock)
        trace_id=metadata_tracer.emit(current_policy,inference_started,len(evidence),
            completion.input_tokens if completion else 0,completion.output_tokens if completion else 0,True)
        result={"answer":answer,"sources":evidence,"reserved_units":units,"provider":completion.model if completion else provider.model}
        if trace_id:
            result["metadata_trace"]={"id":trace_id,"started_at":inference_started.isoformat(),"state":"queued"}
        return result


    @app.put("/v1/tenants/{tenant}/finops/budget")
    def set_finops_budget(tenant:str,body:MoneyBudgetIn,authorization:str=Header(default="")):
        if not bootstrap or not secrets.compare_digest(authorization,"Bearer "+bootstrap): fail(403,"Platform FinOps administrator required")
        if body.daily_micros>body.monthly_micros: fail(400,"Daily budget exceeds monthly budget")
        scope=body.app_id or TENANT_SCOPE
        with db.write(tenant) as con:
            if not con.execute("SELECT 1 FROM tenants WHERE id=?",(tenant,)).fetchone(): fail(404,"Tenant not found")
            if body.app_id and not con.execute("SELECT 1 FROM applications WHERE tenant=? AND id=?",(tenant,scope)).fetchone(): fail(404,"Application not found")
            con.execute("INSERT INTO cost_budgets VALUES(?,?,?,?) ON CONFLICT(tenant,scope) DO UPDATE SET daily_micros=excluded.daily_micros,monthly_micros=excluded.monthly_micros",(tenant,scope,body.daily_micros,body.monthly_micros))
            audit(con,{"tenant":tenant,"id":"bootstrap"},"finops.budget_changed",scope)
        return body.model_dump()

    @app.get("/v1/finops/summary")
    def finops_summary(month:str="",p=Depends(identity)):
        require(p,"tenant_admin")
        month=month or datetime.now(timezone.utc).strftime("%Y-%m")
        if not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])",month): fail(400,"Month must be YYYY-MM")
        with db.connect(p["tenant"]) as con: return finops.summary(con,p["tenant"],month)

    @app.get("/v1/finops/events")
    def finops_events_list(month:str="",after:str="",limit:int=100,p=Depends(identity)):
        require(p,"tenant_admin")
        month=month or datetime.now(timezone.utc).strftime("%Y-%m")
        if not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])",month) or not 1<=limit<=200: fail(400,"Invalid month or page size")
        with db.connect(p["tenant"]) as con:
            return [dict(r) for r in con.execute("SELECT e.*,d.generation_id,d.error_kind FROM cost_events e LEFT JOIN provider_call_details d ON e.tenant=d.tenant AND e.id=d.event_id WHERE e.tenant=? AND e.month=? AND e.id>? ORDER BY e.id LIMIT ?",(p["tenant"],month,after,limit))]

    @app.post("/v1/tenants/{tenant}/finops/events/{eid}/reconcile")
    def reconcile_event(tenant:str,eid:str,body:ReconcileIn,authorization:str=Header(default="")):
        if not bootstrap or not secrets.compare_digest(authorization,"Bearer "+bootstrap): fail(403,"Platform FinOps administrator required")
        with db.write(tenant) as con:
            changed=finops.reconcile(con,tenant,eid,body.confirmed_micros,body.reference)
            if changed: audit(con,{"tenant":tenant,"id":"bootstrap"},"finops.reconciled",eid)
        return {"reconciled":True,"id":eid}

    @app.get("/v1/usage")
    def usage(p=Depends(identity)):
        with db.connect(p["tenant"]) as con:
            return {"quota":con.execute("SELECT quota FROM tenants WHERE id=?",(p["tenant"],)).fetchone()["quota"],"days":[dict(r) for r in con.execute("SELECT day,reserved,requests FROM usage WHERE tenant=? ORDER BY day DESC LIMIT 30",(p["tenant"],))],"provider_usage":[dict(r) for r in con.execute("SELECT day,model,input_tokens,output_tokens,calls FROM provider_usage WHERE tenant=? ORDER BY day DESC LIMIT 100",(p["tenant"],))]}

    @app.post("/v1/apps/{aid}/actions",status_code=201)
    def request_action(aid:str,body:ActionIn,p=Depends(identity)):
        return create_action(aid,body,p)

    def create_action(aid,body,p,knowledge_revision=None):
        require(p,"tenant_admin","developer")
        with db.write(p["tenant"]) as con:
            app_exists(con,p,aid)
            check_knowledge(con,p,aid,knowledge_revision)
            old=con.execute("SELECT id,payload,requester,state FROM approvals WHERE tenant=? AND app=? AND idem=?",(p["tenant"],aid,body.idempotency_key)).fetchone()
            if old:
                if old["payload"]!=body.title or old["requester"]!=p["id"]: fail(409,"Conflicting idempotency key")
                return {"id":old["id"],"state":old["state"]}
            rid=uid()
            con.execute("INSERT INTO approvals VALUES(?,?,?,?,?,?,?,?,?,?)",(p["tenant"],aid,rid,p["id"],"create_ticket",body.title,"pending",int(time.time())+900,None,body.idempotency_key))
            audit(con,p,"action.requested",rid)
        return {"id":rid,"state":"pending"}

    def execute_workflow(wid,aid,body,p):
        lease=uid(); now=int(time.time())
        with db.write(p["tenant"]) as con:
            app_exists(con,p,aid)
            r=con.execute("SELECT state,result FROM workflow_runs WHERE tenant=? AND id=?",(p["tenant"],wid)).fetchone()
            checkpoint=con.execute("SELECT * FROM workflow_checkpoints WHERE tenant=? AND run_id=?",(p["tenant"],wid)).fetchone()
            if not checkpoint or r["state"] not in ("queued","running","failed") or checkpoint["attempts"]>=3 or (checkpoint["lease"] and checkpoint["lease_until"]>now):
                return {"id":wid,"state":r["state"],"result":json.loads(r["result"]).get("output")}
            con.execute("UPDATE workflow_checkpoints SET lease=?,lease_until=?,attempts=attempts+1 WHERE tenant=? AND run_id=?",(lease,now+300,p["tenant"],wid))
            con.execute("UPDATE workflow_runs SET state='running' WHERE tenant=? AND id=?",(p["tenant"],wid))
        def save_checkpoint(data):
            with db.write(p["tenant"]) as con:
                if not con.execute("UPDATE workflow_checkpoints SET checkpoint=? WHERE tenant=? AND run_id=? AND lease=? AND lease_until>=?",(json.dumps(data),p["tenant"],wid,lease,int(time.time()))).rowcount:
                    fail(409,"Workflow lease lost")
        def propose(title):
            # Same stable approval key across recovery attempts. Approval is never automatic.
            return create_action(aid,ActionIn(title=title,idempotency_key="workflow-"+wid),p,getattr(body,"knowledge_revision",None))
        graph=build_workflow(lambda question:execute_query(aid,QueryIn(question=question,model=body.model,max_tokens=getattr(body,"max_tokens",512)),p,getattr(body,"agent_instructions",""),getattr(body,"knowledge_revision",None)),propose,save_checkpoint)
        try:
            with tracing_context(enabled=False):
                output=graph.invoke({"question":body.question,"ticket_title":body.ticket_title,**json.loads(checkpoint["checkpoint"])},config={"recursion_limit":8})
            state=output["status"]
        except Exception:
            with db.write(p["tenant"]) as con:
                if con.execute("UPDATE workflow_checkpoints SET lease=NULL,lease_until=0 WHERE tenant=? AND run_id=? AND lease=?",(p["tenant"],wid,lease)).rowcount:
                    con.execute("UPDATE workflow_runs SET state='failed' WHERE tenant=? AND id=?",(p["tenant"],wid))
            raise
        with db.write(p["tenant"]) as con:
            if not con.execute("UPDATE workflow_checkpoints SET lease=NULL,lease_until=0 WHERE tenant=? AND run_id=? AND lease=? AND lease_until>=?",(p["tenant"],wid,lease,int(time.time()))).rowcount:
                fail(409,"Workflow lease lost")
            con.execute("UPDATE workflow_runs SET state=?,result=? WHERE tenant=? AND id=?",(state,json.dumps({"signature":digest(body.model_dump_json()),"output":output}),p["tenant"],wid))
            audit(con,p,"workflow."+state,wid)
        return {"id":wid,"state":state,"result":output}

    @app.post("/v1/apps/{aid}/workflows",status_code=201)
    def run_workflow(aid:str,body:WorkflowIn,p=Depends(identity)):
        return start_workflow(aid,body,p)

    def start_workflow(aid,body,p):
        require(p,"tenant_admin","developer")
        signature=digest(body.model_dump_json())
        with db.write(p["tenant"]) as con:
            app_exists(con,p,aid)
            old=con.execute("SELECT id,requester,state,result FROM workflow_runs WHERE tenant=? AND app=? AND idempotency=?",(p["tenant"],aid,body.idempotency_key)).fetchone()
            if old:
                if old["requester"]!=p["id"] or json.loads(old["result"]).get("signature")!=signature: fail(409,"Conflicting workflow key")
                wid=old["id"]
            else:
                wid=uid()
                con.execute("INSERT INTO workflow_runs VALUES(?,?,?,?,?,?,?)",(p["tenant"],aid,wid,p["id"],"queued",json.dumps({"signature":signature}),body.idempotency_key))
                con.execute("INSERT INTO workflow_checkpoints(tenant,run_id,body) VALUES(?,?,?)",(p["tenant"],wid,body.model_dump_json()))
        return execute_workflow(wid,aid,body,p)

    def recover_workflow(worker):
        require(worker,"tenant_admin")
        with db.connect(worker["tenant"]) as con:
            r=con.execute("""SELECT w.id,w.app,w.requester,c.body FROM workflow_runs w JOIN workflow_checkpoints c ON (w.tenant,w.id)=(c.tenant,c.run_id)
                WHERE w.tenant=? AND w.state IN ('queued','running','failed') AND c.attempts<3 AND c.lease_until<=? ORDER BY w.id LIMIT 1""",(worker["tenant"],int(time.time()))).fetchone()
            if not r: return {"status":"idle"}
            requester=con.execute("SELECT id,tenant,role FROM identities WHERE tenant=? AND id=? AND (token_hash IS NOT NULL OR subject IS NOT NULL)",(worker["tenant"],r["requester"])).fetchone()
            if requester:
                try:
                    require(dict(requester),"tenant_admin","developer")
                    app_exists(con,dict(requester),r["app"])
                except HTTPException: requester=None
        if not requester:
            with db.write(worker["tenant"]) as con:
                con.execute("UPDATE workflow_checkpoints SET attempts=3 WHERE tenant=? AND run_id=? AND lease_until<=?",(worker["tenant"],r["id"],int(time.time())))
                con.execute("UPDATE workflow_runs SET state='failed' WHERE tenant=? AND id=? AND state IN ('queued','running','failed')",(worker["tenant"],r["id"]))
            return {"status":"revoked"}
        return execute_workflow(r["id"],r["app"],(StudioWorkflowIn if "agent_version" in json.loads(r["body"]) else WorkflowIn).model_validate_json(r["body"]),dict(requester))

    app.state.recover_workflow=lambda token:recover_workflow(identity("Bearer "+token))

    @app.get("/v1/workflows/{wid}")
    def get_workflow(wid:str,p=Depends(identity)):
        with db.connect(p["tenant"]) as con:
            row=con.execute("SELECT id,app,state,result FROM workflow_runs WHERE tenant=? AND id=?",(p["tenant"],wid)).fetchone()
            if not row: fail(404,"Workflow not found")
            app_exists(con,p,row["app"])
            return {"id":row["id"],"state":row["state"],"result":json.loads(row["result"]).get("output")}

    @app.get("/v1/actions")
    def actions(after:str="",limit:int=100,p=Depends(identity)):
        if not 1 <= limit <= 200: fail(400,"Invalid page size")
        with db.connect(p["tenant"]) as con:
            if strict_apps and p["role"]!="tenant_admin":
                return [dict(r) for r in con.execute("SELECT a.id,a.app,a.action,a.payload,a.state,a.requester,a.approver,a.expires FROM approvals a JOIN application_grants g ON (a.tenant,a.app)=(g.tenant,g.app) WHERE a.tenant=? AND g.identity=? AND a.id>? ORDER BY a.id LIMIT ?",(p["tenant"],p["id"],after,limit))]
            return [dict(r) for r in con.execute("SELECT id,app,action,payload,state,requester,approver,expires FROM approvals WHERE tenant=? AND id>? ORDER BY id LIMIT ?",(p["tenant"],after,limit))]

    def deliver_action(worker):
        require(worker,"tenant_admin")
        endpoint=os.getenv("TICKET_CONNECTOR_URL","")
        if not endpoint: return {"status":"idle"}
        if not endpoint.startswith("https://"): raise ValueError("Connector requires HTTPS")
        now=int(time.time()); lease=uid()
        with db.write(worker["tenant"]) as con:
            con.execute("UPDATE action_outbox SET state='failed' WHERE tenant=? AND state='sending' AND lease_until<=? AND attempts>=5",(worker["tenant"],now))
            r=con.execute("SELECT * FROM action_outbox WHERE tenant=? AND attempts<5 AND (state='pending' OR (state='sending' AND lease_until<=?)) AND lease_until<=? ORDER BY id LIMIT 1",(worker["tenant"],now,now)).fetchone()
            if not r: return {"status":"idle"}
            con.execute("UPDATE action_outbox SET state='sending',attempts=attempts+1,lease=?,lease_until=? WHERE tenant=? AND id=?",(lease,now+120,worker["tenant"],r["id"]))
        try:
            with httpx.Client(timeout=15,follow_redirects=False,trust_env=False) as client:
                response=client.post(endpoint,json=json.loads(r["payload"]),headers={"Authorization":"Bearer "+os.getenv("TICKET_CONNECTOR_TOKEN",""),"Idempotency-Key":worker["tenant"]+":"+r["id"]})
                response.raise_for_status()
            state="delivered"
        except Exception:
            state="failed" if r["attempts"]+1>=5 else "pending"
        with db.write(worker["tenant"]) as con:
            if con.execute("UPDATE action_outbox SET state=?,lease=NULL,lease_until=? WHERE tenant=? AND id=? AND lease=?",(state,0 if state!="pending" else int(time.time())+min(300,2**(r["attempts"]+1)*5),worker["tenant"],r["id"],lease)).rowcount:
                audit(con,worker,"outbox."+state,r["id"])
        return {"id":r["id"],"status":state}

    app.state.deliver_action=lambda token:deliver_action(identity("Bearer "+token))

    @app.get("/v1/actions/{rid}/delivery")
    def delivery_status(rid:str,p=Depends(identity)):
        with db.connect(p["tenant"]) as con:
            r=con.execute("SELECT id,app,state,attempts FROM action_outbox WHERE tenant=? AND id=?",(p["tenant"],rid)).fetchone()
            if not r: fail(404,"Delivery not found")
            app_exists(con,p,r["app"])
            return dict(r)

    @app.post("/v1/actions/{rid}/approve")
    def approve(rid:str,p=Depends(identity)):
        require(p,"tenant_admin")
        with db.write(p["tenant"]) as con:
            r=con.execute("SELECT * FROM approvals WHERE tenant=? AND id=?",(p["tenant"],rid)).fetchone()
            if not r: fail(404,"Action not found")
            if r["requester"]==p["id"]: fail(403,"Requester cannot approve own action")
            if r["state"]=="executed": return {"id":rid,"state":"executed","ticket_id":rid}
            if r["state"]!="pending" or r["expires"]<time.time(): fail(409,"Action expired or not pending")
            # Same transaction makes the synthetic side effect and state change atomic.
            con.execute("INSERT INTO tickets VALUES(?,?,?,?)",(p["tenant"],r["app"],rid,r["payload"]))
            con.execute("UPDATE approvals SET state='executed',approver=? WHERE tenant=? AND id=?",(p["id"],p["tenant"],rid))
            if os.getenv("TICKET_CONNECTOR_URL"):
                con.execute("INSERT INTO action_outbox(tenant,id,app,payload,state) VALUES(?,?,?,?,'pending')",(p["tenant"],rid,r["app"],json.dumps({"tenant_id":p["tenant"],"ticket_id":rid,"title":r["payload"]})))
            audit(con,p,"action.approved_and_executed",rid)
        return {"id":rid,"state":"executed","ticket_id":rid}

    @app.post("/v1/actions/{rid}/reject")
    def reject(rid:str,p=Depends(identity)):
        require(p,"tenant_admin")
        with db.write(p["tenant"]) as con:
            r=con.execute("SELECT state,requester,expires FROM approvals WHERE tenant=? AND id=?",(p["tenant"],rid)).fetchone()
            if not r: fail(404,"Action not found")
            if r["requester"]==p["id"]: fail(403,"Requester cannot review own action")
            if r["state"]!="pending" or r["expires"]<time.time(): fail(409,"Action expired or not pending")
            con.execute("UPDATE approvals SET state='rejected',approver=? WHERE tenant=? AND id=?",(p["id"],p["tenant"],rid))
            audit(con,p,"action.rejected",rid)
        return {"id":rid,"state":"rejected"}

    @app.get("/v1/audit")
    def events(p=Depends(identity)):
        require(p,"tenant_admin")
        with db.connect(p["tenant"]) as con:
            return [dict(r) for r in con.execute("SELECT seq,actor,event,resource,ts FROM audit WHERE tenant=? ORDER BY seq DESC LIMIT 200",(p["tenant"],))]
    def studio_model_allowed(con,p,model):
        policy=get_policy(con,p)
        if model not in getattr(provider,"routes",{"local-evidence":{}}): fail(400,"Unknown model")
        if model!="local-evidence" and (not policy["external_allowed"] or model not in policy["allowed_models"]): fail(403,"Model not permitted for tenant")

    def studio_ask(aid,question,spec,p,knowledge_revision=None):
        return execute_query(aid,QueryIn(question=question,model=spec.model,max_tokens=spec.max_tokens),p,spec.instructions,knowledge_revision)

    def studio_workflow(aid,agent_id,n,body,spec,p,knowledge_revision=None):
        key="studio-"+digest(agent_id+":"+body.environment+":"+body.idempotency_key)
        return start_workflow(aid,StudioWorkflowIn(question=body.question,ticket_title=body.ticket_title,idempotency_key=key,model=spec.model,agent_instructions=spec.instructions,max_tokens=spec.max_tokens,agent_version=n,knowledge_revision=knowledge_revision),p)

    register_studio(app,db,identity,require,app_exists,audit,studio_model_allowed,studio_ask,studio_workflow)
    app.add_middleware(AdmissionGuard,max_active=int(os.getenv("MAX_ACTIVE_REQUESTS","64")),
                       on_reject=lambda status:rejected.labels(str(status)).inc())
    return app

app=create_app()
