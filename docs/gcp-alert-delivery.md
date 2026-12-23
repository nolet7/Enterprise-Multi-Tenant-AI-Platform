# Cloud Monitoring notification delivery

The optional script creates a dedicated email channel and five Cloud Monitoring
PromQL alerting policies derived from the live LSK Helm Rules. These policies
form a separate Cloud Monitoring notification route; the existing Kubernetes
Rules and any existing Alertmanager routing are not changed. Avoid duplicate
paging if another receiver is already configured. Every expression is scoped
to this GKE project, region, cluster and application namespace.

Use an approved on-call mailbox. Applying live policies can send real
notifications immediately if a condition is already firing. The operator
must have permission to manage Cloud Monitoring channels and policies.
No new service account, application rollout, billing dataset, or infrastructure
rebuild is needed. No provider inference is invoked.

From the repository, with the existing Terraform state and GKE context:

```bash
python -m scripts.configure_gcp_alerts plan --project ai-platform-lab-509800
python -m scripts.configure_gcp_alerts apply --project ai-platform-lab-509800 --apply
python -m scripts.configure_gcp_alerts verify --project ai-platform-lab-509800
```

The apply phase prompts for the authorized email. If Google requires channel
verification, complete it in Cloud Monitoring then rerun apply. Existing
managed resources are reused; the script refuses conflicting addresses or
policy drift instead of overwriting them. The verify report is configuration
evidence only, saved under ~/.lsk-ai/alert-verification.json.

To perform an independent delivery test, explicitly authorize:

```bash
python -m scripts.configure_gcp_alerts test --project ai-platform-lab-509800 --apply
```

A clearly named test condition uses healthy scrape data and stops qualifying
after five minutes. It does not cause an outage. Wait for the test email
(alert delivery latency is not guaranteed). If received, record operator
attestation and remove the test policy:

```bash
python -m scripts.configure_gcp_alerts finish-test --project ai-platform-lab-509800 --received --apply
```

Only use --received if the intended recipient actually received the message.
If it did not arrive, omit --received; this also removes the test policy and
records failure to verify delivery. The separate receipt report is
~/.lsk-ai/alert-notification-receipt.json. Do not use this lab attestation as
independently audited delivery proof.

References:
- https://cloud.google.com/monitoring/promql/create-promql-alerts
- https://cloud.google.com/monitoring/support/notification-options
