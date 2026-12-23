# LSK fictional enterprise policy library

24 plain-text Markdown documents across the eight reference departments. All policies are synthetic demo fixtures, not actual corporate, statutory, employment, financial or regulatory policies. No manufacturing use case or real personal data is included.

Each policy has a stable ID, version, owner, scope, escalation and human-approval boundaries. The manifest maps each document to the correct onboarded application and supplies one grounded test per policy and one no-evidence test per department.

| Department | Application | Documents |
| --- | --- | --- |
| [hr](./hr/) | Employee Policy Assistant | 3 |
| [finance](./finance/) | Financial Analysis | 3 |
| [risk](./risk/) | Risk Intelligence | 3 |
| [it-sre](./it-sre/) | Incident Management | 3 |
| [procure](./procure/) | Supplier Intelligence | 3 |
| [legal](./legal/) | Compliance Assistant | 3 |
| [support](./support/) | Customer Support | 3 |
| [ops](./ops/) | Operations Intelligence | 3 |

## Manual ingestion
1. Sign in as the corresponding department developer. Open the existing application.
2. In Knowledge base or the legacy workspace, copy the Markdown document text and use the manifest title verbatim.
3. Choose Queue ingestion. Wait for the job to complete and confirm its title in the document list.
4. Use the manifest's questions to verify retrieval via local-evidence and record outcomes. The expected phrase is a fixture, not proof that every retrieval will pass.
5. Build or update the agent and evaluate against the resulting knowledge revision before promotion. Production changes need independent administrator approval.

## Batch ingestion (local authorized port-forward)
From the repo root, with port-forward on 127.0.0.1:8000:

```bash
python -m scripts.ingest_policy_library --department hr
python -m scripts.ingest_policy_library --department hr --apply
python -m scripts.ingest_policy_library --department hr --status
```

The default command is a dry run and does not contact the API. Apply uses the selected department's developer bearer credential from the existing private onboarding record, never the bootstrap credential. It verifies application identity, uses the asynchronous batch endpoint, skips known document titles and active jobs, and never retries writes automatically. Failed, conflicting, or ambiguous jobs require manual review. Run one ingestion operation per department at a time; title matching is not server-side idempotency or byte-level verification.

**Release safety:** Applying to any application containing an agent is refused by default. Even a new document changes the knowledge revision and may suspend an existing deployment until reevaluated and refreshed. Only use `--allow-knowledge-change` during an explicitly reviewed maintenance window with recovery and independent production approval planned. Risk already has a synthetic policy in some labs; this library preserves its established one-business-day deadline but adding these documents is optional. No policy file is installed automatically by Git pull or Helm.

No external model approvals, users, agent versions, releases, budgets, or infrastructure are modified by the importer. Credentials stay outside Git. The platform may have separately configured embedding costs. No real company data should be used in the private demo.
