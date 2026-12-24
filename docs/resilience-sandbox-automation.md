# Disposable GKE capacity and managed Cloud SQL recovery

Use this workflow to collect cloud-specific evidence without modifying the existing
enterprise deployment. The source and restore target are private regional PostgreSQL
16 instances. The source doubles as the load-test database. A third instance is
created by the PITR drill. Never import production data. This is a synthetic
exercise, not a production capacity guarantee or a complete DR certification.

## Tools and approvals

Required: Python, Git, Git Bash, Terraform >=1.7, gcloud, kubectl, Helm, GitHub CLI
(gh) and crane (go-containerregistry). Use a clean checkout; install crane from
https://github.com/google/go-containerregistry/releases and put it on PATH.
Terraform uses application default credentials; crane uses Docker registry
credentials, configured via gcloud. The operator needs permissions to provision
the sandbox, read the existing signed image, publish to the sandbox registry and
verify GitHub attestations. No service-account key is needed.

Create a separate, billing-enabled GCP project with an actual globally unique
ID beginning lsk-drill-, and label it lsk-purpose=disposable-resilience. Obtain
budget, quota and workload approval first. GKE, NAT, regional SQL, the restore
target, storage, backups and the PITR clone can incur costs even when idle.
Do not change the live project. One active sandbox per checkout; protect the
local Terraform state, plan, and evidence files. Never commit them.

## Prepare and apply

Run in Git Bash at the repository root, after pulling the feature branch.
Set the actual sandbox project ID and use your approved narrow public workstation
CIDR (not the example documentation address). The project in tfvars must match
the command line.

```bash
read -rp "Approved sandbox project ID: " SANDBOX_PROJECT
export SANDBOX_PROJECT
export RELEASE_SHA=5fb62a8d5b446d393941017420d5e4a824cbe340
gcloud projects describe "$SANDBOX_PROJECT" --format="yaml(projectId,labels)"
gcloud auth application-default login
gcloud auth configure-docker us-central1-docker.pkg.dev
crane version
cp -n infra/sandboxes/resilience/example.tfvars.example ~/.lsk-ai/resilience.tfvars
code ~/.lsk-ai/resilience.tfvars
python -m scripts.provision_resilience_sandbox plan --project "$SANDBOX_PROJECT" --tfvars ~/.lsk-ai/resilience.tfvars
```

If the dedicated sandbox project has not been labeled, the authorized project
administrator must set the label on that project only. Review the plan, estimated
costs and printed SHA256. Do not approve deletion/replacement or unexpected
resources. Then:

```bash
read -rp "Reviewed plan SHA256: " PLAN_SHA
python -m scripts.provision_resilience_sandbox apply --project "$SANDBOX_PROJECT" --confirm-plan-sha256 "$PLAN_SHA" --confirm-sandbox-costs &&
python -m scripts.provision_resilience_sandbox deploy --project "$SANDBOX_PROJECT" --release-sha "$RELEASE_SHA" --confirm-sandbox-costs
```

The deployment verifies source attestation, copies the exact image digest,
generates fresh sandbox secrets and deploys the existing Helm chart privately.
No rebuild, no live credentials; the script restores the prior kubectl context.
If an unfinished migration or incompatible chart is detected, stop and review.

## Sustained load

The repository's Python load harness already exercises synthetic tenant-scoped
retrieval and checks leakage, throughput, latency and failures. k6 is an optional
additional HTTP performance tool, not a requirement. The following example
thresholds are starting lab targets, not an approved production SLO. Confirm the
load and budget before running. Use the isolated cluster; no paid model calls.

```bash
kubectl config use-context "gke_${SANDBOX_PROJECT}_us-central1_lsk-drill-capacity"
python -m scripts.run_cloud_capacity --project "$SANDBOX_PROJECT" --region us-central1 --cluster lsk-drill-capacity --namespace lsk-drill-capacity --bootstrap-secret lsk-drill-capacity-bootstrap --duration 1800 --concurrency 8 --min-rps 10 --max-p95-ms 500 --max-p99-ms 1000 --confirm-disposable-and-costs
```

Review GKE/Cloud SQL telemetry, pod scaling, saturation and latency in Cloud
Monitoring for the test interval. The report is ~/.lsk-ai/cloud-capacity.json.
This uses a local private port-forward, which can itself constrain throughput.

## Recovery exercise

Allow time for backups and PITR availability after provisioning. The runner
writes two synthetic markers with a recovery point between them, creates a
backup, restores the disposable target, triggers target failover, then creates
a PITR clone and checks that only the earlier marker exists at that point.
No application or production data is copied. Review the actual target overwrite,
failover and clone charges before executing.

```bash
python -m scripts.run_sandbox_recovery --project "$SANDBOX_PROJECT" --release-sha "$RELEASE_SHA" --confirm-sandbox-overwrite-and-clone-costs
```

Evidence is stored in ~/.lsk-ai/managed-dr-controlplane.json,
~/.lsk-ai/managed-pitr-controlplane.json and
~/.lsk-ai/resilience-sandbox/<sandbox-project>/recovery-data.json.
Marker checks and elapsed operation times are not application RTO or validated
RPO. Independently review telemetry and data, compare against approved recovery
objectives, and complete the existing enterprise review checklist. Do not
mark the production acceptance gates as complete solely on these receipts.

## Cleanup (explicitly reviewed)

Review evidence first. Inspect the disposable clone and delete it only if the
project and instance are correct. Do not delete live or unrelated SQL instances.
The Terraform destroy planner refuses unmanaged SQL instances.

```bash
gcloud sql instances list --project "$SANDBOX_PROJECT"
gcloud sql instances delete lsk-drill-pitr --project "$SANDBOX_PROJECT"
python -m scripts.provision_resilience_sandbox destroy-plan --project "$SANDBOX_PROJECT" --tfvars ~/.lsk-ai/resilience.tfvars
read -rp "Reviewed destroy plan SHA256: " PLAN_SHA
python -m scripts.provision_resilience_sandbox destroy-apply --project "$SANDBOX_PROJECT" --confirm-plan-sha256 "$PLAN_SHA" --confirm-sandbox-costs
kubectl config use-context gke_ai-platform-lab-509800_us-central1_lsk-ai
```

Inspect sandbox resources and billing after cleanup; Terraform leaves enabled
APIs and the project itself intact. Keep evidence outside Git. If apply failed
partially, inspect the saved state and resources before retry or teardown.
