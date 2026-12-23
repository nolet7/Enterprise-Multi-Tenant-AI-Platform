# Private Grafana on GKE (independent lab operations release)

The optional workflow deploys Grafana into the dedicated `lsk-observability`
namespace. It does not build the platform image, modify its Helm release,
expose a public endpoint, change tenant policies or reconfigure Cloud SQL.
It requests one pod and a 5 GiB persistent volume (GKE capacity/storage charges
may apply). Review the chosen storage class and available capacity first.
Grafana is for trusted platform operators, **not** departmental users: the
monitoring-reader identity can view the project's configured metrics scope.
Dashboard queries explicitly filter the source project, location, cluster and
application namespace, but this is not a tenant security boundary.

The workflow provisions the existing SRE and AI FinOps operational dashboards,
and uses Google's datasource-syncer with a dedicated keyless Workload Identity
GSA and KSA. The GSA has Monitoring Viewer and token creation permission only
on itself. The internal Grafana service account uses the Admin role required
by the OSS syncer; a random dashboard admin password and a 90-day token are
stored as Kubernetes Secrets without printing them. Restrict access to the
namespace and to its secrets. No token is committed or printed. The operator
must rotate the service token before expiry; this is an explicit operation,
not automated rotation. Previous tokens expire naturally; revoke superseded
tokens in the Grafana service account UI when appropriate.

## Deployment

From the project root (with the correct Terraform state and current kubectl
context):

```bash
python -m scripts.deploy_grafana_gcp plan --project ai-platform-lab-509800
kubectl get storageclass
python -m scripts.deploy_grafana_gcp deploy --project ai-platform-lab-509800 --apply
```

Default storage class is standard-rwo. If it is not available or appropriate,
choose an approved class on both plan and deploy with `--storage-class NAME`.
Do not change the class of an existing PVC; migration requires a separate plan.
The workflow uses Grafana OSS 13.4.1 and Google datasource-syncer v0.19.4-gke.0,
version tags rather than signed digest attestations.

Open a new terminal and keep this private forwarding session running:

```bash
kubectl -n lsk-observability port-forward svc/lsk-grafana 3001:3000
```

Use only this trusted port-forward for the next command. Back in your repository:

```bash
python -m scripts.deploy_grafana_gcp connect --project ai-platform-lab-509800 --apply
python -m scripts.deploy_grafana_gcp verify --project ai-platform-lab-509800
```

Open http://127.0.0.1:3001 and sign in as admin. Copy the random password into
your Windows clipboard without displaying it (clear the clipboard afterwards):

```bash
kubectl -n lsk-observability get secret lsk-grafana-admin -o json | python -c 'import sys,json,base64; print(base64.b64decode(json.load(sys.stdin)["data"]["password"]).decode(),end="")' | clip.exe
```

Navigate to Dashboards > LSK and open LSK AI Platform SRE and AI FinOps
(operational estimates). Inspect the panels for live series and separately
record rendering evidence. The verifier queries scoped healthy live series
through Grafana, compares the dashboard queries with the repository, and checks
the sync CronJob. It does **not** certify every panel, signed image provenance,
notification receipt, billing invoices or production readiness. The report is
written to ~/.lsk-ai/grafana-verification.json.

To rotate the service account token (before 90 days have passed):

```bash
python -m scripts.deploy_grafana_gcp connect --project ai-platform-lab-509800 --rotate-token --apply
```

IAM binding upserts retry explicit HTTP 429/rate-limit errors at most three times, with 65-125 second delays and jitter. Permission errors are not retried. If all attempts are throttled, wait for quota recovery and rerun connect; the existing Grafana and monitoring service account are retained. Do not recreate the deployment or increase quota solely for a transient throttle.

If a sync Job fails with a metadata access-token permission denial, the IAM grant may still be propagating. After the initial connect has configured the identity and CronJob, use `python -m scripts.deploy_grafana_gcp resume --project ai-platform-lab-509800 --apply`. This checks the exact workload pool, KSA annotation and GSA binding, then retries only the known token-denial failure with bounded delays (120 and 300 seconds). It does not rewrite IAM or regenerate secrets. It stops early on terminal Job failures and reports the failed Job name without printing raw logs. If the existing CronJob has already succeeded, run verify instead.

If initialization fails, inspect the sync job status without dumping Kubernetes
Secrets or Grafana data source credentials. Verify that the project permits
Workload Identity and the two IAM bindings; do not broaden the platform
service account or create static keys. If the PVC is pending, inspect its events
and storage quota without attempting to replace application disks.
Use Grafana's Save & test for the data source and confirm alert receiver
delivery separately. Do not expose Grafana to the internet.

Reference: https://cloud.google.com/stackdriver/docs/managed-prometheus/query
