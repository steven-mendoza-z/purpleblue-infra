#!/usr/bin/env python3
"""Validate a Purpleblue service selection and its Gateway route targets."""

from __future__ import annotations

import sys
import os
import re
import ipaddress
from pathlib import Path

import yaml


def load(path: str) -> dict:
    with Path(path).open(encoding="utf-8") as stream:
        value = yaml.safe_load(stream)
    if not isinstance(value, dict):
        raise ValueError(f"{path} must contain a YAML mapping")
    return value


def main() -> int:
    if len(sys.argv) != 4:
        raise SystemExit("Usage: validate_selection.py CATALOG SERVICES ROUTES")

    catalog = load(sys.argv[1])
    selection = load(sys.argv[2])
    routes = load(sys.argv[3])
    definitions = catalog.get("services")
    selected = selection.get("services")
    if catalog.get("version") != 1 or selection.get("version") != 1 or routes.get("version") != 1:
        raise ValueError("catalog, service selection, and routes must use version: 1")
    gateway = selection.get("gateway")
    if not isinstance(gateway, dict) or routes.get("project_id") != gateway.get("project_id"):
        raise ValueError("routes.project_id must match services.gateway.project_id")
    if selection.get("environment") != routes.get("environment"):
        raise ValueError("service selection and routes must target the same environment")
    revisions = selection.get("revisions")
    if not isinstance(revisions, dict):
        raise ValueError("services.revisions must pin IAM action, IAM source, and Gateway source")
    required_revisions = {"iam_action", "iam_source", "gateway"}
    if required_revisions - revisions.keys():
        raise ValueError("services.revisions must include iam_action, iam_source, and gateway")
    for component in required_revisions:
        if not isinstance(revisions[component], str) or not re.fullmatch(r"[a-f0-9]{40}", revisions[component]):
            raise ValueError(f"services.revisions.{component} must be a full 40-character commit SHA")
    if not isinstance(definitions, dict) or not isinstance(selected, list) or not selected:
        raise ValueError("catalog.services and a non-empty selection.services list are required")
    if any(not isinstance(item, str) for item in selected):
        raise ValueError("selection.services must contain unique string IDs")
    if len(selected) != len(set(selected)):
        raise ValueError("selection.services must contain unique string IDs")

    purpleblue_upstreams = {}
    catalog_upstreams = set()
    for definition in definitions.values():
        if isinstance(definition, dict) and isinstance(definition.get("upstream"), dict):
            alias = definition["upstream"].get("service")
            if isinstance(alias, str):
                catalog_upstreams.add(alias)

    for service_id in selected:
        service = definitions.get(service_id)
        if not isinstance(service, dict) or service.get("status") != "available":
            raise ValueError(f"service {service_id!r} is unknown or not available")
        missing = set(service.get("dependencies", [])) - set(selected)
        if missing:
            raise ValueError(f"service {service_id!r} is missing dependencies: {', '.join(sorted(missing))}")
        upstream = service.get("upstream")
        if not isinstance(upstream, dict):
            raise ValueError(f"service {service_id!r} has no valid upstream in the catalog")
        alias, port, network = upstream.get("service"), upstream.get("port"), upstream.get("network")
        if not isinstance(alias, str) or type(port) is not int or not 1 <= port <= 65535 or not isinstance(network, str):
            raise ValueError(f"service {service_id!r} has no valid upstream in the catalog")
        purpleblue_upstreams[alias] = (port, network)

    platform_services = selection.get("platform_services", [])
    if not isinstance(platform_services, list):
        raise ValueError("services.platform_services must be a list when provided")
    local_upstreams = {}
    for item in platform_services:
        if not isinstance(item, dict) or set(item) != {"service", "port"}:
            raise ValueError("each platform_services entry must contain only service and port")
        alias, port = item["service"], item["port"]
        if (not isinstance(alias, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,62}", alias)
                or type(port) is not int or not 1 <= port <= 65535):
            raise ValueError("platform_services service must be a valid DNS alias and port must be between 1 and 65535")
        try:
            ipaddress.ip_address(alias)
        except ValueError:
            pass
        else:
            raise ValueError(f"platform service {alias!r} must be a DNS alias, not an IP address")
        if alias in catalog_upstreams or alias in local_upstreams:
            raise ValueError(f"platform service {alias!r} conflicts with a catalog upstream or duplicate entry")
        local_upstreams[alias] = port

    route_rows = routes.get("routes")
    if not isinstance(route_rows, list) or not route_rows:
        raise ValueError("routes.routes must be a non-empty list")
    for route in route_rows:
        if not isinstance(route, dict):
            raise ValueError("each route must be a YAML mapping")
        upstream = route.get("upstream", {})
        target = upstream.get("service") if isinstance(upstream, dict) else None
        if target in purpleblue_upstreams:
            expected_port, expected_network = purpleblue_upstreams[target]
            if upstream.get("port") != expected_port or upstream.get("network", "backend") != expected_network:
                raise ValueError(f"route {route.get('id', '<unknown>')!r} does not match catalog upstream {target!r}")
        elif target in local_upstreams:
            if upstream.get("port") != local_upstreams[target] or upstream.get("network", "backend") != "backend":
                raise ValueError(f"route {route.get('id', '<unknown>')!r} does not match declared platform upstream {target!r}")
        else:
            raise ValueError(f"route {route.get('id', '<unknown>')!r} targets undeclared upstream {target!r}")

    print(f"Validated {len(selected)} Purpleblue service(s), {len(local_upstreams)} platform service(s), and {len(route_rows)} route(s).")
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as output:
            output.write(f"iam_action_sha={revisions['iam_action']}\n")
            output.write(f"iam_source_sha={revisions['iam_source']}\n")
            output.write(f"gateway_source_sha={revisions['gateway']}\n")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, ValueError, yaml.YAMLError) as error:
        print(str(error), file=sys.stderr)
        raise SystemExit(1) from None
