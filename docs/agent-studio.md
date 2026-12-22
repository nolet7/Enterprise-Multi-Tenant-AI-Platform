# Enterprise Agent Studio & deployment console

The root URL now serves a responsive departmental Agent Studio, backed by the existing FastAPI, LangChain/LangGraph, PostgreSQL/pgvector, FinOps, provider admission and governance layer. The previous operational console remains at /workspace. This is a working declarative studio for two supported workflow templates, not a general-purpose arbitrary-code/drag-and-drop agent IDE.

## Getting started (local only)
Install requirements, start the API as in README, and optionally set APP_ACCESS_MODE=explicit to match enterprise Helm/Compose. For PostgreSQL, run the existing owner-side migration before starting the updated image; all Studio schema changes are additive. Do not give builder users the bootstrap credential.

In a second terminal with the same local BOOTSTRAP_TOKEN:
```bash
python scripts/studio_demo.py
```
This seeds a synthetic Maintenance tenant, application, document, evaluated agent, development/staging/production deployments, and separate admin/developer/viewer credentials. One-time credentials are printed to the local terminal, not stored in a file. Open http://localhost:8000 and connect with the chosen scoped token. Do not use the seed against production.

## Department lifecycle
1. Platform operator registers a tenant and issues its admin identity. Native OIDC tokens work with existing verifier/binding APIs, but interactive OAuth login/provisioning is not implemented.
2. Department admin creates developer/viewer credentials and grants application access. Production uses explicit grants; local compatibility mode retains tenant-wide application access.
3. Developer creates an application (knowledge and cost scope), ingests policy documents or queues ingestion, then creates an agent with name, instructions, approved provider/model, max output and supported workflow template.
4. Each save creates an immutable version. Select a prior version to clone/edit it; read-only preview runs saved config against current authorized knowledge using the same model policy, distributed quota, FinOps and tracing as deployment execution.
5. Define 2–5 evaluation cases including at least one evidence-bearing question with expected answer phrase and one no-evidence question. Evaluation records only case outcomes, not plaintext response content; configuration contains test questions/expected phrases. Evaluation calls may incur model costs and count toward quotas. Local-evidence is deterministic extraction, not an LLM and does not implement style instructions.
6. Successful evaluation of exact version and current knowledge revision is required for release. Promote development then staging then production. Production release and rollback require a different active tenant administrator; reviewer rechecks version, evaluation, model permission and requesting user's authorization. Deployment revisions prevent stale release/rollback races. Rejection leaves active version unchanged.
7. In Playground select environment and invoke deployed version. Viewer can run only production; direct legacy query is blocked for viewers for apps with Studio agents. Developers/admins may still use legacy development APIs intentionally. Runtime takes a snapshot of the active config for each invocation; in-flight requests can finish on prior version.
8. Grounded Q&A uses retrieval and generation. Ticket proposal template can optionally request an explicit ticket title in production by an authorized developer/admin using a stable idempotency key, and delegates to persistent LangGraph workflow and independent action approval/outbox, never auto-approves. Preview and nonproduction runs never propose tickets.
9. Rollback to a previously deployed evaluated version in the selected environment. Production rollback requires independent review; application release is a logical database-backed version switch, not a Kubernetes pod/image deployment.
10. Department admin uses Governance to see application cost totals, identity/grant management, action approvals and audit records. Monetary limits/model allowlists remain platform-operator controlled. Studio run history includes version/environment/status/latency; existing Prometheus/Grafana/LangSmith telemetry remains active. Use one application per agent when per-agent financial attribution is needed.

Knowledge documents are live application data, not immutable per-version snapshots. Each successful ingestion/delete increments a knowledge revision and invalidates release evaluation until rerun. Existing production deployments continue using the authorized current knowledge; a knowledge change does not automatically undeploy a production agent. Production-grade semantic regression datasets, document versioning and per-document ACLs remain separate future gates.

## Supported connectors and security boundaries
- The only business action template is the existing permission-gated ticket proposal with transactional outbox (real downstream connector contract/credentials required separately). No arbitrary Python, unrestricted tool calls, external URL entry or user-supplied credentials are executed by agents.
- Platform-owned model gateway and egress policy determine model availability at authoring, testing, deployment and invocation. Instructions are part of a structured prompt; fixed grounding/system instructions have precedence. Prompt instructions do not grant tool capabilities.
- All seven Studio tables have forced PostgreSQL tenant RLS. App permissions are checked at each API boundary; versions and runtime history are immutable to runtime DB role. Release/evaluation state changes are transactional under tenant lock and append audit events.
- User bearer credentials are kept in browser memory, not storage. Studio uses external JS/CSS and CSP; UI writes user content via textContent. Real company deployment still needs approved SSO flow, private ingress, TLS/WAF, secret rotation, workload identity and tested monitoring.
- Synchronous bounded evaluation may require gateway timeout tuning for external models; no asynchronous large eval scheduler or custom agent graph designer is included. Review rate/FinOps capacity before evaluating.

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
| POST /{agent}/releases | Promote or request rollback with expected revision |
| POST /{agent}/releases/{rid}/review | Independent production approval/rejection |
| POST /{agent}/run | Invoke active environment version |

## Verification
The full Python suite passed 65/65 tests on migrated local PostgreSQL/pgvector, including Studio lifecycle and original resilience/FinOps tests (SQLite-only run passed with PostgreSQL cases skipped). Test scenarios include failed/stale evaluation, production approval separation, revoked requester, rollback, tenant/grant boundaries, approved model rechecks, preview and idempotent ticket proposals. JavaScript passed Node syntax checking. The UI browser smoke script is wired into GitHub CI; local execution was blocked because the Chromium binary was unavailable and its download denied. Live browser CI, live GCP deployment, actual cloud billing and live provider/connector use are not claimed. Use a disposable environment to execute scripts/studio_browser_smoke.py with Playwright Chromium installed.
