#!/usr/bin/env python3
"""Validate the schema and deployment plan in a caller's Compose manifest."""

from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

import yaml


IDENT = re.compile(r"^[a-z0-9][a-z0-9_-]{0,62}$")
ENV_KEY = re.compile(r"^[A-Z_][A-Z0-9_]*$")
REPOSITORY = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
SHA = re.compile(r"^[a-f0-9]{40}$")


def load_yaml(path: Path) -> dict:
    value = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError(f"{path} must contain a YAML mapping")
    return value


def safe_repo_path(value: object, label: str) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_./-]+", value):
        raise ValueError(f"{label} must be a repository-relative path")
    path = Path(value)
    if path.is_absolute() or ".." in path.parts or value.startswith("."):
        raise ValueError(f"{label} must not traverse outside the repository")
    return value


def safe_runtime_path(value: object, label: str) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)*", value):
        raise ValueError(f"{label} must be a safe relative runtime path")
    if any(part in {".", ".."} for part in value.split("/")):
        raise ValueError(f"{label} must not traverse outside the service directory")
    return value


def validate_source(declaration: object, label: str) -> dict:
    if not isinstance(declaration, dict):
        raise ValueError(f"{label} must be a mapping")
    source = declaration.get("source")
    if not isinstance(source, dict):
        raise ValueError(f"{label}.source must be a mapping")
    repository = source.get("repository")
    ref = source.get("ref")
    if not isinstance(repository, str) or not REPOSITORY.fullmatch(repository):
        raise ValueError(f"{label}.source.repository must be owner/repository")
    if not isinstance(ref, str) or not (SHA.fullmatch(ref) or ref == "main"):
        raise ValueError(f"{label}.source.ref must be a full commit SHA or main")
    compose = source.get("compose")
    if not isinstance(compose, dict):
        raise ValueError(f"{label}.source.compose is required")
    compose_file = safe_repo_path(compose.get("file"), f"{label}.source.compose.file")
    project = compose.get("project")
    services = compose.get("services")
    if not isinstance(project, str) or not IDENT.fullmatch(project):
        raise ValueError(f"{label}.source.compose.project must be a valid Compose project")
    if not isinstance(services, list) or not services or any(
        not isinstance(item, str) or not IDENT.fullmatch(item) for item in services
    ):
        raise ValueError(f"{label}.source.compose.services must be a non-empty list of service names")
    if len(services) != len(set(services)):
        raise ValueError(f"{label}.source.compose.services must not contain duplicates")
    version = declaration.get("version")
    if not isinstance(version, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:+-]{0,127}", version):
        raise ValueError(f"{label}.version must be a non-empty version string")
    build = declaration.get("build", True)
    if not isinstance(build, bool):
        raise ValueError(f"{label}.build must be true or false")
    runtime = declaration.get("runtime", {})
    if not isinstance(runtime, dict):
        raise ValueError(f"{label}.runtime must be a mapping")
    variables = runtime.get("variables", {})
    secret_refs = runtime.get("secrets", {})
    if not isinstance(variables, dict) or not isinstance(secret_refs, dict):
        raise ValueError(f"{label}.runtime.variables and runtime.secrets must be mappings")
    for key, value in variables.items():
        if not isinstance(key, str) or not ENV_KEY.fullmatch(key):
            raise ValueError(f"{label}.runtime.variables must use uppercase environment keys")
        if isinstance(value, dict):
            if set(value) == {"var"} and isinstance(value["var"], str) and ENV_KEY.fullmatch(value["var"]):
                continue
            if set(value) == {"secret_file"} and re.fullmatch(r"[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)*", str(value["secret_file"])) and all(part not in {".", ".."} for part in value["secret_file"].split("/")):
                continue
            if set(value) == {"public_keys_dir"} and isinstance(value["public_keys_dir"], str) and ENV_KEY.fullmatch(value["public_keys_dir"]):
                continue
            if set(value) == {"generated_secret_file"} and isinstance(value["generated_secret_file"], str) and re.fullmatch(r"[A-Za-z0-9_.-]+", value["generated_secret_file"]):
                continue
            raise ValueError(f"{label}.runtime.variables.{key} must reference one GitHub variable or a declared secret file")
        elif not isinstance(value, (str, int, bool)) or any(c in str(value) for c in "\r\n\0"):
            raise ValueError(f"{label}.runtime.variables.{key} must be single-line")
    for key, secret_name in secret_refs.items():
        if not isinstance(key, str) or not ENV_KEY.fullmatch(key) or not isinstance(secret_name, str) or not ENV_KEY.fullmatch(secret_name):
            raise ValueError(f"{label}.runtime.secrets must map uppercase env keys to secret names")
    secret_files = runtime.get("secret_files", {})
    if not isinstance(secret_files, dict):
        raise ValueError(f"{label}.runtime.secret_files must map protected file names to secret names")
    normalized_secret_files = {}
    for filename, secret_name in secret_files.items():
        safe_runtime_path(filename, f"{label}.runtime.secret_files path")
        if isinstance(secret_name, dict):
            if set(secret_name) - {"secret", "encoding"} or not isinstance(secret_name.get("secret"), str) or not ENV_KEY.fullmatch(secret_name["secret"]):
                raise ValueError(f"{label}.runtime.secret_files.{filename} must reference a GitHub secret")
            encoding = secret_name.get("encoding", "plain")
            if encoding not in {"plain", "base64"}:
                raise ValueError(f"{label}.runtime.secret_files.{filename}.encoding must be plain or base64")
            normalized_secret_files[filename] = {"secret": secret_name["secret"], "encoding": encoding}
        elif isinstance(secret_name, str) and ENV_KEY.fullmatch(secret_name):
            normalized_secret_files[filename] = {"secret": secret_name, "encoding": "plain"}
        else:
            raise ValueError(f"{label}.runtime.secret_files.{filename} must reference a GitHub secret name")
    for key, value in variables.items():
        if isinstance(value, dict) and "secret_file" in value and value["secret_file"] not in secret_files:
            raise ValueError(f"{label}.runtime.variables.{key} references an undeclared secret file")
        if isinstance(value, dict) and "public_keys_dir" in value:
            if len(value) != 1 or not isinstance(value["public_keys_dir"], str) or not ENV_KEY.fullmatch(value["public_keys_dir"]):
                raise ValueError(f"{label}.runtime.variables.{key} has an invalid public-key directory reference")
    json_files = runtime.get("json_files", {})
    if not isinstance(json_files, dict):
        raise ValueError(f"{label}.runtime.json_files must map protected file names to JSON variable names")
    for filename, variable_name in json_files.items():
        safe_runtime_path(filename, f"{label}.runtime.json_files path")
        if isinstance(variable_name, dict):
            if set(variable_name) != {"secret"} or not isinstance(variable_name["secret"], str) or not ENV_KEY.fullmatch(variable_name["secret"]):
                raise ValueError(f"{label}.runtime.json_files.{filename} must reference a GitHub variable or secret")
        elif not isinstance(variable_name, str) or not ENV_KEY.fullmatch(variable_name):
            raise ValueError(f"{label}.runtime.json_files.{filename} must reference a GitHub variable or secret")
    managed_redis = runtime.get("managed_redis")
    if managed_redis is not None:
        if not isinstance(managed_redis, dict) or set(managed_redis) != {"service", "password_file", "runtime_json_file"}:
            raise ValueError(f"{label}.runtime.managed_redis must declare service, password_file and runtime_json_file")
        service = managed_redis["service"]
        if not isinstance(service, str) or not IDENT.fullmatch(service):
            raise ValueError(f"{label}.runtime.managed_redis.service must be a valid Compose service name")
        if not isinstance(managed_redis["password_file"], str) or not re.fullmatch(r"[A-Za-z0-9_.-]+", managed_redis["password_file"]):
            raise ValueError(f"{label}.runtime.managed_redis.password_file must be a file name")
        password_file = managed_redis["password_file"]
        runtime_json_file = safe_runtime_path(managed_redis["runtime_json_file"], f"{label}.runtime.managed_redis.runtime_json_file")
        if runtime_json_file not in json_files or password_file not in {value.get("generated_secret_file") for value in variables.values() if isinstance(value, dict)}:
            raise ValueError(f"{label}.runtime.managed_redis must reference a generated password file and declared runtime JSON file")
        managed_redis = {"service": service, "password_file": password_file, "runtime_json_file": runtime_json_file}
    config_files = source.get("config_files", {})
    if not isinstance(config_files, dict):
        raise ValueError(f"{label}.source.config_files must map caller files to source-relative destinations")
    for caller_path, destination in config_files.items():
        safe_repo_path(caller_path, f"{label}.source.config_files source")
        safe_repo_path(destination, f"{label}.source.config_files destination")
    migrations = declaration.get("migrations", [])
    if not isinstance(migrations, list):
        raise ValueError(f"{label}.migrations must be a list")
    for index, migration in enumerate(migrations):
        if (not isinstance(migration, dict) or migration.get("service") not in services
                or not isinstance(migration.get("command"), list) or not migration["command"]
                or any(not isinstance(arg, str) for arg in migration["command"])):
            raise ValueError(f"{label}.migrations[{index}] must declare a selected Compose service and command list")
    install_path = declaration.get("install_path")
    if install_path is not None and (not isinstance(install_path, str) or not re.fullmatch(r"/srv/[A-Za-z0-9_./-]+", install_path) or ".." in Path(install_path).parts):
        raise ValueError(f"{label}.install_path must be a safe path under /srv")
    healthcheck = declaration.get("healthcheck")
    if not isinstance(healthcheck, dict) or not isinstance(healthcheck.get("service"), str):
        raise ValueError(f"{label}.healthcheck.service is required")
    if healthcheck["service"] not in services or healthcheck.get("mode", "healthy") not in {"healthy", "running"}:
        raise ValueError(f"{label}.healthcheck must select a service and use healthy or running mode")
    return {
        "version": version,
        "build": build,
        "install_path": install_path,
        "source": {
            "repository": repository,
            "ref": ref,
            "compose": {"file": compose_file, "project": project, "services": services},
        },
        "runtime": {"variables": variables, "secrets": secret_refs, "secret_files": normalized_secret_files, "json_files": json_files, "managed_redis": managed_redis},
        "config_files": config_files,
        "migrations": migrations,
        "healthcheck": healthcheck,
        "backup": declaration.get("backup"),
    }


