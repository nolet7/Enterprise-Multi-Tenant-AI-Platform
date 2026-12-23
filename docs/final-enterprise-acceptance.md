# Final enterprise lab acceptance

This is the operator entry point after all eight department releases are current.
It does not approve new production releases, change tenant policy, expose ingress,
or run disruptive tests against the working GCP lab.

## 1. Verify the deployed lab

Keep the existing private port-forward running in a separate terminal:

```bash
kubectl -n lsk-platform port-forward svc/lsk-platform 8000:8000
```

From the repository root on the workstation with its Terraform state:

```bash
python -m scripts.enterprise_lab_acceptance status --project ai-platform-lab-509800
python -m scripts.enterprise_lab_acceptance verify --project ai-platform-lab-509800 --apply
```

The status phase checks the exact Terraform project and GKE context, two or more
ready and updated API replicas, all eight independently deployed workers, regional
Cloud SQL, backup and PITR configuration, API readiness, billing CronJob presence
and metadata trace configuration. Verify additionally re-runs the deployed agent
runtime cases and the cross-department document-list isolation matrix using the
local scoped credentials. Paid model routes can incur charges. The evidence
snapshot is saved outside Git at ~/.lsk-ai/enterprise-lab-inventory.json.
The operator Git SHA is not the deployed image SHA; establish provenance separately.
Backup settings do not prove restore, and trace configuration does not prove delivery.

## 2. Enable actual billing data

A billing administrator must enable **Standard usage cost** or **Detailed usage
cost** export on the existing billing account, using an approved BigQuery dataset.
Do not replace a shared billing account's existing export destination. The export
contains all projects on that account: approve dataset access separately from
department access. The job filters by the Terraform platform project. For a
resource-level GKE breakdown, enable GKE cost allocation as a separate reviewed
infrastructure change. See the official [billing export setup](https://cloud.google.com/billing/docs/how-to/export-data-bigquery-setup).
Wait for the Google-created export table and real data. Do not create synthetic
billing rows or dummy invoices. Supply distinct existing, private invoice and
report buckets with finance-approved IAM and retention.

```bash
read -rp "Actual billing table (project.dataset.table): " BILLING_TABLE
read -rp "Approved invoice bucket (name only): " INVOICE_BUCKET
read -rp "Separate report bucket (name only): " REPORT_BUCKET
python -m scripts.enterprise_lab_acceptance billing-config --project ai-platform-lab-509800 --export-table "$BILLING_TABLE" --invoice-bucket "$INVOICE_BUCKET" --report-bucket "$REPORT_BUCKET" --apply
```

The configuration is validated and saved at ~/.lsk-ai/billing.json. Set
--query-project if the approved query project differs from the platform project.
The default query maximum is 10 GB per job; configure an approved --max-bytes.
If the file already exists, use --output to write a separate reviewed file,
then use that exact file below. This command does not create buckets, enable
billing export or grant IAM. Finance must arrange delivery of normalized,
non-overlapping provider invoice CSVs (see [FinOps](finops.md)).
 
```bash
python -m scripts.complete_gcp_release plan --project ai-platform-lab-509800 --langsmith --billing-config "$HOME/.lsk-ai/billing.json"
```

Review the actual Terraform plan, billing IAM, expected costs, and every proposed
change before applying. Omit --langsmith if it is not configured.
 
```bash
python -m scripts.complete_gcp_release apply --project ai-platform-lab-509800 --confirm-plan
```

Reconnect the private port-forward after rollout, then:

```bash
python -m scripts.complete_gcp_release verify --project ai-platform-lab-509800 --billing
python -m scripts.enterprise_lab_acceptance billing-run --project ai-platform-lab-509800 --apply
```

The billable validation job uses the deployed CronJob template, assigns a unique
run identifier, waits for completion, and verifies that the newly published
current-month GCS report belongs to that run and contains actual GCP export rows.
The operator needs existing read access to the report bucket. The service identity
writes reports and reads invoices only as configured. An empty export fails
rather than presenting a misleading $0 cloud bill. Missing invoice files are
not proof of zero spend. A concurrent scheduled job can overwrite the monthly
snapshot; in that case the verifier fails closed and the operator should retry.
The job and snapshot remain available for inspection. Billing report evidence
is saved in ~/.lsk-ai/billing-validation.json. Review invoice completeness, 
credits, provider generation reconciliation and approved cost allocation before
signoff. No estimate is added to an invoice. Run outside peak hours.

## 3. Enterprise gates that must be demonstrated independently

* **Identity:** Use the existing reviewed enterprise access workflow in
  [Finish deployment](finish-deployment.md). Configure real OIDC, trusted private
  TLS/DNS, account bindings and recovery access before disabling lab passwords.
* **Provider and observability:** Reconcile real provider generation IDs with
  scripts.reconcile_openrouter; review actual invoice feeds separately. Run
  an authorized synthetic agent question and confirm actual metadata traces
  in LangSmith, then test routed monitoring alerts and the downstream connector.
  A synthetic connectivity-only trace is not application tracing evidence.
* **Capacity:** Use isolated disposable staging with synthetic credentials and
  independent local port-forwards to two replicas. The load harness now supports
  explicit acceptance thresholds; a test that hits its request cap early fails
  the minimum-duration gate. Example ONLY, replace thresholds with reviewed SLOs:
 
```bash
python scripts/load_smoke.py --url http://127.0.0.1:8765 --secondary-url http://127.0.0.1:8766 --tenants 100 --requests 1000000 --duration 1800 --confirm-sustained --concurrency 64 --min-duration 1800 --min-rps 50 --max-p95-ms 500 --max-p99-ms 1000
```

  The harness creates synthetic tenants; never point it at the working database.
  Measure noisy-neighbor behavior separately, DB saturation, queue lag,
  representative corpus size and paid-provider throttling. These illustrative
  thresholds and local-evidence benchmark are not customer capacity commitments.
* **DR and rollback:** Follow [the isolated restore, failover and rollback
  drill](enterprise-resilience.md). Do not restore over the running instance
  or fail over the live lab without an approved maintenance window.
  Record measured RTO and RPO, not backup settings.
* **Acceptance:** Review CI for the immutable deployed artifact, security,
  knowledge governance and every remaining gate. Populate the evidence checklist
  using actual evidence references and independent reviewer signoffs; the
  checked-in example deliberately starts with all statuses pending.

```bash
python scripts/check_release_evidence.py /path/to/reviewed-production-evidence.json --release-sha "$(git rev-parse HEAD)"
```

Use the actual target release Git SHA if the operator checkout differs from the
deployed release. A successful shape check is not certification. Preserve evidence
outside the repository, with access restrictions; Windows users should apply
appropriate NTFS ACLs. Do not commit credentials, raw billing data or private
evidence.
