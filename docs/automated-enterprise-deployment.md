# Enterprise deployment automation

The operator entry point is `python -m scripts.deploy_enterprise`. It composes
the existing deployment and acceptance modules; it does not replace their
authorization checks. The current lab uses the exact signed, deployed source SHA,
not the latest operator branch commit. No new image is required to run this
operator-only update.

## Current deployed lab (no rollout or paid inference by default)

Run from the repository with the authenticated gcloud, gh, kubectl, Terraform
state and Helm CLI already configured. Keep the existing private SSO tunnel and
Windows hosts entries if selecting SSO verification.

```bash
export RELEASE_SHA=5fb62a8d5b446d393941017420d5e4a824cbe340
python -m scripts.deploy_enterprise plan --release-sha "$RELEASE_SHA"
python -m scripts.deploy_enterprise run --release-sha "$RELEASE_SHA"
python -m scripts.deploy_enterprise status --release-sha "$RELEASE_SHA"
```

Run checks exact commit CI, candidate attestation and all nine deployment pins
before collecting live readiness, monitoring and provenance, then discovers
billing export. It starts and closes its own loopback API port-forward. Missing
billing export is a recorded blocker and a nonzero exit, not an acceptance pass.
The run does not automatically rerun browser tests, run paid inference, approve
agents, mutate infrastructure, or rebuild an image.

## Optional operations

Add the following flags to the run command to choose operations. Mutating or
billable operations need the additional `--apply` flag. Do not automatically
enable all flags: they represent different independent change and cost approvals.

| Flag | Effect |
|---|---|
| `--deploy-digest sha256:...` | Deploy reviewed signed candidate using existing migration/Helm path; exact clean candidate checkout required. If already pinned, verify and skip migration. |
| `--prepare-identity` | Prepare private endpoint DNS/TLS and Keycloak using already approved certificates, ingress, database and image prerequisites. |
| `--sso-cutover` | Stage OIDC, create/bind synthetic roles, preflight, cut over and browser-test with existing rollback guard; if already enabled, only verify. |
| `--verify-sso` | Verify existing live SSO without performing cutover. |
| `--prepare-agents` | Queue missing synthetic policies for onboarded departments, wait up to 10 minutes, evaluate, submit releases; no production approval. Existing agents' knowledge changes remain separately reviewed. |
| `--verify-agents` | Run production smoke tests and tenant isolation (may consume paid inference and quota). |
| `--local-governance` | Clean-checkout synthetic rollback, knowledge revision and authorization regression tests; no live DB or paid provider env inherited. Records actual tested SHA, not necessarily deployed SHA. |
| `--capacity` | Approved, separately provisioned GKE sandbox with identical image digest; sustained synthetic load. |
| `--dr` | Approved separate regional Cloud SQL sandbox; preview/execute backup restore, failover, and PITR clone. This is control-plane evidence, not recovered-data/RTO/RPO proof. |
| `--billing-run` | Run preconfigured billing CronJob and compare actual approved scoped invoice totals. |

For existing SSO, run:
```bash
python -m scripts.deploy_enterprise run --release-sha "$RELEASE_SHA" --verify-sso --local-governance
```
This refreshes evidence. Existing reviewer records that hash a refreshed file may
need independent re-review. The local tests do not replace live rollback,
account-disablement, migration compatibility, container scanning or penetration review.

## Sandbox and FinOps configuration

Copy `config/deployment/enterprise-automation.example.json` to
`~/.lsk-ai/enterprise-automation.json`. Replace every placeholder with real
approved resource names and the actual PITR recovery point. The example latency
and throughput values are illustrative, not accepted SLOs. Remove sections not
used. No secrets, invoices or state files belong in Git.

Provision a separate approved sandbox using the constraints in
[enterprise-final-delivery.md](enterprise-final-delivery.md). Capacity runner
requires its named kube context already installed, labeled cluster/namespace,
private Cloud SQL, synthetic data and an exact matching platform digest.
DR requires labeled private regional PostgreSQL source/target,
synthetic pre/post recovery markers, and a new PITR target. It leaves resources
for data-level validation and reviewed cleanup. It never drills the live project.

```bash
python -m scripts.deploy_enterprise run --release-sha "$RELEASE_SHA" \
  --config "$HOME/.lsk-ai/enterprise-automation.json" --capacity --dr --apply
```

Billing-account administrator must enable detailed export; a real table must
exist and a reviewed billing Terraform/Helm configuration must be deployed.
Use the existing billing configuration flow in
[enterprise-final-delivery.md](enterprise-final-delivery.md). A blank dataset,
zero-filled invoice, or a fabricated table is not evidence. Once configured,
pass `--billing-run --apply` and the private finance file; the comparison is
arithmetic evidence only, not finance approval.

## Deployment lifecycle and recovery

A fresh installation still needs a reviewed Terraform plan/apply, Secret Manager
versions, signed publisher setup, candidate build, tenant onboarding, worker
activation, certificates/DNS, and approved identity/billing prerequisites. Those
are implemented in the existing deployment modules and are not silently provisioned
by this coordinator; see [gcp-completion-runbook.md](gcp-completion-runbook.md),
[gcp-llm-setup.md](gcp-llm-setup.md),
[rtellus-private-sso.md](rtellus-private-sso.md), and
[enterprise-final-delivery.md](enterprise-final-delivery.md).
Promote a new candidate only from the exact reviewed commit. Do not force a fresh
Terraform apply or migrate the currently healthy live platform just to close a gate.

Department production requests must be reviewed through the existing
`automate_department_delivery review-plan` and `approve` commands, on the
same trusted loopback URL within the plan's expiry. No unattended administrator
approval is included.

Journal: `~/.lsk-ai/deployment-runs/<project>/<release-sha>/journal.json`.
Successful one-shot deployment, capacity, DR and billing steps with identical
configuration are not repeated; the journal is operator evidence, not fresh
verification. An interrupted/failed one-shot step or changed configuration
requires inspection of actual cloud resources and receipts before archiving the
journal and initiating a new approved attempt. The lock at
`~/.lsk-ai/enterprise-deployment.lock` prevents parallel coordinator instances
on that workstation. Remove a stale lock only after confirming the old process
and any asynchronous cloud operations are no longer active. It is not a
distributed lock; other operators must coordinate via change management.

A generated `review-checklist.json` lists the exact independent review artifacts
for all six open gates. Record actual reviewer decisions with
`scripts.record_enterprise_review`. No gate is marked accepted merely because
an automation command exited successfully. Formal security, account disablement,
governance, recovered-data validation, capacity telemetry and invoice evidence
remain human/external dependencies. Never set production_certified to true.

The existing CI discovery job runs the new orchestration tests automatically.
Use `python -m unittest discover -s tests -p test_deploy_enterprise.py -v`
for the targeted suite.

### Retry governance independently (Windows or Linux)

```bash
python -m scripts.deploy_enterprise governance --release-sha "$RELEASE_SHA"
```

This phase retries only local regression tests and updates the existing journal and review checklist. It does not contact GKE, Artifact Registry, BigQuery or paid models. The subprocess retains Windows APPDATA/LOCALAPPDATA and Python user-base settings so dependencies installed into the active Python user's site are visible, while excluding database URLs, provider secrets and PYTHONPATH. A project virtual environment remains recommended.
