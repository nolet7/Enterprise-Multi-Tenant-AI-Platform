# Google Cloud deployment — GKE + Cloud SQL

This feature branch adds a separate Google Cloud infrastructure profile without replacing the AWS foundation. It deploys the existing multi-tenant API, PostgreSQL row-level security, pgvector retrieval, LangGraph workflows and local-evidence model. Bedrock and OpenAI-compatible routes remain optional; native Vertex AI is not included in this release.

## Architecture

```mermaid
flowchart LR
    User[Authorized operator / API client] --> K[Private-node regional GKE]
    AR[Artifact Registry] --> K
    K --> P[Cloud SQL Auth Proxy per pod]
    P --> DB[(Private Cloud SQL PostgreSQL 16 + pgvector)]
    SM[Secret Manager] --> OP[Authorized deploy operator]
    OP --> K
    K --> M[Cloud Logging / Managed Prometheus]
    J[One-time migration Job] --> DB
    W[Tenant-scoped ingestion worker] --> K
```

- Regional GKE Standard, VPC-native private nodes, Dataplane V2, Cloud NAT, restricted public control-plane endpoint.
- Cloud SQL is private-IP-only, HA by default, backups/PITR enabled, encrypted proxy connection.
- Separate Google/Kubernetes runtime and migration identities via Workload Identity Federation; no downloaded service-account keys. IAM Cloud SQL client authorizes the proxy connection, PostgreSQL credentials authorize SQL access.
- Terraform creates Secret Manager secret containers, not secret payloads. Operator copies selected values into namespace-scoped Kubernetes secrets; this is an explicit operator-driven sync, not CSI or automated rotation. Restrict Kubernetes secret read/write permissions and consider application-layer encryption.
- The default service is ClusterIP. No public unauthenticated endpoint, Ingress, public DB IP, or automatic cloud deployment.
- Managed Prometheus scrapes application metrics. Cloud Logging collects workload and system logs.
- Cloud SQL proxy native sidecar needs GKE Kubernetes >= 1.29; confirm availability on your selected release channel. Use a dedicated GCP project, scoped IAM and approved network CIDRs. The example cost profile is not a quote.

## 1. Prerequisites

Google Cloud project with billing enabled; gcloud CLI (including gke-gcloud-auth-plugin), Terraform >= 1.7, Helm 3, kubectl, Python 3, Docker with buildx and an approved administrator CIDR. The deployer needs permission to enable APIs, create networking, IAM, GKE, Cloud SQL, Artifact Registry, secrets, and Kubernetes workloads. In a shared environment use administrator-created roles rather than owner access.

```bash
git clone -b feature/gcp-deployment https://github.com/nolet7/Enterprise-Multi-Tenant-AI-Platform.git
cd Enterprise-Multi-Tenant-AI-Platform
gcloud auth login
gcloud auth application-default login
gcloud config set project YOUR_PROJECT_ID
cp infra/gcp/example.tfvars.example infra/gcp/terraform.tfvars
# Edit project_id, admin_cidr, region and node_zones. Use your actual authorized IPv4 /32.
terraform -chdir=infra/gcp init
terraform -chdir=infra/gcp validate
terraform -chdir=infra/gcp plan -out=gcp.tfplan
# Review the plan, resource cost, IAM and network changes before applying.
terraform -chdir=infra/gcp apply gcp.tfplan
```

Use a secured, versioned GCS state backend with restricted access and locking for shared production use. The sample defaults to local state for the lab; never commit it or plan files. Defaults create a regional cluster, two node zones, HA SQL, NAT and other billable services. Lower-cost lab settings can be selected explicitly in the example; they sacrifice HA.

## 2. Initialize secrets

Set a strong, unique 64-character hex password for the Cloud SQL built-in postgres owner using the interactive CLI; use the exact same value in the owner secret. The Cloud SQL postgres user has managed Cloud SQL privileges, not PostgreSQL superuser. Never use it for serving requests.

