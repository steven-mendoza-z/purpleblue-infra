#!/usr/bin/env python3
"""Deploy validated Docker Compose services to an authorized existing VM."""

from __future__ import annotations

import io
import json
import os
import re
import shlex
import subprocess
import sys
import tarfile
import tempfile
import base64
import hashlib
from pathlib import Path, PurePosixPath

import yaml


def run(args: list[str], *, env: dict[str, str] | None = None, data: bytes | None = None) -> bytes:
    return subprocess.run(args, check=True, env=env, input=data, stdout=subprocess.PIPE).stdout


def read_json_env(name: str, *, required: bool = True) -> dict:
    raw = os.environ.get(name, "")
    if not raw and not required:
        return {}
    try:
        value = json.loads(raw)
    except json.JSONDecodeError as error:
        raise ValueError(f"{name} must contain a valid JSON object") from error
    if not isinstance(value, dict):
        raise ValueError(f"{name} must be a JSON object")
    return value


def mask_values(value: object) -> None:
    if isinstance(value, str) and value:
        escaped = value.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
        print(f"::add-mask::{escaped}", flush=True)
        try:
            nested = json.loads(value)
        except json.JSONDecodeError:
            return
        if isinstance(nested, (dict, list)):
            mask_values(nested)
    elif isinstance(value, dict):
        for nested in value.values():
            mask_values(nested)
    elif isinstance(value, list):
        for nested in value:
            mask_values(nested)


def ssh_base(host: str, port: str, known_hosts: str, fingerprint: str, key: str) -> tuple[list[str], dict[str, str]]:
    if not host or not re.fullmatch(r"[A-Za-z0-9_.:-]+", host):
        raise ValueError("DEPLOY_HOST is missing or invalid")
    if not re.fullmatch(r"[0-9]{1,5}", port) or int(port) > 65535:
        raise ValueError("DEPLOY_SSH_PORT is invalid")
    if not re.fullmatch(r"[a-z_][a-z0-9_-]{0,31}", os.environ.get("DEPLOY_USER", "")):
        raise ValueError("DEPLOY_USER is missing or invalid")
    if not known_hosts or "\n" in known_hosts or not fingerprint.startswith("SHA256:"):
        raise ValueError("pinned DEPLOY_SSH_KNOWN_HOSTS and DEPLOY_SSH_FINGERPRINT are required")
    temp = tempfile.mkdtemp(prefix="purpleblue-ssh-")
    key_path = Path(temp) / "id"
    hosts_path = Path(temp) / "known_hosts"
    if key.startswith("LS0t"):
        key = base64.b64decode(key, validate=True).decode("utf-8")
    key_path.write_text(key.rstrip() + "\n", encoding="utf-8")
    key_path.chmod(0o600)
    hosts_path.write_text(known_hosts.rstrip() + "\n", encoding="utf-8")
    hosts_path.chmod(0o600)
    ssh = ["ssh", "-i", str(key_path), "-p", port, "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes", "-o", f"UserKnownHostsFile={hosts_path}", "-o", "IdentitiesOnly=yes"]
    scp = ["scp", "-i", str(key_path), "-P", port, "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes", "-o", f"UserKnownHostsFile={hosts_path}", "-o", "IdentitiesOnly=yes"]
    actual = run(["ssh-keygen", "-lf", str(hosts_path), "-E", "sha256"]).decode()
    if fingerprint not in actual:
        raise ValueError("DEPLOY_SSH_FINGERPRINT does not match the pinned known-host key")
    return [*ssh, f"{os.environ['DEPLOY_USER']}@{host}"], {"scp": json.dumps(scp), "temp": temp}


