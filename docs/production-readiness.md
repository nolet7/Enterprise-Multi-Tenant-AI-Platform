# Production acceptance gate

The platform is an enterprise-oriented reference implementation, not an independently certified production system. This document supersedes older readiness-gap lists where the implementation has changed.

## Verified in the local lab

- 72/72 Python tests passed with migrated PostgreSQL/pgvector and the restricted runtime role (no skipped tests). The regression covers RLS, application grants, rate/admission controls, FinOps, workflow and ingestion recovery, agent lifecycle, stale release rejection, queue checkpoints and shared provider breaker.
- 5/5 deterministic retrieval smoke cases passed.
- Chromium browser smoke passed: scoped sign-in, create application, ingest document, create/version agent, evaluate, promote to development/staging/production, independent administrator approval, invoke production agent, and verify mobile layout. No live identity provider was involved.
- Release evaluation is bound to exact version, knowledge revision and evaluation sequence. Runtime fails closed after a knowledge change; old pre-pin releases need a refresh. The queue durably persists each case and fences expired leases. The provider circuit is shared across database-backed replicas, with a single half-open probe and configurable thresholds. Local circuit protection remains as a secondary guard.
- Browser SSO uses a public client with PKCE; actual tenant binding and IdP interoperability are deployment checks.

## Evidence required for production

Every check below must be reviewed for the target release and actual operating environment. Example thresholds are proposed, not contractual; owners should approve capacity and business targets before testing.

| Gate | Required evidence |
|---|---|
| regression_ci | Commit-specific CI, dependency/container scan, rendered Helm and Terraform plans, migration/upgrade test |
| gcp_deployment | Authorized staging GKE deployment, Cloud SQL private connectivity, Workload Identity, Secret Manager, autoscaling, Pub/Sub workers, TLS and ingress controls |
| live_identity | Real OIDC issuer/audience/PKCE/browser CORS; cross-tenant negative test, account disablement and credential rotation |
| provider_connector | Approved model/embedding endpoints, 429 and timeout tests, actual ticket connector idempotency, independent approval |
| billing_reconciliation | BigQuery billing export and provider invoices, monetary reconciliation with unexplained variance disposition; budget denial and alert routing |
| load_capacity | 30–60 minute sustained test at agreed traffic and document sizes; noisy tenant isolation, p95/p99, DB/pool saturation, provider throttling, error rate and scale-out |
| disaster_recovery | Restore/PITR to an isolated instance, reconciliation, failover and measured RTO/RPO versus targets |
| security_review | Independent threat-model review, vulnerability and penetration test, tenant boundary, tool/prompt-injection controls, retention and data residency |
| monitoring_alerts | Prometheus/Grafana, LangSmith metadata-only tracing, actionable alerts delivered and acknowledged, incident runbook exercise |
| rollback | Rehearsed application release rollback and infrastructure/image rollback, migration compatibility, recovery evidence |
| knowledge_governance | Agree app-scoped ACL boundary and fail-closed refresh behavior; if document-level ACLs or uninterrupted knowledge publishing are required, implement and test them before approval |

Use one app for each independently permissioned document collection; there is no document-level ACL or snapshot isolation across knowledge revisions. The ticket proposal and grounded Q&A templates are the supported agent capabilities, not an unrestricted custom connector or multi-agent code execution system. The current worker uses per-tenant scoped credentials; provision each worker as described in the resilience guide. For local worker testing set PLATFORM_TOKEN to a scoped tenant-admin credential. Do not use the bootstrap token.

Copy and fill the example evidence JSON under a controlled change record (no credentials or private tenant data). The following is a **manual fail-closed checklist validator**, not cryptographic attestation or an automatically enforced deployment policy:

```bash
python scripts/check_release_evidence.py docs/release-evidence.example.json --release-sha <full-git-sha>
```

The example intentionally fails because the environment-specific checks are pending. The actual evidence, timestamps and reviewers must be verified by release owners before approving production deployment. No actual GCP resources, billing export, live provider/IdP, external alerts, failover or production RTO/RPO are claimed by local tests.
