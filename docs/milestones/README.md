# Final enterprise delivery: single resumable entry point

The current live release is `5fb62a8d5b446d393941017420d5e4a824cbe340` on
`ai-platform-lab-509800`. The isolated sandbox is `lsk-drill-lateef-509800`.
The repository contains every technical path below. A file, test, or report
does not constitute production certification. Do not create another live
cluster, rebuild the current signed image, or remove the private SSO.

## Start here (Git Bash / repository root)

```bash
git pull --ff-only origin feature/gcp-deployment
python -m pip install -r requirements-milestones.txt
python -m scripts.complete_milestones plan
```

Existing tools: gcloud, Terraform, Helm, kubectl, gh, crane, Docker, Python and
Playwright. Install Trivy from the approved upstream release if not present
(https://github.com/aquasecurity/trivy/releases); Bandit, pip-audit
and PyYAML are in the operator requirements file. Install Checkov separately with
\`pipx install checkov\` to avoid changing the platform dependencies. This file is not used by the
runtime image. For private SSO, retain the trusted Windows hosts mapping and
the localhost-only ingress port-forward described in docs/rtellus-private-sso.md.

Run the entire workflow once. It prompts for the approved workstation CIDR
only if private tfvars do not already exist and then the exact Terraform plan
hash. Approve sandbox GKE/SQL costs, the restore target overwrite, PITR clone,
and the creation of synthetic test tenants. The account-disablement flag
authorizes creation, disablement and deletion of a new unbound synthetic
Keycloak user only.

```bash
python -m scripts.complete_milestones run --apply --confirm-sandbox-costs --confirm-sso-disablement
```

This command runs independent milestones even if billing or a scanner is
blocked; it returns nonzero if any selected task is incomplete. It does not
automatically enable the live billing reporter, run a billable report, run an
extra noisy-load test, deploy an alternate image, or destroy the sandbox.
The current signed application is not rebuilt. Costs continue until cleanup.

```bash
python -m scripts.complete_milestones status
```

All artifacts are under ~/.lsk-ai, not committed. The new journal is
~/.lsk-ai/milestones/deployment-runs/<live-project>/<release-sha>/journal.json.
Successful non-idempotent tasks are reused, not blindly repeated; failures
are retained. Read-only checks may refresh. After investigating a failed
task, explicitly retry it, optionally selecting only that task:

```bash
python -m scripts.complete_milestones run --only provision --retry-task provision --apply --confirm-sandbox-costs
```

Use the actual failed task name; do not remove the lock or journal while a
process is active. An interrupted recovery may have left a PITR clone or
partially restored target; inspect before retry. Review telemetry after
Monitoring's ingestion delay; no load test rerun is needed for telemetry.

## Opt-in operations

* Additional sustained noisy-tenant load: another 30 minutes, to test that
  throttling is confined to the noisy tenant. Throughput of the ordinary run
  is evaluated independently.
  `python -m scripts.complete_milestones run --only noisy_capacity --apply --confirm-sandbox-costs --confirm-noisy-load`
* Billing: an administrator must enable detailed Cloud Billing usage export
  into the existing billing_export dataset. Use the real invoice totals
  template in config/deployment/invoice-totals.example.json and keep the
  filled copy in ~/.lsk-ai/invoice-totals.json. Supply every provider actually
  present and current UTC reporting month. The report is compared only to
  actual scoped net amounts. This is not automatic final invoice acceptance.
  `python -m scripts.complete_milestones run --only billing --apply --enable-billing-reporter --confirm-billing-query`
  When absent, the reporter plan only allows FinOps resources and checks the
  full Helm render against the live release before enabling its CronJob.
  Any unrelated drift blocks the change. No new build or migrations.
* Image rollback: provide a distinct signed candidate reviewed as compatible
  with the CURRENT database schema (no migration). The command copies the
  alternate digest to the disposable registry, replaces only the sandbox API
  container, checks readiness, and restores the baseline even on failure.
  `python -m scripts.complete_milestones run --only image_rollback --apply --confirm-sandbox-costs --alternate-release-sha ACTUAL_REVIEWED_SHA`
  Never substitute an unsigned or unreviewed image.
* Existing account tokens: the live disablement exercise tests fresh login
  on a synthetic unbound account, not revocation of existing JWTs. Review
  real account removal, application subject/grant removal and token lifetime
  independently, using approved test identities only.

## Milestones and evidence

| Gate | Automated evidence | Independent review |
|---|---|---|
| SSO | existing 24 role/56 denial browser check and fresh login disablement | token lifecycle, disablement, TLS, access review |
| Billing | actual table discovery, FinOps-only plan, validated report and variance | invoice completeness, reconciled amounts |
| Capacity | signed 30-minute baseline, Cloud Monitoring interval, optional noisy test | SLO targets, isolated limits, telemetry/saturation |
| Managed DR | backup, restore, failover, before/after PITR markers | application recovery and actual RTO/RPO versus objectives |
| Security | exact release dependency/static/IaC/container scans | threat model, findings disposition, authorized penetration assessment |
| Rollback | synthetic v1/v2/v1 release, stale knowledge denial, alternate signed image rollback | migration compatibility and independent approval |

Use the accompanying threat model and review worksheet for the actual
assessment. For each gate, populate the existing review checklist and use
scripts.record_enterprise_review with actual private check artifacts and a
different reviewer/operator. Never use a template or this runbook as evidence
of a completed check. Scanner results and automated approvals for synthetic
test agents are not independent signoff.

## Clean up after review

Do not run cleanup before recovery/telemetry evidence has been collected
and reviewed. The command asks for exact clone deletion and exact destroy plan
hash. Failed/unknown clone identities are intentionally blocked for manual review.

```bash
python -m scripts.complete_milestones cleanup --apply --confirm-sandbox-costs
kubectl config use-context gke_ai-platform-lab-509800_us-central1_lsk-ai
gcloud auth application-default set-quota-project ai-platform-lab-509800
```

Inspect sandbox billing and residual resources. Terraform intentionally leaves
enabled APIs and the sandbox project itself. The local journal preserves
recorded observations; cleanup doesn't make previously collected evidence
fresh. Do not claim production acceptance until the independent gates are
actually reviewed.
