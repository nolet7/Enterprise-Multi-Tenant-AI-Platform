import sqlite3
from contextlib import contextmanager
from pathlib import Path

SCHEMA = """
PRAGMA foreign_keys=ON;
CREATE TABLE IF NOT EXISTS tenants(id TEXT PRIMARY KEY, name TEXT NOT NULL, quota INTEGER NOT NULL CHECK(quota>0));
CREATE TABLE IF NOT EXISTS identities(id TEXT PRIMARY KEY, tenant TEXT NOT NULL REFERENCES tenants(id), role TEXT NOT NULL, token_hash TEXT UNIQUE, subject TEXT UNIQUE);
CREATE TABLE IF NOT EXISTS applications(tenant TEXT NOT NULL REFERENCES tenants(id), id TEXT NOT NULL, name TEXT NOT NULL, PRIMARY KEY(tenant,id));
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
CREATE TABLE IF NOT EXISTS audit(seq INTEGER PRIMARY KEY AUTOINCREMENT, tenant TEXT NOT NULL, actor TEXT NOT NULL, event TEXT NOT NULL, resource TEXT NOT NULL, ts TEXT DEFAULT CURRENT_TIMESTAMP);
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

class PostgresDatabase:
    def __init__(self, dsn):
        self.dsn = dsn
        import psycopg
        self.integrity_error = psycopg.IntegrityError

    @contextmanager
    def connect(self, tenant=None, credential=None, subject=None):
        import psycopg
        from psycopg.rows import dict_row
        with psycopg.connect(self.dsn, row_factory=dict_row, connect_timeout=5) as con:
            flags=con.execute("SELECT rolsuper,rolbypassrls FROM pg_roles WHERE rolname=current_user").fetchone()
            if flags["rolsuper"] or flags["rolbypassrls"]:
                raise RuntimeError("Runtime database role must not bypass RLS")
            con.execute("SELECT set_config('app.tenant', %s, true), set_config('app.credential', %s, true), set_config('app.subject', %s, true)",(tenant or "",credential or "",subject or ""))
            yield PGConnection(con)

    @contextmanager
    def write(self,tenant=None):
        with self.connect(tenant) as con:
            if tenant:
                # Serialize writes for an individual tenant, avoiding concurrent replay / budget races.
                con.execute("SELECT id FROM tenants WHERE id=? FOR UPDATE",(tenant,))
            yield con

def open_database(path=None):
    import os
    if path is None and os.getenv("DATABASE_URL"):
        return PostgresDatabase(os.environ["DATABASE_URL"])
    return Database(path or os.getenv("DB_PATH","data/platform.db"))
