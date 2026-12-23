# Enterprise Agent Studio & deployment console

The root URL now serves a responsive departmental Agent Studio, backed by the existing FastAPI, LangChain/LangGraph, PostgreSQL/pgvector, FinOps, provider admission and governance layer. The previous operational console remains at /workspace. This is a working declarative studio for two supported workflow templates, not a general-purpose arbitrary-code/drag-and-drop agent IDE.

## Getting started (local only)
Install requirements, start the API as in README, and optionally set APP_ACCESS_MODE=explicit to match enterprise Helm/Compose. For PostgreSQL, run the existing owner-side migration before starting the updated image; all Studio schema changes are additive. Do not give builder users the bootstrap credential.

In a second terminal with the same local BOOTSTRAP_TOKEN:
```bash
python scripts/studio_demo.py
```
This seeds a synthetic Enterprise Risk tenant, application, document, evaluated agent, development/staging/production deployments, and separate admin/developer/viewer credentials. One-time credentials are printed to the local terminal, not stored in a file. Open http://localhost:8000 and connect with the chosen scoped token. Do not use the seed against production.

## Department lifecycle
1. Platform operator registers a tenant and issues its admin identity. Native OIDC tokens work with existing verifier/binding APIs. Optional browser SSO uses Authorization Code with PKCE against an approved public client; tenant identity bindings are still managed by the platform administrator.
2. Department admin creates developer/viewer credentials and grants application access. Production uses explicit grants; local compatibility mode retains tenant-wide application access.
3. Developer creates an application (knowledge and cost scope), ingests policy documents or queues ingestion, then creates an agent with name, instructions, approved provider/model, max output and supported workflow template.
4. Each save creates an immutable version. Select a prior version to clone/edit it; read-only preview runs saved config against current authorized knowledge using the same model policy, distributed quota, FinOps and tracing as deployment execution.
5. Define 2–20 evaluation cases (up to five synchronously; larger suites use the durable evaluation queue) including at least one evidence-bearing question with expected answer phrase and one no-evidence question. Evaluation records only case outcomes, not plaintext response content; configuration contains test questions/expected phrases. Evaluation calls may incur model costs and count toward quotas. Local-evidence is deterministic extraction, not an LLM and does not implement style instructions.
6. Successful evaluation of exact version and current knowledge revision is required for release. Promote development then staging then production. Production release and rollback require a different active tenant administrator; reviewer rechecks version, evaluation, model permission and requesting user's authorization. Deployment revisions prevent stale release/rollback races. Rejection leaves active version unchanged.
7. In Playground select environment and invoke deployed version. Viewer can run only production; direct legacy query is blocked for viewers for apps with Studio agents. Developers/admins may still use legacy development APIs intentionally. Runtime takes a snapshot of the active config for each invocation; in-flight requests can finish on prior version.
8. Grounded Q&A uses retrieval and generation. Ticket proposal template can optionally request an explicit ticket title in production by an authorized developer/admin using a stable idempotency key, and delegates to persistent LangGraph workflow and independent action approval/outbox, never auto-approves. Preview and nonproduction runs never propose tickets.
9. Rollback to a previously deployed evaluated version in the selected environment. Production rollback requires independent review; application release is a logical database-backed version switch, not a Kubernetes pod/image deployment.
10. Department admin uses Governance to see application cost totals, identity/grant management, action approvals and audit records. Monetary limits/model allowlists remain platform-operator controlled. Studio run history includes version/environment/status/latency; existing Prometheus/Grafana/LangSmith telemetry remains active. Use one application per agent when per-agent financial attribution is needed.

Knowledge documents are live application data, not immutable per-version snapshots. Each successful ingestion/delete increments a knowledge revision and invalidates release evaluation until rerun. Existing releases pin the evaluated knowledge revision and fail closed if current knowledge changes. Reevaluate and request a refresh release through the environment pipeline. Pre-upgrade deployments also require reevaluation and refresh before invocation. This is a safety boundary, not immutable document snapshots: changing live knowledge can interrupt service until refresh. Use separate apps for different document access boundaries; per-document ACLs and zero-downtime immutable knowledge snapshots are not implemented.

