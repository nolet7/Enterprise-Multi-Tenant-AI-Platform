# Disposable local resilience acceptance

This opt-in workflow uses Docker Desktop on the workstation, not the existing
GKE cluster or Cloud SQL instance. It builds the checkout into a new randomly
named Compose project, migrates an isolated pgvector database, runs two
independent Uvicorn server processes on internal loopback ports, exercises the
existing synthetic retrieval and cross-tenant load harness, then stops writers
and restores a logical PostgreSQL snapshot into a new database inside that
same disposable PostgreSQL instance. It checks table counts and forced RLS.

The Compose network is internal; no host ports are published, no cloud keys
or production environment settings are copied, and the test uses local
evidence only. It does not need the application's port-forward, Azure/GCP
credentials, OpenRouter key, or Python dependencies beyond the standard
library on the workstation. Docker Desktop must be running and able to
download/build the image. Resource use is local CPU, disk, memory and download
bandwidth. The pgvector base uses a major-version tag, not a signed digest.
Do not interpret this local measurement as production capacity, managed
Cloud SQL recovery time, live-write RPO, failover or a real GCP restore.

```bash
python -m scripts.run_isolated_resilience plan
python -m scripts.run_isolated_resilience run --apply
```

Default illustrative thresholds: 30-second actual minimum duration, at least
5 requests/second, p95 no more than 1000 ms and p99 no more than 2000 ms,
20 synthetic tenants, 8 concurrent requests, request cap 100000.
Review and adjust these before applying if workstation constraints differ.
A truncated or unsuccessful test fails the gate rather than passing it.
These thresholds are not a production SLO.

Only uniquely named resources created by the run are cleaned up in a finally
block, including the database volume and test image. If the workstation is
interrupted, the report names the isolated project when cleanup could run;
inspect Docker Desktop and remove only the matching lskdrill project.
The generated temporary Compose file contains random local-only credentials
and is automatically removed when the process exits normally; restrict local
temporary-file and Docker access.

Evidence is saved outside Git at ~/.lsk-ai/resilience-local.json with measured
latency, throughput, response results, snapshot/restore counts, RLS checks and
cleanup status. A failed run still saves observations where possible. The
existing GKE platform, Grafana, alert policies and tenant credentials are
unmodified. Managed cloud recovery, sustained representative capacity and
rollback still require separately authorized tests.
