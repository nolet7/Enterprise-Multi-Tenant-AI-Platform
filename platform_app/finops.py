"""Tenant-scoped inference/embedding cost ledger. Integer USD micro-units; no floats."""
import json
import os
import uuid
import time
from datetime import datetime, timezone
from dataclasses import dataclass

MICROS = 1_000_000
TENANT_SCOPE = "tenant"

class FinanceError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status, self.message = status, message

@dataclass(frozen=True)
class Rate:
    version: str
    provider: str
    model: str
    input_micros_per_million: int
    output_micros_per_million: int

    def price(self, input_tokens, output_tokens):
        numerator=input_tokens*self.input_micros_per_million+output_tokens*self.output_micros_per_million
        return (numerator+MICROS-1)//MICROS

def period_totals(con,tenant,scope,period):
    row=con.execute("SELECT estimated,held,reconciled,calls,unresolved FROM cost_periods WHERE tenant=? AND scope=? AND period=?",(tenant,scope,period)).fetchone()
    return dict(row) if row else dict(estimated=0,held=0,reconciled=0,calls=0,unresolved=0)

def budget(con,tenant,scope):
    row=con.execute("SELECT daily_micros,monthly_micros FROM cost_budgets WHERE tenant=? AND scope=?",(tenant,scope)).fetchone()
    return dict(row) if row else None

def move(con,tenant,app,day,estimated=0,held=0,reconciled=0,calls=0,unresolved=0):
    for scope in (TENANT_SCOPE,app):
        for period in (day,day[:7]):
            con.execute("""INSERT INTO cost_periods(tenant,scope,period,estimated,held,reconciled,calls,unresolved)
                 VALUES(?,?,?,?,?,?,?,?) ON CONFLICT(tenant,scope,period) DO UPDATE SET
                 estimated=cost_periods.estimated+excluded.estimated,held=cost_periods.held+excluded.held,
                 reconciled=cost_periods.reconciled+excluded.reconciled,calls=cost_periods.calls+excluded.calls,
                 unresolved=cost_periods.unresolved+excluded.unresolved""",
                 (tenant,scope,period,estimated,held,reconciled,calls,unresolved))

def move_model(con,tenant,month,provider,model,operation,calls=0,input_tokens=0,output_tokens=0,estimated=0,held=0,reconciled=0,unresolved=0):
    con.execute("""INSERT INTO cost_model_periods VALUES(?,?,?,?,?,?,?,?,?,?,?,?)
        ON CONFLICT(tenant,month,provider,model,operation) DO UPDATE SET calls=cost_model_periods.calls+excluded.calls,
        input_tokens=cost_model_periods.input_tokens+excluded.input_tokens,output_tokens=cost_model_periods.output_tokens+excluded.output_tokens,
        estimated_micros=cost_model_periods.estimated_micros+excluded.estimated_micros,
        held_micros=cost_model_periods.held_micros+excluded.held_micros,reconciled_micros=cost_model_periods.reconciled_micros+excluded.reconciled_micros,
        unresolved=cost_model_periods.unresolved+excluded.unresolved""",
        (tenant,month,provider,model,operation,calls,input_tokens,output_tokens,estimated,held,reconciled,unresolved))

