# Enterprise acceptance gap review

The observed eight gates are not a 50% implementation score. In the original
index, seven pending gates were unconditional placeholders. This review replaces
those placeholders with scoped receipts and distinguishes automated observations
from local human review records. The latter are not authenticated attestations.
No acceptance action automatically deploys software, disables login, overwrites
production data, grants access, or marks enterprise production certified.

| Gate | Gap found | New or existing implementation | External dependency |
|---|---|---|---|
| Live SSO | No live browser matrix | `verify_live_sso.py`: TLS, actual Studio login, 24 role/tenant mappings, 56 viewer document-list denials | Approved DNS/certs, network path, Keycloak users/bindings, reviewed cutover and disablement exercise |
| Signed provenance | Attestation checked without matching CI | `verify_release_ci.py` + `verify_signed_release.py` | Protected signed-release workflow/WIF and real image attestation |
| Signed deployment | No verified candidate deploy command | `deploy_signed_candidate.py` verifies source SHA/digest + CI and preserves live Helm values through existing migration rollout | Reviewed migration/rollback and exact candidate checkout |
| Billing | Export delivery alone not reconciliation | `verify_finops_reconciliation.py` exact Decimal per-provider reconciliation | Billing admin export, actual project-scoped invoices and independent finance review |
| Sustained capacity | Local load did not prove GKE capacity | Existing `run_cloud_capacity.py`; review record requires cloud telemetry, noisy tenant and thresholds | Approved isolated cloud project/cluster, costs, representative traffic |
| Managed DR | Control-plane restore/failover does not prove recovered data/PITR | Existing `run_managed_dr_controlplane.py` + new `run_managed_pitr.py`; review record requires restored data, PITR and RTO/RPO artifacts | Approved isolated instances and data-level recovery exercise |
| Security | No durable independent review record | `record_enterprise_review.py` with specific evidence categories and SHA256 integrity | Independent authorized reviewer, real security tests |
| Rollback/governance | Local regression tests not operational acceptance | Existing Studio lifecycle tests; new review record requires live rollback/migration/knowledge evidence | Reviewed exercises and reviewer |

## Read-only commit verification

```bash
python -m scripts.verify_release_ci --project ai-platform-lab-509800 --release-sha 4b6d0f1a8e68313cfebc9c208c7410bfd93e3d83
```

Requires `gh auth login` with read access to Actions. The latest push run for each
of the exact workflow files must be completed and successful for the exact SHA.
The result is a receipt; it does not assert that the running image is signed.
To verify a candidate, use the existing `verify_signed_release` script. On the exact
candidate checkout, `deploy_signed_candidate plan` verifies actual provenance and
CI, then prints the digest. `apply --confirm-digest sha256:...` is a separately
reviewed rollout with migration, not a mere verification. Keep recovery access.
The standard image inventory now recognizes both normal SHA and `ci-SHA` tags
without confusing a registry match with an attestation.

## Live identity

After private ingress, valid TLS, Keycloak mapping and reviewed Studio cutover,
create a private JSON list of exactly 24 approved disposable lab accounts with
keys `department`, `role`, `username`, `password` (roles `tenant_admin`, `developer`,
`viewer`). Keep it outside the checkout and remove/rotate after use. This probe
uses Playwright Chromium with certificate verification enabled and confines browser
requests to the configured Studio and IdP origins. It uses the actual browser
login (not a synthetic token), checks exact deployment image pins and read-only
own/cross-tenant document-list access. It does not circumvent MFA, provision
accounts, change authorization or verify account disablement. Run from an approved
private network that resolves both DNS names. Do not disable the lab login until
existing staged verifier and operational cutover prerequisites are satisfied.

```bash
python -m pip install playwright
python -m playwright install chromium
python -m scripts.verify_live_sso --project ai-platform-lab-509800 --release-sha ACTUAL_DEPLOYED_SHA --accounts "$HOME/.lsk-ai/approved-lab-sso.json" --confirm-approved-lab-identities
```

## FinOps

After actual export and a fresh successful `billing-run`, use a private finance
file with keys `project`, `month`, `currency` (`USD`), `totals` (each provider
mapped to `usd` exact decimal string and `reference` to the actual invoice).
Only totals scoped to the identical project and invoice period are comparable.
All provider names must match the validated report. The comparator refuses a
new/replaced report, provider omissions and inconsistent totals. It does not
verify invoice completeness or approve a variance on behalf of finance.

```bash
python -m scripts.verify_finops_reconciliation --project ai-platform-lab-509800 --release-sha ACTUAL_DEPLOYED_SHA --invoice-totals "$HOME/.lsk-ai/actual-invoice-totals.json"
```

## Reviewer receipts

Use `python -m scripts.record_enterprise_review --help`. The CLI requires distinct
operator and reviewer names, a change ID, exact release, explicit independent-review
confirmation, and an existing private artifact for every gate-specific check.
It hashes artifacts; changing an artifact invalidates the corresponding recorded
review. Review records reside under `~/.lsk-ai/reviews/<sha>/`. Names are not
cryptographically verified; this is not an authorization or certification system.
`technical_observed` means an automated technical observation exists, while
`review_recorded` means the reviewer record is present and its artifacts still
match. Neither makes `production_certified` true.

The cloud capacity and managed DR runners continue to require separate disposable
projects. No action is performed on the running platform for these exercises.

## Isolated managed point-in-time recovery

Use the same explicitly labeled disposable source as the control-plane drill. The
PITR target must be a new name (no overwrite). Select an actual UTC recovery point
after seeding synthetic pre/post markers, within the source's retained recovery
window. Clone creation is billable. Verify restored rows and application RTO/RPO
independently; the script deliberately does not claim these from a successful clone.

```bash
python -m scripts.run_managed_pitr plan --project SANDBOX_PROJECT --source lsk-drill-source --target lsk-drill-pitr --point-in-time ACTUAL_UTC_TIMESTAMP
python -m scripts.run_managed_pitr run --project SANDBOX_PROJECT --source lsk-drill-source --target lsk-drill-pitr --point-in-time ACTUAL_UTC_TIMESTAMP --confirm-new-billable-clone lsk-drill-pitr
```
