# FinOps: cost governance and requirements review

## Two independent sources of cost truth

The online ledger tracks external inference and embedding costs, in integer microUSD (one dollar = 1,000,000 microUSD), by UTC day/month, tenant, application, provider, model and operation. It is not a cloud invoice. PostgreSQL row-level security isolates tenants; reservations and rollups run in a short tenant-locked transaction, not across provider calls.

1. Authenticate tenant/app and enforce existing request/token quotas and permitted routes.
2. Reserve an estimated maximum charge using a versioned rate card before calling a paid model or embedding endpoint. With strict enforcement, missing rates or tenant budgets reject a call before dispatch. An optional app budget also applies.
3. Settle using provider-reported tokens when available. Failed requests or missing usage keep the reservation and are explicitly unresolved. A provider can report a charge exceeding the reservation; the ledger records it, alerts and blocks further requests if the budget is consumed. The byte-based input estimate and output ceiling are not a provider-guaranteed cost cap.
4. Authorized platform operator reconciles events to documented invoice charges; replace the estimate with the confirmed amount rather than adding both. Inspect stuck reservations, confirm provider outcome and manually reconcile; do not release an unknown charge blindly.
5. Track cloud bills separately (compute, Kubernetes, databases, storage, egress, logs, tracing and managed APIs), including credits and shared costs. Never add an LLM ledger estimate to an invoice already containing that model charge.

## Setup (synthetic rates, not current provider prices)

Configure the environment FINOPS_ENFORCE=1 (enterprise Compose and PostgreSQL Helm default to strict enforcement). Local single-process development defaults to compatibility mode. In Helm set scale.rateCards with this mapping; in Compose set FINOPS_RATE_CARDS_JSON to the JSON string. Set a key for every permitted external route and embedding model. Local evidence retrieval does not create paid AI events.

```json
{"inference:paid":{"version":"example-2026-12","provider":"example","model":"example-chat","input_micros_per_million":1000000,"output_micros_per_million":2000000},"embedding:semantic":{"version":"example-2026-12","provider":"example","model":"semantic","input_micros_per_million":1000000,"output_micros_per_million":0}}
```

Use approved dated price cards from actual contracted providers; keep historical rate snapshots. Configure budgets via protected operator API:

```http
PUT /v1/tenants/{tenant_id}/finops/budget
Authorization: Bearer <bootstrap-token>
Content-Type: application/json

{"daily_micros":10000000,"monthly_micros":200000000,"app_id":null}
```

Illustrative limits: $10/day, $200/month. Set app_id for a narrower app limit. Tenant admins authenticate with their own token and call GET /v1/finops/summary?month=2026-12 and GET /v1/finops/events?limit=100. Event results are paginated. Portal **Cost & budgets** presents both exposure and breakdown. The operator reconciles with POST /v1/tenants/{tenant_id}/finops/events/{event_id}/reconcile and JSON {"confirmed_micros":150,"reference":"invoice-line-123"}. Reconciliation is idempotent for the same evidence/amount; only use verified invoice references. Do not expose bootstrap APIs externally.

## Monitoring and response

| Signal | Source | Response |
|---|---|---|
| Estimated, confirmed, held, unresolved, daily and monthly exposure | Tenant ledger / portal | Finance checks daily; investigate unknowns and outstanding holds |
| 80% exposure warning on admission | Prometheus FinOps event | Review model usage, quotas and budget |
| Budget denied | Prometheus event + HTTP 429 | Investigate; do not silently increase budget |
| Missing pricing, usage, exceeded reservation | Prometheus FinOps event | Investigate provider usage and rate card |
| Estimated USD over time, by operation | Grafana AI FinOps dashboard | Detect spikes; not invoice truth |
| Cloud forecast and actual | GCP/AWS native billing | Budget notifications to FinOps + on-call |
| Unit economics | Ledger and invoice allocations | Compute known AI cost per billed call, and fully loaded cost per business transaction only after allocating infra |

