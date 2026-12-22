import sqlite3
import os
import threading
from contextlib import contextmanager
from pathlib import Path

SCHEMA = """
PRAGMA foreign_keys=ON;
CREATE TABLE IF NOT EXISTS tenants(id TEXT PRIMARY KEY, name TEXT NOT NULL, quota INTEGER NOT NULL CHECK(quota>0));
CREATE TABLE IF NOT EXISTS identities(id TEXT PRIMARY KEY, tenant TEXT NOT NULL REFERENCES tenants(id), role TEXT NOT NULL, token_hash TEXT UNIQUE, subject TEXT UNIQUE);
CREATE TABLE IF NOT EXISTS applications(tenant TEXT NOT NULL REFERENCES tenants(id), id TEXT NOT NULL, name TEXT NOT NULL, PRIMARY KEY(tenant,id));
CREATE UNIQUE INDEX IF NOT EXISTS identities_tenant_id ON identities(tenant,id);
CREATE TABLE IF NOT EXISTS application_grants(tenant TEXT NOT NULL, app TEXT NOT NULL, identity TEXT NOT NULL, PRIMARY KEY(tenant,app,identity), FOREIGN KEY(tenant,identity) REFERENCES identities(tenant,id), FOREIGN KEY(tenant,app) REFERENCES applications(tenant,id) ON DELETE CASCADE);
CREATE TABLE IF NOT EXISTS documents(tenant TEXT NOT NULL, app TEXT NOT NULL, id TEXT NOT NULL, title TEXT NOT NULL, body TEXT NOT NULL, digest TEXT NOT NULL, PRIMARY KEY(tenant,app,id), UNIQUE(tenant,app,digest), FOREIGN KEY(tenant,app) REFERENCES applications(tenant,id));
CREATE TABLE IF NOT EXISTS usage(tenant TEXT NOT NULL, day TEXT NOT NULL, reserved INTEGER NOT NULL DEFAULT 0, requests INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(tenant,day));
CREATE TABLE IF NOT EXISTS request_windows(tenant TEXT NOT NULL, minute INTEGER NOT NULL, requests INTEGER NOT NULL, PRIMARY KEY(tenant,minute));
CREATE TABLE IF NOT EXISTS approvals(tenant TEXT NOT NULL, app TEXT NOT NULL, id TEXT NOT NULL, requester TEXT NOT NULL, action TEXT NOT NULL, payload TEXT NOT NULL, state TEXT NOT NULL, expires INTEGER NOT NULL, approver TEXT, idem TEXT NOT NULL, PRIMARY KEY(tenant,id), UNIQUE(tenant,app,idem), FOREIGN KEY(tenant,app) REFERENCES applications(tenant,id));
CREATE TABLE IF NOT EXISTS tickets(tenant TEXT NOT NULL, app TEXT NOT NULL, id TEXT NOT NULL, title TEXT NOT NULL, PRIMARY KEY(tenant,id), FOREIGN KEY(tenant,app) REFERENCES applications(tenant,id));
CREATE TABLE IF NOT EXISTS document_chunks(tenant TEXT NOT NULL, app TEXT NOT NULL, doc TEXT NOT NULL, chunk_offset INTEGER NOT NULL, text TEXT NOT NULL, embedding TEXT NOT NULL, model TEXT NOT NULL, PRIMARY KEY(tenant,app,doc,chunk_offset), FOREIGN KEY(tenant,app,doc) REFERENCES documents(tenant,app,id) ON DELETE CASCADE);
CREATE TABLE IF NOT EXISTS tenant_policies(tenant TEXT PRIMARY KEY REFERENCES tenants(id), external_allowed INTEGER NOT NULL DEFAULT 0, allowed_models TEXT NOT NULL DEFAULT '[]');
CREATE TABLE IF NOT EXISTS workflow_runs(tenant TEXT NOT NULL, app TEXT NOT NULL, id TEXT NOT NULL, requester TEXT NOT NULL, state TEXT NOT NULL, result TEXT NOT NULL, idempotency TEXT NOT NULL, PRIMARY KEY(tenant,id), UNIQUE(tenant,app,idempotency), FOREIGN KEY(tenant,app) REFERENCES applications(tenant,id));
CREATE TABLE IF NOT EXISTS ingestion_jobs(tenant TEXT NOT NULL, app TEXT NOT NULL, id TEXT NOT NULL, requester TEXT NOT NULL, title TEXT NOT NULL, body TEXT NOT NULL, status TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0, lease_until INTEGER NOT NULL DEFAULT 0, lease_token TEXT, document_id TEXT, PRIMARY KEY(tenant,id), FOREIGN KEY(tenant,app) REFERENCES applications(tenant,id));
CREATE TABLE IF NOT EXISTS provider_usage(tenant TEXT NOT NULL, day TEXT NOT NULL, model TEXT NOT NULL, input_tokens INTEGER NOT NULL DEFAULT 0, output_tokens INTEGER NOT NULL DEFAULT 0, calls INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(tenant,day,model));
CREATE TABLE IF NOT EXISTS cost_budgets(tenant TEXT NOT NULL REFERENCES tenants(id), scope TEXT NOT NULL, daily_micros BIGINT NOT NULL CHECK(daily_micros>=0), monthly_micros BIGINT NOT NULL CHECK(monthly_micros>=0), PRIMARY KEY(tenant,scope));
CREATE TABLE IF NOT EXISTS cost_periods(tenant TEXT NOT NULL REFERENCES tenants(id), scope TEXT NOT NULL, period TEXT NOT NULL, estimated BIGINT NOT NULL DEFAULT 0, held BIGINT NOT NULL DEFAULT 0, reconciled BIGINT NOT NULL DEFAULT 0, calls BIGINT NOT NULL DEFAULT 0, unresolved BIGINT NOT NULL DEFAULT 0, PRIMARY KEY(tenant,scope,period));
CREATE TABLE IF NOT EXISTS cost_events(tenant TEXT NOT NULL, app TEXT NOT NULL, id TEXT NOT NULL, created_epoch BIGINT NOT NULL, day TEXT NOT NULL, month TEXT NOT NULL, operation TEXT NOT NULL, route TEXT NOT NULL, provider TEXT NOT NULL, model TEXT NOT NULL, rate_version TEXT, input_rate BIGINT, output_rate BIGINT, input_bound BIGINT NOT NULL, output_bound BIGINT NOT NULL, reserved_micros BIGINT NOT NULL, held_micros BIGINT NOT NULL, state TEXT NOT NULL, input_tokens BIGINT, output_tokens BIGINT, estimated_micros BIGINT NOT NULL DEFAULT 0, reconciled_micros BIGINT NOT NULL DEFAULT 0, reconciliation_ref TEXT, PRIMARY KEY(tenant,id), FOREIGN KEY(tenant,app) REFERENCES applications(tenant,id));
CREATE TABLE IF NOT EXISTS provider_call_details(tenant TEXT NOT NULL,event_id TEXT NOT NULL,generation_id TEXT,error_kind TEXT,PRIMARY KEY(tenant,event_id),FOREIGN KEY(tenant,event_id) REFERENCES cost_events(tenant,id));
CREATE INDEX IF NOT EXISTS cost_events_month ON cost_events(tenant,month,id);
CREATE TABLE IF NOT EXISTS cost_model_periods(tenant TEXT NOT NULL REFERENCES tenants(id), month TEXT NOT NULL, provider TEXT NOT NULL, model TEXT NOT NULL, operation TEXT NOT NULL, calls BIGINT NOT NULL DEFAULT 0,input_tokens BIGINT NOT NULL DEFAULT 0,output_tokens BIGINT NOT NULL DEFAULT 0,estimated_micros BIGINT NOT NULL DEFAULT 0,held_micros BIGINT NOT NULL DEFAULT 0,reconciled_micros BIGINT NOT NULL DEFAULT 0,unresolved BIGINT NOT NULL DEFAULT 0,PRIMARY KEY(tenant,month,provider,model,operation));
CREATE TABLE IF NOT EXISTS audit(seq INTEGER PRIMARY KEY AUTOINCREMENT, tenant TEXT NOT NULL, actor TEXT NOT NULL, event TEXT NOT NULL, resource TEXT NOT NULL, ts TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS provider_admission(group_key TEXT PRIMARY KEY, minute BIGINT NOT NULL DEFAULT 0, requests BIGINT NOT NULL DEFAULT 0, tokens BIGINT NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS provider_leases(group_key TEXT NOT NULL REFERENCES provider_admission(group_key), lease_id TEXT PRIMARY KEY, expires BIGINT NOT NULL);
CREATE INDEX IF NOT EXISTS provider_lease_group ON provider_leases(group_key,expires);
CREATE TABLE IF NOT EXISTS tenant_paid_windows(tenant TEXT NOT NULL REFERENCES tenants(id), minute BIGINT NOT NULL, requests BIGINT NOT NULL, PRIMARY KEY(tenant,minute));
CREATE TABLE IF NOT EXISTS workflow_checkpoints(tenant TEXT NOT NULL, run_id TEXT NOT NULL, body TEXT NOT NULL, checkpoint TEXT NOT NULL DEFAULT '{}', lease TEXT, lease_until BIGINT NOT NULL DEFAULT 0, attempts INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(tenant,run_id), FOREIGN KEY(tenant,run_id) REFERENCES workflow_runs(tenant,id));
CREATE TABLE IF NOT EXISTS action_outbox(tenant TEXT NOT NULL, id TEXT NOT NULL, app TEXT NOT NULL, payload TEXT NOT NULL, state TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0, lease TEXT, lease_until BIGINT NOT NULL DEFAULT 0, PRIMARY KEY(tenant,id), FOREIGN KEY(tenant,id) REFERENCES approvals(tenant,id), FOREIGN KEY(tenant,app) REFERENCES applications(tenant,id));
CREATE INDEX IF NOT EXISTS outbox_state ON action_outbox(tenant,state,lease_until);
CREATE TABLE IF NOT EXISTS studio_agents(tenant TEXT NOT NULL, app TEXT NOT NULL, id TEXT NOT NULL, name TEXT NOT NULL, creator TEXT NOT NULL, created BIGINT NOT NULL, PRIMARY KEY(tenant,id), UNIQUE(tenant,app,name), FOREIGN KEY(tenant,app) REFERENCES applications(tenant,id));
CREATE INDEX IF NOT EXISTS studio_agents_app ON studio_agents(tenant,app,id);
CREATE TABLE IF NOT EXISTS studio_versions(tenant TEXT NOT NULL, agent TEXT NOT NULL, version INTEGER NOT NULL, spec TEXT NOT NULL, creator TEXT NOT NULL, created BIGINT NOT NULL, PRIMARY KEY(tenant,agent,version), FOREIGN KEY(tenant,agent) REFERENCES studio_agents(tenant,id));
CREATE TABLE IF NOT EXISTS studio_knowledge_revisions(tenant TEXT NOT NULL, app TEXT NOT NULL, revision BIGINT NOT NULL DEFAULT 0, PRIMARY KEY(tenant,app), FOREIGN KEY(tenant,app) REFERENCES applications(tenant,id));
CREATE TABLE IF NOT EXISTS studio_evaluations(tenant TEXT NOT NULL, agent TEXT NOT NULL, version INTEGER NOT NULL, seq INTEGER NOT NULL, state TEXT NOT NULL, knowledge_revision BIGINT NOT NULL, results TEXT NOT NULL, actor TEXT NOT NULL, started BIGINT NOT NULL, PRIMARY KEY(tenant,agent,version,seq), FOREIGN KEY(tenant,agent,version) REFERENCES studio_versions(tenant,agent,version));
CREATE TABLE IF NOT EXISTS studio_deployments(tenant TEXT NOT NULL, agent TEXT NOT NULL, environment TEXT NOT NULL CHECK(environment IN ('development','staging','production')), version INTEGER NOT NULL, revision INTEGER NOT NULL, release_id TEXT NOT NULL, PRIMARY KEY(tenant,agent,environment), FOREIGN KEY(tenant,agent,version) REFERENCES studio_versions(tenant,agent,version));
CREATE TABLE IF NOT EXISTS studio_releases(tenant TEXT NOT NULL, agent TEXT NOT NULL, id TEXT NOT NULL, environment TEXT NOT NULL, version INTEGER NOT NULL, expected_revision INTEGER NOT NULL, operation TEXT NOT NULL, state TEXT NOT NULL, requester TEXT NOT NULL, reviewer TEXT, created BIGINT NOT NULL, decided BIGINT, PRIMARY KEY(tenant,id), FOREIGN KEY(tenant,agent,version) REFERENCES studio_versions(tenant,agent,version));
CREATE INDEX IF NOT EXISTS studio_releases_agent ON studio_releases(tenant,agent,environment,created);
CREATE TABLE IF NOT EXISTS studio_runs(tenant TEXT NOT NULL, agent TEXT NOT NULL, id TEXT NOT NULL, version INTEGER NOT NULL, environment TEXT NOT NULL, actor TEXT NOT NULL, status TEXT NOT NULL, latency_ms INTEGER NOT NULL, created BIGINT NOT NULL, PRIMARY KEY(tenant,id), FOREIGN KEY(tenant,agent,version) REFERENCES studio_versions(tenant,agent,version));
CREATE INDEX IF NOT EXISTS studio_runs_agent ON studio_runs(tenant,agent,created);
CREATE TABLE IF NOT EXISTS studio_release_pins(tenant TEXT NOT NULL, release_id TEXT NOT NULL, knowledge_revision BIGINT NOT NULL, evaluation_seq INTEGER NOT NULL, PRIMARY KEY(tenant,release_id), FOREIGN KEY(tenant,release_id) REFERENCES studio_releases(tenant,id));
CREATE TABLE IF NOT EXISTS studio_eval_jobs(tenant TEXT NOT NULL, agent TEXT NOT NULL, version INTEGER NOT NULL, seq INTEGER NOT NULL, app TEXT NOT NULL, lease TEXT, lease_until BIGINT NOT NULL DEFAULT 0, attempts INTEGER NOT NULL DEFAULT 0, cursor INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(tenant,agent,version,seq), FOREIGN KEY(tenant,agent,version,seq) REFERENCES studio_evaluations(tenant,agent,version,seq), FOREIGN KEY(tenant,app) REFERENCES applications(tenant,id));
CREATE INDEX IF NOT EXISTS studio_eval_jobs_claim ON studio_eval_jobs(tenant,lease_until);
CREATE TABLE IF NOT EXISTS provider_circuits(group_key TEXT PRIMARY KEY REFERENCES provider_admission(group_key), failures INTEGER NOT NULL DEFAULT 0, open_until BIGINT NOT NULL DEFAULT 0, probe_lease TEXT);
CREATE TABLE IF NOT EXISTS lab_password_accounts(tenant TEXT NOT NULL, identity_id TEXT NOT NULL, username_hash TEXT UNIQUE NOT NULL, salt TEXT NOT NULL, verifier TEXT NOT NULL, PRIMARY KEY(tenant,identity_id), FOREIGN KEY(tenant,identity_id) REFERENCES identities(tenant,id));
CREATE TABLE IF NOT EXISTS lab_password_sessions(tenant TEXT NOT NULL, identity_id TEXT NOT NULL, token_hash TEXT PRIMARY KEY, expires BIGINT NOT NULL, FOREIGN KEY(tenant,identity_id) REFERENCES identities(tenant,id));
CREATE INDEX IF NOT EXISTS lab_password_sessions_tenant ON lab_password_sessions(tenant,identity_id,expires);
CREATE TABLE IF NOT EXISTS lab_login_windows(scope TEXT PRIMARY KEY, minute BIGINT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0);
"""
class Database:
    def __init__(self, path):
        self.path = str(path)
        Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as con:
            con.executescript(SCHEMA)

    @contextmanager
    def connect(self, tenant=None, credential=None, subject=None):
        con = sqlite3.connect(self.path, timeout=10)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA foreign_keys=ON")
        try:
            yield con
            con.commit()
        except BaseException:
            con.rollback()
            raise
        finally:
            con.close()

    @contextmanager
    def write(self, tenant=None):
        with self.connect(tenant) as con:
            con.execute("BEGIN IMMEDIATE")
            yield con