def git_ref(repo: str, ref: str, token: str) -> tuple[Path, str, tempfile.TemporaryDirectory]:
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repo):
        raise ValueError("invalid source repository")
    temp = tempfile.TemporaryDirectory(prefix="purpleblue-source-")
    root = Path(temp.name)
    askpass = root / "askpass.sh"
    askpass.write_text('#!/bin/sh\ncase "$1" in *Username*) echo x-access-token ;; *) echo "$PB_REPOSITORY_TOKEN" ;; esac\n', encoding="utf-8")
    askpass.chmod(0o700)
    env = os.environ.copy()
    env.update({"GIT_ASKPASS": str(askpass), "GIT_TERMINAL_PROMPT": "0", "PB_REPOSITORY_TOKEN": token or "x"})
    url = f"https://github.com/{repo}.git"
    resolved = ref
    if not re.fullmatch(r"[a-f0-9]{40}", ref):
        resolved = run(["git", "ls-remote", url, ref, f"refs/tags/{ref}", f"refs/tags/{ref}^{{}}"], env=env).decode().splitlines()[0].split()[0]
    checkout = root / "source"
    run(["git", "init", str(checkout)])
    run(["git", "-C", str(checkout), "remote", "add", "origin", url])
    run(["git", "-C", str(checkout), "fetch", "--depth", "1", "origin", resolved], env=env)
    run(["git", "-C", str(checkout), "checkout", "--detach", "FETCH_HEAD"])
    return checkout, resolved, temp


def safe_archive_path(name: str) -> str:
    path = PurePosixPath(name)
    if path.is_absolute() or ".." in path.parts or "\0" in name:
        raise ValueError("unsafe file path in deployment archive")
    return str(path)


