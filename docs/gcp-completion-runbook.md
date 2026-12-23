# GCP project completion runbook

This is an enterprise reference deployment with repeatable operator automation. It preserves the existing private lab, eight tenants, OpenRouter route, budgets and agent versions. The actual production acceptance gates in `docs/production-readiness.md` remain independent; do not claim load capacity, SSO, DR, financial invoice reconciliation or alert delivery until demonstrated.

## Release sequence (existing deployed environment)

For an existing lab provisioned before the risk-workspace change, first follow [risk workspace cutover](risk-workspace-cutover.md) to add the new reference tenant without destroying data.

Start with the existing Terraform state and correct Git branch, project and kubectl context. Do not destroy or recreate the infrastructure. Keep secrets out of Git; restrict local credential directory ACLs on Windows.

1. Build the current immutable image:

   ```bash
   bash scripts/build_gcp_image.sh --apply
   export DIGEST="$(cat "$HOME/.lsk-ai/release-digest")"
   ```

2. Prepare all eight existing tenants for dedicated Pub/Sub workers (or use repeated `--department risk` etc. to phase rollout). This writes only tenant IDs to a variables file outside Git, not credentials. Existing file mappings are preserved. If worker Terraform variables were previously supplied through other files, merge them into this file first; review the plan for removals.

   ```bash
   python -m scripts.prepare_gcp_features --write
   terraform -chdir=infra/gcp init
   terraform -chdir=infra/gcp plan -var-file="$HOME/.lsk-ai/gcp-features.tfvars.json" -out=gcp-features.tfplan
   ```

   Review plan and quota/cost impact. Eight workers request at least 2 vCPU and 2 GiB in aggregate, plus SQL proxies and API resources; node pool autoscaling may create additional nodes. Do not accept unexpected replacement or destruction. Then:

   ```bash
   terraform -chdir=infra/gcp apply gcp-features.tfplan
   ```

3. For LangSmith create a dedicated key at https://smith.langchain.com/ and store it as `lsk-ai-langsmith` in Secret Manager in the Terraform project using the same secure stdin procedure as OpenRouter. Create secret metadata once; add a version via stdin. No key is required to deploy workers alone. LangSmith is external data processing; the runtime exports metadata only, and tenant approval is separate.

4. Deploy the selected features and new schema. Keep localhost port-forward open until worker identity creation finishes. The script checks context, reads current Helm values, validates Terraform tenant mapping, creates distinct scoped worker identities and Kubernetes Secrets without printing tokens, preserves all existing model routes and settings, and calls the existing migration/deploy script. If a worker identity was created but secret creation failed, inspect/revoke that identity before retrying. Never use a bootstrap token as a worker token.

   ```bash
   python -m scripts.activate_gcp_features --workers --langsmith
   python -m scripts.activate_gcp_features --workers --langsmith --digest "$DIGEST" --apply
   ```

   Omit `--langsmith` if key is not available. The script does not switch all ingestion into worker-only mode by default; use `--worker-only` after worker readiness and queue recovery are verified for every onboarded tenant. New tenants require worker provisioning before making worker-only mode the standard.

5. Reconnect private forwarding if interrupted, then explicitly approve LangSmith metadata for Enterprise Risk, preserving existing model permissions. This requires the new bootstrap-only GET policy endpoint and prior external processing approval. Concurrent policy edits must be serialized by the operator.

   ```bash
   kubectl -n lsk-platform port-forward svc/lsk-platform 8000:8000
   # In a separate shell:
   BOOTSTRAP_TOKEN="$(gcloud secrets versions access latest --secret=lsk-ai-bootstrap)" python -m scripts.enable_langsmith --department risk --apply
   python -m scripts.verify_gcp_release --workers
   ```

   Trigger a synthetic query; confirm counts/timing/boolean metadata in the chosen LangSmith project and absence of prompt, response and tenant text. LangSmith delivery remains best-effort and is not an accounting source.

## Automated generation-level reconciliation

New inference events store provider generation ID and a sanitized error class. Old events lacking an ID remain unresolved; no retroactive guessed association. The operator script queries the OpenRouter generation endpoint, checks ID and model, converts confirmed charge to integer microUSD and calls the existing authorized idempotent reconciliation endpoint. This is a read-only preview unless `--apply` is supplied; only the dedicated OpenRouter alias is supported. Failed lookup, ambiguous/missing generation IDs and reserved events are skipped. Use a scheduled approved operator automation if required; do not grant a Kubernetes workload the platform bootstrap credential.