class FinOps:
    def __init__(self, db, cards=None, enforce=None):
        self.db=db
        self.enforce=(os.getenv("FINOPS_ENFORCE","0")=="1") if enforce is None else enforce
        raw=cards if cards is not None else json.loads(os.getenv("FINOPS_RATE_CARDS_JSON") or "{}")
        self.cards={}
        for key, spec in raw.items():
            rate=Rate(**spec)
            if not (key.startswith(("inference:","embedding:")) and all(isinstance(x,str) and x and len(x)<=200 for x in (rate.version,rate.provider,rate.model))
                    and all(type(x) is int and 0<=x<=10**12 for x in (rate.input_micros_per_million,rate.output_micros_per_million))):
                raise ValueError("Invalid FinOps rate card")
            self.cards[key]=rate

    def reserve(self, con, tenant, app, operation, route, provider, model, input_bound, output_bound):
        day=datetime.now(timezone.utc).date().isoformat()
        key=("inference:" if operation=="inference" else "embedding:")+route
        rate=self.cards.get(key)
        if rate and (rate.provider,rate.model)!=(provider,model):
            raise FinanceError(503,"Rate card does not match configured model")
        tb=budget(con,tenant,TENANT_SCOPE)
        ab=budget(con,tenant,app)
        if self.enforce and not tb:
            raise FinanceError(403,"Tenant monetary budget required")
        if (self.enforce or tb or ab) and not rate:
            raise FinanceError(503,"Approved pricing required for paid model")
        reserved=rate.price(input_bound,output_bound) if rate else 0
        warning=False
        for scope,b in [(TENANT_SCOPE,tb),(app,ab)]:
            if not b: continue
            for period,cap in [(day,b["daily_micros"]),(day[:7],b["monthly_micros"])]:
                t=period_totals(con,tenant,scope,period)
                exposure=t["estimated"]+t["held"]+t["reconciled"]+reserved
                if exposure>cap: raise FinanceError(429,"Monetary AI budget exceeded")
                if cap and exposure*100>=cap*80: warning=True
        eid=uuid.uuid4().hex
        con.execute("""INSERT INTO cost_events(tenant,app,id,created_epoch,day,month,operation,route,provider,model,rate_version,
             input_rate,output_rate,input_bound,output_bound,reserved_micros,held_micros,state)
             VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,'reserved')""",
             (tenant,app,eid,int(time.time()),day,day[:7],operation,route,provider,model,rate.version if rate else None,
              rate.input_micros_per_million if rate else None,rate.output_micros_per_million if rate else None,input_bound,output_bound,reserved,reserved))
        move(con,tenant,app,day,held=reserved,calls=1,unresolved=1)
        move_model(con,tenant,day[:7],provider,model,operation,calls=1,held=reserved,unresolved=1)
        return eid,warning

    def settle(self, tenant, eid, input_tokens=None, output_tokens=None, generation_id=None, error_kind=None):
        """Missing usage (including timeout) keeps estimated reservation pending reconciliation."""
        known=all(type(i) is int and 0<=i<=10**9 for i in (input_tokens,output_tokens))
        with self.db.write(tenant) as con:
            e=con.execute("SELECT * FROM cost_events WHERE tenant=? AND id=?",(tenant,eid)).fetchone()
            if not e or e["state"]!="reserved": return None
            if generation_id or error_kind:
                con.execute("INSERT INTO provider_call_details(tenant,event_id,generation_id,error_kind) VALUES(?,?,?,?)",
                            (tenant,eid,generation_id,error_kind))
            if known and e["rate_version"] is not None:
                amount=Rate(e["rate_version"],e["provider"],e["model"],e["input_rate"],e["output_rate"]).price(input_tokens,output_tokens)
                state="estimated"
                move(con,tenant,e["app"],e["day"],estimated=amount,held=-e["held_micros"],unresolved=-1)
                held=0
            else:
                amount=0
                held=e["held_micros"]
                state="unpriced" if known else "unknown"
            move_model(con,tenant,e["month"],e["provider"],e["model"],e["operation"],
                       input_tokens=input_tokens if known else 0,output_tokens=output_tokens if known else 0,
                       estimated=amount,held=held-e["held_micros"],unresolved=-int(state=="estimated"))
            con.execute("UPDATE cost_events SET state=?,input_tokens=?,output_tokens=?,estimated_micros=?,held_micros=? WHERE tenant=? AND id=?",
                        (state,input_tokens if known else None,output_tokens if known else None,amount,held,tenant,eid))
        return {"state":state,"estimated_micros":amount,"over_reservation":amount>e["reserved_micros"]}

    def reconcile(self,con,tenant,eid,confirmed,reference):
        e=con.execute("SELECT * FROM cost_events WHERE tenant=? AND id=?",(tenant,eid)).fetchone()
        if not e: raise FinanceError(404,"Cost event not found")
        if e["state"]=="reconciled":
            if (e["reconciled_micros"],e["reconciliation_ref"])!=(confirmed,reference):
                raise FinanceError(409,"Cost event already reconciled")
            return False
        if e["state"]=="reserved" and int(time.time())-e["created_epoch"]<600:
            raise FinanceError(409,"Recent outstanding call cannot be reconciled; wait for completion")
        move(con,tenant,e["app"],e["day"],estimated=-e["estimated_micros"],held=-e["held_micros"],reconciled=confirmed,unresolved=-int(e["state"] in ("reserved","unknown","unpriced")))
        move_model(con,tenant,e["month"],e["provider"],e["model"],e["operation"],estimated=-e["estimated_micros"],held=-e["held_micros"],reconciled=confirmed,unresolved=-int(e["state"] in ("reserved","unknown","unpriced")))
        con.execute("UPDATE cost_events SET state='reconciled',held_micros=0,reconciled_micros=?,reconciliation_ref=? WHERE tenant=? AND id=?",
                    (confirmed,reference,tenant,eid))
        return True

    def summary(self,con,tenant,month):
        total=period_totals(con,tenant,TENANT_SCOPE,month)
        total["exposure_micros"]=total["estimated"]+total["held"]+total["reconciled"]
        b=budget(con,tenant,TENANT_SCOPE)
        total["monthly_budget_micros"]=b["monthly_micros"] if b else None
        total["budget_percent"]=round(100*total["exposure_micros"]/b["monthly_micros"],2) if b and b["monthly_micros"] else None
        today=datetime.now(timezone.utc).date().isoformat()
        daily=period_totals(con,tenant,TENANT_SCOPE,today)
        daily["daily_budget_micros"]=b["daily_micros"] if b else None
        daily["period"]=today
        rows=[dict(r) for r in con.execute("""SELECT a.id AS app,a.name,p.estimated,p.held,p.reconciled,p.calls,p.unresolved,
            b.monthly_micros AS monthly_budget_micros FROM cost_periods p JOIN applications a ON (a.tenant,a.id)=(p.tenant,p.scope)
            LEFT JOIN cost_budgets b ON (b.tenant,b.scope)=(p.tenant,p.scope)
            WHERE p.tenant=? AND p.period=? ORDER BY p.estimated+p.held+p.reconciled DESC,a.id LIMIT 201""",(tenant,month))]
        by_model=[dict(r) for r in con.execute("""SELECT provider,model,operation,calls,input_tokens,output_tokens,estimated_micros,held_micros,reconciled_micros,unresolved
            FROM cost_model_periods WHERE tenant=? AND month=?
            ORDER BY estimated_micros DESC,provider,model,operation LIMIT 201""",(tenant,month))]
        return {"currency":"USD","unit":"microUSD","month":month,"totals":total,"today":daily,
                "by_application":rows[:200],"by_model":by_model[:200],"breakdown_truncated":len(rows)>200 or len(by_model)>200,
                "scope":"external inference and embedding; estimates exclude cloud infrastructure and invoice adjustments"}
