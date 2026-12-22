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

## Verification
```bash
python -m unittest discover -s tests -v
```
11 automated API tests passed locally on Python 3.12. These cover auth, tenant scope, retrieval and deletion, roles, idempotent approval, quota, revocation, audit, endpoints and provider failure. No GPU, external paid API, Docker build or live cluster was needed for these tests.

## Architecture and future delivery
- [Current architecture and threat model](docs/architecture.md)
- [Feature backlog and implementation status](docs/roadmap.md)
- [Development operational runbook](docs/runbook.md)

The initial implementation intentionally favors a modular, single-instance SQLite service and opaque credentials. It does **not** yet implement Keycloak/OIDC, PostgreSQL RLS, vector embeddings, LangGraph/MCP, Terraform EKS, Helm/Argo CD, real provider billing, or production HA. The Kubernetes YAML is an unverified development profile requiring a built image and secret. See roadmap before claiming capabilities.

## License
No license has been selected by the repository owner.
