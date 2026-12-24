# Independent milestone review worksheet

This file is a blank process template. Copy to a private evidence location
and complete with observed facts only. It cannot itself satisfy a gate.

- Project:
- Exact deployed release SHA and image digest:
- Review date and change reference:
- Operator:
- Independent reviewer:
- Scope and environment:
- Evidence paths under ~/.lsk-ai (including SHA256):
- Technical result and limitations:
- Unresolved findings and exceptions:
- Remediation owner and due date:
- Decision (accepted / rejected / pending):
- Reviewer confirmation:

## Required evidence by gate

- **Live SSO:** browser login; tenant-role mapping; cross-tenant denials;
  fresh login disablement; existing token behavior and actual platform grant
  revocation; trusted TLS.
- **Billing:** real export rows; complete, scoped provider invoice references;
  variances; finance reviewer decision.
- **Capacity:** sustained signed-image workload; latency/throughput objectives;
  noisy tenant isolation; database, CPU, memory, HPA telemetry and saturation.
- **Managed recovery:** backup restoration and data integrity; PITR boundary;
  failover; approved RTO/RPO; measured application availability and actual
  write loss (control-plane interval is not the application RTO).
- **Security:** reviewed threat model; exact-release scanner results and
  disposition; authorization; prompt/tool boundaries; retention/residency;
  authorized penetration review.
- **Rollback:** synthetic agent rollback; compatible image rollback;
  migration forward/backward compatibility and approved maintenance procedure;
  stale knowledge/re-evaluation; independent approval.

Record acceptance using scripts.record_enterprise_review only after actual
review. Its check names and artifact hashes are authoritative. See
scripts.deploy_enterprise governance and the generated review-checklist.json.
