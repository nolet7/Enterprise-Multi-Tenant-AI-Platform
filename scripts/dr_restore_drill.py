"""Disposable loopback PostgreSQL logical restore drill; never targets cloud or production."""
import argparse
import json
import os
import re
import subprocess
import tempfile
import time
from pathlib import Path
import psycopg

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--source",required=True)
    parser.add_argument("--target",required=True)
    parser.add_argument("--confirm-disposable",action="store_true")
    args=parser.parse_args()
    if not args.confirm_disposable or os.getenv("PGHOST") not in {"127.0.0.1","localhost","::1"} or not re.fullmatch(r"lsk_dr_[a-z0-9_]+",args.target) or not re.fullmatch(r"[a-z0-9_]+",args.source) or args.target==args.source:
        raise SystemExit("Only a confirmed disposable local DB and new lsk_dr_* target are allowed")
    env=os.environ.copy()
    def connect(name):
        return psycopg.connect(dbname=name,host=env["PGHOST"],port=env.get("PGPORT","5432"),user=env.get("PGUSER","postgres"))
    tables=["tenants","documents","document_chunks","workflow_runs","workflow_checkpoints","action_outbox","cost_events","provider_call_details","cost_periods","ingestion_jobs","audit","studio_agents","studio_versions","studio_knowledge_revisions","studio_evaluations","studio_deployments","studio_releases","studio_runs","studio_release_pins","studio_eval_jobs","provider_circuits"]
    def counts(name):
        with connect(name) as con:
            return {t:con.execute("SELECT count(*) FROM "+t).fetchone()[0] for t in tables}
    before=counts(args.source)
    if not before["tenants"] or not before["documents"]: raise SystemExit("Seed synthetic fixtures first")
    # Quiesce writers for this logical restore test. This is not a PITR RPO test.
    backup_started=time.time();start=time.monotonic()
    with tempfile.TemporaryDirectory() as tmp:
        dump=Path(tmp)/"backup.dump"
        subprocess.run(["pg_dump","-Fc","-f",str(dump),args.source],env=env,check=True)
        subprocess.run(["createdb",args.target],env=env,check=True)
        subprocess.run(["pg_restore","--exit-on-error","-d",args.target,str(dump)],env=env,check=True)
    recovered=counts(args.target)
    with connect(args.target) as con:
        # Verify restored table policy and fail-closed tenant isolation under runtime role.
        roles=con.execute("SELECT relrowsecurity,relforcerowsecurity FROM pg_class WHERE relname='workflow_checkpoints'").fetchone()
        assert roles==(True,True)
        tenant=con.execute("SELECT id FROM tenants ORDER BY id LIMIT 1").fetchone()[0]
        con.execute("SET ROLE lsk_app")
        assert con.execute("SELECT count(*) FROM tenants").fetchone()[0]==0
        con.execute("SELECT set_config('app.tenant',%s,true)",(tenant,))
        assert con.execute("SELECT count(*) FROM tenants").fetchone()[0]==1
    result={"source_counts":before,"restore_counts":recovered,"matching":before==recovered,
            "elapsed_seconds":round(time.monotonic()-start,3),"backup_start_epoch":backup_started,
            "rpo_scope":"quiesced logical snapshot only; not live write loss or PITR"}
    print(json.dumps(result,indent=2))
    if before!=recovered: raise SystemExit(1)
if __name__=="__main__": main()
