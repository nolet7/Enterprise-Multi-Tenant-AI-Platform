#!/usr/bin/env bash
# Opt-in configuration-only deployment. Existing Helm settings and digest are retained.
set -Eeuo pipefail
umask 077
cd "$(dirname "${BASH_SOURCE[0]}")/.."
case "${1:-}" in
  "") echo "Dry run: merge OpenRouter route and rate card, sync existing Secret Manager key, upgrade current Helm release with its existing image. Run with --apply to perform changes."; exit 0 ;;
  --apply) ;;
  *) echo "Usage: bash scripts/setup_llm_gcp.sh [--apply]" >&2; exit 2 ;;
esac
for bin in terraform gcloud kubectl helm python; do command -v "$bin" >/dev/null || { echo "Missing $bin" >&2; exit 1; }; done
tf() { terraform -chdir=infra/gcp output -raw "$1"; }
project=$(tf project_id)
region=$(tf region)
cluster=$(tf cluster_name)
ns=$(tf namespace)
context="gke_${project}_${region}_${cluster}"
[[ "$(kubectl config current-context)" == "$context" ]] || { echo "Select $context first" >&2; exit 1; }
k() { kubectl --context "$context" -n "$ns" "$@"; }
h() { helm --kube-context "$context" --namespace "$ns" "$@"; }
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
h get values lsk-platform -o json > "$tmp/values.json"
k get configmap lsk-ai-model-routes --ignore-not-found -o json > "$tmp/configmap.json"
python scripts/llm_config.py "$tmp"
helm template lsk-platform deploy/helm/lsk-platform --namespace "$ns" -f "$tmp/merged.json" --show-only templates/scale-config.yaml | python scripts/check_scale_config.py
helm lint deploy/helm/lsk-platform -f "$tmp/merged.json"
# Read the key through a pipe, not a command argument, local file, or terminal output.
gcloud secrets versions access latest --project "$project" --secret "${OPENROUTER_SECRET_ID:-lsk-ai-openrouter}" |
  python -c 'import sys,json,base64; key=sys.stdin.buffer.read().strip(); assert key and not any(c in b" \t\r\n" for c in key), "Invalid provider secret"; print(json.dumps({"apiVersion":"v1","kind":"Secret","metadata":{"name":"lsk-ai-provider"},"type":"Opaque","data":{"OPENROUTER_API_KEY":base64.b64encode(key).decode()}}))' |
  k apply --server-side -f -
k create configmap lsk-ai-model-routes --from-file=MODEL_ROUTES_JSON="$tmp/routes.json" --dry-run=client -o yaml | k apply -f -
h upgrade lsk-platform deploy/helm/lsk-platform --reset-values -f "$tmp/merged.json" --atomic --wait --timeout 10m
# Environment variables do not refresh on a Secret/ConfigMap update alone.
k rollout restart deployment/lsk-platform
k rollout status deployment/lsk-platform --timeout=5m
k get pods
echo "OpenRouter configured. Reconnect private port-forward if needed; approve tenant policy separately."
