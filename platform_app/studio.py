"""Tenant-scoped declarative agent studio; no user-supplied code or arbitrary tools."""
import json
import time
import uuid
from typing import Literal
from fastapi import Depends, HTTPException
from pydantic import BaseModel, Field, model_validator

Environment = Literal["development","staging","production"]

class EvaluationCase(BaseModel):
    question: str = Field(min_length=1,max_length=2000)
    expect_sources: bool
    answer_contains: str = Field(default="",max_length=200)

class AgentSpec(BaseModel):
    description: str = Field(default="",max_length=500)
    instructions: str = Field(min_length=1,max_length=2000)
    model: str = Field(default="local-evidence",min_length=1,max_length=100)
    max_tokens: int = Field(default=512,ge=32,le=2048)
    workflow: Literal["grounded_qa","ticket_proposal"]="grounded_qa"
    tests: list[EvaluationCase] = Field(min_length=2,max_length=5)
    @model_validator(mode="after")
    def test_coverage(self):
        if not any(c.expect_sources and c.answer_contains.strip() for c in self.tests):
            raise ValueError("Include a grounded case with an expected answer phrase")
        if not any(not c.expect_sources for c in self.tests):
            raise ValueError("Include a no-evidence case")
        return self

class CreateAgent(BaseModel):
    name: str = Field(min_length=1,max_length=100)
    spec: AgentSpec

class ReleaseIn(BaseModel):
    version: int = Field(ge=1)
    environment: Environment
    expected_revision: int = Field(ge=0)
    operation: Literal["promote","rollback"]="promote"

class ReviewIn(BaseModel):
    decision: Literal["approve","reject"]

class PreviewIn(BaseModel):
    question: str = Field(min_length=1,max_length=2000)

class RunIn(BaseModel):
    environment: Environment="production"
    question: str = Field(min_length=1,max_length=2000)
    ticket_title: str = Field(default="",max_length=200)
    idempotency_key: str = Field(default="",max_length=100)

def now(): return int(time.time())
def uid(): return uuid.uuid4().hex
def fail(status,message): raise HTTPException(status,message)

