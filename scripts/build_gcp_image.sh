#!/usr/bin/env bash
# Explicit push, immutable commit-tagged architecture-specific build.
set -Eeuo pipefail
umask 077
cd "$(dirname "${BASH_SOURCE[0]}")/.."
if [[ "${1:-}" != "--apply" ]]; then
  echo "Dry run. Run with --apply to build and push current Git commit to Terraform Artifact Registry."
  exit 0
fi
for bin in docker terraform gcloud git; do command -v "$bin" >/dev/null || { echo "Missing $bin" >&2; exit 1; }; done
[[ -z "$(git status --porcelain)" ]] || { echo "Commit tracked changes before building" >&2; exit 1; }
project=$(terraform -chdir=infra/gcp output -raw project_id)
image=$(terraform -chdir=infra/gcp output -raw image_repository)
tag=$(git rev-parse HEAD)
gcloud auth configure-docker "${image%%/*}" --quiet
docker buildx build --platform linux/amd64 --push --tag "$image:$tag" .
digest=$(gcloud artifacts docker images describe "$image:$tag" --project="$project" --format='value(image_summary.digest)')
[[ "$digest" =~ ^sha256:[0-9a-f]{64}$ ]] || { echo "Unable to verify published image digest" >&2; exit 1; }
mkdir -p "$HOME/.lsk-ai"
printf '%s\n' "$digest" > "$HOME/.lsk-ai/release-digest"
echo "Image: $image@$digest"
echo "Saved verified digest to $HOME/.lsk-ai/release-digest"