```bash
PROJECT=$(terraform -chdir=infra/gcp output -raw project_id)
INSTANCE=$(terraform -chdir=infra/gcp output -raw sql_instance)
gcloud sql users set-password postgres --instance="$INSTANCE" --project="$PROJECT" --prompt-for-password
# Enter the same password securely and press Enter; don't echo passwords in terminal output.
read -rsp "Cloud SQL postgres password: " OWNER_PASSWORD; echo
printf %s "$OWNER_PASSWORD" | gcloud secrets versions add "$INSTANCE-db-owner" --project="$PROJECT" --data-file=-
unset OWNER_PASSWORD
# Initial provisioning only; do NOT rerun these two commands on every release.
python -c 'import secrets; print(secrets.token_hex(32),end="")' | gcloud secrets versions add "$INSTANCE-db-app" --project="$PROJECT" --data-file=-
python -c 'import secrets; print(secrets.token_hex(32),end="")' | gcloud secrets versions add "$INSTANCE-bootstrap" --project="$PROJECT" --data-file=-
```

The deploy script expects hex secrets, so there is no DSN URL escaping issue. Password rotation is a coordinated change: the existing migration deliberately does not overwrite the runtime role password. Change SQL credentials and Secret Manager versions together, restart workloads, verify and retire previous versions. Restrict access to the bootstrap secret; it is an administrative credential. Do not log secret payloads.

## 3. Build and push an immutable container

```bash
REGION=$(terraform -chdir=infra/gcp output -raw region)
IMAGE=$(terraform -chdir=infra/gcp output -raw image_repository)
TAG=$(git rev-parse --short=12 HEAD)
gcloud auth configure-docker "${REGION}-docker.pkg.dev"
docker buildx build --platform linux/amd64 --tag "$IMAGE:$TAG" --push .
DIGEST=$(gcloud artifacts docker images describe "$IMAGE:$TAG" --project="$PROJECT" --format='value(image_summary.digest)')
echo "$DIGEST"  # a public-to-your-registry image hash, not a credential
```

Grant the builder Artifact Registry writer only on the target repository; nodes receive repository reader. Tags are immutable, so use a new commit tag for a new build.

## 4. Deploy using the reviewed digest

```bash
bash scripts/deploy_gcp.sh "$DIGEST"
```

Script authenticates to the intended cluster and verifies context, annotates runtime/migration KSAs, reads secret values to temporary protected files, renders an explicit one-shot Job, waits for schema/role initialization, deletes the owner-containing Kubernetes secret on success, and deploys the API with a digest, HPA, PDB and PodMonitoring. It stops if migration fails. Existing failed jobs must be reviewed and removed explicitly before retry; remove the migration secret when no longer needed. Do not run concurrent releases (migration and secret operations are operator controlled). Plan disruptive DDL and take a backup prior to production migrations.

## 5. Verify the deployment

```bash
NS=$(terraform -chdir=infra/gcp output -raw namespace)
kubectl -n "$NS" get pods,svc,hpa,pdb,podmonitoring
kubectl -n "$NS" rollout status deployment/lsk-platform
kubectl -n "$NS" logs deployment/lsk-platform -c platform --tail=100
kubectl -n "$NS" port-forward svc/lsk-platform 8000:8000
```

From a separate terminal:
```bash
curl -fsS http://localhost:8000/healthz
curl -fsS http://localhost:8000/readyz
curl -fsS http://localhost:8000/metrics
# Synthetic test creates demo tenants and a ticket; run in a lab, not on live customer data.
export BOOTSTRAP_TOKEN="$(gcloud secrets versions access latest --project="$PROJECT" --secret="$INSTANCE-bootstrap")"
python scripts/demo.py
unset BOOTSTRAP_TOKEN
```

Portal: http://localhost:8000; API docs: http://localhost:8000/docs. Verify application metrics in Cloud Monitoring Metrics Explorer and logs in Cloud Logging. The Cloud SQL Auth Proxy uses encrypted transport from pod to database; sslmode=disable applies solely to the localhost hop. For live OIDC and model config, mount an approved ConfigMap/Secret via Helm extraEnvFrom (never put tokens in Helm values), then configure tenant policies via API. Local-evidence runs without a model provider.

