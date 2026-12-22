import hashlib
import sqlite3
import jwt
import os
import secrets
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal
from fastapi import FastAPI, Depends, HTTPException, Header, Request
from fastapi.responses import FileResponse, PlainTextResponse
from pydantic import BaseModel, Field
from .db import Database
from .auth import OIDCVerifier
from .provider import ModelProvider, ProviderError
from .retrieval import retrieve

def digest(value): return hashlib.sha256(value.encode()).hexdigest()
def uid(): return uuid.uuid4().hex
def fail(status, detail): raise HTTPException(status,detail)
def audit(con, p, event, resource):
    con.execute("INSERT INTO audit(tenant,actor,event,resource) VALUES(?,?,?,?)",(p["tenant"],p["id"],event,resource))

class TenantIn(BaseModel):
    name: str = Field(min_length=1,max_length=100)
    daily_budget: int = Field(default=50000,ge=1,le=100000000)
class IdentityIn(BaseModel):
    role: Literal["tenant_admin","developer","viewer"]
class OIDCBinding(BaseModel):
    tenant_id: str = Field(min_length=1,max_length=64)
    subject: str = Field(min_length=1,max_length=255)
    role: Literal["tenant_admin","developer","viewer"]
class AppIn(BaseModel):
    name: str = Field(min_length=1,max_length=100)
class DocIn(BaseModel):
    title: str = Field(min_length=1,max_length=200)
    text: str = Field(min_length=1,max_length=50000)
class QueryIn(BaseModel):
    question: str = Field(min_length=1,max_length=2000)
    max_tokens: int = Field(default=512,ge=32,le=2048)
class ActionIn(BaseModel):
    title: str = Field(min_length=1,max_length=200)
    idempotency_key: str = Field(min_length=8,max_length=100)

