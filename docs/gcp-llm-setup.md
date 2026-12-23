# GCP private lab: OpenRouter setup

This configuration-only workflow assumes Terraform and the existing Helm release are healthy, with a digest-pinned application image. No Terraform apply or database migration is needed for model setup. Use an operator identity authorized to access the dedicated provider Secret Manager secret and update the private GKE release.

1. Create a dedicated API key with a provider-side spending limit and store it in Google Secret Manager as `lsk-ai-openrouter` in the Terraform project. Do not commit credentials. The script reads the latest version; use a dedicated key and rotate it as needed.
2. Review `config/models/openrouter.json` and verify the example dated rate card against current provider pricing before enabling paid inference.
3. Select the correct GKE context and run:

   ```bash
   bash scripts/setup_llm_gcp.sh
   bash scripts/setup_llm_gcp.sh --apply
   ```

   The first command only describes the plan. Apply reads the current Helm overrides, preserves the existing image digest and lab/worker settings, merges the route and rate card, syncs the key and route ConfigMap, performs a Helm upgrade and restarts pods to refresh environment variables. It does not change tenant permissions. The separate Secret/ConfigMap writes are not part of Helm rollback; review/recover them if an upgrade fails. Run with exclusive operator access, not concurrently with other releases. Any changed pods can interrupt a local port-forward.
4. Reconnect the private port-forward and verify readiness. Existing department credential records from onboarding must be outside the source tree, with restricted filesystem permissions.
5. Preview budgets and optionally approve the Enterprise Risk tenant's external model policy:

   ```bash
   python scripts/configure_department_budgets.py --department risk --approve-openrouter
   BOOTSTRAP_TOKEN="$(gcloud secrets versions access latest --secret=lsk-ai-bootstrap)" python scripts/configure_department_budgets.py --department risk --approve-openrouter --apply
   ```

   Ensure the current gcloud project is the intended Terraform project. The explicit approval flag **replaces** the tenant's external model allowlist; do not use it on tenants with existing embedding, tracing or other model permissions unless reviewed. The budget commands set absolute limits and may be safely repeated in the same lab; they do not reset accrued usage. Multiple writes are not atomic; inspect partial failures and retry deliberately. Without the approval flag the script leaves existing policy untouched. With no department selection, it previews budgets for all eight departments, and requires explicit apply to change them.
6. Use only synthetic documents until external data processing is authorized. Create a new agent version with the approved model, run grounded/no-evidence evaluation, and promote through the existing release approval gates. Verify the actual provider usage and cost events, not just a successful rollout. Configured rates are estimates, not provider invoices.

The model setup is secret-free in Git. The live secret remains in Secret Manager and is synchronized into a restricted Kubernetes Secret; this lab workflow is not a substitute for automated rotation, external secret controllers and enterprise identity controls.
