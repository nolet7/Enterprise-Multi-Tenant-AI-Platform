
CREATE EXTENSION IF NOT EXISTS vector;
CREATE TABLE IF NOT EXISTS tenants(id TEXT PRIMARY KEY, name TEXT NOT NULL, quota INTEGER NOT NULL CHECK(quota>0));
CREATE TABLE IF NOT EXISTS identities(id TEXT PRIMARY KEY, tenant TEXT NOT NULL REFERENCES tenants(id), role TEXT NOT NULL, token_hash TEXT UNIQUE, subject TEXT UNIQUE);
CREATE TABLE IF NOT EXISTS applications(tenant TEXT NOT NULL REFERENCES tenants(id), id TEXT NOT NULL, name TEXT NOT NULL, PRIMARY KEY(tenant,id));
CREATE UNIQUE INDEX IF NOT EXISTS identities_tenant_id ON identities(tenant,id);
CREATE TABLE IF NOT EXISTS application_grants(tenant TEXT NOT NULL, app TEXT NOT NULL, identity TEXT NOT NULL, PRIMARY KEY(tenant,app,identity), FOREIGN KEY(tenant,identity) REFERENCES identities(tenant,id), FOREIGN KEY(tenant,app) REFERENCES applications(tenant,id) ON DELETE CASCADE);
CREATE INDEX IF NOT EXISTS grants_identity ON application_grants(tenant,identity,app);
ALTER TABLE application_grants ENABLE ROW LEVEL SECURITY;
ALTER TABLE application_grants FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tenant_scope ON application_grants;
CREATE POLICY tenant_scope ON application_grants USING (tenant=current_setting('app.tenant',true)) WITH CHECK (tenant=current_setting('app.tenant',true));
CREATE TABLE IF NOT EXISTS documents(tenant TEXT NOT NULL, app TEXT NOT NULL, id TEXT NOT NULL, title TEXT NOT NULL, body TEXT NOT NULL, digest TEXT NOT NULL, PRIMARY KEY(tenant,app,id), UNIQUE(tenant,app,digest), FOREIGN KEY(tenant,app) REFERENCES applications(tenant,id));
CREATE TABLE IF NOT EXISTS usage(tenant TEXT NOT NULL, day TEXT NOT NULL, reserved INTEGER NOT NULL DEFAULT 0, requests INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(tenant,day));
CREATE TABLE IF NOT EXISTS request_windows(tenant TEXT NOT NULL, minute INTEGER NOT NULL, requests INTEGER NOT NULL, PRIMARY KEY(tenant,minute));
CREATE TABLE IF NOT EXISTS approvals(tenant TEXT NOT NULL, app TEXT NOT NULL, id TEXT NOT NULL, requester TEXT NOT NULL, action TEXT NOT NULL, payload TEXT NOT NULL, state TEXT NOT NULL, expires INTEGER NOT NULL, approver TEXT, idem TEXT NOT NULL, PRIMARY KEY(tenant,id), UNIQUE(tenant,app,idem), FOREIGN KEY(tenant,app) REFERENCES applications(tenant,id));
CREATE TABLE IF NOT EXISTS tickets(tenant TEXT NOT NULL, app TEXT NOT NULL, id TEXT NOT NULL, title TEXT NOT NULL, PRIMARY KEY(tenant,id), FOREIGN KEY(tenant,app) REFERENCES applications(tenant,id));
CREATE TABLE IF NOT EXISTS document_chunks(tenant TEXT NOT NULL, app TEXT NOT NULL, doc TEXT NOT NULL, chunk_offset INTEGER NOT NULL, text TEXT NOT NULL, embedding vector(384) NOT NULL, model TEXT NOT NULL, PRIMARY KEY(tenant,app,doc,chunk_offset), FOREIGN KEY(tenant,app,doc) REFERENCES documents(tenant,app,id) ON DELETE CASCADE);
CREATE TABLE IF NOT EXISTS tenant_policies(tenant TEXT PRIMARY KEY REFERENCES tenants(id), external_allowed INTEGER NOT NULL DEFAULT 0, allowed_models TEXT NOT NULL DEFAULT '[]');
CREATE TABLE IF NOT EXISTS workflow_runs(tenant TEXT NOT NULL, app TEXT NOT NULL, id TEXT NOT NULL, requester TEXT NOT NULL, state TEXT NOT NULL, result TEXT NOT NULL, idempotency TEXT NOT NULL, PRIMARY KEY(tenant,id), UNIQUE(tenant,app,idempotency), FOREIGN KEY(tenant,app) REFERENCES applications(tenant,id));
CREATE TABLE IF NOT EXISTS ingestion_jobs(tenant TEXT NOT NULL, app TEXT NOT NULL, id TEXT NOT NULL, requester TEXT NOT NULL, title TEXT NOT NULL, body TEXT NOT NULL, status TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0, lease_until BIGINT NOT NULL DEFAULT 0, lease_token TEXT, document_id TEXT, PRIMARY KEY(tenant,id), FOREIGN KEY(tenant,app) REFERENCES applications(tenant,id));
CREATE TABLE IF NOT EXISTS provider_usage(tenant TEXT NOT NULL, day TEXT NOT NULL, model TEXT NOT NULL, input_tokens INTEGER NOT NULL DEFAULT 0, output_tokens INTEGER NOT NULL DEFAULT 0, calls INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(tenant,day,model));
CREATE TABLE IF NOT EXISTS audit(seq BIGSERIAL PRIMARY KEY, tenant TEXT NOT NULL, actor TEXT NOT NULL, event TEXT NOT NULL, resource TEXT NOT NULL, ts TIMESTAMPTZ DEFAULT CURRENT_TIMESTAMP);

