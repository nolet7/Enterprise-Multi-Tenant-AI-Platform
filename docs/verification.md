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
