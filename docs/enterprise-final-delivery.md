# Enterprise project: consolidated closing workflow

Project: `ai-platform-lab-509800`. The deployment branch continues to use the eight
non-manufacturing departments. Existing production agent releases, user approvals,
quotas, alert setup, Grafana, and tracing are preserved. No routine rebuild is needed
just because operator scripts or docs changed.

## One command for the current lab

From the repository. By default the script starts and closes its own private API port-forward; `--url` optionally uses a trusted existing one.

```bash
python -m scripts.finish_enterprise_project run --project ai-platform-lab-509800 --release-sha 4b6d0f1a8e68313cfebc9c208c7410bfd93e3d83
```

If the deployed image changes, use its actual release SHA, not the newer operator
script commit. The command refreshes inventory, provenance, monitoring, quotas and
backup observations, checks Keycloak preparation and discovers billing export.
Failures are isolated and recorded in `~/.lsk-ai/enterprise-completion.json`.
A missing provider prerequisite is blocked, not passed. No paid inference, test
alert, migration, release approval, live traffic test or password cutover by default.
`--verify-agents --apply` explicitly reruns departmental runtime validation; it may
use paid inference and daily quota. `--verify-signed` verifies an existing signed
candidate and its deployment pins. `--configure-billing --apply` writes a local
billing config only for a real unique export table and existing buckets.

## Private identity (once, not repeated each deployment)

The existing database provisioning receipt supplied by the operator confirms the
separate role/database, dedicated Workload Identity and namespace credentials.
Do not rerun provisioning unnecessarily. The private endpoint automation expects an
approved DNS subdomain and trusted certificate chains/private keys (outside Git).
Copy `config/identity/private-endpoints.example.json` to
`~/.lsk-ai/private-endpoints-config.json`, replace every placeholder with approved
values, and supply reviewed pinned upstream image digests. Use a domain your
organization controls; no public A record is required for private traffic. Use an
approved certificate authority, for example DNS-01 with an owned domain, or a
managed enterprise CA whose root is deployed to browser, workstation and workload
trust stores. The script checks key match, SAN and expiry, not full CA trust.
The DNS zone is private-only and limited to the lab VPC; existing contradictory
records or TLS secrets stop the run. Revalidate the load balancer IP after recreation.
Do not turn off TLS verification or grant public access for troubleshooting.

```bash
python -m scripts.finish_enterprise_project run --project ai-platform-lab-509800 --release-sha ACTUAL_DEPLOYED_SHA --prepare-identity --apply
```

This creates only missing DNS/TLS prerequisites and deploys Keycloak if absent.
It writes private config files for the existing staged OIDC verifier and cutover
scripts. It intentionally does not create real users, grant tenant access or
remove emergency password login. Proceed with `docs/private-identity-completion.md`
for approved subjects, browser and negative tests and explicit cutover. The private
VPC needs authorized client connectivity and private DNS resolution (VPN or reviewed
operator tunnel); a workstation on the public internet cannot reach the internal LB.

## Cloud-only resilience drills (separate disposable project)

Do not run load or failover against the deployed eight departments. The new scripts
are deliberately guarded by distinct project/name/label checks. A sandbox must be
approved, funded, and already provisioned with synthetic data only. For capacity,
use a GKE cluster and namespace prefixed `lsk-drill-`, each labeled
`lsk-purpose=disposable-capacity`; use a private Cloud SQL proxy and an independently
provisioned disposable database in the same sandbox project, and supply the sandbox
bootstrap secret name. The runner makes its own private port-forward and writes a
load receipt. Choose approved latency and throughput thresholds, then review DB
saturation, HPA, noisy tenant behavior and provider constraints separately.

```bash
python -m scripts.run_cloud_capacity --project SANDBOX_PROJECT --region us-central1 --cluster lsk-drill-capacity --namespace lsk-drill-capacity --bootstrap-secret SANDBOX_BOOTSTRAP_SECRET --duration 1800 --min-rps APPROVED_RPS --max-p95-ms APPROVED_P95 --max-p99-ms APPROVED_P99 --confirm-disposable-and-costs
```

For managed DR, use two private PostgreSQL 16 regional sandbox instances named
`lsk-drill-*`, with backups/PITR enabled and `lsk-purpose=disposable-dr-source`
and `lsk-purpose=disposable-dr-target` labels. The following control-plane drill
creates a fresh backup of the synthetic source, overwrites ONLY the labeled
sandbox target, and invokes failover on the target. It retains resources for
independent validation and cleanup. Its measurements are control-plane durations,
not application RTO/RPO. Independently validate data recovery, PITR and write-loss
against authorized thresholds before marking the disaster recovery gate passed.

```bash
python -m scripts.run_managed_dr_controlplane plan --project SANDBOX_PROJECT --source lsk-drill-source --target lsk-drill-target
python -m scripts.run_managed_dr_controlplane run --project SANDBOX_PROJECT --source lsk-drill-source --target lsk-drill-target --confirm-overwrite-disposable-target lsk-drill-target
```

## Required human/external approvals

- Billing account administrator must enable detailed usage export. Empty datasets
  are not valid data. Review the generated billing config and the Terraform plan
  before apply; use `enterprise_lab_acceptance billing-run` and actual invoice
  reconciliation. Provider invoices are not fabricated.
- Signed release: configure the protected GitHub environment and scoped WIF,
  build the signed candidate, then use the separately reviewed migration/deploy
  path and verify the exact SHA/digest. Existing local image builds are not signed
  retroactively.
- Security/rollback/knowledge governance: use the independent checklist at
  `docs/production-readiness.md` and `docs/release-evidence.example.json`. Local
  `test_studio` covers release/rollback, governance, approval and tenant scope;
  live acceptance still requires reviewers and environment-specific exercises.
  `check_release_evidence` validates documented fields, not reviewer authenticity.
- No lab evidence is an enterprise production certification. All new automation
  is source-tested only until run in the actual approved environment.