CREATE INDEX IF NOT EXISTS chunks_scope ON document_chunks(tenant,app,model);
CREATE INDEX IF NOT EXISTS chunks_fts ON document_chunks USING GIN (to_tsvector('simple',text));
CREATE INDEX IF NOT EXISTS chunks_vector ON document_chunks USING hnsw (embedding vector_cosine_ops);
CREATE INDEX IF NOT EXISTS audit_scope ON audit(tenant,seq DESC);
CREATE INDEX IF NOT EXISTS identity_token ON identities(token_hash);

ALTER TABLE tenants ENABLE ROW LEVEL SECURITY;
ALTER TABLE tenants FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tenant_scope ON tenants;
CREATE POLICY tenant_scope ON tenants USING (id = current_setting('app.tenant', true)) WITH CHECK (id = current_setting('app.tenant', true));

ALTER TABLE identities ENABLE ROW LEVEL SECURITY;
ALTER TABLE identities FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tenant_scope ON identities;
CREATE POLICY tenant_scope ON identities USING (tenant = current_setting('app.tenant', true)) WITH CHECK (tenant = current_setting('app.tenant', true));

ALTER TABLE applications ENABLE ROW LEVEL SECURITY;
ALTER TABLE applications FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tenant_scope ON applications;
CREATE POLICY tenant_scope ON applications USING (tenant = current_setting('app.tenant', true)) WITH CHECK (tenant = current_setting('app.tenant', true));

ALTER TABLE documents ENABLE ROW LEVEL SECURITY;
ALTER TABLE documents FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tenant_scope ON documents;
CREATE POLICY tenant_scope ON documents USING (tenant = current_setting('app.tenant', true)) WITH CHECK (tenant = current_setting('app.tenant', true));

ALTER TABLE usage ENABLE ROW LEVEL SECURITY;
ALTER TABLE usage FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tenant_scope ON usage;
CREATE POLICY tenant_scope ON usage USING (tenant = current_setting('app.tenant', true)) WITH CHECK (tenant = current_setting('app.tenant', true));

ALTER TABLE request_windows ENABLE ROW LEVEL SECURITY;
ALTER TABLE request_windows FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tenant_scope ON request_windows;
CREATE POLICY tenant_scope ON request_windows USING (tenant = current_setting('app.tenant', true)) WITH CHECK (tenant = current_setting('app.tenant', true));

ALTER TABLE approvals ENABLE ROW LEVEL SECURITY;
ALTER TABLE approvals FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tenant_scope ON approvals;
CREATE POLICY tenant_scope ON approvals USING (tenant = current_setting('app.tenant', true)) WITH CHECK (tenant = current_setting('app.tenant', true));

ALTER TABLE tickets ENABLE ROW LEVEL SECURITY;
ALTER TABLE tickets FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tenant_scope ON tickets;
CREATE POLICY tenant_scope ON tickets USING (tenant = current_setting('app.tenant', true)) WITH CHECK (tenant = current_setting('app.tenant', true));

ALTER TABLE document_chunks ENABLE ROW LEVEL SECURITY;
ALTER TABLE document_chunks FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tenant_scope ON document_chunks;
CREATE POLICY tenant_scope ON document_chunks USING (tenant = current_setting('app.tenant', true)) WITH CHECK (tenant = current_setting('app.tenant', true));

