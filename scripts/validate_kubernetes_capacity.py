#!/usr/bin/env python3
"""Fail before rollout when the cluster cannot meet declared host placement."""

from __future__ import annotations

import json
import sys
from pathlib import Path


def main() -> int:
    if len(sys.argv) != 3:
        raise SystemExit("Usage: validate_kubernetes_capacity.py MANIFEST_JSON NODES_JSON")
    manifest = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    node_list = json.loads(Path(sys.argv[2]).read_text(encoding="utf-8"))
    nodes = node_list.get("items")
    if not isinstance(nodes, list):
        raise ValueError("Kubernetes node response must contain an items list")

    def eligible_hostnames(selector: dict[str, str]) -> set[str]:
        result: set[str] = set()
        for node in nodes:
            metadata = node.get("metadata", {})
            spec = node.get("spec", {})
            if spec.get("unschedulable", False):
                continue
            labels = metadata.get("labels", {})
            if any(labels.get(key) != value for key, value in selector.items()):
                continue
            ready = any(
                condition.get("type") == "Ready" and condition.get("status") == "True"
                for condition in node.get("status", {}).get("conditions", [])
            )
            if not ready:
                continue
            tainted = any(
                taint.get("effect") in {"NoSchedule", "NoExecute"}
                for taint in spec.get("taints", [])
            )
            if tainted:
                continue
            hostname = labels.get("kubernetes.io/hostname")
            if isinstance(hostname, str) and hostname:
                result.add(hostname)
        return result

    placement_specs = list(manifest.get("workloads", []))
    gateway = manifest.get("gateway")
    if isinstance(gateway, dict):
        placement_specs.append(gateway)

    for workload in placement_specs:
        workload_id = workload["id"]
        placement = workload["placement"]
        hosts = eligible_hostnames(placement.get("node_selector", {}))
        if placement["mode"] == "spread" and len(hosts) < placement["min_domains"]:
            raise ValueError(
                f"workload {workload_id!r} requires {placement['min_domains']} eligible hostnames, found {len(hosts)}"
            )
        if placement["mode"] == "colocate" and not hosts:
            raise ValueError(f"workload {workload_id!r} has no eligible host for colocate placement")
        print(f"{workload_id}: {len(hosts)} eligible host(s)")

    for datastore_id, datastore in manifest.get("datastores", {}).items():
        if datastore.get("mode") != "in-cluster":
            continue
        hosts = eligible_hostnames(datastore.get("placement", {}).get("node_selector", {}))
        if not hosts:
            raise ValueError(f"database {datastore_id!r} has no eligible host")
        print(f"database {datastore_id}: {len(hosts)} eligible host(s)")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, ValueError, KeyError, json.JSONDecodeError) as error:
        print(str(error), file=sys.stderr)
        raise SystemExit(1) from None
