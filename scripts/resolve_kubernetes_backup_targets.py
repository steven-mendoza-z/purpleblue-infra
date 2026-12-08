#!/usr/bin/env python3
"""Resolve authorized backup targets and their Kubernetes CronJob profiles."""

from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

import yaml

from resolve_backup_targets import resolve


def main() -> int:
    if len(sys.argv) != 9:
        raise SystemExit(
            "Usage: resolve_kubernetes_backup_targets.py AUTHORIZATION K8S_AUTHORIZATION BACKUP_MANIFEST K8S_MANIFEST REPOSITORY ENVIRONMENT OPERATION SELECTION"
        )
    authorization_path, k8s_authorization_path, backup_manifest_path, k8s_manifest_path, repository, environment, operation, selection = sys.argv[1:]
    rows, github_environment, scope = resolve(
        authorization_path, backup_manifest_path, repository, environment, operation, selection
    )
    with Path(k8s_manifest_path).open(encoding="utf-8") as stream:
        manifest = yaml.safe_load(stream)
    if not isinstance(manifest, dict) or manifest.get("version") != 1:
        raise ValueError("Kubernetes workload manifest must use version: 1")
    if manifest.get("environment") != environment:
        raise ValueError("Kubernetes workload environment must match backup environment")
    with Path(k8s_authorization_path).open(encoding="utf-8") as stream:
        k8s_authorizations = yaml.safe_load(stream)
    if not isinstance(k8s_authorizations, dict) or k8s_authorizations.get("version") != 1:
        raise ValueError("Kubernetes backup authorization must use version: 1")
    authorized_environment = (
        k8s_authorizations.get("repositories", {}).get(repository, {}).get("environments", {}).get(environment)
        if isinstance(k8s_authorizations, dict) else None
    )
    if not isinstance(authorized_environment, dict):
        raise ValueError(f"repository {repository!r} has no Kubernetes backup authorization for {environment!r}")
    if manifest.get("namespace") != authorized_environment.get("namespace"):
        raise ValueError("Kubernetes namespace does not match the central backup authorization")
    workloads = manifest.get("workloads")
    if not isinstance(workloads, dict):
        raise ValueError("Kubernetes workloads mapping is required")

    targets = []
    for row in rows:
        service_id = row["service"]
        workload = workloads.get(service_id)
        if not isinstance(workload, dict):
            raise ValueError(f"authorized service {service_id!r} has no selected Kubernetes workload")
        profile_path = workload.get("backup_values_file")
        if not isinstance(profile_path, str) or not re.fullmatch(r"[A-Za-z0-9_./-]+\.ya?ml", profile_path):
            raise ValueError(f"Kubernetes backup profile path is invalid for service {service_id!r}")
        if ".." in Path(profile_path).parts:
            raise ValueError(f"Kubernetes backup profile path cannot traverse parent directories: {service_id!r}")
        caller_root = Path(k8s_manifest_path).parts[0]
        with Path(caller_root, profile_path).open(encoding="utf-8") as stream:
            profile = yaml.safe_load(stream)
        if not isinstance(profile, dict):
            raise ValueError(f"Kubernetes backup profile for {service_id!r} must be a mapping")
        target_authorization = authorized_environment.get("targets", {}).get(service_id)
        if not isinstance(target_authorization, dict):
            raise ValueError(f"Kubernetes backup target {service_id!r} is not centrally authorized")
        config = profile.get("config")
        database_policy = target_authorization.get("database")
        storage_policy = target_authorization.get("storage")
        if not isinstance(config, dict) or not isinstance(database_policy, dict) or not isinstance(storage_policy, dict):
            raise ValueError(f"Kubernetes backup authorization/profile is incomplete for {service_id!r}")
        alias = database_policy.get("alias")
        if config.get("BACKUP_PROJECT") != target_authorization.get("project"):
            raise ValueError(f"backup project for {service_id!r} does not match central authorization")
        if config.get("BACKUP_DATABASES") != alias:
            raise ValueError(f"backup database selection for {service_id!r} does not match central authorization")
        for suffix, key in (("HOST", "host"), ("PORT", "port"), ("NAME", "name"), ("USER", "user")):
            expected = database_policy.get(key)
            actual = config.get(f"BACKUP_DB_{str(alias).upper().replace('-', '_')}_{suffix}")
            if str(actual) != str(expected):
                raise ValueError(f"backup database {key} for {service_id!r} does not match central authorization")
        if config.get("BACKUP_STORAGE_PROVIDER") != storage_policy.get("provider"):
            raise ValueError(f"backup storage provider for {service_id!r} does not match central authorization")
        if config.get("BACKUP_STORAGE_BUCKET") != storage_policy.get("bucket"):
            raise ValueError(f"backup storage bucket for {service_id!r} does not match central authorization")
        if str(config.get("BACKUP_STORAGE_PREFIX", "")).strip("/") != str(storage_policy.get("prefix", "")).strip("/"):
            raise ValueError(f"backup storage prefix for {service_id!r} does not match central authorization")
        if profile.get("existingSecret") != target_authorization.get("secret_name"):
            raise ValueError(f"backup Secret for {service_id!r} does not match central authorization")
        image = profile.get("image")
        if not isinstance(image, dict) or image.get("repository") != target_authorization.get("image_repository"):
            raise ValueError(f"backup image repository for {service_id!r} does not match central authorization")
        if not isinstance(image.get("tag"), str) or not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", image["tag"]):
            raise ValueError(f"backup image tag for {service_id!r} must be a pinned semantic version")
        targets.append({"service": service_id, "project": row["project"], "profile_path": profile_path})

    result = {
        "namespace": manifest.get("namespace"),
        "targets": targets,
        "scope": scope,
    }
    serialized = json.dumps(result, separators=(",", ":"))
    print(serialized)
    if "GITHUB_OUTPUT" in os.environ:
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as output:
            output.write(f"targets_json={json.dumps(targets, separators=(',', ':'))}\n")
            output.write(f"namespace={manifest['namespace']}\n")
            output.write(f"github_environment={github_environment}\n")
            output.write(f"scope={scope}\n")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, ValueError, yaml.YAMLError, KeyError) as error:
        print(str(error), file=sys.stderr)
        raise SystemExit(1) from None