```bash
OPENROUTER_API_KEY="$(gcloud secrets versions access latest --secret=lsk-ai-openrouter)" python -m scripts.reconcile_openrouter --department risk
OPENROUTER_API_KEY="$(gcloud secrets versions access latest --secret=lsk-ai-openrouter)" BOOTSTRAP_TOKEN="$(gcloud secrets versions access latest --secret=lsk-ai-bootstrap)" python -m scripts.reconcile_openrouter --department risk --apply
```

Generation records are provider usage evidence, not the monthly invoice. Per-call rounding may differ from invoice aggregation; finance reconciles that variance. No old cost hold is released merely because a request failed or no lookup record exists.

## BigQuery invoice reporting

A billing administrator must enable standard or detailed export and provide the real export table, approved invoice bucket and distinct report bucket. Configure retention, access and object versioning; do not invent IDs or provision billing exports without billing authority. Copy `config/departments/billing.example.json` outside Git and replace placeholders. Then run:

```bash
python -m scripts.prepare_gcp_features --billing-config "$HOME/.lsk-ai/billing.json" --write
terraform -chdir=infra/gcp plan -var-file="$HOME/.lsk-ai/gcp-features.tfvars.json" -out=gcp-billing.tfplan
# Review, then:
terraform -chdir=infra/gcp apply gcp-billing.tfplan
python -m scripts.activate_gcp_features --billing --digest "$DIGEST" --apply
python -m scripts.verify_gcp_release --workers --billing
```

Terraform grants only query project jobUser, export dataset dataViewer and bucket-level reader/writer access to a separate Workload Identity service account. Existing bucket and export creation remains an explicit operator prerequisite. Use the approved external invoice CSV feed from docs/finops.md; verify report CronJob, bytes billed, source freshness, and no double counting. Verify notification routing for Managed Prometheus Rules; alert definitions alone do not deliver pages.

## Enterprise SSO and private HTTPS

The chart now includes an opt-in OIDC + TLS ingress profile, disabled by default. It requires an existing approved private ingress controller, actual ingress class, DNS, TLS Secret, issuer/audience/HTTPS JWKS, OAuth public client and browser callback/token endpoints. Bind authorized subjects using the bootstrap-only OIDC binding API; test account disablement and cross-tenant denial. Copy `deploy/gcp/enterprise-access.values.example.yaml`, replace placeholders, merge into current Helm overrides (do not replace provider/worker/billing settings) and review; the chart refuses ingress if lab-password authentication is enabled. The generic Ingress depends on the chosen controller's private-network and HTTPS redirect policy, DNS, certificate renewal, WAF and authorization. Do not expose lab passwords or bootstrap endpoints to public internet; use ingress restrictions approved by security. No real identity provider or network controller is installed by this generic profile.

## Load, disaster recovery, security, rollout

Use a separate disposable environment with synthetic data and approved quotas. The load harness now allows up to an hour with explicit sustained confirmation. Example:

```bash
python scripts/load_smoke.py --url http://127.0.0.1:8765 --secondary-url http://127.0.0.1:8766 --tenants 100 --requests 1000000 --duration 1800 --concurrency 64 --confirm-sustained
```

The request cap can end a test early; check measured duration, error rates, p95/p99, saturation and noisy-tenant behavior against approved targets. Benchmark real-provider traffic separately under an approved budget. The DR restore script checks provider correlation along with agent, ledger and checkpoint state; run existing disposable local logical restore and separate Cloud SQL PITR clone/failover procedures in docs/enterprise-resilience.md. Inventory check does not prove recovery. Do not run failover on the current working environment casually. Capture actual RTO/RPO evidence and rehearse Helm/image rollback after additive migrations. Complete dependency/container checks and independent security review. Fill production release evidence only after corresponding checks pass; no automated script fabricates acceptance.

## Definition of done

- Repository: code, templates, infrastructure and operational commands are versioned.
- Private lab: successful rollout, healthy inventory, real LLM inference, evaluation, independent release approval, queues and metadata trace tested.
- Production: signed evidence for every gate in docs/production-readiness.md, including billing, real SSO, load, DR, security, alert delivery and rollback. Deployment script success alone is insufficient.
