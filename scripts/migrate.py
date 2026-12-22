"""Explicit owner-side migration; runtime role must not have owner privileges."""
import os
from pathlib import Path
import psycopg
from psycopg import sql

def main():
    owner=os.environ["MIGRATION_DATABASE_URL"]
    role=os.environ.get("DATABASE_APP_ROLE","lsk_app")
    password=os.environ["DATABASE_APP_PASSWORD"]
    with psycopg.connect(owner,autocommit=True) as con:
        if not con.execute("SELECT 1 FROM pg_roles WHERE rolname=%s",(role,)).fetchone():
            con.execute(sql.SQL("CREATE ROLE {} LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS PASSWORD {}").format(sql.Identifier(role),sql.Literal(password)))
        con.execute(Path("platform_app/sql/001_schema.sql").read_text())
        con.execute(sql.SQL("GRANT USAGE ON SCHEMA public TO {}").format(sql.Identifier(role)))
        con.execute(sql.SQL("GRANT SELECT,INSERT,UPDATE,DELETE ON ALL TABLES IN SCHEMA public TO {}").format(sql.Identifier(role)))
        con.execute(sql.SQL("REVOKE UPDATE,DELETE ON audit FROM {}").format(sql.Identifier(role)))
        con.execute(sql.SQL("REVOKE DELETE ON cost_events,cost_periods,cost_model_periods,provider_call_details FROM {}").format(sql.Identifier(role)))
        con.execute(sql.SQL("REVOKE UPDATE,DELETE ON studio_versions,studio_runs,studio_release_pins FROM {}").format(sql.Identifier(role)))
        con.execute(sql.SQL("REVOKE DELETE ON studio_evaluations,studio_releases FROM {}").format(sql.Identifier(role)))
        con.execute(sql.SQL("GRANT USAGE,SELECT ON ALL SEQUENCES IN SCHEMA public TO {}").format(sql.Identifier(role)))
    print("Migration and least-privilege application grant complete.")
if __name__=="__main__": main()
