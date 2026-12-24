# LSK enterprise AI platform threat model (review baseline)

Status: engineering assessment template, not an approved security review.
Scope: release, private GKE/API ingress, Keycloak, Cloud SQL, Pub/Sub,
provider gateway, RAG, agent execution, release review, LangSmith metadata,
Artifact Registry, and FinOps. Confirm this inventory against actual
deployment and revise before signoff.

| Trust boundary | Threat | Design controls to examine | Evidence to collect |
|---|---|---|---|
| End user / Keycloak / API | token theft, stale account, wrong issuer or audience | HTTPS trust, PKCE S256, scoped identity, subject mapping, token expiry | 24 role checks, fresh-login disablement, revoked app grant, token lifetime tests |
| Department / app / datastore | cross-tenant document, run, export or job access | tenant and app authorization, PostgreSQL forced RLS, least-privilege roles | 56 document denials, additional endpoint/mutation negative tests, RLS proof |
| RAG / external model | prompt injection, unauthorized context or tool use | data treated as evidence, scoped retrieval, approved model policies, human action gates | adversarial evaluation, forbidden tool tests, external provider payload sampling |
| Developer / release reviewer | self approval, stale evaluation, unauthorized rollback | immutable versions, revision locks, separated reviewer, audit | synthetic governance report, reviewed real release records |
| Build / registry / GKE | tampered image or dependency | signed release, digest pin, CI, WIF, least privilege | exact release attestation, vulnerability results and disposition |
| Runtime / worker / SQL | workload impersonation, exposed DB, leaked secrets | private SQL proxy, workload identity, separate SQL users and tenant workers | IAM/RBAC inventory, network policies and secret access tests |
| Telemetry and providers | sensitive event data, retention/residency violation | metadata-only trace controls, approved retention, minimal provider input | actual trace schema, contractual review, log/trace samples |
| FinOps / invoice storage | runaway spend or manipulated invoices | app quotas, budgets, distinct dedicated buckets, query caps, reconciliation | quota deny tests, bucket access and actual reviewed reports |
| Recovery / sandbox | overwriting production, incomplete restoration | separate labeled project, plan hash, synthetic marker checks, backups/PITR | signed sandbox receipt, recovery durations, recovery objectives and review |

Reviewers must document test scope, date, release SHA, exceptions, severity,
owner, remediation and residual risk. Use an authorized isolated environment
for penetration testing; do not run ZAP active scans against the live platform
by default. No external reviewer identity or certification is implied.