def main() -> int:
    if len(sys.argv) != 3:
        raise SystemExit("Usage: deploy_compose_manifest.py CALLER_DIR MANIFEST_PATH")
    caller = Path(sys.argv[1]).resolve()
    manifest_path = (caller / sys.argv[2]).resolve()
    if caller not in manifest_path.parents:
        raise ValueError("manifest must be inside the caller checkout")
    plan = json.loads(os.environ["PLAN_JSON"])["deployment"]
    manifest = yaml.safe_load(manifest_path.read_text(encoding="utf-8"))
    deployment = manifest["infrastructure"]["deployments"][plan["id"]]
    variables = read_json_env("GITHUB_VARIABLES_JSON")
    secrets = read_json_env("DEPLOYMENT_SECRET_VALUES_JSON", required=False)
    direct_secrets = {
        "POSTGRES_PASSWORD": "DIRECT_POSTGRES_PASSWORD",
        "DJANGO_SECRET_KEY": "DIRECT_DJANGO_SECRET_KEY",
        "IAM_JWT_PRIVATE_KEY": "DIRECT_IAM_JWT_PRIVATE_KEY",
        "IAM_OAUTH_ENCRYPTION_KEY": "DIRECT_IAM_OAUTH_ENCRYPTION_KEY",
        "EMAIL_HOST_PASSWORD": "DIRECT_EMAIL_HOST_PASSWORD",
        "IAM_GOOGLE_CLIENT_SECRET": "DIRECT_IAM_GOOGLE_CLIENT_SECRET",
        "IAM_GATEWAY_EVENT_SECRET": "DIRECT_IAM_GATEWAY_EVENT_SECRET",
    }
    secrets.update({name: os.environ[env_name] for name, env_name in direct_secrets.items() if os.environ.get(env_name)})
    has_managed_redis = any(service.get("runtime", {}).get("managed_redis") for service in plan["services"].values())
    if not secrets.get("GATEWAY_RUNTIME_JSON") and has_managed_redis and secrets.get("IAM_GATEWAY_EVENT_SECRET"):
        secrets["GATEWAY_RUNTIME_JSON"] = json.dumps({
            "iam_event_secret": secrets["IAM_GATEWAY_EVENT_SECRET"],
            "redis_durable_replicas": 0,
            "redis_durability_timeout_ms": 5000,
        })
    tokens = read_json_env("SOURCE_REPOSITORY_TOKENS_JSON", required=False)
    direct_tokens = {
        "steven-mendoza-z/iam-service": "DIRECT_IAM_REPOSITORY_TOKEN",
        "steven-mendoza-z/gateway": "DIRECT_GATEWAY_REPOSITORY_TOKEN",
        "steven-mendoza-z/nginx-server": "DIRECT_NGINX_REPOSITORY_TOKEN",
    }
    tokens.update({repo: os.environ[env_name] for repo, env_name in direct_tokens.items() if os.environ.get(env_name)})
    mask_values(secrets)
    mask_values(tokens)
    mask_values(os.environ.get("DEPLOY_SSH_PRIVATE_KEY", ""))
    host = os.environ.get("DEPLOY_HOST", "")
    key = os.environ.get("DEPLOY_SSH_PRIVATE_KEY", "")
    if not key:
        raise ValueError("DEPLOY_SSH_PRIVATE_KEY is required")
    ssh, ssh_meta = ssh_base(host, os.environ.get("DEPLOY_SSH_PORT", "22"), os.environ.get("DEPLOY_SSH_KNOWN_HOSTS", ""), os.environ.get("DEPLOY_SSH_FINGERPRINT", ""), key)
    scp = json.loads(ssh_meta["scp"])
    user_host = ssh[-1]
    refresh = os.environ.get("INFRA_REFRESH", "false").lower() == "true"
    rebuild = os.environ.get("INFRA_REBUILD", "false").lower() == "true"
    repo_slug = os.environ["GITHUB_REPOSITORY"].replace("/", "-")

    for service_id, spec in plan["services"].items():
        src = spec["source"]
        token = tokens.get(src["repository"], "")
        checkout, revision, checkout_tmp = git_ref(src["repository"], src["ref"], token)
        try:
            compose = src["compose"]
            compose_file = safe_archive_path(compose["file"])
            if not (checkout / compose_file).is_file():
                raise ValueError(f"{service_id}: Compose file not found at the selected revision")
            resolved_env: dict[str, str] = {}
            generated_public_keys: dict[str, str] = {}
            project = compose["project"]
            remote_dir = spec.get("install_path") or f"/srv/purpleblue-infra/{repo_slug}/{plan['environment']}/{service_id}/current"
            secret_root = f"/etc/purpleblue-infra/{repo_slug}/{plan['environment']}/{service_id}"
            managed_redis = spec["runtime"].get("managed_redis")
            for key_name, value in spec["runtime"]["variables"].items():
                if isinstance(value, dict):
                    if "var" in value:
                        if value["var"] not in variables:
                            raise ValueError(f"required GitHub variable {value['var']} is missing")
                        value = variables[value["var"]]
                    else:
                        if "secret_file" in value:
                            value = f"{secret_root}/secrets/{PurePosixPath(value['secret_file']).name}"
                        elif "generated_secret_file" in value:
                            value = f"{secret_root}/persistent/{PurePosixPath(value['generated_secret_file']).name}"
                        else:
                            var_name = value["public_keys_dir"]
                            raw_keys = variables.get(var_name)
                            if isinstance(raw_keys, str):
                                try:
                                    raw_keys = json.loads(raw_keys)
                                except json.JSONDecodeError as error:
                                    raise ValueError(f"required GitHub variable {var_name} must contain a valid JSON object") from error
                            if not isinstance(raw_keys, dict) or not raw_keys:
                                raise ValueError(f"required public-key variable {var_name} is missing or invalid")
                            for kid, encoded_key in raw_keys.items():
                                if not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", kid) or not isinstance(encoded_key, str):
                                    raise ValueError("the public-key variable contains an invalid entry")
                                generated_public_keys[kid + ".pub"] = base64.b64decode(encoded_key, validate=True).decode("utf-8")
                            value = f"{secret_root}/jwt-public"
                resolved_env[key_name] = str(value).lower() if isinstance(value, bool) else str(value)
            secret_files = {}
            runtime_json_files = {}
            for filename, secret_ref in spec["runtime"]["secret_files"].items():
                secret_name = secret_ref["secret"]
                if not secrets.get(secret_name):
                    raise ValueError(f"required GitHub secret {secret_name} is missing")
                secret_value = secrets[secret_name]
                if secret_ref["encoding"] == "base64":
                    secret_value = base64.b64decode(secret_value, validate=True).decode("utf-8")
                secret_files[filename] = secret_value
            for key_name, secret_name in spec["runtime"]["secrets"].items():
                if secret_name not in secrets or not secrets[secret_name]:
                    raise ValueError(f"required GitHub secret {secret_name} is missing")
                resolved_env[key_name] = str(secrets[secret_name])
            for filename, var_name in spec["runtime"]["json_files"].items():
                if isinstance(var_name, dict):
                    value = secrets.get(var_name["secret"])
                    if not value:
                        raise ValueError(f"required GitHub secret {var_name['secret']} is missing")
                else:
                    value = variables.get(var_name)
                    if value is None:
                        raise ValueError(f"required GitHub variable {var_name} is missing")
                if isinstance(value, str):
                    json.loads(value)
                runtime_json_files[filename] = json.dumps(value, separators=(",", ":"))
            state_dir = f"/var/lib/purpleblue-infra/{repo_slug}/{plan['environment']}"
            state_name = re.sub(r"[^a-zA-Z0-9_.-]", "-", service_id) + ".json"
            state = json.loads(run(ssh + [f"cat {shlex.quote(state_dir + '/' + state_name)} 2>/dev/null || true"]).decode() or "{}")
            same_revision = state.get("revision") == revision and state.get("version") == spec["version"]
            config_identity = {
                "compose": compose,
                "config_files": spec["config_files"],
                "runtime": spec["runtime"],
                "migrations": spec["migrations"],
                "healthcheck": spec["healthcheck"],
            }
            config_hash = hashlib.sha256(json.dumps(config_identity, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
            same_config = state.get("config_hash") == config_hash if "config_hash" in state else not managed_redis
            if same_revision and same_config and not refresh and not rebuild:
                print(f"{service_id}: skipped (version and source unchanged)")
                checkout_tmp.cleanup()
                continue

            with tempfile.NamedTemporaryFile(suffix=".tar.gz", delete=False) as archive_file:
                archive_path = Path(archive_file.name)
            try:
                with tarfile.open(archive_path, "w:gz") as archive:
                    for path in checkout.rglob("*"):
                        if ".git" in path.parts or path.is_symlink() or not path.is_file() or path.name == ".env" or path.name.startswith(".env."):
                            continue
                        archive.add(path, arcname="app/" + path.relative_to(checkout).as_posix())
                    for caller_path, destination in spec["config_files"].items():
                        source_file = (caller / caller_path).resolve()
                        if caller not in source_file.parents or not source_file.is_file():
                            raise ValueError(f"missing or unsafe caller config file: {caller_path}")
                        archive.add(source_file, arcname="app/" + safe_archive_path(destination))
                    env_bytes = "".join(f"{k}={shlex.quote(v)}\n" for k, v in sorted(resolved_env.items())).encode()
                    info = tarfile.TarInfo("app/.env")
                    info.mode = 0o600
                    info.size = len(env_bytes)
                    archive.addfile(info, io.BytesIO(env_bytes))
                    for filename, value in secret_files.items():
                        data = value.encode()
                        info = tarfile.TarInfo("app/" + safe_archive_path(filename))
                        info.mode = 0o600
                        info.size = len(data)
                        archive.addfile(info, io.BytesIO(data))
                    for filename, value in generated_public_keys.items():
                        data = value.encode()
                        info = tarfile.TarInfo("app/.runtime-public-keys/" + safe_archive_path(filename))
                        info.mode = 0o644
                        info.size = len(data)
                        archive.addfile(info, io.BytesIO(data))
                    for filename, value in runtime_json_files.items():
                        data = value.encode()
                        info = tarfile.TarInfo("app/.runtime-json-files/" + safe_archive_path(filename))
                        info.mode = 0o600
                        info.size = len(data)
                        archive.addfile(info, io.BytesIO(data))
                remote_archive = f"/tmp/purpleblue-{repo_slug}-{plan['environment']}-{service_id}-{os.environ['GITHUB_RUN_ID']}.tar.gz"
                run(scp + [str(archive_path), f"{user_host}:{remote_archive}"])
            finally:
                archive_path.unlink(missing_ok=True)

            services = compose["services"]
            commands = spec["migrations"]
            script = r'''set -Eeuo pipefail
dir=$1; archive=$2; project=$3; compose_file=$4; services=$5; state_dir=$6; state_file=$7; revision=$8; version=$9; mode=${10}; health=${11}; health_service=${12}; run_id=${13}; migration_json=${14}; build=${15}; networks=${16}; secret_root=${17}; runtime_json_paths=${18}; managed_redis=${19}; config_hash=${20}
sudo install -d -o "$(id -un)" -g docker "$(dirname "$dir")" "$state_dir" "$secret_root"
chmod 700 "$state_dir"
if [[ "$managed_redis" != '{}' ]]; then
  sudo install -d -o "$(id -un)" -g docker -m 700 "$secret_root/persistent"
  password_file=$(python3 - "$managed_redis" "$secret_root" <<'PY'
import json, pathlib, sys
config = json.loads(sys.argv[1])
print(pathlib.Path(sys.argv[2], "persistent", config["password_file"]))
PY
)
  if [[ ! -s "$password_file" ]]; then
    temporary="$password_file.tmp.$$"
    (umask 077; python3 -c 'import secrets; print(secrets.token_hex(32))' > "$temporary")
    sudo mv "$temporary" "$password_file"
  fi
  sudo chmod 0444 "$password_file"
fi
stage=$(mktemp -d "$(dirname "$dir")/.stage.XXXXXX")
trap 'rm -rf "$stage"' EXIT
chmod 600 "$archive"
tar -xzf "$archive" -C "$stage" --no-same-owner
rm -f "$archive"
python3 - "$networks" <<'PY'
import json, subprocess, sys
for network in json.loads(sys.argv[1]):
    name = network["name"]
    result = subprocess.run(["docker", "network", "inspect", "--format", "{{.Internal}}", name], text=True, capture_output=True)
    if result.returncode:
        command = ["docker", "network", "create", "--driver", "bridge"]
        if network["internal"]: command.append("--internal")
        subprocess.run([*command, name], check=True, stdout=subprocess.DEVNULL)
    elif result.stdout.strip().lower() != str(network["internal"]).lower():
        raise SystemExit(f"network {name} exists with the wrong internal setting")
PY
sudo rm -rf "$secret_root/secrets" "$secret_root/jwt-public" "$secret_root/json"
if [[ -d "$stage/app/.runtime-secrets" ]]; then sudo mv "$stage/app/.runtime-secrets" "$secret_root/secrets"; fi
if [[ -d "$stage/app/.runtime-public-keys" ]]; then sudo mv "$stage/app/.runtime-public-keys" "$secret_root/jwt-public"; fi
if [[ -d "$stage/app/.runtime-json-files" ]]; then
  sudo mv "$stage/app/.runtime-json-files" "$secret_root/json"
  python3 - "$secret_root" "$stage/app" "$runtime_json_paths" <<'PY'
import json, os, pathlib, sys
root, app = pathlib.Path(sys.argv[1]), pathlib.Path(sys.argv[2])
for relative in json.loads(sys.argv[3]):
    target = root / "json" / relative
    link = app / relative
    link.parent.mkdir(parents=True, exist_ok=True)
    if link.exists() or link.is_symlink(): link.unlink()
    link.symlink_to(target)
PY
fi
if [[ "$managed_redis" != '{}' ]]; then
  python3 - "$secret_root" "$managed_redis" <<'PY'
import json, pathlib, sys
root, config = pathlib.Path(sys.argv[1]), json.loads(sys.argv[2])
password = (root / "persistent" / config["password_file"]).read_text(encoding="utf-8").strip()
runtime = root / "json" / config["runtime_json_file"]
document = json.loads(runtime.read_text(encoding="utf-8"))
document["redis_url"] = f"redis://default:{password}@{config['service']}:6379/0"
runtime.write_text(json.dumps(document, separators=(",", ":")), encoding="utf-8")
runtime.chmod(0o600)
PY
fi
sudo chown -R "$(id -un):docker" "$secret_root"
sudo chmod 700 "$secret_root" "$secret_root/secrets" "$secret_root/jwt-public" "$secret_root/json" 2>/dev/null || true
if [[ "$mode" == build || "$mode" == rebuild ]]; then
  if [[ "$build" == true ]]; then docker compose -p "$project" --env-file "$stage/app/.env" -f "$stage/app/$compose_file" build $services;
  else docker compose -p "$project" --env-file "$stage/app/.env" -f "$stage/app/$compose_file" pull $services; fi
fi
if [[ -e "$dir" ]]; then mv "$dir" "$dir.previous-$run_id"; fi
mv "$stage/app" "$dir"
cd "$dir"
for item in "$@"; do :; done
'''
            # Migration command list is encoded as JSON and parsed remotely only as argv.
            migration_json = json.dumps(commands, separators=(",", ":"))
            script += r'''python3 - "$migration_json" "$project" "$compose_file" <<'PY'
import json, subprocess, sys
commands = json.loads(sys.argv[1])
for item in commands:
    subprocess.run(["docker", "compose", "-p", sys.argv[2], "-f", sys.argv[3], "run", "--rm", item["service"], *item["command"]], check=True)
PY
if [[ "$project" == gw-* ]]; then printf '\nGATEWAY_RUNTIME_UID=%s\nGATEWAY_RUNTIME_GID=%s\n' "$(id -u)" "$(id -g)" >> "$dir/.env"; fi
docker compose -p "$project" --env-file "$dir/.env" -f "$dir/$compose_file" up -d $services
deadline=$((SECONDS+180))
while (( SECONDS < deadline )); do
  ready=1
  status=$(docker compose -p "$project" --env-file "$dir/.env" -f "$dir/$compose_file" ps --format '{{.Health}} {{.State}}' "$health_service" | tail -n 1 || true)
  if [[ "$health" == healthy && "$status" != healthy* ]]; then ready=0; fi
  if [[ "$health" == running && "$status" != *running* && "$status" != healthy* ]]; then ready=0; fi
  if (( ready )); then
    printf '{"revision":"%s","version":"%s","config_hash":"%s","run_id":"%s"}\n' "$revision" "$version" "$config_hash" "$run_id" > "$state_dir/$state_file.tmp"
    chmod 600 "$state_dir/$state_file.tmp"
    mv "$state_dir/$state_file.tmp" "$state_dir/$state_file"
    exit 0
  fi
  sleep 5
done
docker compose -p "$project" --env-file "$dir/.env" -f "$dir/$compose_file" ps >&2
exit 1
'''
            args = [
                remote_dir, remote_archive, project, compose_file,
                " ".join(services), state_dir, state_name, revision, spec["version"],
                "rebuild" if rebuild and spec.get("build", True) else "deploy" if same_revision else "build",
                spec["healthcheck"].get("mode", "healthy"), spec["healthcheck"]["service"],
                os.environ.get("GITHUB_RUN_ID", "local"),
            ]
            args.extend([
                migration_json,
                str(spec.get("build", True)).lower(),
                json.dumps(deployment.get("networks", []), separators=(",", ":")),
                secret_root,
                json.dumps(list(runtime_json_files), separators=(",", ":")),
                json.dumps(managed_redis or {}, separators=(",", ":")),
                config_hash,
            ])
            run(ssh + ["bash -s -- " + " ".join(shlex.quote(value) for value in args)], data=script.encode())
            print(f"{service_id}: deployed revision {revision}")
        finally:
            checkout_tmp.cleanup()
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, KeyError, ValueError, subprocess.CalledProcessError, yaml.YAMLError, json.JSONDecodeError) as error:
        print(str(error), file=sys.stderr)
        raise SystemExit(1) from None
