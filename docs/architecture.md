# Architecture and decisions

## Current architecture (v0.1)
```mermaid
flowchart TD
  UI[Developer portal / API client] --> API[FastAPI control and data plane]
  API --> Auth[Opaque token or OIDC verification and RBAC]
  API --> DB[(SQLite: tenant-scoped state)]
  API --> R[Lexical retrieval]
  R --> DB
  API --> P[Provider adapter]
  P --> L[Local deterministic evidence]
  P --> M[Optional OpenAI-compatible server]
  API --> A[Approval and atomic synthetic ticket]
  API --> Metrics[Prometheus scrape]
```
A modular monolith gives the first vertical slice a single transactional boundary. SQLite is suitable only for a single-instance lab; no claim of an HA service. The server-configured external provider receives retrieved source text when enabled; only synthetic/authorized data may be used. No autonomous tool execution is delegated to the model. The model answer is not verified for logical faithfulness. The default provider extracts evidence instead of generating claims.

## Planned enterprise deployment
- PostgreSQL and pgvector with row-level policies, migration tooling and service identities.
- Live Keycloak integration and group-to-tenant mapping (OIDC signature, issuer and audience checks already implemented against configured issuer/JWKS).
- Separate durable ingestion workers, application gateway, and agent runtime using LangGraph and MCP.
- Per-tenant provider policies, tokenizer-based cost reconciliation, rate limits and cancellation.
- Terraform-managed EKS and private dependencies; Helm and Argo CD, network policy, TLS and managed secrets.
- OpenTelemetry distributed traces; evaluation harness and Grafana dashboards; backup/restore drills and canary rollouts.

## Threat model
Assets: document contents, tokens, tenant metadata, action payloads, usage and audit evidence.
Trust boundary: caller -> authenticated gateway -> scoped database -> optionally trusted model service.
Controls: high-entropy tokens hashed at rest, tenant-scoped queries, deny-by-role, immutable approval parameters, expiry, idempotency, bounded input lengths, conservative quota reservation, parameterized SQL.
Residual risks: SQLite has no database-native row security, shared tenant-wide viewer permissions, token expiry not implemented, no PII redaction, no tamper-evident audit, no TLS in local mode, no external provider DLP. Not suitable for sensitive real data. Production requires independent security assessment.
