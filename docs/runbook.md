# Development runbook
- /healthz verifies process liveness and /readyz checks SQLite connectivity.
- A 401 indicates missing, invalid or revoked credentials; a 403 means role or bootstrap denial; a scoped missing resource returns 404.
- 429 means daily quota is exhausted. Usage resets by UTC day; failed provider calls retain reserved units conservatively.
- 503 means an external provider failed. Check server-side provider URL, credentials and availability. No fallback is silently attempted.
- Pending approvals expire after 15 minutes; repeated approval returns the same synthetic ticket.
- For a consistent backup, stop the single-instance service and copy the database file or use SQLite's backup API. Restore only into isolated development first.
- Rotate a credential by creating a replacement identity then revoking the previous ID. Keep the bootstrap token private and unset it after onboarding if no additional tenants are needed.
- Do not deploy this development profile to the public Internet. TLS and network access controls are not implemented.
