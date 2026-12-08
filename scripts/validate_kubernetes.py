#!/usr/bin/env python3
"""Validate a Kubernetes workload selection against the Purpleblue service catalog."""

from __future__ import annotations

import json
import ipaddress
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


def main() -> int:
    if len(sys.argv) != 3:
        raise SystemExit("Usage: validate_kubernetes.py CATALOG KUBERNETES_MANIFEST")

    catalog = load(sys.argv[1])
    manifest = load(sys.argv[2])
    definitions = catalog.get("services")
    selected = manifest.get("services")
    if catalog.get("version") != 1 or manifest.get("version") != 1:
        raise ValueError("catalog and Kubernetes manifest must use version: 1")
    if not isinstance(definitions, dict) or not isinstance(selected, list) or not selected:
        raise ValueError("catalog.services and a non-empty explicit services list are required")
    if any(not isinstance(item, str) for item in selected) or len(selected) != len(set(selected)):
        raise ValueError("services must contain unique string service IDs")

    namespace = manifest.get("namespace")
    if not isinstance(namespace, str) or not re.fullmatch(r"[a-z0-9]([-a-z0-9]*[a-z0-9])?", namespace) or len(namespace) > 63:
        raise ValueError("namespace must be a valid Kubernetes namespace name")

    workloads = manifest.get("workloads")
    if not isinstance(workloads, dict):
        raise ValueError("workloads must be a mapping keyed by service ID")
    if set(workloads) != set(selected):
        raise ValueError("workloads must define exactly the explicitly selected services")

    def resolve_workload(workload_id: str, spec: object) -> dict:
        if not isinstance(spec, dict):
            raise ValueError(f"workloads.{workload_id} must be a mapping")
        replicas = spec.get("replicas")
        if type(replicas) is not int or not 1 <= replicas <= 50:
            raise ValueError(f"workloads.{workload_id}.replicas must be an integer from 1 to 50")
        placement = spec.get("placement")
        if not isinstance(placement, dict):
            raise ValueError(f"workloads.{workload_id}.placement is required")
        mode = placement.get("mode")
        if mode not in {"spread", "colocate"}:
            raise ValueError(f"workloads.{workload_id}.placement.mode must be spread or colocate")
        min_domains = placement.get("min_domains", 1)
        if mode == "spread" and (type(min_domains) is not int or not 1 <= min_domains <= replicas):
            raise ValueError(f"workloads.{workload_id}.placement.min_domains must be between 1 and replicas")
        node_selector = placement.get("node_selector", {})
        if not isinstance(node_selector, dict) or any(
            not isinstance(key, str) or not isinstance(value, str) for key, value in node_selector.items()
        ):
            raise ValueError(f"workloads.{workload_id}.placement.node_selector must map labels to strings")
        values_file = spec.get("values_file")
        if not isinstance(values_file, str) or not re.fullmatch(r"[A-Za-z0-9_./-]+\.ya?ml", values_file):
            raise ValueError(f"workloads.{workload_id}.values_file must be a repository-relative YAML path")
        if ".." in Path(values_file).parts:
            raise ValueError(f"workloads.{workload_id}.values_file cannot traverse parent directories")
        backup_values_file = spec.get("backup_values_file")
        if not isinstance(backup_values_file, str) or not re.fullmatch(
            r"[A-Za-z0-9_./-]+\.ya?ml", backup_values_file
        ):
            raise ValueError(f"workloads.{workload_id}.backup_values_file must be a repository-relative YAML path")
        if ".." in Path(backup_values_file).parts:
            raise ValueError(f"workloads.{workload_id}.backup_values_file cannot traverse parent directories")
        return {
            "id": workload_id,
            "replicas": replicas,
            "placement": {"mode": mode, "min_domains": min_domains, "node_selector": node_selector},
            "values_file": values_file,
            "backup_values_file": backup_values_file,
        }

    resolved = []
    for service_id in selected:
        definition = definitions.get(service_id)
        if not isinstance(definition, dict) or definition.get("status") != "available":
            raise ValueError(f"service {service_id!r} is unknown or not available")
        resolved.append(resolve_workload(service_id, workloads[service_id]))

    gateway = resolve_workload("gateway", manifest.get("gateway"))
    gateway_cidrs = manifest.get("gateway", {}).get("egress_cidrs", [])
    if not isinstance(gateway_cidrs, list) or any(not isinstance(item, str) for item in gateway_cidrs):
        raise ValueError("gateway.egress_cidrs must be a list of allowed external Redis CIDRs")
    try:
        normalized_gateway_cidrs = [str(ipaddress.ip_network(item, strict=False)) for item in gateway_cidrs]
    except ValueError as error:
        raise ValueError(f"gateway.egress_cidrs contains an invalid CIDR: {error}") from None
    if normalized_gateway_cidrs != gateway_cidrs or len(gateway_cidrs) != len(set(gateway_cidrs)):
        raise ValueError("gateway.egress_cidrs must use unique canonical CIDR notation")
    gateway["egress_cidrs"] = gateway_cidrs

    datastores = manifest.get("datastores", {})
    if not isinstance(datastores, dict):
        raise ValueError("datastores must be a mapping")
    for datastore_id, datastore in datastores.items():
        if not isinstance(datastore_id, str) or not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,62}", datastore_id):
            raise ValueError("datastore IDs must be lowercase DNS labels")
        if not isinstance(datastore, dict) or datastore.get("mode") not in {"external", "in-cluster"}:
            raise ValueError(f"datastores.{datastore_id}.mode must be external or in-cluster")
        if datastore.get("mode") == "external":
            host = datastore.get("host")
            if not isinstance(host, str) or not host or any(char.isspace() for char in host):
                raise ValueError(f"datastores.{datastore_id}.host is required for external databases")
            if type(datastore.get("port", 5432)) is not int or not 1 <= datastore.get("port", 5432) <= 65535:
                raise ValueError(f"datastores.{datastore_id}.port must be between 1 and 65535")
            cidrs = datastore.get("egress_cidrs")
            if not isinstance(cidrs, list) or not cidrs or any(not isinstance(item, str) for item in cidrs):
                raise ValueError(f"datastores.{datastore_id}.egress_cidrs must list allowed database IP ranges")
            try:
                normalized = [str(ipaddress.ip_network(item, strict=False)) for item in cidrs]
            except ValueError as error:
                raise ValueError(f"datastores.{datastore_id}.egress_cidrs contains an invalid CIDR: {error}") from None
            if normalized != cidrs:
                raise ValueError(f"datastores.{datastore_id}.egress_cidrs must use canonical CIDR notation")
            if len(normalized) != len(set(normalized)):
                raise ValueError(f"datastores.{datastore_id}.egress_cidrs must not contain duplicate ranges")
        else:
            placement = datastore.get("placement", {})
            node_selector = placement.get("node_selector", {}) if isinstance(placement, dict) else None
            if not isinstance(node_selector, dict) or any(
                not isinstance(key, str) or not isinstance(value, str) for key, value in node_selector.items()
            ):
                raise ValueError(f"datastores.{datastore_id}.placement.node_selector must map labels to strings")
            release = datastore.get("release")
            values_file = datastore.get("values_file")
            host = datastore.get("host")
            if not isinstance(release, str) or not re.fullmatch(r"[a-z0-9]([-a-z0-9]*[a-z0-9])?", release):
                raise ValueError(f"datastores.{datastore_id}.release must be a valid Helm release name")
            if not isinstance(values_file, str) or not re.fullmatch(r"[A-Za-z0-9_./-]+\.ya?ml", values_file) or ".." in Path(values_file).parts:
                raise ValueError(f"datastores.{datastore_id}.values_file must be a repository-relative YAML path")
            expected_host = f"{release}-postgresql.{namespace}.svc.cluster.local"
            if host != expected_host:
                raise ValueError(f"datastores.{datastore_id}.host must be {expected_host!r} for the declared release")
            if type(datastore.get("port", 5432)) is not int or datastore.get("port", 5432) != 5432:
                raise ValueError(f"datastores.{datastore_id}.port must be 5432 for the PostgreSQL chart")

    output = {
        "namespace": namespace,
        "environment": manifest.get("environment"),
        "platform_id": manifest.get("platform_id"),
        "workloads": resolved,
        "gateway": gateway,
        "datastores": datastores,
    }
    encoded = json.dumps(output, separators=(",", ":"))
    print(encoded)
    if "GITHUB_OUTPUT" in __import__("os").environ:
        with open(__import__("os").environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as output_file:
            output_file.write(f"manifest_json={encoded}\n")
            output_file.write(f"namespace={namespace}\n")
            output_file.write(f"services_json={json.dumps(selected, separators=(',', ':'))}\n")
            output_file.write(f"services_selection={','.join(selected)}\n")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, ValueError, yaml.YAMLError) as error:
        print(str(error), file=sys.stderr)
        raise SystemExit(1) from None
