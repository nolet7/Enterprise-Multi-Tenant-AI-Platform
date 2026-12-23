# Private identity and remaining acceptance gates

Target design: isolated Keycloak realm, public browser client with exact redirect and
origin, authorization code + S256 PKCE, API-specific audience, server-side subject to
tenant/role bindings, private TLS ingress, a dedicated PostgreSQL database with
verified server TLS, and a separately reviewed operator cutover. Keycloak groups are
organizational metadata, not platform authorization. Keep bootstrap and emergency
access offline. No secrets or real users are stored in Git.

## 1. Run the bounded local real-IdP drill first

From the Git checkout with Docker Desktop running and Python cryptography installed
(`pip install cryptography` if missing):

```bash
python -m scripts.run_private_identity_lab plan
python -m scripts.run_private_identity_lab run --apply
```

This uses a random Compose project with an internal-only network and generated CA,
server certificates and 24 synthetic passwords. It uses Keycloak dev mode with TLS
and an isolated SQLite platform fixture; never use this profile for production.
No host ports, cloud credentials or paid model calls. It checks eight tenants,
24 subject mappings, wrong PKCE verifier rejection, callback state and token CORS,
56 document-list access denials, viewer write denial and immediate platform binding
revocation. The HTTP form probe is not a Chromium browser UI test. IdP logout/session
revocation and expired access-token behavior must be separately reviewed. The
output is ~/.lsk-ai/identity-local.json. The drill and its image are removed in finally.
A failed cleanup is not a pass. Docker engine admins can inspect disposable credentials.

## 2. Deploy the real private IdP after network and DB prerequisites

Use the dedicated Traefik installer with an approved exact chart version and approved
RFC1918 source ranges. The rendered chart is checked for an internal-only HTTPS
load balancer, non-default class and no host ports. Review chart/image and charges.

```bash
python -m scripts.deploy_private_ingress plan --project ai-platform-lab-509800 --chart-version VERSION --source-cidr APPROVED_VPC_CIDR
python -m scripts.deploy_private_ingress deploy --project ai-platform-lab-509800 --chart-version VERSION --source-cidr APPROVED_VPC_CIDR --apply --confirm-costs
```

Replace VERSION and APPROVED_VPC_CIDR with reviewed values; don't guess CIDRs.
The installer requires PyYAML (included in typical platform dependencies). The
load balancer and its backend are not publicly accessible by design, but the
actual GKE service, firewall and client connectivity must be verified. Use Cloud DNS private zone records for separate
Studio and IdP names, trusted TLS certificates for both, and approved VPC access
(VPN or a private operator proxy/port-forward to the ingress on HTTPS with matching
hostname resolution). Do not create an external ingress or change GKE authorized
networks. An existing private LB or port-forward does not prove private DNS or TLS.

For the existing GKE lab, prefer the Cloud SQL connector option below rather than
changing the existing per-instance CA or enabling a public database IP.

```bash
python -m scripts.prepare_keycloak_cloud_sql plan --project ai-platform-lab-509800
python -m scripts.prepare_keycloak_cloud_sql apply --project ai-platform-lab-509800 --confirm-db-admin
```

This explicitly approved apply creates a separate Keycloak database and restricted
login, namespace credentials and dedicated Workload Identity connector account.
It reuses the existing private Cloud SQL instance and a temporary migration Job;
existing platform DB credentials and instance configuration are not rotated or
changed. The job checks that the new login has no platform public-schema table
privileges or CREATE privilege. It cleans up the temporary Job/Secret; if interrupted,
inspect for remnants. Existing credentials are not overwritten. Review database DDL
logging settings so password-bearing role creation statements are not logged.
This is shared-instance logical separation, not a separate database failure domain.
The connector has project-level Cloud SQL client access but only its database login
credentials. Review shared-instance capacity and access policies before production.

For this option use `config/identity/keycloak-cloud-sql.example.json`; the database
secret has username/password only. Fill in reviewed digest-pinned Keycloak and
Cloud SQL Auth Proxy images. The proxy is a native sidecar bound to loopback;
remote DB transport is encrypted/authenticated by the connector. The DNS and TLS
requirements for both browser-facing hostnames are unchanged. Do not create a
private zone for a public domain you do not control or use an untrusted certificate.

For direct database TLS instead, the operator must provision/approve these dependencies: a NetworkPolicy-enforcing
cluster, dedicated namespace lsk-identity, private ingress class and namespace,
Keycloak DB DNS with a CA-matching certificate, separate PostgreSQL database named
keycloak plus restricted DB user, and namespace-scoped Secrets. Use Secret Manager
and approved provisioning to create the Secrets; don't pass passwords on a CLI.
The DB secret keys are username, password, ca.crt. Bootstrap secret keys are username,
password. The TLS secret is of type kubernetes.io/tls. Use upstream Keycloak digest
reviewed by the operator. Separate Studio TLS Secret in lsk-platform is required.
Do not reuse the platform's DB-owner credentials. Managed DB and load balancer add
charges. Network policy limits inbound Keycloak HTTP to the approved ingress namespace;
limit access to that namespace and manage egress/DB network rules independently.

Copy the appropriate example (`keycloak-cloud-sql.example.json` or `keycloak-private.example.json`) to `$HOME/.lsk-ai/keycloak-private.json` outside Git and fill actual values.
Render and review:

```bash
python -m scripts.deploy_private_keycloak plan --project ai-platform-lab-509800 --config "$HOME/.lsk-ai/keycloak-private.json"
```

After prerequisites, explicitly deploy:

```bash
python -m scripts.deploy_private_keycloak deploy --project ai-platform-lab-509800 --config "$HOME/.lsk-ai/keycloak-private.json" --confirm-private-prerequisites --apply
```