ALTER TABLE tenant_policies ENABLE ROW LEVEL SECURITY;
ALTER TABLE tenant_policies FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tenant_scope ON tenant_policies;
CREATE POLICY tenant_scope ON tenant_policies USING (tenant = current_setting('app.tenant', true)) WITH CHECK (tenant = current_setting('app.tenant', true));

ALTER TABLE workflow_runs ENABLE ROW LEVEL SECURITY;
ALTER TABLE workflow_runs FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tenant_scope ON workflow_runs;
CREATE POLICY tenant_scope ON workflow_runs USING (tenant = current_setting('app.tenant', true)) WITH CHECK (tenant = current_setting('app.tenant', true));

ALTER TABLE provider_usage ENABLE ROW LEVEL SECURITY;
ALTER TABLE provider_usage FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tenant_scope ON provider_usage;
CREATE POLICY tenant_scope ON provider_usage USING (tenant = current_setting('app.tenant', true)) WITH CHECK (tenant = current_setting('app.tenant', true));

ALTER TABLE audit ENABLE ROW LEVEL SECURITY;
ALTER TABLE audit FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tenant_scope ON audit;
CREATE POLICY tenant_scope ON audit USING (tenant = current_setting('app.tenant', true)) WITH CHECK (tenant = current_setting('app.tenant', true));

DROP POLICY IF EXISTS identity_auth ON identities;
CREATE POLICY identity_auth ON identities FOR SELECT USING (
  (token_hash IS NOT NULL AND token_hash = NULLIF(current_setting('app.credential', true),''))
  OR (subject IS NOT NULL AND subject = NULLIF(current_setting('app.subject', true),''))
);
REVOKE ALL ON ALL TABLES IN SCHEMA public FROM PUBLIC;
REVOKE ALL ON ALL SEQUENCES IN SCHEMA public FROM PUBLIC;

ALTER TABLE ingestion_jobs ENABLE ROW LEVEL SECURITY;
ALTER TABLE ingestion_jobs FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tenant_scope ON ingestion_jobs;
CREATE POLICY tenant_scope ON ingestion_jobs USING (tenant=current_setting('app.tenant',true)) WITH CHECK (tenant=current_setting('app.tenant',true));
CREATE INDEX IF NOT EXISTS jobs_status ON ingestion_jobs(tenant,status,lease_until);

CREATE TABLE IF NOT EXISTS cost_budgets(tenant TEXT NOT NULL REFERENCES tenants(id), scope TEXT NOT NULL, daily_micros BIGINT NOT NULL CHECK(daily_micros>=0), monthly_micros BIGINT NOT NULL CHECK(monthly_micros>=0), PRIMARY KEY(tenant,scope));
CREATE TABLE IF NOT EXISTS cost_periods(tenant TEXT NOT NULL REFERENCES tenants(id), scope TEXT NOT NULL, period TEXT NOT NULL, estimated BIGINT NOT NULL DEFAULT 0, held BIGINT NOT NULL DEFAULT 0, reconciled BIGINT NOT NULL DEFAULT 0, calls BIGINT NOT NULL DEFAULT 0, unresolved BIGINT NOT NULL DEFAULT 0, PRIMARY KEY(tenant,scope,period));
CREATE TABLE IF NOT EXISTS cost_events(tenant TEXT NOT NULL, app TEXT NOT NULL, id TEXT NOT NULL, created_epoch BIGINT NOT NULL, day TEXT NOT NULL, month TEXT NOT NULL, operation TEXT NOT NULL, route TEXT NOT NULL, provider TEXT NOT NULL, model TEXT NOT NULL, rate_version TEXT, input_rate BIGINT, output_rate BIGINT, input_bound BIGINT NOT NULL, output_bound BIGINT NOT NULL, reserved_micros BIGINT NOT NULL, held_micros BIGINT NOT NULL, state TEXT NOT NULL, input_tokens BIGINT, output_tokens BIGINT, estimated_micros BIGINT NOT NULL DEFAULT 0, reconciled_micros BIGINT NOT NULL DEFAULT 0, reconciliation_ref TEXT, PRIMARY KEY(tenant,id), FOREIGN KEY(tenant,app) REFERENCES applications(tenant,id));
CREATE INDEX IF NOT EXISTS cost_events_month ON cost_events(tenant,month,id);
CREATE TABLE IF NOT EXISTS cost_model_periods(tenant TEXT NOT NULL REFERENCES tenants(id), month TEXT NOT NULL, provider TEXT NOT NULL, model TEXT NOT NULL, operation TEXT NOT NULL, calls BIGINT NOT NULL DEFAULT 0,input_tokens BIGINT NOT NULL DEFAULT 0,output_tokens BIGINT NOT NULL DEFAULT 0,estimated_micros BIGINT NOT NULL DEFAULT 0,held_micros BIGINT NOT NULL DEFAULT 0,reconciled_micros BIGINT NOT NULL DEFAULT 0,unresolved BIGINT NOT NULL DEFAULT 0,PRIMARY KEY(tenant,month,provider,model,operation));
ALTER TABLE cost_budgets ENABLE ROW LEVEL SECURITY;
ALTER TABLE cost_budgets FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tenant_scope ON cost_budgets;
CREATE POLICY tenant_scope ON cost_budgets USING (tenant=current_setting('app.tenant',true)) WITH CHECK (tenant=current_setting('app.tenant',true));
REVOKE ALL ON cost_budgets FROM PUBLIC;
ALTER TABLE cost_periods ENABLE ROW LEVEL SECURITY;
ALTER TABLE cost_periods FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tenant_scope ON cost_periods;
CREATE POLICY tenant_scope ON cost_periods USING (tenant=current_setting('app.tenant',true)) WITH CHECK (tenant=current_setting('app.tenant',true));
REVOKE ALL ON cost_periods FROM PUBLIC;
ALTER TABLE cost_events ENABLE ROW LEVEL SECURITY;
ALTER TABLE cost_events FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tenant_scope ON cost_events;
CREATE POLICY tenant_scope ON cost_events USING (tenant=current_setting('app.tenant',true)) WITH CHECK (tenant=current_setting('app.tenant',true));
REVOKE ALL ON cost_events FROM PUBLIC;

