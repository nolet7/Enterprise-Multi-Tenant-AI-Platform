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
CREATE TABLE IF NOT EXISTS audit(seq INTEGER PRIMARY KEY AUTOINCREMENT, tenant TEXT NOT NULL, actor TEXT NOT NULL, event TEXT NOT NULL, resource TEXT NOT NULL, ts TEXT DEFAULT CURRENT_TIMESTAMP);
"""
class Database:
    def __init__(self, path):
        self.path = str(path)
        Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as con:
            con.executescript(SCHEMA)

    @contextmanager
    def connect(self):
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
    def write(self):
        with self.connect() as con:
            con.execute("BEGIN IMMEDIATE")
            yield con
