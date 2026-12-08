#!/usr/bin/env python3
"""Resolve a consumer backup request against the central repository allowlist."""

from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

import yaml


def load(path: str) -> dict:
    with Path(path).open(encoding="utf-8") as stream:
        value = yaml.safe_load(stream)
    if not isinstance(value, dict):
        raise ValueError(f"{path} must contain a YAML mapping")
    return value


def resolve(auth_path: str, manifest_path: str, repository: str, environment: str,
            operation: str, requested: str) -> tuple[list[dict], str, str]:
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,31}", environment):
        raise ValueError("environment ID must be a lowercase service environment identifier")
    if operation not in {"scheduled", "manual", "pre-deploy"}:
        raise ValueError("operation must be scheduled, manual, or pre-deploy")
    if requested and requested != "all" and not re.fullmatch(r"[a-z0-9][a-z0-9_-]*(,[a-z0-9][a-z0-9_-]*)*", requested):
        raise ValueError("selection must be all or a comma-separated list of service IDs")
    auth = load(auth_path)
    manifest = load(manifest_path)
    if auth.get("version") != 1 or manifest.get("version") != 1:
        raise ValueError("backup authorization and target manifests must use version: 1")
    if manifest.get("repository") != repository:
        raise ValueError("backup target manifest repository does not match the calling repository")

    repositories = auth.get("repositories")
    caller = repositories.get(repository) if isinstance(repositories, dict) else None
    auth_envs = caller.get("environments") if isinstance(caller, dict) else None
    authorization = auth_envs.get(environment) if isinstance(auth_envs, dict) else None
    authorized = authorization.get("targets") if isinstance(authorization, dict) else None
    if not isinstance(authorized, dict) or not authorized:
        raise ValueError(f"repository {repository!r} is not authorized for environment {environment!r}")
    authorized_environment = authorization.get("github_environment")
    if not isinstance(authorized_environment, str):
        raise ValueError("central authorization must name the protected GitHub Environment")

    environments = manifest.get("environments")
    config = environments.get(environment) if isinstance(environments, dict) else None
    if not isinstance(config, dict):
        raise ValueError(f"target manifest has no configuration for environment {environment!r}")
    targets = config.get("targets")
    policies = config.get("operations")
    if not isinstance(targets, dict) or not targets:
        raise ValueError("environment targets must be a non-empty mapping")
    if any(not isinstance(item, str) or not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,47}", item) for item in targets):
        raise ValueError("target IDs must be lowercase service identifiers")
    configured = set(targets)
    unauthorized = configured - set(authorized)
    if unauthorized:
        raise ValueError(f"consumer configures unauthorized services: {', '.join(sorted(unauthorized))}")
    if not isinstance(policies, dict) or operation not in policies:
        raise ValueError(f"operation {operation!r} is not configured for this environment")

    policy = policies[operation]
    if policy == "all":
        permitted = configured & set(authorized)
    elif isinstance(policy, list) and all(isinstance(item, str) for item in policy):
        permitted = set(policy)
        if not permitted <= configured or not permitted <= set(authorized):
            raise ValueError(f"operation {operation!r} includes an unconfigured or unauthorized service")
    else:
        raise ValueError(f"operation {operation!r} must select service IDs or all")
    if not permitted:
        raise ValueError(f"operation {operation!r} resolves to no authorized services")

    if operation == "pre-deploy" and not requested:
        raise ValueError("pre-deploy must explicitly select one or more services")
    if requested:
        requested_items = [] if requested == "all" else requested.split(",")
        if requested_items and len(requested_items) != len(set(requested_items)):
            raise ValueError("selection contains duplicate service IDs")
        selected = permitted if requested == "all" else set(requested_items)
        if not selected or not selected <= permitted:
            raise ValueError("requested services must be configured and authorized for this operation")
    else:
        selected = permitted

    github_environment = config.get("github_environment")
    if not isinstance(github_environment, str) or not re.fullmatch(r"[A-Za-z0-9 _.-]{1,100}", github_environment):
        raise ValueError("github_environment must be a valid GitHub Environment name")
    if github_environment != authorized_environment:
        raise ValueError("consumer manifest GitHub Environment does not match central authorization")

    rows = []
    for service_id in sorted(selected):
        if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,47}", service_id):
            raise ValueError(f"target ID {service_id!r} is invalid")
        target = targets[service_id]
        if not isinstance(target, dict):
            raise ValueError(f"target {service_id!r} must be a mapping")
        project, config_path = target.get("project"), target.get("config_path")
        authorized_target = authorized[service_id]
        if not isinstance(authorized_target, dict):
            raise ValueError(f"central target authorization for {service_id!r} is invalid")
        if not isinstance(project, str) or not re.fullmatch(r"[A-Za-z0-9._-]{1,64}", project):
            raise ValueError(f"target {service_id!r} has an invalid backup project")
        if (not isinstance(config_path, str)
                or not re.fullmatch(r"/etc/[A-Za-z0-9_./-]+", config_path)
                or ".." in config_path.split("/")):
            raise ValueError(f"target {service_id!r} has an invalid backup config path")
        if project != authorized_target.get("project") or config_path != authorized_target.get("config_path"):
            raise ValueError(f"target {service_id!r} does not match the central project/config authorization")
        rows.append({"service": service_id, "project": project, "config_path": config_path})
    return rows, github_environment, ",".join(sorted(selected))


def main() -> int:
    if len(sys.argv) != 7:
        print("usage: resolve_backup_targets.py AUTH MANIFEST REPOSITORY ENVIRONMENT OPERATION REQUESTED", file=sys.stderr)
        return 2
    try:
        rows, github_environment, scope = resolve(*sys.argv[1:])
    except (OSError, ValueError, yaml.YAMLError) as error:
        print(str(error), file=sys.stderr)
        return 1

    serialized = json.dumps(rows, separators=(",", ":"))
    print(serialized)
    output_path = os.environ.get("GITHUB_OUTPUT")
    if output_path:
        delimiter = "BACKUP_TARGETS_" + os.urandom(12).hex()
        with open(output_path, "a", encoding="utf-8") as output:
            output.write(f"targets<<{delimiter}\n{serialized}\n{delimiter}\n")
            output.write(f"github_environment={github_environment}\n")
            output.write(f"scope={scope}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