def main() -> int:
    if len(sys.argv) != 2:
        raise SystemExit("Usage: validate_infrastructure_manifest.py CALLER_MANIFEST")
    manifest_path = Path(sys.argv[1])
    manifest = load_yaml(manifest_path)
    if manifest.get("version") != 1:
        raise ValueError("manifest must use version: 1")

    repository = os.environ.get("GITHUB_REPOSITORY", "")
    if not REPOSITORY.fullmatch(repository):
        raise ValueError("GITHUB_REPOSITORY must be owner/repository")
    deployment_name = os.environ.get("DEPLOYMENT_NAME", "")
    infra = manifest.get("infrastructure")
    if not isinstance(infra, dict) or infra.get("runtime") != "docker-compose":
        raise ValueError("infrastructure.runtime must be docker-compose")
    topology = infra.get("topology")
    if type(topology) is not int or topology not in {1, 2, 3}:
        raise ValueError("infrastructure.topology must be 1, 2, or 3")

    services = manifest.get("services")
    deployments = infra.get("deployments")
    service_deployments = infra.get("service_deployments", services)
    if not isinstance(services, dict) or not isinstance(service_deployments, dict) or not isinstance(deployments, dict) or not deployments:
        raise ValueError("services and infrastructure.deployments must be non-empty mappings")
    if deployment_name and deployment_name not in deployments:
        raise ValueError(f"deployment {deployment_name!r} is not declared in the manifest")

    resolved = []
    selected = None
    seen_projects: set[str] = set()
    roles: set[str] = set()
    environments: set[str] = set()
    for deployment_id, declaration in deployments.items():
        if not isinstance(deployment_id, str) or not IDENT.fullmatch(deployment_id):
            raise ValueError("deployment IDs must be lowercase Compose-safe identifiers")
        if not isinstance(declaration, dict):
            raise ValueError(f"infrastructure.deployments.{deployment_id} must be a mapping")
        github_environment = declaration.get("github_environment")
        if not isinstance(github_environment, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", github_environment):
            raise ValueError(f"deployment {deployment_id!r} needs a valid github_environment name")
        role = declaration.get("role")
        if role not in {"central", "isolated-purpleblue", "business", "integrated"}:
            raise ValueError(f"deployment {deployment_id!r} has an invalid role")
        roles.add(role)
        environment = declaration.get("environment")
        if not isinstance(environment, str) or not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,31}", environment) or environment in environments:
            raise ValueError("each deployment needs a unique valid environment ID")
        environments.add(environment)
        project = declaration.get("project")
        if not isinstance(project, str) or not IDENT.fullmatch(project) or project in seen_projects:
            raise ValueError("each deployment needs a unique valid Compose project")
        seen_projects.add(project)
        networks = declaration.get("networks", [])
        if not isinstance(networks, list):
            raise ValueError(f"deployment {deployment_id!r}.networks must be a list")
        for network in networks:
            if (not isinstance(network, dict) or not isinstance(network.get("name"), str)
                    or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,62}", network["name"])
                    or not isinstance(network.get("internal"), bool)):
                raise ValueError(f"deployment {deployment_id!r}.networks contains an invalid network declaration")
        service_ids = declaration.get("services")
        if not isinstance(service_ids, list) or not service_ids or any(not isinstance(item, str) for item in service_ids) or len(service_ids) != len(set(service_ids)):
            raise ValueError(f"deployment {deployment_id!r}.services must be a non-empty unique list")
        resolved_services = {}
        service_projects: set[str] = set()
        service_paths: set[str] = set()
        backup_projects: set[str] = set()
        for service_id in service_ids:
            if service_id not in services:
                raise ValueError(f"deployment {deployment_id!r} references unknown service {service_id!r}")
            definition = services[service_id]
            if not isinstance(definition, dict) or ("status" in definition and definition.get("status") != "available"):
                raise ValueError(f"service {service_id!r} is unknown or not available")
            service_declaration = service_deployments.get(service_id)
            if not isinstance(service_declaration, dict):
                raise ValueError(f"service {service_id!r} has no infrastructure deployment declaration")
            resolved_services[service_id] = validate_source(service_declaration, f"infrastructure.service_deployments.{service_id}")
            compose_project = resolved_services[service_id]["source"]["compose"]["project"]
            if compose_project in service_projects:
                raise ValueError(f"deployment {deployment_id!r} reuses a Compose project between services")
            service_projects.add(compose_project)
            service_path = resolved_services[service_id]["install_path"] or f"/srv/purpleblue-infra/{repository.replace('/', '-')}/{environment}/{service_id}/current"
            if service_path in service_paths:
                raise ValueError(f"deployment {deployment_id!r} reuses an install path between services")
            service_paths.add(service_path)
            if resolved_services[service_id]["backup"] is not None:
                backup = resolved_services[service_id]["backup"]
                if not isinstance(backup, dict):
                    raise ValueError(f"services.{service_id}.deployment.backup must be a mapping")
                backup["profile"] = safe_repo_path(backup.get("profile"), f"services.{service_id}.deployment.backup.profile")
                if not isinstance(backup.get("project"), str) or not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,31}", backup["project"]):
                    raise ValueError(f"services.{service_id} backup.project must be a valid identifier")
                if backup["project"] in backup_projects:
                    raise ValueError(f"deployment {deployment_id!r} reuses a backup project between services")
                backup_projects.add(backup["project"])
                if not isinstance(backup.get("bootstrap_volume"), str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", backup["bootstrap_volume"]):
                    raise ValueError(f"services.{service_id} backup.bootstrap_volume is required")
        gateway = declaration.get("gateway")
        if gateway is not None and gateway not in service_ids:
            raise ValueError(f"deployment {deployment_id!r}.gateway must reference a selected service")
        if role in {"business", "integrated"} and not gateway:
            raise ValueError(f"deployment {deployment_id!r} requires its own declared Gateway")
        route_file = declaration.get("routes_file")
        if gateway:
            route_file = safe_repo_path(route_file, f"deployment {deployment_id}.routes_file")
        resolved.append({
            "id": deployment_id,
            "role": role,
            "environment": environment,
            "github_environment": github_environment,
            "project": project,
            "networks": networks,
            "gateway": gateway,
            "routes_file": route_file,
            "services": resolved_services,
        })
        if deployment_name == deployment_id:
            selected = resolved[-1]

    if topology == 1 and (len(resolved) != 1 or roles != {"central"}):
        raise ValueError("topology 1 requires one central deployment")
    if topology == 2 and (len(resolved) != 2 or roles != {"isolated-purpleblue", "business"}):
        raise ValueError("topology 2 requires an isolated-purpleblue deployment and a separate business deployment")
    if topology == 2:
        business = next(item for item in resolved if item["role"] == "business")
        if not any(spec.get("backup") for spec in business["services"].values()):
            raise ValueError("topology 2 business deployment must declare at least one backup profile")
    if topology == 3 and (len(resolved) != 1 or roles != {"integrated"}):
        raise ValueError("topology 3 requires one integrated deployment with a shared Gateway")

    if len(resolved) != len(deployments):
        raise ValueError("not all declared deployments were authorized")
    if deployment_name and selected is None:
        raise ValueError(f"deployment {deployment_name!r} is not declared in the manifest")
    plan = {"topology": topology, "repository": repository, "deployment": selected or resolved[0]}
    encoded = json.dumps(plan, separators=(",", ":"))
    print(encoded)
    output_path = os.environ.get("GITHUB_OUTPUT")
    if output_path:
        with open(output_path, "a", encoding="utf-8") as output:
            output.write(f"plan_json={encoded}\n")
            output.write(f"github_environment={plan['deployment']['github_environment']}\n")
            backup_targets = []
            for service_id, service in plan["deployment"]["services"].items():
                backup = service.get("backup")
                if backup:
                    backup_targets.append({"service": service_id, **backup})
            output.write(f"backup_targets={json.dumps(backup_targets, separators=(',', ':'))}\n")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, KeyError, ValueError, yaml.YAMLError) as error:
        print(str(error), file=sys.stderr)
        raise SystemExit(1) from None
