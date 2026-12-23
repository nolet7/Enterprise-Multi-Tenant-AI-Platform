# Finish the private enterprise deployment

This runbook is designed for the existing GKE lab with Terraform state and previously provisioned Risk Intelligence tenant. It chains the existing automation rather than replacing it. No live cloud operation was performed by authoring these scripts. All actual external checks require an authorized operator.

## 1. Risk application release

If the synthetic Risk agent was seeded and v1 passed evaluation, preview the promotion sequence, then execute it:

```bash
python -m scripts.advance_risk_release --version 1
python -m scripts.advance_risk_release --version 1 --apply
```

The script requires a current passed evaluation, advances development and staging with real synthetic runtime checks, and submits production. It refuses implicit downgrades, stale or conflicting approvals. An independent risk administrator must explicitly review the production request in Agent Studio. Verify the approved deployment with a viewer credential:

```bash
python -m scripts.advance_risk_release --phase verify --version 1 --apply
```

Use the intended actual immutable version if different. This workflow may make paid model calls. No real risk decisions or ticket actions are executed.

## 2. Consolidated infrastructure and image release

If LangSmith is desired, create the Secret Manager secret `lsk-ai-langsmith` once and add a valid key without echoing it. Do not share it in chat or add it to Git. If key is not ready, omit `--langsmith` at plan time.

Keep the port-forward running. From the repository root, with authenticated GCP CLI/terraform/kubectl/Helm/Docker:

```bash
python -m scripts.complete_gcp_release plan --project ai-platform-lab-509800 --langsmith
```

The plan prepares all eight active worker mappings, preserves existing reviewed worker/billing configuration, prints the Terraform plan and saves it and its digest in the private `~/.lsk-ai` directory. It detects replacement/delete actions and refuses to apply them. Review resource additions, autoscaling capacity, quotas, credentials, IAM and expected charges. The saved plan may contain sensitive state, so protect its filesystem ACL and do not commit it.

```bash
python -m scripts.complete_gcp_release apply --project ai-platform-lab-509800 --confirm-plan
```

This checks the exact reviewed plan hash, Git commit, context, readiness and optional key, builds/pushes the immutable release image, applies the reviewed Terraform plan and rolls out the selected features using prior Helm overrides. If a stage fails after Terraform apply, do not blindly replay the consumed plan; inspect progress, generate another reviewed plan or resume the appropriate documented feature deployment. Keep the port-forward available during provisioning and reconnect after pod replacement.

```bash
python -m scripts.complete_gcp_release verify --project ai-platform-lab-509800
```

After deployment, enable metadata tracing explicitly for the already approved risk tenant:

```bash
BOOTSTRAP_TOKEN="$(gcloud secrets versions access latest --secret=lsk-ai-bootstrap --project=ai-platform-lab-509800)" python -m scripts.enable_langsmith --department risk --apply
```

Run an authorized synthetic query, then verify that the actual LangSmith project receives only timing, token counts, source counts and status. No claim of delivery is made by this command.

## 3. Reconcile new provider records

After the new image is deployed, generate synthetic model calls and preview the reconciliation:

```bash
OPENROUTER_API_KEY="$(gcloud secrets versions access latest --secret=lsk-ai-openrouter --project=ai-platform-lab-509800)" python -m scripts.reconcile_openrouter --department risk
```

If the provider matches are correct, explicitly apply:

```bash
OPENROUTER_API_KEY="$(gcloud secrets versions access latest --secret=lsk-ai-openrouter --project=ai-platform-lab-509800)" BOOTSTRAP_TOKEN="$(gcloud secrets versions access latest --secret=lsk-ai-bootstrap --project=ai-platform-lab-509800)" python -m scripts.reconcile_openrouter --department risk --apply
```

Historical unresolved events without generation IDs are left untouched. Provider generation records are not equivalent to complete monthly invoices.

## 4. BigQuery reporting

A billing administrator must supply the existing export table, query project, approved invoice bucket, separate report bucket and maximum bytes billed. Copy config/departments/billing.example.json outside Git and replace the placeholders. Then execute the same reviewed plan workflow with `--billing-config "$HOME/.lsk-ai/billing.json"` (and `--langsmith` if desired). Verify with `--billing`. This creates the least-privilege report identity, namespace CronJob and configuration; actual cloud billing export must already be enabled. Once approved, optionally trigger a one-off query job (billable):

```bash
kubectl -n lsk-platform create job --from=cronjob/lsk-platform-finops-report lsk-finops-validation
kubectl -n lsk-platform wait --for=condition=complete job/lsk-finops-validation --timeout=650s
kubectl -n lsk-platform logs job/lsk-finops-validation
```

Use a unique validation job name for subsequent runs. Confirm source freshness, actual GCS report output and the finance-approved invoice feed. Do not fabricate provider invoices or include token estimates as additional invoice costs.

## 5. Enterprise SSO and private HTTPS

Use a trusted private ingress controller and pre-created TLS secret, DNS, real OAuth/OIDC IdP public client, correct issuer/JWKS/audience and tested account bindings. Copy config/identity/private-oidc.example.json outside Git, supply real values, and preview:

```bash
python -m scripts.enable_enterprise_access --project ai-platform-lab-509800 --config "$HOME/.lsk-ai/private-oidc.json"
```

After security and access owners confirm the ingress is private, OIDC is tested, TLS and recovery access are approved, explicitly cut over:

```bash
python -m scripts.enable_enterprise_access --project ai-platform-lab-509800 --config "$HOME/.lsk-ai/private-oidc.json" --confirm-private-sso --apply
```

This preserves the existing Helm values, model routes, budgets and workers; disables lab password login and enables the approved HTTPS profile. It checks the ingress class and TLS Secret exist but cannot prove internal reachability or IdP interoperability. Test actual browser sign-in and tenant boundaries afterward. Do not enable public ingress or lock out operators using an untested IdP.

## 6. Sustained performance and disaster recovery

Use a separate explicitly authorized disposable staging environment; do not run synthetic load provisioning, restore, or failover against the live working tenant data. Use docs/enterprise-resilience.md for the isolated logical restore and managed Cloud SQL clone/failover evidence procedure. Use the existing load harness for 30–60 minute approved scenarios, e.g.:

```bash
python scripts/load_smoke.py --url http://127.0.0.1:8765 --secondary-url http://127.0.0.1:8766 --tenants 100 --requests 1000000 --duration 1800 --concurrency 64 --confirm-sustained
```

The request cap may end the test early; verify actual duration and capacity. Run a distinct noisy-neighbor scenario with calibrated tenant request limit and collect p95, p99, error/denial rates, saturation, DB connections, queue lag and provider throttling. Verify restoration/failover and collect measured RTO/RPO, not estimated backup schedules. Review alert delivery and rollback. Final acceptance is an independently reviewed evidence checklist; never auto-mark tests as passed without actual evidence.

```bash
python scripts/check_release_evidence.py /path/to/reviewed-production-evidence.json --release-sha "$(git rev-parse HEAD)"
```

See docs/production-readiness.md. A private lab agent production release is not equivalent to a full enterprise production acceptance.
