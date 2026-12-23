# Manifest-driven departmental agent delivery

Private lab only. Run from the repository root with the existing authorized local port-forward. All policy documents are fictional. The CLI never changes tenant identity bindings, external-model permissions, budgets, documents, Kubernetes or Terraform.

## Prepare the policy library
Use [policy ingestion](../knowledge/policies/README.md) for each selected department. Wait for each required versioned document title to be present.

## Review an offline plan for the remaining departments
```bash
python -m scripts.release_department_agents plan --department hr --department finance --department it-sre --department procure --department legal --department ops
```

## Submit the batch
```bash
python -m scripts.release_department_agents submit --department hr --department finance --department it-sre --department procure --department legal --department ops --apply
```
This checks inventory and approved model for all selected tenants before writes. It uses each department developer credential, creates a missing agent, evaluates the manifest's three grounded and one no-evidence cases, promotes development, runs smoke tests, promotes staging and smoke tests, then requests a pending production release. Default local-evidence performs extraction and does not incur external LLM inference charges. Optional `--model openrouter-gemini-flash-lite` requires preexisting departmental approval and budget; it can incur inference charges.

A failure stops processing the batch. Inspect `status` before retrying. Known matching pending releases are not resubmitted; already-current environments are not promoted again. Runtime smoke tests may be repeated. Existing differing agent specifications are not overwritten unless explicitly requesting `--update-existing`, which creates a new immutable version and does not automatically approve production. Do not use that flag casually for Risk or Support with established releases. The title inventory preflight is not equivalent to cryptographic verification of stored document contents. The platform rechecks evaluation/knowledge revision server-side. No client-side lock or automatic retry of uncertain writes is added.

## Independently review the exact release
List status:
```bash
python -m scripts.release_department_agents status --department hr
```
Read the version and pending release ID. An authorized department administrator reviews and explicitly runs:
```bash
python -m scripts.release_department_agents review --department hr --release-id EXACT_ID --version 1 --apply
```
Use the actual version (not necessarily 1). This uses the saved admin credential distinct from the developer identity. It does not prove that two separate people used the credentials in the private lab; real production requires separated access and human review. Optional `--decision reject` rejects the exact pending release. Repeat independently for each department. There is intentionally no bulk approval command.

## Validate actual production
```bash
python -m scripts.release_department_agents verify --department hr --department finance --department it-sre --department procure --department legal --department ops --apply
```
Viewer tests run the *actual deployed immutable version* and compare evidence presence and expected phrase. This is a small functional fixture suite, not performance, security or production certification. Verify existing Risk and Support separately if desired, without updating them.

## Repeat cross-tenant document-list isolation
```bash
python -m scripts.verify_tenant_isolation
```
Eight viewers test access to their own app, then the 56 directed cross-department document-list requests must be blocked (403/404). Other errors fail the test rather than count as isolation evidence. This does not test all API paths or adversarial RAG leakage.

## Offline tests
```bash
python -m unittest discover -s tests -p test_department_release_cli.py -v
```
