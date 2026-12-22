"""Opt-in private lab password authentication; existing tenant identities remain authoritative."""
import hashlib
import hmac
import re
import secrets
import sqlite3
import time

class PasswordError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status

def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()

def verifier(password, salt):
    return hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), 600_000).hex()

def username_key(username):
    name = username.strip().lower()
    if not re.fullmatch(r"[a-z0-9][a-z0-9_.-]{2,63}", name):
        raise PasswordError(400, "Invalid username")
    return digest(name)

class LabPasswords:
    def __init__(self, db, enabled=False):
        self.db, self.enabled = db, enabled

    def require_enabled(self):
        if not self.enabled:
            raise PasswordError(404, "Lab password login disabled")

    def bind(self, tenant, identity, username, password):
        self.require_enabled()
        key = username_key(username)
        if not 8 <= len(password) <= 128:
            raise PasswordError(400, "Password must be 8–128 characters")
        salt = secrets.token_hex(16)
        hashed = verifier(password, salt)
        try:
            with self.db.write(tenant) as con:
                row = con.execute("SELECT role FROM identities WHERE tenant=? AND id=? AND (token_hash IS NOT NULL OR subject IS NOT NULL)", (tenant, identity)).fetchone()
                if not row:
                    raise PasswordError(404, "Active identity not found")
                if row["role"] == "tenant_admin" and len(password) < 16:
                    raise PasswordError(400, "Administrator password must be at least 16 characters")
                con.execute("INSERT INTO lab_password_accounts(tenant,identity_id,username_hash,salt,verifier) VALUES(?,?,?,?,?) ON CONFLICT(tenant,identity_id) DO UPDATE SET username_hash=excluded.username_hash,salt=excluded.salt,verifier=excluded.verifier", (tenant,identity,key,salt,hashed))
                con.execute("DELETE FROM lab_password_sessions WHERE tenant=? AND identity_id=?", (tenant,identity))
                con.execute("INSERT INTO audit(tenant,actor,event,resource) VALUES(?,?,?,?)", (tenant,"bootstrap","lab_password.bound",identity))
        except getattr(self.db, "integrity_error", sqlite3.IntegrityError):
            raise PasswordError(409, "Username already assigned") from None

    def _admit(self, key):
        minute = int(time.time())//60
        # Globally shared, bounded counters. Always commit increments before returning a denial.
        with self.db.write() as con:
            con.execute("INSERT INTO lab_login_windows(scope,minute,attempts) VALUES('global',?,0) ON CONFLICT DO NOTHING", (minute,))
            con.execute("UPDATE lab_login_windows SET minute=?,attempts=CASE WHEN minute=? THEN attempts ELSE 0 END WHERE scope='global'", (minute,minute))
            global_ok = con.execute("UPDATE lab_login_windows SET attempts=attempts+1 WHERE scope='global' AND attempts<60").rowcount
            if not global_ok:
                return False
            con.execute("DELETE FROM lab_login_windows WHERE scope!='global' AND minute<?", (minute-1,))
            con.execute("INSERT INTO lab_login_windows(scope,minute,attempts) VALUES(?,?,0) ON CONFLICT DO NOTHING", (key,minute))
            con.execute("UPDATE lab_login_windows SET minute=?,attempts=CASE WHEN minute=? THEN attempts ELSE 0 END WHERE scope=?", (minute,minute,key))
            return bool(con.execute("UPDATE lab_login_windows SET attempts=attempts+1 WHERE scope=? AND attempts<5", (key,)).rowcount)

    def login(self, username, password):
        self.require_enabled()
        try:
            key = username_key(username)
        except PasswordError:
            key = digest("\0invalid-username")
        if not self._admit(key):
            raise PasswordError(429, "Too many sign-in attempts; try again in a minute")
        with self.db.connect(credential=key) as con:
            row = con.execute("SELECT tenant,identity_id,salt,verifier FROM lab_password_accounts WHERE username_hash=?", (key,)).fetchone()
        # Dummy hash protects against trivial user-existence timing differences.
        candidate = verifier(password, row["salt"] if row else "0"*32)
        if not row or not hmac.compare_digest(candidate, row["verifier"]):
            raise PasswordError(401, "Invalid username or password")
        tenant, identity = row["tenant"], row["identity_id"]
        token = secrets.token_urlsafe(32)
        now = int(time.time())
        with self.db.write(tenant) as con:
            current = con.execute("SELECT verifier,username_hash FROM lab_password_accounts WHERE tenant=? AND identity_id=?", (tenant,identity)).fetchone()
            active = con.execute("SELECT 1 FROM identities WHERE tenant=? AND id=? AND (token_hash IS NOT NULL OR subject IS NOT NULL)", (tenant,identity)).fetchone()
            if not active or not current or current["username_hash"] != key or not hmac.compare_digest(current["verifier"], candidate):
                raise PasswordError(401, "Invalid username or password")
            con.execute("DELETE FROM lab_password_sessions WHERE tenant=? AND expires<=?", (tenant,now))
            con.execute("INSERT INTO lab_password_sessions(tenant,identity_id,token_hash,expires) VALUES(?,?,?,?)", (tenant,identity,digest(token),now+3600))
            con.execute("INSERT INTO audit(tenant,actor,event,resource) VALUES(?,?,?,?)", (tenant,identity,"lab_password.login",identity))
        return {"access_token": token, "expires_in": 3600}

    def resolve(self, token):
        if not self.enabled:
            return None
        key = digest(token)
        with self.db.connect(credential=key) as con:
            row = con.execute("SELECT tenant,identity_id FROM lab_password_sessions WHERE token_hash=? AND expires>?", (key,int(time.time()))).fetchone()
        if not row:
            return None
        with self.db.connect(tenant=row["tenant"]) as con:
            # Recheck the session under tenant context; revocation and password resets invalidate it.
            return con.execute("SELECT i.id,i.tenant,i.role FROM identities i JOIN lab_password_sessions s ON (i.tenant,i.id)=(s.tenant,s.identity_id) WHERE s.tenant=? AND s.token_hash=? AND s.expires>? AND (i.token_hash IS NOT NULL OR i.subject IS NOT NULL)", (row["tenant"],key,int(time.time()))).fetchone()

    def logout(self, tenant, identity, token):
        if self.enabled:
            with self.db.write(tenant) as con:
                con.execute("DELETE FROM lab_password_sessions WHERE tenant=? AND identity_id=? AND token_hash=?", (tenant,identity,digest(token)))