For queued ingestion, create one tenant admin token per tenant in a Kubernetes secret and adapt deploy/gcp/worker.yaml.example using the pinned digest. Avoid the bootstrap credential. Use the actual namespace and lowercase tenant slug. Direct ingestion works without a worker. For production replace broad tenant-admin worker credentials with a scoped worker identity when supported.

## 6. SRE / GitOps and public access

- Use the optional network policy example only after replacing the Cloud SQL private IP and verifying DNS, metadata, managed Prometheus collectors, worker placement and outbound routes. The default does NOT claim enforced egress restrictions at network level.
- For business user traffic, configure approved internal ingress or external HTTPS load balancing with authentication, certificates and private access controls. Avoid exposing metrics and administrative endpoints publicly. No ingress is provisioned by default.
- Use the GCP Helm values with an Argo CD Application pointing to this branch after migration/secret setup; disable automated sync until the first release and avoid dual Helm/Argo CD release ownership. GitOps image promotion should update the digest.
- Establish alerts for latency, errors, saturation, database utilization, backups and token quota. Managed Prometheus dashboard/alert integration and load/DR tests are follow-up work.
- Review Cloud SQL connection limits before scaling, using the v1.1 bounded per-process connection pool. The application's durable agent crash recovery and per-app grants remain open as documented in the original roadmap.

## 7. Rollback and cleanup

```bash
helm history lsk-platform -n "$NS"
helm rollback lsk-platform PREVIOUS_REVISION -n "$NS" --wait
```

Rollback does not undo database schema changes. Test forward-compatible migrations and restore using Cloud SQL backup/PITR only under an authorized recovery plan. To end a disposable lab, back up necessary data, remove workloads, explicitly disable deletion protection via a reviewed Terraform apply, then review a destroy plan. Cloud resources cost money until removed; Artifact Registry images, backups or secret versions may persist. No resources were created as part of this branch authoring.

## References

- [Cloud SQL connectivity from GKE](https://cloud.google.com/sql/docs/postgres/connect-kubernetes-engine)
- [Workload Identity Federation for GKE](https://cloud.google.com/kubernetes-engine/docs/how-to/workload-identity)
- [Cloud SQL PostgreSQL extensions](https://cloud.google.com/sql/docs/postgres/extensions)

## v1.1 scaling and AI observability
The PostgreSQL Helm profile enables explicit app grants and bounded connection pools. Set `scale.dbPoolMax`, `scale.maxActiveRequests`, `scale.modelMaxConcurrent` and HPA maximum only after calculating database and provider limits with rollout headroom. Add additional developer/viewer application grants before switching existing tenants to explicit mode. For LangSmith metadata-only tracing, provide the key in a restricted Kubernetes secret via `extraEnvFrom`, set PLATFORM_LANGSMITH_METADATA=1 and obtain explicit tenant allowlist permission. See [enterprise scale review](../../docs/enterprise-scale-review.md). This deployment profile is not a validated high-traffic cloud release.

## GKE boot disk quota compatibility
The temporary default node pool uses the configured node zones and explicit 30 GB boot disks; the managed pool uses 50 GB disks. Both use `node_boot_disk_type` (default `pd-balanced`). For quota-constrained sandbox projects, set `node_boot_disk_type = "pd-standard"` in local terraform.tfvars before planning. Standard disks avoid the SSD-backed persistent disk capacity quota, but have lower I/O performance. This does not change Cloud SQL storage, HA, node count, or private networking. Validate regional standard disk and CPU quotas and allow capacity for upgrades. A change on an existing healthy cluster can recreate nodes or the cluster: review the complete plan. If an initial cluster creation fails, check cloud inventory and Terraform state, preserve successfully created resources, and review any targeted recovery/deletion before generating a fresh plan. Never reuse a saved plan after a partial apply.
