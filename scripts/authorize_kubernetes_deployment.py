#!/usr/bin/env python3
"""Apply central repo/environment/service authorization to Kubernetes deploys."""

from __future__ import annotations

import sys
from pathlib import Path

import yaml


def load(path: str) -> dict:
    with Path(path).open(encoding="utf-8") as stream:
        value = yaml.safe_load(stream)
    if not isinstance(value, dict):
        raise ValueError(f"{path} must contain a YAML mapping")
    return value


def main() -> int:
    if len(sys.argv) != 7:
        raise SystemExit(
            "Usage: authorize_kubernetes_deployment.py AUTHORIZATION SERVICES K8S_MANIFEST REPOSITORY ENVIRONMENT GITHUB_ENVIRONMENT"
        )
    auth_path, services_path, k8s_path, repository, environment, github_environment = sys.argv[1:]
    authorization = load(auth_path)
    services = load(services_path)
    k8s = load(k8s_path)
    if authorization.get("version") != 1:
        raise ValueError("Kubernetes deployment authorization must use version: 1")
    repositories = authorization.get("repositories")
    caller = repositories.get(repository) if isinstance(repositories, dict) else None
    environments = caller.get("environments") if isinstance(caller, dict) else None
    policy = environments.get(environment) if isinstance(environments, dict) else None
    if not isinstance(policy, dict):
        raise ValueError(f"repository {repository!r} is not authorized for deployment environment {environment!r}")
    for other_repository, other_caller in repositories.items():
        other_environments = other_caller.get("environments", {}) if isinstance(other_caller, dict) else {}
        if not isinstance(other_environments, dict):
            continue
        for other_environment, other_policy in other_environments.items():
            if (other_repository, other_environment) != (repository, environment) and isinstance(other_policy, dict) and other_policy.get("namespace") == policy.get("namespace"):
                raise ValueError("Kubernetes namespace is already assigned to another repository/environment")
    if services.get("environment") != environment or k8s.get("environment") != environment:
        raise ValueError("service and Kubernetes manifest environments must match the authorized environment")
    if services.get("platform_id") != policy.get("platform_id") or k8s.get("platform_id") != policy.get("platform_id"):
        raise ValueError("platform_id does not match central Kubernetes deployment authorization")
    if k8s.get("namespace") != policy.get("namespace"):
        raise ValueError("Kubernetes namespace does not match central deployment authorization")
    gateway_cidrs = k8s.get("gateway", {}).get("egress_cidrs", [])
    authorized_gateway_cidrs = policy.get("gateway_egress_cidrs", [])
    if not isinstance(gateway_cidrs, list) or not isinstance(authorized_gateway_cidrs, list) or not set(gateway_cidrs) <= set(authorized_gateway_cidrs):
        raise ValueError("external Redis egress CIDRs exceed central deployment authorization")
    central_datastores = policy.get("datastores", {})
    requested_datastores = k8s.get("datastores", {})
    for datastore_id, datastore in requested_datastores.items():
        if datastore.get("mode") != "external":
            continue
        allowed = central_datastores.get(datastore_id, {}).get("egress_cidrs", [])
        requested_cidrs = datastore.get("egress_cidrs", [])
        if not isinstance(allowed, list) or not isinstance(requested_cidrs, list) or not requested_cidrs or not set(requested_cidrs) <= set(allowed):
            raise ValueError(f"external database egress CIDRs for {datastore_id!r} exceed central deployment authorization")
    if github_environment != policy.get("github_environment"):
        raise ValueError("GitHub Environment does not match central deployment authorization")
    selected = services.get("services")
    authorized = policy.get("services")
    if not isinstance(selected, list) or not selected or not isinstance(authorized, list):
        raise ValueError("selected and authorized service lists are required")
    if not set(selected) <= set(authorized):
        rejected = sorted(set(selected) - set(authorized))
        raise ValueError(f"services are not authorized for this repo/environment: {', '.join(rejected)}")
    if set(k8s.get("workloads", {})) != set(selected):
        raise ValueError("Kubernetes workloads must match the explicit authorized service selection")
    print(f"Authorized Kubernetes deployment for {repository} / {environment} in namespace {policy['namespace']}.")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, ValueError, yaml.YAMLError) as error:
        print(str(error), file=sys.stderr)
        raise SystemExit(1) from None
