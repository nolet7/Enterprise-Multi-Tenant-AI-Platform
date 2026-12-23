# Independent operations milestones

Run these after the eight departmental agents have been deployed. Do not wait for
billing export to start the independent read-only checks. The scripts never
change budgets, tenant policies, identity configuration or infrastructure in
these checks. Evidence is written under ~/.lsk-ai (restrict NTFS ACLs on Windows).

## 1. Operations inventory, no agent inference

From the repository root with the existing GKE context and private port-forward:

```bash
python -m scripts.operations_acceptance inventory --project ai-platform-lab-509800
```

This uses department admin credentials to query application usage counters, not
paid queries. It reports remaining daily usage quota, actual recent successful
Cloud SQL backup inventory, and fresh remotely scraped API metrics from Google's
Prometheus query API. It checks PodMonitoring and Rules presence, but not actual
alert delivery or Grafana dashboard rendering. Any failed probe is retained in
the evidence file, and other probes still run. The 48-hour backup freshness
check is a lab example, not a recovery SLA. No restore or failover occurs.
Read permissions to Cloud Monitoring, Cloud SQL backups and Kubernetes resources
are needed. An empty metric response is not a pass. Check metrics scope,
collector health and workload metric labels if samples are missing.

```bash
python -m scripts.operations_acceptance monitor --project ai-platform-lab-509800
python -m scripts.operations_acceptance backups --project ai-platform-lab-509800
```

The report file names are operations-inventory.json, operations-monitor.json
and operations-backups.json.

## 2. Real correlated LangSmith trace

The API now returns a random per-query trace handle if an explicitly approved
metadata-only event was queued. This is not confirmation of successful delivery.
No prompt, answer, tenant identifier, document text or user identity is added
to the exported event. Existing tenant permissions remain unchanged.

A new image is required. If the BigQuery export table is not ready, the existing
reviewed rollout can include LangSmith without the optional billing configuration.
If billing is ready, use the approved billing configuration in the same plan
rather than performing two builds. Existing configuration is preserved.

```bash
python -m scripts.complete_gcp_release plan --project ai-platform-lab-509800 --langsmith
```

Inspect the saved Terraform plan; confirm no unapproved changes before applying:

```bash
python -m scripts.complete_gcp_release apply --project ai-platform-lab-509800 --confirm-plan
```

Reconnect the private port-forward after the rollout. Verify the deployment:
 
```bash
python -m scripts.complete_gcp_release verify --project ai-platform-lab-509800
python -m scripts.operations_acceptance provenance --project ai-platform-lab-509800 --release-sha "$(git rev-parse HEAD)"
```

Provenance compares the Artifact Registry commit tag's digest with all nine
deployment image specifications. It does not attest the build, verify signatures
or validate commit-specific CI. Use the actual deployed commit if different.

For a tenant already approved for metadata tracing, invoke exactly one positive
synthetic case using its viewer credential. The default requires a local-evidence production release and at least 10,000
remaining application usage units before dispatch. It uses the existing externally
approved policy (approved external embeddings, if any, may still incur cost).
For an already approved paid OpenRouter Gemini release, explicitly add
--allow-paid-inference to the trace command. The verifier checks current UTC
tenant daily/monthly monetary budgets, requires positive headroom, and submits
one invocation only. Server-side exact reservation, rate limits, and configured
app budgets remain in effect. The preflight does not guarantee an exact price;
provider charges may occur. No automatic inference retry or budget change occurs.

```bash
python -m scripts.operations_acceptance trace --project ai-platform-lab-509800 --department risk --apply
```

The runtime case must pass first. The verifier reads the exact returned random
trace UUID using the in-pod LangSmith key; raw trace contents and credentials are
not printed, and it checks only the fixed input/output schema. It retries read
visibility for a bounded interval, never resubmits the inference. The current
pinned LangSmith SDK supports the run retrieval method; check SDK migration
requirements before upgrading. If the tenant has no authorized metadata
permission, the probe fails without granting approvals. Use the existing
enable_langsmith workflow only after external processing is explicitly approved.
The result is written to operations-trace.json. This is an individual trace
observation, not a full SaaS privacy review.

## 3. Billing discovery without a misleading traceback

```bash
python -m scripts.operations_acceptance billing-discover --project ai-platform-lab-509800
```

Exit 2 means no unique detailed export table is available. It is an expected
pending prerequisite while the billing-account administrator enables the export
or Google populates the dataset. If there is an existing export at a different
destination, specify --dataset project.dataset. No tables are created, guessed
or queried for cost; the actual billing-run still verifies exported rows.
Use the existing [billing rollout](final-enterprise-acceptance.md) once ready.

## 4. Identity preflight before any cutover

The repository supports private HTTPS ingress and OIDC with authorization code
and PKCE. A real IdP, public client ID, account bindings, trusted private
hostname, TLS secret and ingress class must be supplied by the access owner.
Do not disable the current lab sign-in or expose public ingress just to complete
a checklist. Copy the example and edit locally with real values:

```bash
cp config/identity/private-oidc.example.json "$HOME/.lsk-ai/private-oidc.json"
```

After replacing placeholders:

```bash
python -m scripts.enable_enterprise_access --project ai-platform-lab-509800 --config "$HOME/.lsk-ai/private-oidc.json" --preflight
```

The preflight validates exact issuer/endpoint discovery, authorization code,
advertised S256 PKCE and a public JWKS over HTTPS without credentials or redirects.
It does not validate the registered client, private network reachability, browser
sign-in, account bindings or revocation. After a separate approved staging
login and rollback test, use the existing reviewed SSO cutover runbook.

## 5. Remaining explicitly scoped drills

* Route the managed Prometheus rules to an approved alert receiver and test
  actual receipt and acknowledgement. Validate Grafana dashboards using the
  chosen telemetry source. The inventory does not provision a receiver or
  assert that rules are delivering notifications.
* Use an isolated disposable staging namespace **and database** for the existing
  load harness. Use separate loopback port-forwards and synthetic tenant
  credentials. A request cap or early test stop cannot pass the minimum-duration
  gate. See the [performance runbook](enterprise-resilience.md). Never supply
  the working production lab port-forward or database.
* Use the existing logical restore drill on a disposable local PostgreSQL
  database first; then an approved separate Cloud SQL clone/restore instance.
  The source lab remains untouched. Record end-to-end recovery time, acknowledged
  canary sequence loss and rollback result, not estimated settings.
* Reconcile provider generation records and finance-authorized monthly invoices;
  actual ERP/ticket delivery and idempotency require an approved downstream
  service. The existing synthetic ticket action is not proof of real integration.
* Inspect the artifact's CI results and complete independent security and
  knowledge-governance review. Final release approval must remain independently
  signed off; use the evidence validator only with reviewed evidence.

The platform intentionally does not auto-failover the working database, generate
dummy billing data, provision an arbitrary IdP or auto-approve production gates.