Grafana uses process counters, so scrape interruptions and restarts can undercount; use ledger for accounting. No tenant identifiers in Prometheus labels. Alert rules are included in observability/alerts.yml; route and test notification delivery using the deployment's alert manager or Cloud Monitoring. Managed GCP rules are not automatically created. Budget thresholds use exposure including unsettled requests; global cloud alerts are separate.

## Cloud billing workflow (operator setup required)
* GCP: enable detailed Cloud Billing export to BigQuery, GKE cost allocation, and billing budgets filtered to the dedicated platform project. Budget threshold notifications at 50%, 80%, 100% actual and 100% forecast. Include GKE/Cloud SQL, disks, Artifact Registry, network, Cloud Logging/Monitoring and managed model usage. Assign billing roles separately from app roles.
* AWS: enable Cost and Usage Report / Data Exports, activate allocation tags and use AWS Budgets notifications. Track EKS/EC2, RDS, load balancers, storage, CloudWatch, networking and Bedrock. Isolate environment/account and use authoritative net cost. Budget notifications are not guaranteed spending caps.
* Include external AI providers and LangSmith invoices separately. Choose an explicit shared cost allocation basis approved by finance (CPU/memory requested for Kubernetes, storage usage, request shares, etc.); leave unowned lines visible, not assigned by inference.
* Normalize invoice/export lines to CSV with header:
```csv
provider,line_id,month,service,category,currency,net_cost_usd,tenant,app
gcp,example-001,2026-12,GKE,infrastructure,USD,10.25,,
gcp,example-002,2026-12,GKE,infrastructure,USD,-0.25,,
external,example-003,2026-12,LLM,model,USD,4.10,tenant-a,app-a
```
Run `python scripts/cloud_cost_report.py normalized.csv --month 2026-12`. Reports use Decimal, reject repeated provider/line IDs and non-USD, retain credits and show unallocated cost. This is the offline normalization interface. The scheduled BigQuery/GCS report job is described in [enterprise-resilience.md](enterprise-resilience.md); live credentials, exports and invoice delivery still require setup. Never combine overlapping export and invoice lines, and never import estimates as invoices.

## Requirements coverage and release gates

| Use case | Implementation | Remaining production gate |
|---|---|---|
| Tenant onboarding, identity, authorization, tenant boundaries | API, RBAC, PostgreSQL RLS, explicit app grants | Enterprise identity lifecycle, external pen test, document ACL |
| Document upload/search and grounded Q&A | Retrieval, indexed PostgreSQL and LangChain prompt | Representative corpus recall/quality, async object storage/queue |
| Agentic proposal and approval | LangGraph, policy checks, audit and approval | Real ERP integration and live recovery exercise |
| Multiple model providers and guardrails | Model policy, shared database limiter, bounded concurrency, external egress opt-in | Real provider contract tests and distributed circuit breaker |
| AI evaluation and observability | Smoke evaluations, LangSmith opt-in metadata, Prometheus/Grafana | Live LangSmith, quality regression dataset, alert delivery |
| AI cost monitoring | Durable budget/charge ledger, reconciliation, portal and metrics | Live provider rates, invoice match automation, token estimator calibration |
| Infra/observability costs | Scheduled BigQuery/GCS report, invoice normalization | Enable live exports and approved invoice feed; verify allocation and notification |
| Enterprise deployment/reliability | Helm, AWS/GCP reference infrastructure, pool, HPA and PDB | Cloud plan/apply, private ingress/WAF/TLS, multi-zone/DR exercises, sustained traffic test |

This review maps documented repository use cases; original customer-specific acceptance criteria, cloud billing access and production traffic are not available. Do not claim production readiness, hard absolute cloud caps, exact invoice reconciliation or verified high-volume capacity. Pricing tiers, cache discounts, non-token model charges, trace fees and shared costs require actual billing inputs. Cost events and rollups require retention/archival and lock throughput validation at scale. See enterprise-scale-review.md for design gates.
