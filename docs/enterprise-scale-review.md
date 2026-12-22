# Enterprise architecture & scale readiness review (v1.1)

**Historical baseline:** Subsequent implementation of shared admission, dedicated Pub/Sub workers, workflow checkpoints, outbox, billing reporting and local resilience validation is described in [enterprise-resilience.md](enterprise-resilience.md). The remaining unverified cloud gates still apply.

## Decision
**Publish as a production-oriented, tested reference implementation, NOT as an operational large-scale production service.** The codebase now demonstrates important scaling and isolation patterns and a reproducible local traffic smoke test. No live cloud deployment, independent security review, provider benchmark, sustained load, HA/DR or regulated compliance certification is claimed.

## Review findings and implemented mitigations

| Finding | Impact | v1.1 mitigation | Remaining scale gate |
|---|---|---|---|
| Per-transaction new PostgreSQL connection | handshake overhead / DB exhaustion on autoscale | bounded psycopg pool, bounded checkout queue, statement/lock timeouts, 503 on saturation | connection budgeting; managed pooler if needed; failover drill |
| Unbounded fallback re-reading every document body | CPU/memory and I/O blowup | indexed GIN lexical + bounded HNSW candidates; no PostgreSQL full-document fallback | index tuning, partitioning, recall evaluation with actual corpus; reindex old documents |
| Tenant row lock held during retrieval | noisy-neighbor contention | retrieval outside write lock; bounded short quota mutations | move high-rate admission counters to atomic distributed limiter when measured bottleneck |
| Unbounded requests / chunked body bypass | overload and memory exhaustion | ASGI admission limit and streaming size/time checks; fail-fast 503; bounded model concurrency | gateway/WAF limits, per-IP/principal and edge throttling; aggregate model quota |
| Tenant-wide app visibility | excessive intra-tenant access | explicit app grants in PostgreSQL Helm profile, admin grant/revoke API, keyset pagination | per-document ACL, scoped ingestion service identity, external policy review |
| Provider integration | raw prompt risk, provider saturation | LangChain Core structured prompt template, existing explicit route policies and provider bulkhead | shared provider circuit/quotas, pooled provider connections, deadline budgets, managed model testing |
| AI observability privacy | possible disclosure to third-party tracing | LangSmith SDK opt-in with strict metadata schema plus tenant egress permission, automatic tracing disabled around raw input/graph | verified region, contractual retention/access settings, live LangSmith endpoint validation |
| Workload placement | colocated replicas or disruption | topology spread, HPA, PDB, rolling update strategy, graceful termination | measured HPA/custom in-flight/queue autoscaling; multi-zone failover |
| Sustained growth in data | high-cardinality index and write load | SQL candidate limits, FTS and pool, app pagination | lifecycle retention, object storage, independently scaled workers, sharding/cells |

The GCP profile isolates migration and runtime credentials and Cloud SQL transport via proxy. The AWS infrastructure profile is a reference as well, not a verified rollout. Use private ingress, TLS, an approved WAF and gateway, IAM, secret-manager integration/rotation and network egress enforcement before accepting real traffic. No Internet-facing service should expose bootstrap endpoints, metrics or internal queue tools.

## Target architecture (proposed future scale topology)
```mermaid
flowchart TD
    U[Clients] --> GW[Regional HTTPS LB / WAF / API gateway]
    GW --> R[Stateless API pool and admission]
    R --> AUTH[OIDC / tenant and app authorization]
    AUTH --> LIM[Distributed per-tenant and provider limiter]
    LIM --> QRY[Query service]
    LIM --> ING[Ingestion API]
    ING --> OBJ[Encrypted object store]
    ING --> MQ[Durable message queue / DLQ]
    MQ --> W[Independent autoscaled ingestion workers]
    OBJ --> W
    W --> VS[(Tenant-partitioned vector and SQL search)]
    QRY --> VS
    QRY --> MOD[Approved model gateway with provider bulkheads]
    MOD --> P[Approved inference providers]
    QRY --> AG[Durable workflow workers / checkpoint store]
    AG --> APR[Approval and transactional outbox]
    APR --> INT[Authorized downstream APIs]
    R --> MET[Prometheus / OpenTelemetry / logging]
    MOD --> LS[LangSmith metadata-only traces]
```

Only the corresponding in-process/data-plane primitives listed in the review are implemented. The edge gateway, external queue/object store, distributed admission, workflow checkpointing/outbox, cross-region routing and independent deployment units are proposed, not shipped. Use Pub/Sub + Cloud Storage on GCP or SQS + S3 on AWS if required by corpus and throughput. Do not introduce Redis, Kafka, or microservices until the capacity tests demonstrate the need; the current modular monolith has simpler correctness boundaries. Prefer cell-based tenant partitioning for blast-radius and noisy-neighbor isolation when single-cluster limits are reached.

