# Reference architecture

```mermaid
flowchart TD
  UI[Developer portal / API clients / MCP] --> API[FastAPI control and data plane]
  API --> ID[OIDC verification and RBAC]
  API --> POL[Platform-owner model egress policy]
  API --> DB[(PostgreSQL + pgvector / RLS)]
  API --> Q[Durable scoped ingestion queue]
  Q --> W[Worker via authenticated API]
  API --> R[Vector and lexical retrieval]
  R --> DB
  API --> G[LangGraph grounded workflow]
  G --> AP[Independent human approval]
  AP --> DB
  API --> P[Model route adapter]
  P --> L[Local extractive evidence]
  P --> M[Approved OpenAI-compatible or Bedrock provider]
  API --> OBS[Prometheus / OTel]
  OBS --> DASH[Grafana alerts and dashboards]
```

## Trust and ownership
The API uses a non-superuser, non-BYPASSRLS role, and sets transaction-local tenant or verified credential/subject context. The migration role creates extension/schema/policies and grants; never use it in the application. RLS protects against accidental missing tenant predicates. A compromised database service credential can set application session context, so network isolation and credential protection remain critical. Same-tenant developer/viewer permissions are tenant-wide, not per-app grants.

The platform owner must authorize external model routes and external embedding routes for each tenant. No fallback sends data to another provider automatically. The local default uses signed hash features and evidence extraction; it is not a semantic model. External embeddings are optional and must return 384 dimensions; model changes require reindexing. pgvector selects candidates and lexical reranking combines them; migrated documents without chunks fall back to lexical retrieval.

Per-tenant write transactions serialize budget and approval mutations. Workflow output is persisted; a crash during execution leaves a running job requiring operator review. Ingestion jobs are leased with bounded retries and remove queued text after terminal status. Deleting a document cascades chunk removal.

## Operations
The local Compose profile is inexpensive and single-instance. Enterprise Compose uses a private database network, distinct migration and application credentials and actual Prometheus/Grafana. Helm has a separate PostgreSQL mode; HPA and PDB require that mode and operational resource metrics. Kubernetes secrets must be supplied outside Git. EKS/RDS Terraform is opt-in and unprovisioned. External model costs are not inferred from token counts.

## v1.1 update
PostgreSQL uses a bounded transaction-safe connection pool. The full-corpus fallback is removed for PostgreSQL; ANN + indexed lexical retrieval uses bounded candidate sets. Local compatibility remains tenant-wide, but the PostgreSQL Helm profile enables explicit per-application grants. LangChain Core builds model prompts; optional LangSmith exports only opt-in operational metadata. See [scale review](enterprise-scale-review.md).
