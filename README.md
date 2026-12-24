# LSK Enterprise Multi-Tenant AI Platform — enterprise reference release

A production-oriented, working reference for a fictional financial-services organization. This release includes real PostgreSQL/pgvector and row-level security, policy-governed model egress, LangGraph workflows, MCP protocol tools, durable document ingestion, token records, two-person action approval and SRE telemetry. It is not an independently certified or live enterprise deployment.

## Start immediately (Python 3.12)
```bash
python -m venv .venv
# Windows Git Bash: source .venv/Scripts/activate
# Linux/macOS: source .venv/bin/activate
python -m pip install -r requirements.txt
export BOOTSTRAP_TOKEN="$(python -c 'import secrets; print(secrets.token_hex(32))')"
python -m uvicorn platform_app.main:app --host 127.0.0.1 --port 8000
```
SQLite fallback works without cloud costs. See http://localhost:8000 for portal, /docs for API, /metrics for Prometheus.
In another terminal with the same bootstrap credential run `python scripts/demo.py`.

## Enterprise integration environment
Copy .env.example to .env. Generate unique hex credentials for BOOTSTRAP_TOKEN, POSTGRES_PASSWORD, DATABASE_APP_PASSWORD and GRAFANA_ADMIN_PASSWORD. Do not commit them.
```bash
docker compose -f compose.enterprise.yaml up --build
```
Compose provisions local PostgreSQL/pgvector, owner-only migration, distinct runtime role, platform, Prometheus (9090) and Grafana (3000). It has not been run in the build environment because Docker was unavailable. PostgreSQL itself was run and tested directly. Stop with `docker compose -f compose.enterprise.yaml down` (persistent data retained).
For an existing PostgreSQL instance run `python scripts/migrate.py` using MIGRATION_DATABASE_URL and DATABASE_APP_PASSWORD, then start the application with DATABASE_URL containing only the application-role DSN. Set TLS parameters appropriate to your managed database.

## Core workflow
1. POST /v1/tenants using bootstrap bearer token. Bearer token in response is the tenant administrator.
2. POST /v1/apps with tenant identity. Register a developer using /v1/identities.
3. POST /v1/apps/{aid}/documents for direct ingestion, /upload for base64 PDF/CSV/Markdown/text, or /ingestion-jobs for durable queue (run `python scripts/ingestion_worker.py` with tenant admin PLATFORM_TOKEN).
4. POST /v1/apps/{aid}/query with question; returned evidence includes source ID and character offset.
5. POST /v1/apps/{aid}/workflows with question, unique idempotency_key and optional ticket_title. LangGraph retrieves evidence and proposes only when evidence exists.
6. Independent tenant admin approves using /v1/actions/{id}/approve; requester cannot approve. Rejection also supported.
7. Inspect /v1/usage, /v1/audit and /v1/workflows/{id}. Audit is append-only for runtime DB role.

## Model providers
Default local-evidence extracts evidence without paid keys. To configure explicit routes set MODEL_ROUTES_JSON (example):
```json
{"bedrock":{"type":"bedrock","region":"us-east-1","model":"YOUR_APPROVED_MODEL_ID"},"openai-compatible":{"type":"openai","url":"https://YOUR_APPROVED_ENDPOINT/v1","model":"YOUR_MODEL","key_env":"MODEL_API_KEY"}}
```
Use approved IAM workload credentials for Bedrock. Platform-owner bootstrap PUT /v1/tenants/{tenant_id}/policy with external_allowed and allowed_models must explicitly permit external transfer. Query model field selects a route. No automatic cross-provider fallback. Model usage records provider-reported tokens, not invoice costs; quota uses conservative application units. For semantic embedding opt-in configure EMBEDDING_BASE_URL, EMBEDDING_MODEL and EMBEDDING_API_KEY; add the embedding model to allowed_models. Require 384-dimensional vectors. Default hash vector is non-semantic.

## MCP and identity
Install `pip install -r requirements-mcp.txt`. Run `python scripts/mcp_demo.py` against a live local API with bootstrap token. MCP server launches with `python -m platform_app.mcp_server`, PLATFORM_TOKEN and PLATFORM_APP_ID fixed to a preauthorized developer identity and app. No approval tool exposed.
OIDC requires configured OIDC_ISSUER, OIDC_AUDIENCE, OIDC_JWKS_URL (HTTPS); bind trusted subject with platform bootstrap POST /v1/oidc-bindings. Live Keycloak not provisioned; signed JWT tests cover issuer/audience/expiration and tenant binding.

## Verification and deployment
```bash
python -m unittest discover -s tests -v
python -m evaluation.run
```
Set TEST_DATABASE_URL to a disposable migrated PostgreSQL database to enable real RLS integration tests. See [verification](docs/verification.md), [architecture](docs/architecture.md), [runbook](docs/runbook.md), [remaining readiness requirements](docs/roadmap.md).
The optional [Terraform EKS/RDS foundation](infra/terraform/README.md), [Helm chart](deploy/helm/lsk-platform), [Argo CD manifest](deploy/argocd/application.yaml) require independent validation and cloud approval. No paid resources were created. CI includes database, protocol, dependency/security and manifest checks; remote status must be inspected in Actions.

