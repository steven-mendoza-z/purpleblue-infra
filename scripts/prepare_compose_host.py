#!/usr/bin/env python3
"""Run the pinned Compose-host Ansible bootstrap using protected runner inputs."""

from __future__ import annotations

import base64
import json
import os
import subprocess
import tempfile
from pathlib import Path

import yaml


def main() -> int:
    playbook_root = Path(os.environ["ANSIBLE_ROOT"]).resolve()
    host = os.environ["DEPLOY_HOST"]
    user = os.environ["DEPLOY_USER"]
    port = os.environ.get("DEPLOY_SSH_PORT", "22")
    known_hosts = os.environ["DEPLOY_SSH_KNOWN_HOSTS"]
    fingerprint = os.environ["DEPLOY_SSH_FINGERPRINT"]
    key = os.environ["DEPLOY_SSH_PRIVATE_KEY"]
    if key.startswith("LS0t"):
        key = base64.b64decode(key, validate=True).decode("utf-8")
    if not host or not user or not known_hosts or not fingerprint.startswith("SHA256:"):
        raise ValueError("host bootstrap requires the protected host, user, pinned host key and SSH key")
    versions = json.loads(os.environ["HOST_BOOTSTRAP_VARIABLES_JSON"])
    required = {"docker_ce_version", "docker_ce_cli_version", "containerd_io_version", "docker_compose_plugin_version"}
    if not isinstance(versions, dict) or not required <= versions.keys() or any(not isinstance(versions[k], str) or not versions[k] for k in required):
        raise ValueError("HOST_BOOTSTRAP_VARIABLES_JSON must include all four pinned Docker package versions")
    with tempfile.TemporaryDirectory(prefix="purpleblue-ansible-") as temp_dir:
        temp = Path(temp_dir)
        key_path, hosts_path = temp / "id", temp / "known_hosts"
        key_path.write_text(key.rstrip() + "\n", encoding="utf-8")
        key_path.chmod(0o600)
        hosts_path.write_text(known_hosts.rstrip() + "\n", encoding="utf-8")
        hosts_path.chmod(0o600)
        key_info = subprocess.run(["ssh-keygen", "-lf", str(hosts_path), "-E", "sha256"], check=True, text=True, capture_output=True).stdout
        if fingerprint not in key_info:
            raise ValueError("DEPLOY_SSH_FINGERPRINT does not match DEPLOY_SSH_KNOWN_HOSTS")
        public_key = subprocess.run(["ssh-keygen", "-y", "-f", str(key_path)], check=True, text=True, capture_output=True).stdout.strip()
        inventory = {
            "all": {
                "children": {
                    "compose_hosts": {
                        "hosts": {
                            "authorized_compose_host": {
                                "ansible_host": host,
                                "ansible_user": user,
                                "ansible_port": int(port),
                                "ansible_ssh_private_key_file": str(key_path),
                                "ansible_ssh_common_args": f"-o StrictHostKeyChecking=yes -o UserKnownHostsFile={hosts_path} -o IdentitiesOnly=yes",
                            }
                        }
                    }
                }
            }
        }
        inventory_path, vars_path = temp / "inventory.yml", temp / "host-vars.json"
        inventory_path.write_text(yaml.safe_dump(inventory, sort_keys=False), encoding="utf-8")
        extra_vars = {
            **versions,
            "purpleblue_deploy_user": user,
            "purpleblue_deploy_authorized_key": public_key,
        }
        vars_path.write_text(json.dumps(extra_vars), encoding="utf-8")
        env = os.environ.copy()
        env["ANSIBLE_HOST_KEY_CHECKING"] = "True"
        subprocess.run(
            ["ansible-playbook", "-i", str(inventory_path), str(playbook_root / "compose-host.yml"), "-e", f"@{vars_path}"],
            cwd=playbook_root,
            env=env,
            check=True,
        )
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, KeyError, ValueError, subprocess.CalledProcessError, json.JSONDecodeError, yaml.YAMLError) as error:
        print(str(error), file=os.sys.stderr)
        raise SystemExit(1) from None