class PGConnection:
    """Compatibility adapter for parameterized statements shared with SQLite."""
    def __init__(self, connection):
        self.connection = connection

    def execute(self, sql, values=()):
        sql = sql.replace("?", "%s")
        if sql.startswith("INSERT OR IGNORE INTO "):
            sql = sql.replace("INSERT OR IGNORE INTO ", "INSERT INTO ", 1) + " ON CONFLICT DO NOTHING"
        return self.connection.execute(sql, values)

class DatabaseBusy(Exception):
    """Bounded database capacity or execution deadline reached."""

class PostgresDatabase:
    def __init__(self, dsn):
        self.dsn = dsn
        import psycopg
        from psycopg.rows import dict_row
        from psycopg_pool import ConnectionPool
        self.integrity_error = psycopg.IntegrityError
        self.max_size = int(os.getenv("DB_POOL_MAX", "8"))
        self.timeout = float(os.getenv("DB_POOL_TIMEOUT", "2"))
        if self.max_size < 1 or self.timeout <= 0:
            raise ValueError("Invalid database pool settings")
        self._lock = threading.Lock()
        self._started = False
        def configure(con):
            flags=con.execute("SELECT rolsuper,rolbypassrls,rolcreaterole,rolcreatedb FROM pg_roles WHERE rolname=current_user").fetchone()
            if any(flags.values()):
                raise RuntimeError("Runtime database role must be least privilege")
            con.commit()
        self.pool=ConnectionPool(dsn,kwargs={"row_factory":dict_row,"connect_timeout":5},
            min_size=0,max_size=self.max_size,timeout=self.timeout,max_waiting=32,
            configure=configure,open=False)

    def start(self):
        with self._lock:
            if not self._started:
                self.pool.open()
                self._started=True

    def close(self):
        if self._started:
            self.pool.close()

    @contextmanager
    def connect(self, tenant=None, credential=None, subject=None):
        from psycopg_pool import PoolTimeout, TooManyRequests
        from psycopg.errors import QueryCanceled, LockNotAvailable
        self.start()
        try:
            with self.pool.connection() as con:
                # All identity context is transaction-local; a pooled connection cannot retain it.
                con.execute("SELECT set_config('app.tenant', %s, true), set_config('app.credential', %s, true), set_config('app.subject', %s, true)",(tenant or "",credential or "",subject or ""))
                con.execute("SET LOCAL statement_timeout = '5s'")
                con.execute("SET LOCAL lock_timeout = '2s'")
                yield PGConnection(con)
        except (PoolTimeout, TooManyRequests, QueryCanceled, LockNotAvailable) as exc:
            raise DatabaseBusy("Database temporarily busy") from exc

    @contextmanager
    def write(self,tenant=None):
        with self.connect(tenant) as con:
            if tenant:
                # Keep critical sections short; never hold while doing model calls/retrieval.
                con.execute("SELECT id FROM tenants WHERE id=? FOR UPDATE",(tenant,))
            yield con

def open_database(path=None):
    import os
    if path is None and os.getenv("DATABASE_URL"):
        return PostgresDatabase(os.environ["DATABASE_URL"])
    return Database(path or os.getenv("DB_PATH","data/platform.db"))