## Google Cloud (GCP) deployment
The [GKE + Cloud SQL deployment guide](infra/gcp/README.md) describes a separate Google Cloud profile on branch `feature/gcp-deployment`. It includes Terraform, an immutable Artifact Registry release, Workload Identity, private Cloud SQL connectivity, migration job, Helm HPA/PDB, Cloud Logging and managed Prometheus. The AWS path remains available. No GCP resources have been provisioned.

## Enterprise-scale hardening (v1.1)
See [enterprise-scale review and capacity gates](docs/enterprise-scale-review.md) for implemented connection pooling, bounded admission, indexed retrieval, app-specific authorization, LangChain Core prompts, opt-in LangSmith metadata tracing, test evidence and the proposed large-scale architecture. The reference is not certified for live high-traffic production. PostgreSQL runtime pools must be sized together with maximum deployment replicas.

### FinOps and cloud cost governance
The platform includes a tenant/application external-AI cost ledger, versioned rate cards, admission budgets, unresolved charge holds, invoice reconciliation, tenant portal cost view, Grafana dashboard and alert rules. See [FinOps setup and requirements coverage](docs/finops.md) for strict mode, synthetic configuration examples, separate cloud invoice reporting and production acceptance gaps.

### Resilience and enterprise operations
[Enterprise resilience release and operations runbook](docs/enterprise-resilience.md): shared provider admission, tenant-filtered Pub/Sub with dedicated workers, durable LangGraph checkpoints and approved-action outbox, scheduled cloud/invoice FinOps reporting, two-replica load scenarios, and isolated database restore drill. Cloud resources and optional configurations must be provisioned and verified in a sandbox before production.

## Self-service Agent Studio
Open the root web portal to build and preview declarative departmental agents, version configuration, evaluate on approved knowledge, promote through development/staging/production with independent production approval, roll back and invoke deployed agents. For a complete local demonstration, run `python scripts/studio_demo.py` with the same local BOOTSTRAP_TOKEN; connect with the printed scoped credentials. [Agent Studio operator guide](docs/agent-studio.md). The legacy operational console is at /workspace. The supported templates are grounded Q&A and independently approved ticket proposal, not arbitrary agent code execution.

**Production acceptance:** see the [readiness gate and evidence checklist](docs/production-readiness.md) before promoting this reference implementation to a live enterprise environment.


For the private GCP lab, see [OpenRouter setup and departmental budgets](docs/gcp-llm-setup.md) for repeatable configuration-only deployment and explicit tenant approval.


## Complete GCP feature rollout

Follow [the GCP completion runbook](docs/gcp-completion-runbook.md) for the image build, dedicated Pub/Sub workers, LangSmith metadata opt-in, generation-level cost reconciliation, optional BigQuery reporting, enterprise access and release acceptance. Live production evidence remains required.


## Non-manufacturing enterprise reference departments

The standard lab includes Human Resources, Finance, Enterprise Risk Management, IT/SRE, Procurement, Legal & Compliance, Customer Service and Business Operations. The flagship **Enterprise Risk Copilot** uses fictional operational risk policies to answer reporting and escalation questions with evidence. It does not make risk-acceptance or regulatory decisions. See [risk workspace cutover](docs/risk-workspace-cutover.md) for a safe additive migration of an existing lab and [risk configuration](config/use-cases/enterprise-risk.json) for the synthetic test fixture.


For the consolidated, review-gated deployment of all remaining milestones, follow [Finish the private enterprise deployment](docs/finish-deployment.md). This orchestrates the existing feature rollout and leaves independent agent approval and real production validation intact.


### Final lab acceptance and billing validation

After departmental releases, follow [Final enterprise lab acceptance](docs/final-enterprise-acceptance.md) for consolidated live inventory, runtime verification, finance-approved configuration, correlated billing job evidence, and separately reviewed SSO, capacity, DR and rollback gates.


### Independent operations milestones

Follow [Independent operations milestones](docs/operations-acceptance.md) to collect live Prometheus and backup evidence, inspect departmental quota headroom, validate billing discovery, match release image pins, verify an exact metadata-only LangSmith trace, and preflight private OIDC discovery without an unreviewed cutover.

## Enterprise deployment automation

Use `python -m scripts.deploy_enterprise plan --release-sha ACTUAL_DEPLOYED_SHA` to preview the resumable deployment and acceptance workflow. See [Automated enterprise deployment](docs/automated-enterprise-deployment.md) for the current lab command, optional signed rollouts, identity/agent preparation, approved sandbox drills, billing and independent review gates.
