# Enterprise Risk Management workspace (non-manufacturing reference)

The platform's active reference departments are HR, Finance, Enterprise Risk Management, IT/SRE, Procurement, Legal/Compliance, Customer Service and Business Operations. The risk application is **Risk Intelligence**, and its draft agent is **Enterprise Risk Copilot**.

The use case is a fictional financial-services/enterprise risk policy assistant: incident reporting, risk ownership, control requirements and escalation. It answers from authorized documents, abstains when unsupported and leaves risk acceptance, legal determinations and operational decisions to humans. The synthetic one-business-day deadline is a test fixture, not a regulatory requirement.

## Existing private lab migration

This is an additive tenant cutover. It deliberately does not rename or delete the former Maintenance tenant, move its documents to a different tenant, revoke its users, release its financial holds or remove its records. It remains historical until reviewed and retired by the operator. A pre-existing legacy worker is supported to avoid breaking existing job recovery; no new legacy tenant or worker is created by standard onboarding. Reconcile historical cost events separately and review subscriptions, identities and retention before intentional teardown.

1. Pull the branch; keep private port-forward running. Add only the new risk tenant and application using the existing onboarding directory:

   ```bash
   BOOTSTRAP_TOKEN="$(gcloud secrets versions access latest --secret=lsk-ai-bootstrap --project=ai-platform-lab-509800)" python scripts/onboard_departments.py --department risk --apply
   ```

   If the risk credential record exists, the script refuses to recreate it. Inspect partial onboarding before any retry.

2. For private lab login only, bind the new risk users without resetting other departmental sessions:

   ```bash
   BOOTSTRAP_TOKEN="$(gcloud secrets versions access latest --secret=lsk-ai-bootstrap --project=ai-platform-lab-509800)" python scripts/configure_lab_passwords.py --department risk
   ```

   Enter an approved 8–128 character developer/viewer password at the hidden prompt. The unique administrator password is saved in the existing private administrator-password file. Never reuse lab passwords for real enterprise access.

3. Configure risk-specific budgets. The optional flag grants external processing for the lab model; without it, model policies remain unchanged:

   ```bash
   BOOTSTRAP_TOKEN="$(gcloud secrets versions access latest --secret=lsk-ai-bootstrap --project=ai-platform-lab-509800)" python scripts/configure_department_budgets.py --department risk --approve-openrouter --apply
   ```

4. Seed a synthetic document and draft agent version 1. The optional evaluate flag calls the selected model; no environment release is submitted:

   ```bash
   python -m scripts.seed_risk_agent --model openrouter-gemini-flash-lite --evaluate --apply
   ```

   Alternatively choose `local-evidence` for free local extraction. A repeat command detects an existing matching agent and refuses to alter its knowledge/version or deploy it.

5. Sign in as `risk-developer`; review the Risk Intelligence workspace, evaluation and preview. Promote development and staging, submit production and obtain an independent approval from `risk-admin`. Test production as `risk-viewer`.

6. Rebuild and deploy the branch as in the completion runbook to update default UI examples. Generate Terraform worker variables from active departments; if an existing file contains a legacy worker, preserve it until an explicitly reviewed retirement. Worker-only cutover still requires all eight active departments. Enable LangSmith for risk only after external policy and metadata configuration are authorized.

If retiring the old lab workload, first finish or intentionally dispose of its pending ingestion, workflow, approvals and financial reconciliation. A bootstrap operator can disable its external model policy with the existing policy API; retention/access revocation and subscription retirement must be reviewed independently. No destructive migration is performed by the new scripts.
