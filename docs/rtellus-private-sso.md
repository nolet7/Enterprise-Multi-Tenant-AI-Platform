# Private enterprise SSO: rtellus-maint.com

The assigned lab project is `ai-platform-lab-509800`. GoDaddy remains authoritative
for `rtellus-maint.com`. The only public changes needed for initial certificates
are two temporary ACME TXT records. Do not add public A/AAAA records, change
nameservers or change existing website, MX, SPF or DKIM records. The certificate
names become public in certificate-transparency logs even though services remain
private. The CLI does not request or store GoDaddy credentials.

## 1. Plan and certificate issuance

Run from the repository, using an interactive terminal with Docker Desktop and an
actual console (Windows Terminal/PowerShell is recommended if Git Bash cannot run
Docker interactively). In Git Bash:

```bash
git pull --ff-only origin feature/gcp-deployment
python -m scripts.setup_rtellus_sso plan --project ai-platform-lab-509800
read -rp "ACME contact email: " ACME_EMAIL
python -m scripts.setup_rtellus_sso certificates --project ai-platform-lab-509800 --email "$ACME_EMAIL" --confirm-public-certificates
```

Review the resolved official Certbot image digest and type ISSUE. When the propagation gate
prints a challenge, sign in to GoDaddy, choose the domain's DNS page, add a TXT
record with the displayed token and the corresponding relative name:

| Full certificate hostname | GoDaddy TXT Name |
| --- | --- |
| id.lab.rtellus-maint.com | _acme-challenge.id.lab |
| agents.lab.rtellus-maint.com | _acme-challenge.agents.lab |

Use the exact value shown by the propagation gate. Do not press Enter: the CLI
polls Google and Cloudflare public DNS automatically and releases the Certbot
hook only when both return the exact TXT value. If the record does not propagate
within 20 minutes, the CLI cancels the container before submitting validation.
Do not delete unrelated TXT records. Repeat for the second challenge. After successful issuance, remove only the temporary validation
records. Separate certificates and private keys are saved below
`~/.lsk-ai/tls/rtellus/`; Docker stores the ACME account and renewal history
in the named volume lsk-rtellus-acme. Restrict local access to these files and
the Docker volume (Windows ACLs, not Git). Existing valid exports are reused;
the script will not replace an existing endpoint config or rotate deployed TLS
secrets. Manual DNS challenges do not support unattended renewal; schedule
reviewed renewal and secret rotation before expiry. GoDaddy may require
additional setup for DNS API access; none is needed for this workflow.

## 2. Prepare private endpoints and Keycloak

```bash
python -m scripts.setup_rtellus_sso prepare --project ai-platform-lab-509800 --confirm-private-deployment
```

The CLI resolves the approved existing lab Keycloak version and the live Cloud SQL
proxy to immutable image digests, prompts for image review, uses the already
provisioned Keycloak credentials and database, and verifies the internal
load balancer. It creates a private Cloud DNS zone scoped to the lab VPC,
separate TLS Secrets, and the dedicated Keycloak deployment. It refuses unexpected
existing identity images or hostname configuration. It does not create a cluster,
database instance, public service or additional proxy IAM grants. Keycloak
replicas and private DNS may add cloud cost.

## 3. Private workstation connectivity

Use an approved private network route/DNS (VPN) if available. Otherwise, use an
authorized Kubernetes port-forward to the dedicated ingress service, from a
second terminal, and keep it running until the acceptance test ends:

```bash
kubectl --context gke_ai-platform-lab-509800_us-central1_lsk-ai -n lsk-ingress port-forward --address 127.0.0.1 svc/lsk-private-ingress-traefik 443:443
```

For the tunnel option only, open the Windows hosts file with administrator rights
(e.g. elevated Notepad, file C:\\Windows\\System32\\drivers\\etc\\hosts, select
All Files). Check for existing conflicting entries, then add:

```text
127.0.0.1 id.lab.rtellus-maint.com
127.0.0.1 agents.lab.rtellus-maint.com
```

These are workstation-only, not GoDaddy records. Remove those exact two entries
after finishing the lab tunnel. If port 443 is occupied, resolve that conflict
without killing unrelated services, or use an approved VPN. Keep verification
enabled; never use curl -k or ignore browser TLS errors. Verify actual HTTPS:

```bash
curl -fsS https://id.lab.rtellus-maint.com/realms/lsk-enterprise/.well-known/openid-configuration
```

## 4. Stage, create and validate approved synthetic lab identities

```bash
export RELEASE_SHA=5fb62a8d5b446d393941017420d5e4a824cbe340
python -m scripts.setup_rtellus_sso stage --project ai-platform-lab-509800 --release-sha "$RELEASE_SHA" --confirm-synthetic-admins
```

Uses the exact deployed release; do not substitute the operator script HEAD.
The stage adds an OIDC verifier with private port-forward access only and retains
the lab password login. Using the existing Keycloak bootstrap secret (never
printed), it creates 24 randomly named synthetic users with random credentials
and creates exact immutable subject bindings and least-privilege application
grants for the eight departments. The eight tenant admin accounts are real lab
permissions; restrict credentials and disable/revoke them following approved
acceptance. The secrets reside outside Git in approved-lab-sso.json. The script
will not reset an existing account or silently retry partial provisioning. On
interruption, inspect actual Keycloak users and the private bindings receipt.
It validates real HTTPS authorization-code + PKCE, wrong-verifier rejection,
24 role/tenant mappings, and 56 document-list denials via loopback API, without
provider calls or modifying agent releases. This is not yet browser UI acceptance.

## 5. Cutover and actual browser validation

Install the CLI test dependency before cutover:

```bash
python -m pip install playwright
python -m playwright install chromium
python -m scripts.setup_rtellus_sso cutover --project ai-platform-lab-509800 --release-sha "$RELEASE_SHA" --confirm-cutover
```

The script first checks Chromium, repeats the pre-cutover tests, and records the
prior Helm revision. Then it enables the private HTTPS Studio and disables lab
password login, preserving the image digest and bootstrap/port-forward recovery
path. The browser acceptance must pass all 24 roles and 56 denials with TLS
verification on. It rolls back to the prior staged revision if browser testing
fails and there is no concurrent Helm revision. Use the same actual release SHA
to run the existing acceptance index. For a later read-only browser retest use
the verify phase (requires network/tunnel and approved existing lab identities).
Do not launch cutover concurrently with other Helm changes.

```bash
python -m scripts.finish_enterprise_project status --project ai-platform-lab-509800 --release-sha "$RELEASE_SHA"
```

A live-sso-verification.json receipt is technical evidence, not a reviewer
approval. Actual account disablement/subject revocation and independent security
review remain necessary; do not fabricate or self-sign that evidence. Remove
or rotate synthetic user credentials after acceptance and provision individually
approved real accounts separately. No SSO credentials or certificates are
committed to source control.
