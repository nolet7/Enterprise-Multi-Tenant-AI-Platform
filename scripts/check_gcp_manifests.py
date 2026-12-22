"""Offline invariant checks for Helm-rendered deployment manifests."""
import sys
from pathlib import Path
import yaml


def documents(path):
    return {d["kind"]: d for d in yaml.safe_load_all(Path(path).read_text()) if d}


def main():
    local, gcp, migration = map(documents, sys.argv[1:])
    assert "PersistentVolumeClaim" in local
    assert "PersistentVolumeClaim" not in gcp
    assert {"Deployment", "Service", "HorizontalPodAutoscaler", "PodDisruptionBudget", "PodMonitoring"} <= gcp.keys()
    scale = gcp["ConfigMap"]["data"]
    assert scale["PROVIDER_TPM"] == "1000000", "TPM must be quoted decimal, not scientific notation"
    deployment = gcp["Deployment"]["spec"]
    assert "replicas" not in deployment, "HPA owns replica count"
    pod = deployment["template"]["spec"]
    assert pod["serviceAccountName"] == "lsk-runtime"
    assert pod["initContainers"][0]["restartPolicy"] == "Always"
    assert "--private-ip" in pod["initContainers"][0]["args"]
    env = {item["name"]: item["valueFrom"]["secretKeyRef"] for item in pod["containers"][0]["env"]}
    assert env["DATABASE_URL"]["name"] == "lsk-platform-secrets"
    assert "MIGRATION_DATABASE_URL" not in env
    assert "@sha256:" in pod["containers"][0]["image"]
    service = gcp["Service"]["spec"]
    assert service.get("type", "ClusterIP") == "ClusterIP"
    job_pod = migration["Job"]["spec"]["template"]["spec"]
    assert job_pod["serviceAccountName"] == "lsk-migration"
    assert job_pod["restartPolicy"] == "Never"
    assert job_pod["initContainers"][0]["restartPolicy"] == "Always"
    assert job_pod["containers"][0]["command"] == ["python", "scripts/migrate.py"]
    keys = {item["name"]: item.get("valueFrom", {}).get("secretKeyRef", {}).get("name") for item in job_pod["containers"][0]["env"]}
    assert keys["MIGRATION_DATABASE_URL"] == "lsk-migration-secrets"
    print("Local and GCP manifest invariants passed.")


if __name__ == "__main__":
    main()