The script creates a new realm/configuration and ClusterIP Service, starts one replica
then scales to two after readiness, and refuses an existing deployment rather than
overwriting a realm. It does not provision secrets, database, ingress controller,
private DNS or the VPN. If partially created, inspect before retrying. Rotate/remove
bootstrap credentials after provisioning a separate approved admin; enable regular DB
backups and test restore. The private operator must review realm, client settings,
TLS, headers, Keycloak admin access, capacity, cache discovery and live browser login.
Provision actual users and MFA according to organization policy.

## 3. Stage verifier, bind reviewed real users, then cut over

Copy the suggested platform profile printed by the plan to ~/.lsk-ai/private-oidc.json;
replace with actual TLS Secret name in lsk-platform. Confirm DNS and trust from both
workstation and workload. Run:

```bash
python -m scripts.enable_enterprise_access --project ai-platform-lab-509800 --config "$HOME/.lsk-ai/private-oidc.json" --preflight
python -m scripts.enable_enterprise_access --project ai-platform-lab-509800 --config "$HOME/.lsk-ai/private-oidc.json" --stage --apply
```

Stage adds only issuer/audience/JWKS to the verifier (no new ingress, no password
login change); Helm atomic rollout may break the old port-forward, reconnect.
Create approved mapping JSON outside Git with actual immutable IdP subject IDs, e.g.
one row {"department":"hr","role":"viewer","subject":"actual-issuer-subject"}.
Do not treat group names, email or username as immutable subject IDs.

```bash
python -m scripts.bind_enterprise_subjects --mapping "$HOME/.lsk-ai/oidc-subjects.json" --url http://127.0.0.1:8003
BOOTSTRAP_TOKEN="$(gcloud secrets versions access latest --secret=lsk-ai-bootstrap --project=ai-platform-lab-509800)" python -m scripts.bind_enterprise_subjects --mapping "$HOME/.lsk-ai/oidc-subjects.json" --url http://127.0.0.1:8003 --apply
```

The receipt records each completed binding and grant; no credentials. Duplicate
subjects or partial failure require review, not automatic rebind. Test real access
tokens using private port-forward and tenant boundaries. Test IdP client PKCE/CORS
and browser flow in a separate approved staging endpoint before final cutover.
Retain private emergency access and Helm revision; only after approval:

```bash
python -m scripts.enable_enterprise_access --project ai-platform-lab-509800 --config "$HOME/.lsk-ai/private-oidc.json" --confirm-private-sso --apply
```

Confirm Studio SSO login, actual 24 role mappings as applicable, cross-tenant
denials, disabling accounts, token lifetime, rollback and audit. Never claim that
Keycloak account disablement instantly revokes already issued offline JWTs; remove
the platform subject binding for immediate platform access revocation.

## 4. Other milestones

```bash
python -m scripts.finalize_enterprise_milestones billing --project ai-platform-lab-509800
python -m scripts.finalize_enterprise_milestones status --project ai-platform-lab-509800 --release-sha YOUR_FULL_DEPLOYED_IMAGE_RELEASE_GIT_SHA
```

Billing checks print a short result to avoid Windows terminal truncation. Enable
detailed usage export in the billing account; do not fabricate a table or invoice.
Then use existing enterprise_lab_acceptance billing-config and reviewed
complete_gcp_release plan/apply with billing-config; verify billing-run.

The evidence index is read-only and explicitly not certification. Use existing
production evidence checklist for signed image provenance, managed Cloud SQL
restore/PITR/failover in a separate approved sandbox, 30–60 minute representative
load, provider invoice reconciliation and independent security review. The existing
live source DB is never failed over or restored by this automation. No signed
attestation is inferred from a digest match or local Docker build. No reviewer
signoff is generated from local observations.

### Signed release candidate automation

The signed-release workflow is opt-in via a reviewed `signed-release-*` tag, not
an ordinary push. Configure GitHub environment `signed-gcp-release`, require
reviewers and protect release tags; set environment variables
GCP_RELEASE_WIF_PROVIDER (full provider resource with project number) and
GCP_RELEASE_SERVICE_ACCOUNT (dedicated registry publisher). Configure GCP
Workload Identity Federation to trust the exact repository ID, approved workflow
and protected environment/tag policy; grant only Artifact Registry writer on
the release repository and service account impersonation for that restricted
principal. Do not grant cluster or project administrator rights. GitHub artifact
attestation eligibility depends on repository visibility and plan; confirm before
use. Never put a service-account JSON key into GitHub.

The workflow tests the exact checkout, builds a new candidate tag ci-<Git SHA>,
publishes and attests its digest; it does not overwrite the existing release tag
or deploy it. Check existing GCP validation/CI for the same commit as additional
evidence. Authenticate GitHub CLI and Docker for the registry, then verify the
actual candidate digest, reviewed source SHA and signer workflow:

```bash
gh attestation verify "oci://us-central1-docker.pkg.dev/ai-platform-lab-509800/lsk-ai/platform@sha256:ACTUAL_DIGEST" --repo nolet7/Enterprise-Multi-Tenant-AI-Platform --signer-workflow nolet7/Enterprise-Multi-Tenant-AI-Platform/.github/workflows/signed-release.yml --source-digest ACTUAL_SOURCE_SHA
```

Only a subsequent reviewed digest-pinned deployment of that exact verified
artifact counts as signed deployed provenance. Do not claim the already running
locally built image was signed retroactively.

The read-only wrapper resolves the exact CI tag and verifies deployment pins:

```bash
python -m scripts.verify_signed_release --project ai-platform-lab-509800 --release-sha ACTUAL_SOURCE_SHA
```

The report distinguishes signed candidate provenance from deployed specification
match. No cluster changes are performed by the wrapper.