def register_studio(app,db,identity,require,app_exists,audit,model_allowed,ask,workflow):
    prefix="/v1/apps/{aid}/agents"
    def manage(p): require(p,"tenant_admin","developer")
    def agent(con,p,aid,agent_id):
        app_exists(con,p,aid)
        r=con.execute("SELECT * FROM studio_agents WHERE tenant=? AND app=? AND id=?",(p["tenant"],aid,agent_id)).fetchone()
        if not r: fail(404,"Agent not found")
        return dict(r)
    def version(con,p,agent_id,n):
        r=con.execute("SELECT * FROM studio_versions WHERE tenant=? AND agent=? AND version=?",(p["tenant"],agent_id,n)).fetchone()
        if not r: fail(404,"Version not found")
        return AgentSpec.model_validate_json(r["spec"])
    def knowledge_revision(con,p,aid):
        row=con.execute("SELECT revision FROM studio_knowledge_revisions WHERE tenant=? AND app=?",(p["tenant"],aid)).fetchone()
        return row["revision"] if row else 0
    def deployments(con,p,agent_id):
        return [dict(r) for r in con.execute("SELECT environment,version,revision,release_id FROM studio_deployments WHERE tenant=? AND agent=? ORDER BY environment",(p["tenant"],agent_id))]
    def current(con,p,agent_id,env):
        return con.execute("SELECT version,revision FROM studio_deployments WHERE tenant=? AND agent=? AND environment=?",(p["tenant"],agent_id,env)).fetchone()
    def latest_eval(con,p,agent_id,n):
        r=con.execute("SELECT seq,state,knowledge_revision,results,started FROM studio_evaluations WHERE tenant=? AND agent=? AND version=? ORDER BY seq DESC LIMIT 1",(p["tenant"],agent_id,n)).fetchone()
        return {**dict(r),"results":json.loads(r["results"])} if r else None
    def validate_release(con,p,aid,agent_id,body):
        spec=version(con,p,agent_id,body.version)
        model_allowed(con,p,spec.model)
        active=current(con,p,agent_id,body.environment)
        if (active["revision"] if active else 0)!=body.expected_revision: fail(409,"Deployment changed; refresh before releasing")
        if active and active["version"]==body.version: fail(409,"Version already active")
        ev=latest_eval(con,p,agent_id,body.version)
        if not ev or ev["state"]!="passed" or ev["knowledge_revision"]!=knowledge_revision(con,p,aid): fail(409,"Pass evaluation against current knowledge before release")
        if body.operation=="rollback":
            if not con.execute("SELECT 1 FROM studio_releases WHERE tenant=? AND agent=? AND environment=? AND version=? AND state='deployed'",(p["tenant"],agent_id,body.environment,body.version)).fetchone(): fail(409,"Rollback requires previously deployed version")
        elif body.environment!="development":
            prior=current(con,p,agent_id,"development" if body.environment=="staging" else "staging")
            if not prior or prior["version"]!=body.version: fail(409,"Promote the same version from the preceding environment")
    def deploy(con,p,agent_id,body,rid):
        con.execute("INSERT INTO studio_deployments VALUES(?,?,?,?,?,?) ON CONFLICT(tenant,agent,environment) DO UPDATE SET version=excluded.version,revision=excluded.revision,release_id=excluded.release_id",(p["tenant"],agent_id,body.environment,body.version,body.expected_revision+1,rid))
        con.execute("UPDATE studio_releases SET state='deployed',reviewer=?,decided=? WHERE tenant=? AND id=?",(p["id"],now(),p["tenant"],rid))
        audit(con,p,"studio."+body.operation+"."+body.environment,rid)

    @app.get(prefix)
    def list_agents(aid:str,p=Depends(identity)):
        with db.connect(p["tenant"]) as con:
            app_exists(con,p,aid)
            rows=con.execute("SELECT id,name,created FROM studio_agents WHERE tenant=? AND app=? ORDER BY created DESC,id LIMIT 200",(p["tenant"],aid)).fetchall()
            by_agent={}
            for d in con.execute("""SELECT d.agent,d.environment,d.version,d.revision,d.release_id FROM studio_deployments d JOIN studio_agents a ON (a.tenant,a.id)=(d.tenant,d.agent) WHERE d.tenant=? AND a.app=? ORDER BY d.environment""",(p["tenant"],aid)):
                by_agent.setdefault(d["agent"],[]).append({k:d[k] for k in ("environment","version","revision","release_id")})
            result=[]
            for r in rows:
                d=by_agent.get(r["id"],[])
                if p["role"]=="viewer":
                    d=[x for x in d if x["environment"]=="production"]
                    if not d: continue
                result.append({**dict(r),"deployments":d})
            return result

    @app.post(prefix,status_code=201)
    def create_agent(aid:str,body:CreateAgent,p=Depends(identity)):
        manage(p); agent_id=uid()
        with db.write(p["tenant"]) as con:
            app_exists(con,p,aid)
            model_allowed(con,p,body.spec.model)
            if con.execute("SELECT 1 FROM studio_agents WHERE tenant=? AND app=? AND name=?",(p["tenant"],aid,body.name)).fetchone(): fail(409,"Agent name exists in application")
            con.execute("INSERT INTO studio_agents VALUES(?,?,?,?,?,?)",(p["tenant"],aid,agent_id,body.name,p["id"],now()))
            con.execute("INSERT INTO studio_versions VALUES(?,?,?,?,?,?)",(p["tenant"],agent_id,1,body.spec.model_dump_json(),p["id"],now()))
            audit(con,p,"studio.agent_created",agent_id)
        return {"id":agent_id,"name":body.name,"version":1}

    @app.get(prefix+"/{agent_id}")
    def details(aid:str,agent_id:str,p=Depends(identity)):
        manage(p)
        with db.connect(p["tenant"]) as con:
            a=agent(con,p,aid,agent_id)
            a["versions"]=[dict(r) for r in con.execute("SELECT version,creator,created FROM studio_versions WHERE tenant=? AND agent=? ORDER BY version DESC LIMIT 100",(p["tenant"],agent_id))]
            a["deployments"]=deployments(con,p,agent_id)
            a["knowledge_revision"]=knowledge_revision(con,p,aid)
            a["releases"]=[dict(r) for r in con.execute("SELECT id,environment,version,expected_revision,operation,state,requester,reviewer,created,decided FROM studio_releases WHERE tenant=? AND agent=? ORDER BY created DESC,id DESC LIMIT 100",(p["tenant"],agent_id))]
            a["runs"]=[dict(r) for r in con.execute("SELECT id,version,environment,status,latency_ms,created FROM studio_runs WHERE tenant=? AND agent=? ORDER BY created DESC,id DESC LIMIT 50",(p["tenant"],agent_id))]
            return a

    @app.post(prefix+"/{agent_id}/versions",status_code=201)
    def add_version(aid:str,agent_id:str,body:AgentSpec,p=Depends(identity)):
        manage(p)
        with db.write(p["tenant"]) as con:
            agent(con,p,aid,agent_id)
            model_allowed(con,p,body.model)
            n=con.execute("SELECT max(version) AS n FROM studio_versions WHERE tenant=? AND agent=?",(p["tenant"],agent_id)).fetchone()["n"]+1
            con.execute("INSERT INTO studio_versions VALUES(?,?,?,?,?,?)",(p["tenant"],agent_id,n,body.model_dump_json(),p["id"],now()))
            audit(con,p,"studio.version_created",agent_id)
        return {"version":n}

    @app.get(prefix+"/{agent_id}/versions/{n}")
    def get_version(aid:str,agent_id:str,n:int,p=Depends(identity)):
        manage(p)
        with db.connect(p["tenant"]) as con:
            agent(con,p,aid,agent_id)
            return {"version":n,"spec":version(con,p,agent_id,n).model_dump(),"evaluation":latest_eval(con,p,agent_id,n)}

    @app.post(prefix+"/{agent_id}/versions/{n}/preview")
    def preview(aid:str,agent_id:str,n:int,body:PreviewIn,p=Depends(identity)):
        manage(p)
        with db.connect(p["tenant"]) as con:
            agent(con,p,aid,agent_id)
            spec=version(con,p,agent_id,n)
            model_allowed(con,p,spec.model)
        result=ask(aid,body.question,spec,p)
        return {"version":n,"environment":"preview","result":result}

    @app.post(prefix+"/{agent_id}/versions/{n}/evaluate")
    def evaluate(aid:str,agent_id:str,n:int,p=Depends(identity)):
        manage(p)
        with db.write(p["tenant"]) as con:
            agent(con,p,aid,agent_id)
            spec=version(con,p,agent_id,n)
            model_allowed(con,p,spec.model)
            prev=latest_eval(con,p,agent_id,n)
            if prev and prev["state"]=="running" and prev["started"]+300>now(): fail(409,"Evaluation already running")
            if prev and prev["state"]=="running":
                con.execute("UPDATE studio_evaluations SET state='failed' WHERE tenant=? AND agent=? AND version=? AND seq=?",(p["tenant"],agent_id,n,prev["seq"]))
            seq=prev["seq"]+1 if prev else 1
            kr=knowledge_revision(con,p,aid)
            con.execute("INSERT INTO studio_evaluations VALUES(?,?,?,?,?,?,?,?,?)",(p["tenant"],agent_id,n,seq,"running",kr,"[]",p["id"],now()))
        results=[]
        for i,case in enumerate(spec.tests):
            try:
                result=ask(aid,case.question,spec,p)
                sources=bool(result["sources"])
                phrase=not case.answer_contains or case.answer_contains.casefold() in result["answer"].casefold()
                results.append({"case":i+1,"passed":sources==case.expect_sources and phrase,"sources":sources,"phrase_match":phrase})
            except Exception:
                results.append({"case":i+1,"passed":False,"error":"Execution failed; inspect service status and policy"})
                break
        passed=len(results)==len(spec.tests) and all(r["passed"] for r in results)
        with db.write(p["tenant"]) as con:
            agent(con,p,aid,agent_id)
            passed=passed and kr==knowledge_revision(con,p,aid)
            state="passed" if passed else "failed"
            if not con.execute("UPDATE studio_evaluations SET state=?,results=? WHERE tenant=? AND agent=? AND version=? AND seq=? AND state='running'",(state,json.dumps(results),p["tenant"],agent_id,n,seq)).rowcount: fail(409,"Evaluation expired")
            audit(con,p,"studio.evaluation."+state,agent_id)
            return latest_eval(con,p,agent_id,n)

    @app.post(prefix+"/{agent_id}/releases",status_code=201)
    def release(aid:str,agent_id:str,body:ReleaseIn,p=Depends(identity)):
        manage(p); rid=uid()
        with db.write(p["tenant"]) as con:
            agent(con,p,aid,agent_id)
            validate_release(con,p,aid,agent_id,body)
            if con.execute("SELECT 1 FROM studio_releases WHERE tenant=? AND agent=? AND environment=? AND state='pending'",(p["tenant"],agent_id,body.environment)).fetchone(): fail(409,"Pending release awaits review")
            con.execute("INSERT INTO studio_releases VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",(p["tenant"],agent_id,rid,body.environment,body.version,body.expected_revision,body.operation,"pending",p["id"],None,now(),None))
            if body.environment!="production": deploy(con,p,agent_id,body,rid)
            else: audit(con,p,"studio.release_requested",rid)
        return {"id":rid,"state":"pending" if body.environment=="production" else "deployed"}

    @app.post(prefix+"/{agent_id}/releases/{rid}/review")
    def review(aid:str,agent_id:str,rid:str,body:ReviewIn,p=Depends(identity)):
        require(p,"tenant_admin")
        with db.write(p["tenant"]) as con:
            agent(con,p,aid,agent_id)
            r=con.execute("SELECT * FROM studio_releases WHERE tenant=? AND agent=? AND id=?",(p["tenant"],agent_id,rid)).fetchone()
            if not r: fail(404,"Release not found")
            if r["state"]!="pending": fail(409,"Release already decided")
            if r["requester"]==p["id"]: fail(403,"Independent administrator required")
            if body.decision=="reject":
                con.execute("UPDATE studio_releases SET state='rejected',reviewer=?,decided=? WHERE tenant=? AND id=?",(p["id"],now(),p["tenant"],rid))
                audit(con,p,"studio.release_rejected",rid)
                return {"id":rid,"state":"rejected"}
            requester=con.execute("SELECT id,tenant,role FROM identities WHERE tenant=? AND id=? AND (token_hash IS NOT NULL OR subject IS NOT NULL)",(p["tenant"],r["requester"])).fetchone()
            if not requester: fail(409,"Release requester revoked")
            manage(dict(requester));app_exists(con,dict(requester),aid)
            release_body=ReleaseIn(version=r["version"],environment=r["environment"],expected_revision=r["expected_revision"],operation=r["operation"])
            validate_release(con,p,aid,agent_id,release_body)
            deploy(con,p,agent_id,release_body,rid)
            return {"id":rid,"state":"deployed"}

    @app.post(prefix+"/{agent_id}/run")
    def run(aid:str,agent_id:str,body:RunIn,p=Depends(identity)):
        if body.environment!="production": manage(p)
        with db.connect(p["tenant"]) as con:
            agent(con,p,aid,agent_id)
            active=current(con,p,agent_id,body.environment)
            if not active: fail(409,"No active deployment")
            n=active["version"]; spec=version(con,p,agent_id,n)
            model_allowed(con,p,spec.model)
        if body.ticket_title:
            if spec.workflow!="ticket_proposal": fail(403,"Agent does not have ticket proposal capability")
            manage(p)
            if body.environment!="production": fail(403,"Ticket proposals are enabled only in production")
            if len(body.idempotency_key)<8: fail(400,"Ticket proposal requires an idempotency key")
        rid=uid(); start=time.monotonic(); status="failed"
        try:
            result=workflow(aid,agent_id,n,body,spec,p) if body.ticket_title else ask(aid,body.question,spec,p)
            status="success"
            return {"run_id":rid,"version":n,"environment":body.environment,"result":result}
        finally:
            with db.write(p["tenant"]) as con:
                con.execute("INSERT INTO studio_runs VALUES(?,?,?,?,?,?,?,?,?)",(p["tenant"],agent_id,rid,n,body.environment,p["id"],status,int((time.monotonic()-start)*1000),now()))
                audit(con,p,"studio.run."+status,agent_id)
