# LSK Enterprise Multi-Tenant AI Platform

A production-oriented **reference project, v0.1 (local vertical slice)** for a fictional financial-services organization. It demonstrates platform control/data plane concepts, tenant isolation, retrieval with source evidence, local inference, usage quotas and two-person approval of synthetic ticket creation. It is not a production-certified deployment.

## Quick start (Windows Git Bash, Linux or macOS)

Python 3.12:
```bash
python -m venv .venv
# Windows Git Bash: source .venv/Scripts/activate
# Linux/macOS: source .venv/bin/activate
python -m pip install -r requirements.txt
export BOOTSTRAP_TOKEN="$(python -c 'import secrets; print(secrets.token_urlsafe(48))')"
python -m uvicorn platform_app.main:app --host 127.0.0.1 --port 8000
```

Open http://localhost:8000 for the portal and http://localhost:8000/docs for interactive API documentation.
In another terminal (set the same bootstrap token), run `python scripts/demo.py` for an actual tenant-isolation, evidence-retrieval and approval demonstration.

To create your own tenant:
```bash
curl -X POST http://localhost:8000/v1/tenants \
  -H "Authorization: Bearer $BOOTSTRAP_TOKEN" -H "Content-Type: application/json" \
  -d '{"name":"Finance","daily_budget":50000}'
```
Copy the returned token into the portal. Use POST /v1/identities to create a separate developer identity for action requests; an independent tenant administrator approves. Never publish credentials.

Docker alternative: copy .env.example to .env, fill BOOTSTRAP_TOKEN, then run `docker compose up --build`. For metrics add `--profile monitoring` before `up`. To run the demo with the matching bootstrap token, export it in your shell. Stop with `docker compose down` (persistent data remains). No cloud charges are required.

## Implemented behavior
- Platform bootstrap creates isolated tenants and individual opaque high-entropy credentials stored by hash.
- Tenant admins issue and revoke credentials; roles govern write actions and audit access.
- Applications and documents are scoped to authenticated tenant, not an untrusted caller-supplied tenant header.
- Chunk-based lexical retrieval returns ranked evidence and source offsets; duplicate text ingestion is idempotent.
- Default local provider extracts matching evidence, without external API calls or paid keys.
- Optional server-configured OpenAI-compatible adapter (set MODEL_BASE_URL including /v1, MODEL_NAME and MODEL_API_KEY). WARNING: this sends authorized document excerpts to that configured provider; use synthetic data only in this development release.
- Atomic usage reservation counts conservative application units (UTF-8 input bytes plus output allocation), not actual billed tokens or dollars.
- Two-person approval of a predefined synthetic ticket action: immutable stored payload, expiry, tenant scope, transactionally idempotent execution.
- Tenant audit history, health/readiness and aggregate Prometheus-format counters.
- Browser portal backed by the real API, not fabricated charts.
- CI workflow and single-replica Kubernetes development manifest (not deployed or validated against a cluster).

## MCP integration
Install `pip install -r requirements-mcp.txt` to enable the local stdio MCP server. Run `python scripts/mcp_demo.py` with the API running and bootstrap token set to exercise actual MCP initialization, discovery, RAG and ticket proposal. For a configured MCP client launch `python -m platform_app.mcp_server` with PLATFORM_URL, PLATFORM_TOKEN and PLATFORM_APP_ID in its environment. The app identifier and credential are fixed server-side. No approval tool is exposed. The actual stdio protocol demo passed locally.

## Optional OIDC
Set OIDC_ISSUER, OIDC_AUDIENCE and OIDC_JWKS_URL for a trusted RS256 issuer with HTTPS JWKS. Use the bootstrap credential to POST tenant_id, subject and role to /v1/oidc-bindings. Tenant memberships are stored server-side; client JWT tenant claims are ignored. This is a single-issuer configuration; live identity-provider integration remains to be validated. Tenant inference is throttled by TENANT_REQUESTS_PER_MINUTE (default 60).

## Verification
```bash
python -m unittest discover -s tests -v
```
14 automated API tests passed locally on Python 3.12. These cover auth, tenant scope, retrieval and deletion, roles, idempotent approval, quota, revocation, audit, endpoints and provider failure. No GPU, external paid API, Docker build or live cluster was needed for these tests. The HTTP demo also passed. Run `python -m evaluation.run` for the five-case synthetic retrieval smoke dataset (not a production quality benchmark).

## Architecture and future delivery
- [Current architecture and threat model](docs/architecture.md)
- [Feature backlog and implementation status](docs/roadmap.md)
- [Development operational runbook](docs/runbook.md)

The initial implementation intentionally favors a modular, single-instance SQLite service and opaque credentials. It includes optional OIDC token verification (mock signing keys tested, live Keycloak not verified). It does **not** yet implement PostgreSQL RLS, vector embeddings, full LangGraph workflows, production Terraform EKS, real provider billing, or production HA. The Kubernetes YAML, Helm chart, Argo CD application and Terraform EKS foundation are unverified development references requiring additional setup; no cloud resources were created. See roadmap before claiming capabilities.

## License
No license has been selected by the repository owner.
