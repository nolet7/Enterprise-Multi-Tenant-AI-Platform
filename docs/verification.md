# Verification evidence — v1 enterprise upgrade

Locally executed:
- Python 3.12 unit/API suite: see latest command results below.
- Real PostgreSQL 16.2 with pgvector 0.6.2, migration with an owner role, application using non-owner/non-superuser and RLS enforcement.
- Direct SQL query without tenant WHERE clause returned zero other-tenant document/chunk rows; cross-tenant insertion rejected by RLS; audit deletion rejected by grant.
- Actual PostgreSQL vector ingestion/query and LangGraph execution succeeded.
- Mock HTTP model provider tested tenant egress denial, approved requests and provider-reported token recording. Bedrock tested using injected fake SDK client, not a live AWS endpoint.
- Durable ingestion worker endpoint, scoped leases and retrieval, actual LangGraph proposal and replay behavior covered by tests.
- YAML parsed for Compose, Prometheus rules and CI. Docker/Helm/Terraform/live cloud apply are not performed locally.

No production certifications or audited service-level attainment are claimed.

Final regression run: **23 passed, 0 failed, 0 skipped** with TEST_DATABASE_URL set to the disposable migrated PostgreSQL/pgvector server. Five-case retrieval smoke dataset passed 5/5. PostgreSQL tests include RLS with omitted WHERE clause, rejected cross-tenant insert and denied audit deletion. These are local integration results, not cloud load or production security certification.

## v1.1 scale-hardening evidence
Executed against a disposable real PostgreSQL 16.2/pgvector server: **29 tests passed, 0 skipped, 0 failed**, including explicit app grants/revocation (SQLite API), pooled tenant/credential isolation (PostgreSQL), concurrent rate-limit enforcement (PostgreSQL), chunked body limits and fail-fast overload, and LangSmith metadata-only integration using an injected fake SDK client. HTTP demo succeeded and five-case local retrieval evaluation passed. One local single-process HTTP smoke used 20 synthetic tenants, 20 concurrent clients, 500 requests, local-evidence provider: all 500 HTTP 200, zero evidence mismatches, 5.652 seconds, 88.47 req/s; P50 216.91ms, P95 297.17ms, P99 397.14ms. These are small-corpus, local integration measurements; not a sustainable cloud capacity claim, live LLM benchmark, or production SLO. No remote LangSmith traces or live model calls made. Subsequent instrumentation/manifest edits were syntax-checked; CI/live deployment validation remains pending.

Final v1.1 regression after the schema, instrumentation and app grant improvements: **29/29 tests passed** (real PostgreSQL integration enabled). Second disposable PostgreSQL HTTP smoke: **40 tenants, 1,000 requests, 30 concurrent clients, 1,000 HTTP 200, 0 evidence mismatches**, 11.376 s elapsed, 87.90 req/s, P50 343.64 ms, P95 400.78 ms, P99 417.22 ms. HTTP demo and five-case retrieval evaluation passed. Not a sustained or production benchmark.
