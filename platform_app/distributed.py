"""Shared admission using database transactions; no network calls under locks."""
import os
import time
from dataclasses import dataclass

class RateDenied(Exception):
    pass

@dataclass(frozen=True)
class Limit:
    rpm: int
    concurrency: int
    tpm: int

class DistributedLimiter:
    def __init__(self, db):
        self.db=db
        self.defaults=Limit(int(os.getenv("PROVIDER_RPM","120")),int(os.getenv("PROVIDER_CONCURRENCY","24")),int(os.getenv("PROVIDER_TPM","1000000")))
        self.tenant_rpm=int(os.getenv("TENANT_PAID_RPM","60"))
        self.ttl=int(os.getenv("PROVIDER_LEASE_SECONDS","180"))
        if min(self.defaults.rpm,self.defaults.concurrency,self.defaults.tpm,self.tenant_rpm)<=0 or self.ttl<120:
            raise ValueError("Invalid distributed limits")

    def acquire(self, con, tenant, group, lease, tokens, now=None):
        now=int(time.time()) if now is None else now
        minute=now//60
        limits=self.defaults
        # UPSERT and UPDATE serialize all competing replicas on the same group.
        con.execute("INSERT INTO provider_admission(group_key) VALUES(?) ON CONFLICT DO NOTHING",(group,))
        con.execute("UPDATE provider_admission SET minute=?,requests=CASE WHEN minute=? THEN requests ELSE 0 END,tokens=CASE WHEN minute=? THEN tokens ELSE 0 END WHERE group_key=?",(minute,minute,minute,group))
        con.execute("DELETE FROM provider_leases WHERE group_key=? AND expires<=?",(group,now))
        if con.execute("SELECT count(*) AS n FROM provider_leases WHERE group_key=?",(group,)).fetchone()["n"]>=limits.concurrency:
            raise RateDenied("Shared provider concurrency limit")
        if not con.execute("UPDATE provider_admission SET requests=requests+1,tokens=tokens+? WHERE group_key=? AND requests<? AND tokens+?<=?",(tokens,group,limits.rpm,tokens,limits.tpm)).rowcount:
            raise RateDenied("Shared provider rate limit")
        con.execute("INSERT INTO tenant_paid_windows VALUES(?,?,0) ON CONFLICT DO NOTHING",(tenant,minute))
        if not con.execute("UPDATE tenant_paid_windows SET requests=requests+1 WHERE tenant=? AND minute=? AND requests<?",(tenant,minute,self.tenant_rpm)).rowcount:
            raise RateDenied("Tenant paid-call rate limit")
        con.execute("DELETE FROM tenant_paid_windows WHERE tenant=? AND minute<?",(tenant,minute-60))
        con.execute("INSERT INTO provider_leases VALUES(?,?,?)",(group,lease,now+self.ttl))

    def release(self, lease):
        with self.db.write() as con:
            con.execute("DELETE FROM provider_leases WHERE lease_id=?",(lease,))
