#!/usr/bin/env bash
# Requires a reviewed Terraform apply, configured Secret Manager versions and a pushed image digest.
set -Eeuo pipefail
umask 077
cd "$(dirname "${BASH_SOURCE[0]}")/.."
for bin in terraform gcloud kubectl helm python; do command -v "$bin" >/dev/null || { echo "Missing $bin" >&2; exit 1; }; done
digest="${1:-}"
[[ "$digest" =~ ^sha256:[0-9a-f]{64}$ ]] || { echo 'Usage: scripts/deploy_gcp.sh sha256:<64 hex>' >&2; exit 2; }
tf_dir=infra/gcp
if [[ "${2:-}" == "--sandbox" ]]; then
  tf_dir=infra/sandboxes/resilience
  [[ -z "${PLATFORM_VALUES_FILE:-}" ]] || { echo "Sandbox refuses external Helm overrides" >&2; exit 1; }
elif [[ -n "${2:-}" ]]; then
  echo "Unknown deploy option" >&2; exit 2
fi
tf() { terraform -chdir="$tf_dir" output -raw "$1"; }
project=$(tf project_id)
region=$(tf region)
cluster=$(tf cluster_name)
ns=$(tf namespace)
repo=$(tf image_repository)
connection=$(tf sql_connection_name)
ingestion_topic=$(tf ingestion_topic)
runtime_sa=$(tf runtime_service_account)
migration_sa=$(tf migration_service_account)
if [[ "$tf_dir" == "infra/sandboxes/resilience" ]]; then
  [[ "$project" == lsk-drill-* && "$cluster" == lsk-drill-capacity && "$ns" == lsk-drill-capacity ]] || { echo "Unsafe sandbox state" >&2; exit 1; }
  [[ "$(gcloud projects describe "$project" --format='value(labels.lsk-purpose)')" == "disposable-resilience" ]] || { echo "Sandbox project label missing" >&2; exit 1; }
fi
chart=deploy/helm/lsk-platform
args=(-f deploy/gcp/values.yaml)
if [[ -n "${PLATFORM_VALUES_FILE:-}" ]]; then args+=(-f "$PLATFORM_VALUES_FILE"); fi
args+=(--set-string "ingestion.topic=$ingestion_topic" --set-string "image.repository=$repo" --set-string "image.digest=$digest" --set-string "cloudSql.connectionName=$connection")
# Validate rendered numeric environment variables before changing cloud resources.
helm template lsk-platform "$chart" --namespace "$ns" "${args[@]}" --show-only templates/scale-config.yaml | python scripts/check_scale_config.py
# Avoid deploying into an unrelated current context.
gcloud container clusters get-credentials "$cluster" --region "$region" --project "$project"
context="gke_${project}_${region}_${cluster}"
[[ "$(kubectl config current-context)" == "$context" ]] || { echo 'Unexpected kubectl context' >&2; exit 1; }
k() { kubectl --context "$context" -n "$ns" "$@"; }
kubectl --context "$context" create namespace "$ns" --dry-run=client -o yaml | kubectl --context "$context" apply -f -
if [[ "$tf_dir" == "infra/sandboxes/resilience" ]]; then
  kubectl --context "$context" label namespace "$ns" lsk-purpose=disposable-capacity --overwrite
fi
for kind in runtime migration; do
  sa="$runtime_sa"
  [[ "$kind" == runtime ]] || sa="$migration_sa"
  k create serviceaccount "lsk-$kind" --dry-run=client -o yaml | k apply -f -
  k annotate serviceaccount "lsk-$kind" "iam.gke.io/gcp-service-account=$sa" --overwrite
done
tmp=$(mktemp -d)
cleanup() { rm -rf "$tmp"; }
trap cleanup EXIT
# Read passwords out of Secret Manager into chmod-protected files; never print them or pass them in CLI args.
for key in db-owner db-app bootstrap; do
  id=$(terraform -chdir="$tf_dir" output -json secret_ids | python -c 'import json,sys;print(json.load(sys.stdin)[sys.argv[1]])' "$key")
  gcloud secrets versions access latest --project "$project" --secret "$id" --out-file "$tmp/$key"
done
python - "$tmp" <<'PYCODE'
import pathlib, re, sys
p = pathlib.Path(sys.argv[1])
values = {k:(p/k).read_text().strip() for k in ("db-owner","db-app","bootstrap")}
if any(not re.fullmatch(r"[0-9a-fA-F]{64}", v) for v in values.values()):
    raise SystemExit("Expected 64-character hex values in Secret Manager")
(p/"owner-url").write_text("postgresql://postgres:"+values["db-owner"]+"@127.0.0.1:5432/platform?sslmode=disable")
(p/"runtime-url").write_text("postgresql://lsk_app:"+values["db-app"]+"@127.0.0.1:5432/platform?sslmode=disable")
(p/"db-app").write_text(values["db-app"])
(p/"bootstrap").write_text(values["bootstrap"])
PYCODE
# The operator's Kubernetes privileges must be restricted. Use server-side apply to avoid last-applied copies.
k create secret generic lsk-migration-secrets --from-file=migration-database-url="$tmp/owner-url" --from-file=database-app-password="$tmp/db-app" --dry-run=client -o yaml | k apply --server-side -f -
# A fixed job name prevents accidental parallel migrations. An unfinished job must be reviewed.
if k get job lsk-platform-migrate >/dev/null 2>&1; then
  [[ "$(k get job lsk-platform-migrate -o jsonpath='{.status.succeeded}')" == "1" ]] || { echo 'Previous migration job requires operator review' >&2; exit 1; }
  k delete job lsk-platform-migrate --wait=true
fi
helm template lsk-platform "$chart" --namespace "$ns" "${args[@]}" --set cloudSql.migration.enabled=true --show-only templates/gcp-migration.yaml | k create -f -
if ! k wait --for=condition=complete job/lsk-platform-migrate --timeout=650s; then
  echo "Migration failed; inspect job and proxy logs. Runtime not deployed." >&2
  exit 1
fi
k logs job/lsk-platform-migrate -c migrate
k delete secret lsk-migration-secrets
k create secret generic lsk-platform-secrets --from-file=database-url="$tmp/runtime-url" --from-file=bootstrap-token="$tmp/bootstrap" --dry-run=client -o yaml | k apply --server-side -f -
helm upgrade --install lsk-platform "$chart" --kube-context "$context" --namespace "$ns" "${args[@]}" --atomic --wait --timeout 10m
k rollout status deployment/lsk-platform --timeout=5m
k get pods,svc,hpa,pdb
echo "Access privately: kubectl --context $context -n $ns port-forward svc/lsk-platform 8000:8000"

