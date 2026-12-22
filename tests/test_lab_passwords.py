import os
import tempfile
import unittest
from unittest.mock import patch
import uuid
from pathlib import Path
from platform_app.db import Database, PostgresDatabase
from platform_app.password_login import LabPasswords, PasswordError

class PasswordTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.db=Database(Path(self.temp.name)/"password.db")
        self.p=LabPasswords(self.db,True)
        self.tenant=uuid.uuid4().hex
        self.identity=uuid.uuid4().hex
        with self.db.write(self.tenant) as con:
            con.execute("INSERT INTO tenants(id,name,quota) VALUES(?,?,?)",(self.tenant,"Lab",10000))
            con.execute("INSERT INTO identities(id,tenant,role,token_hash) VALUES(?,?,?,?)",(self.identity,self.tenant,"developer",uuid.uuid4().hex))
    def tearDown(self): self.temp.cleanup()
    def test_login_expiry_reset_revocation(self):
        name="maint-dev"
        self.p.bind(self.tenant,self.identity,name,"lab-test-password")
        result=self.p.login(name,"lab-test-password")
        token=result["access_token"]
        self.assertEqual(self.p.resolve(token)["id"],self.identity)
        self.assertEqual(self.p.resolve(token)["role"],"developer")
        self.assertIsNone(LabPasswords(self.db,False).resolve(token))
        self.p.logout(self.tenant,self.identity,token)
        self.assertIsNone(self.p.resolve(token))
        token=self.p.login(name,"lab-test-password")["access_token"]
        self.p.bind(self.tenant,self.identity,name,"lab-new-password")
        self.assertIsNone(self.p.resolve(token))
        with self.assertRaises(PasswordError): self.p.login(name,"lab-test-password")
        token=self.p.login(name,"lab-new-password")["access_token"]
        with self.db.write(self.tenant) as con:
            con.execute("UPDATE lab_password_sessions SET expires=0 WHERE tenant=?",(self.tenant,))
        self.assertIsNone(self.p.resolve(token))
        token=self.p.login(name,"lab-new-password")["access_token"]
        with self.db.write(self.tenant) as con:
            con.execute("UPDATE identities SET token_hash=NULL WHERE tenant=? AND id=?",(self.tenant,self.identity))
        self.assertIsNone(self.p.resolve(token))
    def test_throttle_and_admin_password(self):
        with patch("platform_app.password_login.time.time",return_value=2000000000):
            for _ in range(5):
                with self.assertRaises(PasswordError) as cm: self.p.login("no-account","bad")
                self.assertEqual(cm.exception.status,401)
            with self.assertRaises(PasswordError) as cm: self.p.login("no-account","bad")
            self.assertEqual(cm.exception.status,429)
        with self.db.write(self.tenant) as con:
            con.execute("UPDATE identities SET role='tenant_admin' WHERE tenant=? AND id=?",(self.tenant,self.identity))
        with self.assertRaises(PasswordError): self.p.bind(self.tenant,self.identity,"admin-user","weak1234")
    def test_off_by_default(self):
        with self.assertRaises(PasswordError): LabPasswords(self.db).login("some-name","lab-test-password")

@unittest.skipUnless(os.getenv("TEST_DATABASE_URL"),"disposable PostgreSQL required")
class PostgresPasswordTests(PasswordTests):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.db=PostgresDatabase(os.environ["TEST_DATABASE_URL"])
        self.p=LabPasswords(self.db,True)
        self.tenant=uuid.uuid4().hex
        self.identity=uuid.uuid4().hex
        with self.db.write(self.tenant) as con:
            con.execute("INSERT INTO tenants(id,name,quota) VALUES(?,?,?)",(self.tenant,"Lab",10000))
            con.execute("INSERT INTO identities(id,tenant,role,token_hash) VALUES(?,?,?,?)",(self.identity,self.tenant,"developer",uuid.uuid4().hex))
        # Shared limits are a test fixture; this database must be disposable.
        with self.db.write() as con: con.execute("DELETE FROM lab_login_windows")
    def tearDown(self):
        self.db.close();self.temp.cleanup()
