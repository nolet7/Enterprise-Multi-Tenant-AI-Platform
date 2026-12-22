# Enterprise release scope

Implemented and locally tested: PostgreSQL RLS + pgvector, tenant RBAC/OIDC signature verification, vector/lexical retrieval, file ingestion, durable tenant queue, provider policy and token records, LangGraph orchestration, MCP, approval lifecycle, metrics, React-free developer portal.

Authored, awaiting environment validation: Docker Compose enterprise profile, EKS and optional Multi-AZ RDS Terraform, Helm PostgreSQL deployment profile, Argo CD, Grafana dashboards, Prometheus alerts, CI security and manifest gates.

Remaining before a real production rollout: live OIDC/Bedrock/embedding integration, verified TLS/egress configuration, secret-manager integration and rotation, identity/app-specific grants and data residency decisions, durable distributed provider circuit state, exact monetary billing reconciliation, ingestion per-provider budgets, independently evaluated semantic quality, disaster recovery/load testing, cluster and multi-replica deployment validation. LangGraph persists workflow final status in DB; no automatic graph replay after process failure yet. This is an enterprise-oriented reference implementation, not an audited production service.

## v1.1 hardening update
Connection pooling, bounded admission, indexed lexical retrieval, explicit application grants in PostgreSQL Helm profile, LangChain Core prompt templates, privacy-safe opt-in LangSmith metadata tracing, and HTTP load smoke are now implemented. Remaining gates and target design are in [enterprise-scale review](enterprise-scale-review.md).