## LangChain and LangSmith
- LangChain Core `ChatPromptTemplate` builds the fixed system instruction and role-separated untrusted evidence payload, using provider adapters rather than losing tenant policy control to an agent framework.
- LangGraph orchestrates bounded retrieval/proposal workflow. Raw automatic LangChain/LangGraph tracing is explicitly disabled at request boundary and graph invocation.
- LangSmith SDK exports only safe numerical counts, timing and success status via a bounded background queue. No raw prompts, completions, evidence, tenant IDs, application IDs or credentials are included by code. Queue full/failure is logged without content. This is operational metadata tracing, not full prompt visibility or a live evaluated LangSmith deployment.
- Set `PLATFORM_LANGSMITH_METADATA=1`, `LANGSMITH_API_KEY` (secret), `LANGSMITH_PROJECT` and `LANGSMITH_TRACING=false`. For each consenting tenant, platform administrator sets external_allowed=true and includes `langsmith-metadata` in allowed_models along with any separately approved models. Do not confuse the permission marker with a model route. Tracing remains off by default. Verify data residency, retention and access controls before use.

## Access modes
Local demos default to tenant-wide compatibility; the PostgreSQL Helm configuration sets APP_ACCESS_MODE=explicit. Admins have tenant-wide authority; developer-created apps grant their creator access; admins grant or revoke additional identities via PUT/DELETE /v1/apps/{aid}/grants/{identity_id}. Developer/viewer app reads and writes use the explicit grant in this mode. Existing applications require grants migration before changing modes; tenant admins can perform it. Grant enforcement is app-layer, while DB tenant RLS remains database enforced. The current credential model does not provide cross-tenant enterprise SSO membership or scoped per-document ACLs.

## Capacity planning (illustrative, not a benchmark)
Assume 500 peak requests/s and average 5 seconds external-model latency: Little's Law suggests 2,500 concurrent in-flight requests if every request takes that long. At 12 concurrent model calls/API process, that implies at least ~209 processes before headroom, subject to provider token/RPM quota, network, CPU, costs and burst shape. Do not simply set HPA to 209: separate model traffic and async workflows, test saturation, right-size pool capacity and reserve database headroom. Example 30 pods × 8 connections = 240 possible database connections plus migration/ops and rollout surge; pick DB_POOL_MAX and max replicas based on measured Cloud SQL/RDS limits. Never scale pods independent of database/provider capacity.
The Helm default 2–5 replicas is an integration profile, not sized for 500 RPS. Per-pod model bulkheads and admission protection do not replace a distributed limiter/circuit across pods.

## Validation procedure & release gates
- Use a disposable environment, synthetic tenants, no paid external provider. Run migrations before app startup; for an existing large DB create the new GIN index using reviewed concurrent indexing/change plan and reindex older documents that lack chunks.
- `python -m unittest discover -s tests -v` with TEST_DATABASE_URL sees real RLS, pooled reuse, concurrency, app grants, and trace policy; without it PG tests skip.
- `python -m evaluation.run` is a five-case smoke test, not a semantic quality benchmark.
- With a local service or authorized lab port-forward and BOOTSTRAP_TOKEN, run: `python scripts/load_smoke.py --tenants 20 --requests 500 --concurrency 20`. Creates synthetic tenant records. Local-only targeting; never run against production. Set tenant RPM high enough for the planned smoke.
- Perform representative sustained baseline, burst/overload, cold-start, noisy-neighbor, large corpus recall, provider throttling, DB failover, pod/node eviction, network partition, rollback and PITR/restore exercises. Measure latency distributions, error budget, success rate, pool saturation, heap, CPU, queue lag, retrieval recall/groundedness and billing. Agree acceptance targets with stakeholders before claiming capacity. No SLO achieved claim from synthetic smoke.
- Target examples (not measured): 99.95% gateway availability, 500 sustained RPS at agreed traffic mix, non-AI API P95 <200ms, RAG P95 <5s depending on model, zero tested cross-tenant disclosure, bounded queues, RTO 30 min / RPO 5 min subject to restore testing.
- Require independently validated Terraform plan, Helm render, image and dependency security scans, workload identity, secrets rotation, backup restore, OIDC, WAF/ingress TLS, permissions and cloud load tests before public production launch.

References: Google Cloud Well-Architected Framework reliability and elasticity; Psycopg connection pool docs; pgvector filtered ANN search documentation; LangSmith sensitive tracing guidance.