def create_app(path=None, bootstrap=None, provider=None, verifier=None, requests_per_minute=None):
    db = Database(path or os.getenv("DB_PATH","data/platform.db"))
    bootstrap = bootstrap if bootstrap is not None else os.getenv("BOOTSTRAP_TOKEN","")
    provider = provider or ModelProvider()
    verifier = verifier or OIDCVerifier.from_env()
    rpm = requests_per_minute if requests_per_minute is not None else int(os.getenv("TENANT_REQUESTS_PER_MINUTE","60"))
    if rpm < 1: raise ValueError("TENANT_REQUESTS_PER_MINUTE must be positive")
    app = FastAPI(title="LSK Enterprise AI Platform", version="0.1.0")
    stats = {"requests":0,"errors":0}
    @app.middleware("http")
    async def observe(request: Request, call_next):
        request_id=uid()
        stats["requests"]+=1
        response=await call_next(request)
        if response.status_code>=500: stats["errors"]+=1
        response.headers["X-Request-ID"]=request_id
        response.headers["Cache-Control"]="no-store"
        response.headers["X-Content-Type-Options"]="nosniff"
        return response

    def identity(authorization: str = Header(default="")):
        scheme, _, token=authorization.partition(" ")
        if scheme.lower()!="bearer" or not token: fail(401,"Bearer credential required")
        with db.connect() as con:
            row=con.execute("SELECT id,tenant,role FROM identities WHERE token_hash=?",(digest(token),)).fetchone()
        if not row and verifier and token.count(".")==2:
            try: subject=verifier.subject(token)
            except jwt.PyJWTError: fail(401,"Invalid OIDC credential")
            with db.connect() as con:
                row=con.execute("SELECT id,tenant,role FROM identities WHERE subject=?",(subject,)).fetchone()
        if not row: fail(401,"Invalid credential")
        return dict(row)

    def require(p,*roles):
        if p["role"] not in roles: fail(403,"Permission denied")

    def app_exists(con,p,app_id):
        if not con.execute("SELECT 1 FROM applications WHERE tenant=? AND id=?",(p["tenant"],app_id)).fetchone(): fail(404,"Application not found")

    def new_identity(con,tenant,role):
        ident, raw=uid(),secrets.token_urlsafe(32)
        con.execute("INSERT INTO identities(id,tenant,role,token_hash) VALUES(?,?,?,?)",(ident,tenant,role,digest(raw)))
        return {"identity_id":ident,"token":raw,"role":role,"tenant_id":tenant}

    @app.get("/", include_in_schema=False)
    def portal():
        return FileResponse(Path(__file__).with_name("portal.html"),headers={"Content-Security-Policy":"default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'"})

    @app.get("/healthz")
    def health(): return {"status":"ok"}

    @app.get("/readyz")
    def ready():
        with db.connect() as con: con.execute("SELECT 1")
        return {"status":"ready"}

    @app.get("/metrics",response_class=PlainTextResponse)
    def metrics():
        return "# TYPE platform_http_requests_total counter\nplatform_http_requests_total "+str(stats["requests"])+"\n# TYPE platform_http_errors_total counter\nplatform_http_errors_total "+str(stats["errors"])+"\n"

    @app.post("/v1/tenants",status_code=201)
    def create_tenant(body:TenantIn, authorization:str=Header(default="")):
        if not bootstrap or not secrets.compare_digest(authorization,"Bearer "+bootstrap): fail(403,"Bootstrap authorization required")
        tenant=uid()
        with db.write() as con:
            con.execute("INSERT INTO tenants VALUES(?,?,?)",(tenant,body.name,body.daily_budget))
            result=new_identity(con,tenant,"tenant_admin")
            audit(con,{"tenant":tenant,"id":"bootstrap"},"tenant.created",tenant)
        return result

    @app.post("/v1/oidc-bindings",status_code=201)
    def bind_oidc(body:OIDCBinding,authorization:str=Header(default="")):
        if not verifier: fail(503,"OIDC not configured")
        if not bootstrap or not secrets.compare_digest(authorization,"Bearer "+bootstrap): fail(403,"Bootstrap authorization required")
        ident=uid()
        with db.write() as con:
            if not con.execute("SELECT 1 FROM tenants WHERE id=?",(body.tenant_id,)).fetchone(): fail(404,"Tenant not found")
            try: con.execute("INSERT INTO identities(id,tenant,role,subject) VALUES(?,?,?,?)",(ident,body.tenant_id,body.role,body.subject))
            except sqlite3.IntegrityError: fail(409,"OIDC subject already bound")
            audit(con,{"tenant":body.tenant_id,"id":"bootstrap"},"oidc.bound",ident)
        return {"identity_id":ident,"role":body.role}

    @app.get("/v1/me")
    def me(p=Depends(identity)): return p

    @app.post("/v1/identities",status_code=201)
    def add_identity(body:IdentityIn,p=Depends(identity)):
        require(p,"tenant_admin")
        with db.write() as con:
            result=new_identity(con,p["tenant"],body.role)
            audit(con,p,"identity.created",result["identity_id"])
        return result

    @app.delete("/v1/identities/{target}")
    def revoke(target:str,p=Depends(identity)):
        require(p,"tenant_admin")
        if target==p["id"]: fail(400,"Cannot revoke own credential")
        with db.write() as con:
            if not con.execute("UPDATE identities SET token_hash=NULL,subject=NULL WHERE tenant=? AND id=? AND (token_hash IS NOT NULL OR subject IS NOT NULL)",(p["tenant"],target)).rowcount: fail(404,"Identity not found")
            audit(con,p,"identity.revoked",target)
        return {"revoked":True}

    @app.post("/v1/apps",status_code=201)
    def register(body:AppIn,p=Depends(identity)):
        require(p,"tenant_admin","developer")
        aid=uid()
        with db.write() as con:
            con.execute("INSERT INTO applications VALUES(?,?,?)",(p["tenant"],aid,body.name))
            audit(con,p,"application.created",aid)
        return {"id":aid,"name":body.name}

    @app.get("/v1/apps")
    def apps(p=Depends(identity)):
        with db.connect() as con:
            return [dict(r) for r in con.execute("SELECT id,name FROM applications WHERE tenant=?",(p["tenant"],))]

    @app.post("/v1/apps/{aid}/documents",status_code=201)
    def ingest(aid:str,body:DocIn,p=Depends(identity)):
        require(p,"tenant_admin","developer")
        did=uid()
        with db.write() as con:
            app_exists(con,p,aid)
            existing=con.execute("SELECT id FROM documents WHERE tenant=? AND app=? AND digest=?",(p["tenant"],aid,digest(body.text))).fetchone()
            if existing: return {"id":existing["id"],"duplicate":True}
            con.execute("INSERT INTO documents VALUES(?,?,?,?,?,?)",(p["tenant"],aid,did,body.title,body.text,digest(body.text)))
            audit(con,p,"document.ingested",did)
        return {"id":did,"duplicate":False}

    @app.get("/v1/apps/{aid}/documents")
    def list_docs(aid:str,p=Depends(identity)):
        with db.connect() as con:
            app_exists(con,p,aid)
            return [dict(r) for r in con.execute("SELECT id,title FROM documents WHERE tenant=? AND app=?",(p["tenant"],aid))]

    @app.delete("/v1/apps/{aid}/documents/{did}")
    def delete_doc(aid:str,did:str,p=Depends(identity)):
        require(p,"tenant_admin","developer")
        with db.write() as con:
            app_exists(con,p,aid)
            if not con.execute("DELETE FROM documents WHERE tenant=? AND app=? AND id=?",(p["tenant"],aid,did)).rowcount: fail(404,"Document not found")
            audit(con,p,"document.deleted",did)
        return {"deleted":True}

    @app.post("/v1/apps/{aid}/query")
    def query(aid:str,body:QueryIn,p=Depends(identity)):
        today=datetime.now(timezone.utc).date().isoformat()
        with db.write() as con:
            app_exists(con,p,aid)
            minute=int(time.time())//60
            con.execute("INSERT OR IGNORE INTO request_windows VALUES(?,?,0)",(p["tenant"],minute))
            if not con.execute("UPDATE request_windows SET requests=requests+1 WHERE tenant=? AND minute=? AND requests<?",(p["tenant"],minute,rpm)).rowcount: fail(429,"Tenant inference rate exceeded")
            con.execute("DELETE FROM request_windows WHERE minute<?",(minute-60,))
            evidence=retrieve(con.execute("SELECT id,title,body FROM documents WHERE tenant=? AND app=?",(p["tenant"],aid)),body.question)
            # Conservative application quota units, not provider billed tokens.
            units=len(body.question.encode())+sum(len(e["text"].encode()) for e in evidence)+body.max_tokens
            quota=con.execute("SELECT quota FROM tenants WHERE id=?",(p["tenant"],)).fetchone()[0]
            con.execute("INSERT OR IGNORE INTO usage(tenant,day) VALUES(?,?)",(p["tenant"],today))
            if not con.execute("UPDATE usage SET reserved=reserved+?,requests=requests+1 WHERE tenant=? AND day=? AND reserved+?<=?",(units,p["tenant"],today,units,quota)).rowcount: fail(429,"Daily usage quota exceeded")
            audit(con,p,"query.reserved",aid)
        try:
            answer=provider.answer(body.question,evidence,body.max_tokens)
        except ProviderError:
            with db.write() as con: audit(con,p,"query.provider_failed",aid)
            fail(503,"Model provider unavailable")
        with db.write() as con: audit(con,p,"query.completed",aid)
        return {"answer":answer,"sources":evidence,"reserved_units":units,"provider":provider.model}

    @app.get("/v1/usage")
    def usage(p=Depends(identity)):
        with db.connect() as con:
            return {"quota":con.execute("SELECT quota FROM tenants WHERE id=?",(p["tenant"],)).fetchone()[0],"days":[dict(r) for r in con.execute("SELECT day,reserved,requests FROM usage WHERE tenant=? ORDER BY day DESC LIMIT 30",(p["tenant"],))]}

    @app.post("/v1/apps/{aid}/actions",status_code=201)
    def request_action(aid:str,body:ActionIn,p=Depends(identity)):
        require(p,"tenant_admin","developer")
        with db.write() as con:
            app_exists(con,p,aid)
            old=con.execute("SELECT id,payload,requester,state FROM approvals WHERE tenant=? AND app=? AND idem=?",(p["tenant"],aid,body.idempotency_key)).fetchone()
            if old:
                if old["payload"]!=body.title or old["requester"]!=p["id"]: fail(409,"Conflicting idempotency key")
                return {"id":old["id"],"state":old["state"]}
            rid=uid()
            con.execute("INSERT INTO approvals VALUES(?,?,?,?,?,?,?,?,?,?)",(p["tenant"],aid,rid,p["id"],"create_ticket",body.title,"pending",int(time.time())+900,None,body.idempotency_key))
            audit(con,p,"action.requested",rid)
        return {"id":rid,"state":"pending"}

    @app.get("/v1/actions")
    def actions(p=Depends(identity)):
        with db.connect() as con:
            return [dict(r) for r in con.execute("SELECT id,app,action,payload,state,requester,approver,expires FROM approvals WHERE tenant=?",(p["tenant"],))]

    @app.post("/v1/actions/{rid}/approve")
    def approve(rid:str,p=Depends(identity)):
        require(p,"tenant_admin")
        with db.write() as con:
            r=con.execute("SELECT * FROM approvals WHERE tenant=? AND id=?",(p["tenant"],rid)).fetchone()
            if not r: fail(404,"Action not found")
            if r["requester"]==p["id"]: fail(403,"Requester cannot approve own action")
            if r["state"]=="executed": return {"id":rid,"state":"executed","ticket_id":rid}
            if r["state"]!="pending" or r["expires"]<time.time(): fail(409,"Action expired or not pending")
            # Same transaction makes the synthetic side effect and state change atomic.
            con.execute("INSERT INTO tickets VALUES(?,?,?,?)",(p["tenant"],r["app"],rid,r["payload"]))
            con.execute("UPDATE approvals SET state='executed',approver=? WHERE tenant=? AND id=?",(p["id"],p["tenant"],rid))
            audit(con,p,"action.approved_and_executed",rid)
        return {"id":rid,"state":"executed","ticket_id":rid}

    @app.post("/v1/actions/{rid}/reject")
    def reject(rid:str,p=Depends(identity)):
        require(p,"tenant_admin")
        with db.write() as con:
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
        with db.connect() as con:
            return [dict(r) for r in con.execute("SELECT seq,actor,event,resource,ts FROM audit WHERE tenant=? ORDER BY seq DESC LIMIT 200",(p["tenant"],))]
    return app

app=create_app()