ALTER TABLE cost_model_periods ENABLE ROW LEVEL SECURITY;
ALTER TABLE cost_model_periods FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tenant_scope ON cost_model_periods;
CREATE POLICY tenant_scope ON cost_model_periods USING (tenant=current_setting('app.tenant',true)) WITH CHECK (tenant=current_setting('app.tenant',true));
REVOKE ALL ON cost_model_periods FROM PUBLIC;

CREATE TABLE IF NOT EXISTS provider_admission(group_key TEXT PRIMARY KEY, minute BIGINT NOT NULL DEFAULT 0, requests BIGINT NOT NULL DEFAULT 0, tokens BIGINT NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS provider_leases(group_key TEXT NOT NULL REFERENCES provider_admission(group_key), lease_id TEXT PRIMARY KEY, expires BIGINT NOT NULL);
CREATE INDEX IF NOT EXISTS provider_lease_group ON provider_leases(group_key,expires);
CREATE TABLE IF NOT EXISTS tenant_paid_windows(tenant TEXT NOT NULL REFERENCES tenants(id), minute BIGINT NOT NULL, requests BIGINT NOT NULL, PRIMARY KEY(tenant,minute));
CREATE TABLE IF NOT EXISTS workflow_checkpoints(tenant TEXT NOT NULL, run_id TEXT NOT NULL, body TEXT NOT NULL, checkpoint TEXT NOT NULL DEFAULT '{}', lease TEXT, lease_until BIGINT NOT NULL DEFAULT 0, attempts INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(tenant,run_id), FOREIGN KEY(tenant,run_id) REFERENCES workflow_runs(tenant,id));
CREATE TABLE IF NOT EXISTS action_outbox(tenant TEXT NOT NULL, id TEXT NOT NULL, app TEXT NOT NULL, payload TEXT NOT NULL, state TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0, lease TEXT, lease_until BIGINT NOT NULL DEFAULT 0, PRIMARY KEY(tenant,id), FOREIGN KEY(tenant,id) REFERENCES approvals(tenant,id), FOREIGN KEY(tenant,app) REFERENCES applications(tenant,id));
CREATE INDEX IF NOT EXISTS outbox_state ON action_outbox(tenant,state,lease_until);
ALTER TABLE tenant_paid_windows ENABLE ROW LEVEL SECURITY;
ALTER TABLE tenant_paid_windows FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tenant_scope ON tenant_paid_windows;
CREATE POLICY tenant_scope ON tenant_paid_windows USING (tenant=current_setting('app.tenant',true)) WITH CHECK (tenant=current_setting('app.tenant',true));
ALTER TABLE workflow_checkpoints ENABLE ROW LEVEL SECURITY;
ALTER TABLE workflow_checkpoints FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tenant_scope ON workflow_checkpoints;
CREATE POLICY tenant_scope ON workflow_checkpoints USING (tenant=current_setting('app.tenant',true)) WITH CHECK (tenant=current_setting('app.tenant',true));
ALTER TABLE action_outbox ENABLE ROW LEVEL SECURITY;
ALTER TABLE action_outbox FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tenant_scope ON action_outbox;
CREATE POLICY tenant_scope ON action_outbox USING (tenant=current_setting('app.tenant',true)) WITH CHECK (tenant=current_setting('app.tenant',true));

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
ALTER TABLE studio_agents ENABLE ROW LEVEL SECURITY;
ALTER TABLE studio_agents FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tenant_scope ON studio_agents;
CREATE POLICY tenant_scope ON studio_agents USING (tenant=current_setting('app.tenant',true)) WITH CHECK (tenant=current_setting('app.tenant',true));
REVOKE ALL ON studio_agents FROM PUBLIC;
ALTER TABLE studio_versions ENABLE ROW LEVEL SECURITY;
ALTER TABLE studio_versions FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tenant_scope ON studio_versions;
CREATE POLICY tenant_scope ON studio_versions USING (tenant=current_setting('app.tenant',true)) WITH CHECK (tenant=current_setting('app.tenant',true));
REVOKE ALL ON studio_versions FROM PUBLIC;
ALTER TABLE studio_knowledge_revisions ENABLE ROW LEVEL SECURITY;
ALTER TABLE studio_knowledge_revisions FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tenant_scope ON studio_knowledge_revisions;
CREATE POLICY tenant_scope ON studio_knowledge_revisions USING (tenant=current_setting('app.tenant',true)) WITH CHECK (tenant=current_setting('app.tenant',true));
REVOKE ALL ON studio_knowledge_revisions FROM PUBLIC;
ALTER TABLE studio_evaluations ENABLE ROW LEVEL SECURITY;
ALTER TABLE studio_evaluations FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tenant_scope ON studio_evaluations;
CREATE POLICY tenant_scope ON studio_evaluations USING (tenant=current_setting('app.tenant',true)) WITH CHECK (tenant=current_setting('app.tenant',true));
REVOKE ALL ON studio_evaluations FROM PUBLIC;
ALTER TABLE studio_deployments ENABLE ROW LEVEL SECURITY;
ALTER TABLE studio_deployments FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tenant_scope ON studio_deployments;
CREATE POLICY tenant_scope ON studio_deployments USING (tenant=current_setting('app.tenant',true)) WITH CHECK (tenant=current_setting('app.tenant',true));
REVOKE ALL ON studio_deployments FROM PUBLIC;
ALTER TABLE studio_releases ENABLE ROW LEVEL SECURITY;
ALTER TABLE studio_releases FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tenant_scope ON studio_releases;
CREATE POLICY tenant_scope ON studio_releases USING (tenant=current_setting('app.tenant',true)) WITH CHECK (tenant=current_setting('app.tenant',true));
REVOKE ALL ON studio_releases FROM PUBLIC;
ALTER TABLE studio_runs ENABLE ROW LEVEL SECURITY;
ALTER TABLE studio_runs FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tenant_scope ON studio_runs;
CREATE POLICY tenant_scope ON studio_runs USING (tenant=current_setting('app.tenant',true)) WITH CHECK (tenant=current_setting('app.tenant',true));
REVOKE ALL ON studio_runs FROM PUBLIC;

CREATE TABLE IF NOT EXISTS studio_release_pins(tenant TEXT NOT NULL, release_id TEXT NOT NULL, knowledge_revision BIGINT NOT NULL, evaluation_seq INTEGER NOT NULL, PRIMARY KEY(tenant,release_id), FOREIGN KEY(tenant,release_id) REFERENCES studio_releases(tenant,id));
CREATE TABLE IF NOT EXISTS studio_eval_jobs(tenant TEXT NOT NULL, agent TEXT NOT NULL, version INTEGER NOT NULL, seq INTEGER NOT NULL, app TEXT NOT NULL, lease TEXT, lease_until BIGINT NOT NULL DEFAULT 0, attempts INTEGER NOT NULL DEFAULT 0, cursor INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(tenant,agent,version,seq), FOREIGN KEY(tenant,agent,version,seq) REFERENCES studio_evaluations(tenant,agent,version,seq), FOREIGN KEY(tenant,app) REFERENCES applications(tenant,id));
CREATE INDEX IF NOT EXISTS studio_eval_jobs_claim ON studio_eval_jobs(tenant,lease_until);
CREATE TABLE IF NOT EXISTS provider_circuits(group_key TEXT PRIMARY KEY REFERENCES provider_admission(group_key), failures INTEGER NOT NULL DEFAULT 0, open_until BIGINT NOT NULL DEFAULT 0, probe_lease TEXT);
ALTER TABLE studio_release_pins ENABLE ROW LEVEL SECURITY;
ALTER TABLE studio_release_pins FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tenant_scope ON studio_release_pins;
CREATE POLICY tenant_scope ON studio_release_pins USING (tenant=current_setting('app.tenant',true)) WITH CHECK (tenant=current_setting('app.tenant',true));
REVOKE ALL ON studio_release_pins FROM PUBLIC;
ALTER TABLE studio_eval_jobs ENABLE ROW LEVEL SECURITY;
ALTER TABLE studio_eval_jobs FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tenant_scope ON studio_eval_jobs;
CREATE POLICY tenant_scope ON studio_eval_jobs USING (tenant=current_setting('app.tenant',true)) WITH CHECK (tenant=current_setting('app.tenant',true));
REVOKE ALL ON studio_eval_jobs FROM PUBLIC;

CREATE TABLE IF NOT EXISTS lab_password_accounts(tenant TEXT NOT NULL, identity_id TEXT NOT NULL, username_hash TEXT UNIQUE NOT NULL, salt TEXT NOT NULL, verifier TEXT NOT NULL, PRIMARY KEY(tenant,identity_id), FOREIGN KEY(tenant,identity_id) REFERENCES identities(tenant,id));
CREATE TABLE IF NOT EXISTS lab_password_sessions(tenant TEXT NOT NULL, identity_id TEXT NOT NULL, token_hash TEXT PRIMARY KEY, expires BIGINT NOT NULL, FOREIGN KEY(tenant,identity_id) REFERENCES identities(tenant,id));
CREATE INDEX IF NOT EXISTS lab_password_sessions_tenant ON lab_password_sessions(tenant,identity_id,expires);
CREATE TABLE IF NOT EXISTS lab_login_windows(scope TEXT PRIMARY KEY, minute BIGINT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0);
ALTER TABLE lab_password_accounts ENABLE ROW LEVEL SECURITY;
ALTER TABLE lab_password_accounts FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tenant_scope ON lab_password_accounts;
CREATE POLICY tenant_scope ON lab_password_accounts USING (tenant=current_setting('app.tenant',true)) WITH CHECK (tenant=current_setting('app.tenant',true));
DROP POLICY IF EXISTS credential_lookup ON lab_password_accounts;
CREATE POLICY credential_lookup ON lab_password_accounts FOR SELECT USING (username_hash=NULLIF(current_setting('app.credential',true),''));
REVOKE ALL ON lab_password_accounts FROM PUBLIC;
ALTER TABLE lab_password_sessions ENABLE ROW LEVEL SECURITY;
ALTER TABLE lab_password_sessions FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tenant_scope ON lab_password_sessions;
CREATE POLICY tenant_scope ON lab_password_sessions USING (tenant=current_setting('app.tenant',true)) WITH CHECK (tenant=current_setting('app.tenant',true));
DROP POLICY IF EXISTS credential_lookup ON lab_password_sessions;
CREATE POLICY credential_lookup ON lab_password_sessions FOR SELECT USING (token_hash=NULLIF(current_setting('app.credential',true),''));
REVOKE ALL ON lab_password_sessions FROM PUBLIC;
REVOKE ALL ON lab_login_windows FROM PUBLIC;

CREATE TABLE IF NOT EXISTS provider_call_details(tenant TEXT NOT NULL,event_id TEXT NOT NULL,generation_id TEXT,error_kind TEXT,PRIMARY KEY(tenant,event_id),FOREIGN KEY(tenant,event_id) REFERENCES cost_events(tenant,id));
ALTER TABLE provider_call_details ENABLE ROW LEVEL SECURITY;
ALTER TABLE provider_call_details FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tenant_scope ON provider_call_details;
CREATE POLICY tenant_scope ON provider_call_details USING (tenant=current_setting('app.tenant',true)) WITH CHECK (tenant=current_setting('app.tenant',true));
