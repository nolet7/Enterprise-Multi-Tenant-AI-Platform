# Automated departmental delivery and recovery

Use these commands in the private lab with the local authorized port-forward running. Prerequisites: onboarded departments, private role-scoped credential records, and ingested synthetic policy library for new agents. No external cron, scheduler, infrastructure change or public ingress is created.

## 1. Reconcile all departments
```bash
python -m scripts.automate_department_delivery prepare --apply
```
Current production releases are left unchanged even if newer drafts exist. Missing agents are created using the manifest/local-evidence after policy and model preflight; a differing preexisting draft without a production release is refused. Existing pending production requests are preserved without rerunning evaluation. For stale production knowledge, retain the exact previously deployed spec and reuse a matching latest version or clone forward, evaluate, run development/staging smoke tests and request production review. Never silently approve production or promote an unrelated newer draft. The stale-production flow uses the model already in production, which may incur external inference charges. Suites larger than five cases require separate queued evaluation. A failure stops subsequent work; inspect status, resolve the issue and rerun. No automatic retries of ambiguous writes.

Optional: `--department risk` (repeat to select multiple) for a scoped run. Without selection all eight departments are included.

## 2. Discover eligible production approvals
```bash
python -m scripts.automate_department_delivery review-plan
```
This is read-only to the API and saves a private, expiring review plan at `~/.lsk-ai/department-release-review.json`. It captures exact department, application, requester/admin IDs, release IDs/versions, knowledge and deployment revisions, evaluated immutable spec, specification hash, model and evaluation sequence/results. Open the local plan and review the actual specifications and outcomes before proceeding. It may contain instructions and test questions; keep it private. No token is saved. If there are no pending releases, no approval is necessary. Running approve with a valid, unexpired empty plan is a successful no-op (exit code 0); malformed or expired plans still fail.

## 3. Explicit administrator batch approval
```bash
python -m scripts.automate_department_delivery approve --apply
```
Run only after reviewing the saved plan. The selected departments are bound to that plan. The plan expires after 30 minutes. The CLI checks the whole batch before any approval, then rechecks each release and uses the separate tenant administrator credential with existing server-side release validation. It never auto-approves during developer preparation. A batch is not an atomic database transaction across departments; if one approval fails, inspect statuses and generate a new plan for remaining releases. Server revalidates the original release pin. The same lab operator holding both roles demonstrates application-level role separation, not two independent people. Real company deployments should restrict administrator credentials to distinct authorized human approvers.

## 4. Consolidated production and isolation verification
```bash
python -m scripts.automate_department_delivery verify --apply
```
This invokes each actual production agent using the scoped viewer credential, validates its deployed test suite, then repeats the directed document-list isolation matrix (56 denials for eight departments). It may incur model charges for agents using external routes. A targeted command checks only the selected departments. Evidence is functional, not performance, disaster-recovery, or complete security certification.

Use the lower-level CLI for explicit rejection, custom draft changes, or exact-version reviews: [department-agent-release.md](department-agent-release.md).
