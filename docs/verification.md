# Verification evidence

Executed in the build environment with Python 3.12:
- `python -m unittest discover -s tests -v`: 14 passed, 0 failures.
- `python -m evaluation.run`: 5/5 expected top-1/no-match outcomes on the supplied synthetic fixture; no generalization claim.
- Local Uvicorn instance + `python scripts/demo.py`: tenant creation, developer identity, application, document ingestion, evidence return, cross-tenant HTTP 404 and independent approval produced a synthetic ticket.
- Local Uvicorn instance + `python scripts/mcp_demo.py`: actual stdio protocol initialization, discovery, evidence retrieval and pending ticket proposal; no approval tool exposed.

Not executed: live OIDC provider, paid model endpoint, cloud provisioning, Terraform validation, Helm lint, Docker image build, Kubernetes deployment, GitHub Actions remote runs, performance/load/security certification. The OIDC tests use real signed JWTs with a controlled in-process signing-key fixture. The local provider returns evidence, not a generative model answer. There is no client production claim.