## Supported connectors and security boundaries
- The only business action template is the existing permission-gated ticket proposal with transactional outbox (real downstream connector contract/credentials required separately). No arbitrary Python, unrestricted tool calls, external URL entry or user-supplied credentials are executed by agents.
- Platform-owned model gateway and egress policy determine model availability at authoring, testing, deployment and invocation. Instructions are part of a structured prompt; fixed grounding/system instructions have precedence. Prompt instructions do not grant tool capabilities.
- All nine Studio tables have forced PostgreSQL tenant RLS. App permissions are checked at each API boundary; versions and runtime history are immutable to runtime DB role. Release/evaluation state changes are transactional under tenant lock and append audit events.
- User bearer credentials are kept in browser memory, not storage. Studio uses external JS/CSS and CSP; UI writes user content via textContent. Real company deployment still needs approved SSO flow, private ingress, TLS/WAF, secret rotation, workload identity and tested monitoring.
- The bounded synchronous path may require gateway timeout tuning. The evaluation queue persists each case outcome and resumes via the existing worker (run `python -m scripts.ingestion_worker` with the required scoped tenant worker credentials; see resilience guide). Review rate/FinOps capacity before evaluating. No arbitrary graph designer is included.

## Agent Studio API
All paths below are relative to /v1/apps/{aid}/agents.
| Method/path | Operation |
|---|---|
| GET / | List accessible agents (viewer only published) |
| POST / | Create agent and version 1 |
| GET /{agent} | Version/deployment/release/run history for builders |
| POST /{agent}/versions | Create immutable version |
| GET /{agent}/versions/{n} | Read config/latest evaluation |
| POST /{agent}/versions/{n}/preview | Read-only draft invocation |
| POST /{agent}/versions/{n}/evaluate | Persist evaluation outcome |
| POST /{agent}/versions/{n}/evaluation-jobs | Queue a durable evaluation |
| POST /{agent}/releases | Promote, refresh or request rollback with expected revision |
| POST /{agent}/releases/{rid}/review | Independent production approval/rejection |
| POST /{agent}/run | Invoke active environment version |

## Optional browser SSO
Configure the existing verifier (OIDC_ISSUER, OIDC_AUDIENCE, OIDC_JWKS_URL) and the five OIDC_BROWSER_* variables listed in .env.example. For Helm, supply them through an approved extraEnvFrom Secret/ConfigMap. Register the exact HTTPS callback URL (Studio root), public client with S256 PKCE and token endpoint CORS for the Studio origin. Require a signed access token with the configured issuer/audience; bind subject and tenant using the existing administrative identity API. No client secret belongs in the browser. The token lives in memory and local disconnect clears it; federated IdP logout and automatic user provisioning are not supported. Test this against your own IdP before enabling production access.

## Verification
See [production readiness](production-readiness.md) for local verification and environment-dependent acceptance gates. The browser smoke exercises the real Studio UI on a disposable API; never run the seed or smoke against production.

## Onboard reference departments in the deployed sandbox
With the authorized GKE service port-forward running on 127.0.0.1:8000, run `python scripts/onboard_departments.py` for a dry run. Then supply the bootstrap credential via BOOTSTRAP_TOKEN or the interactive prompt and run `python scripts/onboard_departments.py --apply`. Creates eight separate departmental tenants, admin/developer/viewer identities, one application per tenant, and verifies developer/viewer access. Credentials are saved outside the repository in `~/.lsk-ai/department_credentials` (restrict NTFS ACLs on Windows). The output directory is an intentional one-time guard; do not rerun blindly after a partial failure. This creates workspaces, not deployed agents or tenant-specific Pub/Sub workers. See resilience guide for tenant-worker provisioning. Never commit credential files.


## Private sandbox username/password sign-in
For a disposable GKE sandbox accessed only by local Kubernetes port-forward, use the optional `deploy/gcp/lab-password.values.yaml` profile with the new image. It is OFF by default; do not expose a deployment using this profile to public ingress or real employee data. OIDC remains the enterprise authentication option.

After migration/deployment, run `python scripts/configure_lab_passwords.py` with the bootstrap credential in BOOTSTRAP_TOKEN and a private lab initial developer/viewer password in LAB_USER_PASSWORD (or interactive prompts). It binds usernames such as `risk-developer` and `risk-viewer` to the existing tenant identities. Administrative usernames receive unique generated passwords stored in the private credential directory's `lab_admin_passwords.json`. Never use a shared administrator password. Passwords are not stored in the repository or database in plaintext; the private operator credential file must be access-restricted. Rerunning the binding script resets password sessions, not application grants. Password sessions expire after one hour, sign-out revokes the session, password rebinding invalidates prior sessions, and account/aggregate sign-in limits are shared across replicas. Existing token and OIDC access are preserved. Disabling the configuration rejects password-session authentication. This is a sandbox convenience, not production identity lifecycle, MFA or self-service password reset.
