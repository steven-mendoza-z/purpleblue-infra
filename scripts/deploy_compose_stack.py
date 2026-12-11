#!/usr/bin/env python3
"""Package and deploy the caller-owned central Compose stack over pinned SSH."""

from __future__ import annotations

import base64
import json
import os
import re
import shlex
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path


def run(args: list[str], *, data: bytes | None = None, capture: bool = False) -> bytes:
    result = subprocess.run(args, input=data, check=True, stdout=subprocess.PIPE if capture else None)
    return result.stdout if capture else b""


def env(name: str, *, required: bool = True) -> str:
    value = os.environ.get(name, "")
    if required and not value.strip():
        raise ValueError(f"required GitHub value {name} is missing")
    return value


def dotenv(value: str) -> str:
    if any(char in value for char in "\x00\r\n"):
        raise ValueError("Compose environment values cannot contain control newlines")
    return "'" + value.replace("\\", "\\\\").replace("'", "\\'") + "'"


def main() -> None:
    if len(sys.argv) != 2:
        raise SystemExit("Usage: deploy_compose_stack.py CALLER_DIRECTORY")
    infra_root = Path(__file__).resolve().parents[1]
    caller_root = Path(sys.argv[1]).resolve()
    compose_candidates = (caller_root / "compose.yml", caller_root / "docker-compose.yml")
    compose_source = next((path for path in compose_candidates if path.is_file()), compose_candidates[0])
    gateway_source = caller_root / "gateway.yml"
    for source, label in ((compose_source, "Compose"), (gateway_source, "Gateway configuration")):
        if caller_root not in source.resolve().parents or not source.is_file():
            if label == "Compose":
                raise ValueError("Compose file is missing; expected compose.yml or docker-compose.yml at the repository root")
            raise ValueError(f"{label} file is missing or outside the repository")
    limits_source = infra_root / "templates/gateway-limits.conf"
    if not limits_source.is_file():
        raise ValueError("Gateway limits template is missing from purpleblue-infra")
    key = env("DEPLOY_SSH_PRIVATE_KEY")
    if key.startswith("LS0t"):
        key = base64.b64decode(key, validate=True).decode()
    host, user, port = env("DEPLOY_HOST"), env("DEPLOY_USER"), env("DEPLOY_SSH_PORT", required=False) or "22"
    if not re.fullmatch(r"[A-Za-z0-9_.:-]+", host) or not re.fullmatch(r"[a-z_][a-z0-9_-]{0,31}", user):
        raise ValueError("DEPLOY_HOST or DEPLOY_USER is invalid")
    if not re.fullmatch(r"[0-9]{1,5}", port) or int(port) > 65535:
        raise ValueError("DEPLOY_SSH_PORT is invalid")
    known_hosts, fingerprint = env("DEPLOY_SSH_KNOWN_HOSTS"), env("DEPLOY_SSH_FINGERPRINT")
    if "\n" in fingerprint or not fingerprint.startswith("SHA256:"):
        raise ValueError("DEPLOY_SSH_FINGERPRINT is invalid")

    values = {
        "IAM_IMAGE_TAG": env("IAM_IMAGE_TAG", required=False) or "latest",
        "GATEWAY_IMAGE_TAG": env("GATEWAY_IMAGE_TAG", required=False) or "latest",
        "IAM_DJANGO_ALLOWED_HOSTS": env("IAM_DJANGO_ALLOWED_HOSTS"),
        "IAM_DEFAULT_FROM_EMAIL": env("IAM_DEFAULT_FROM_EMAIL"),
        "IAM_GOOGLE_CLIENT_ID": env("IAM_GOOGLE_CLIENT_ID", required=False),
        "IAM_GOOGLE_CALLBACK_URL": env("IAM_GOOGLE_CALLBACK_URL"),
        "IAM_JWT_ISSUER": env("IAM_JWT_ISSUER"),
        "IAM_JWT_ACTIVE_KID": env("IAM_JWT_ACTIVE_KID"),
        "IAM_DJANGO_CSRF_TRUSTED_ORIGINS": env("IAM_DJANGO_CSRF_TRUSTED_ORIGINS", required=False),
        "GATEWAY_LETSENCRYPT_EMAIL": env("GATEWAY_LETSENCRYPT_EMAIL"),
        "GATEWAY_HOSTS": env("GATEWAY_HOSTS"),
    }
    for name in ("IAM_IMAGE_TAG", "GATEWAY_IMAGE_TAG"):
        if not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}", values[name]):
            raise ValueError(f"{name} must be a valid container image tag")

    secrets = {
        "postgres_password": env("POSTGRES_PASSWORD"),
        "django_secret_key": env("DJANGO_SECRET_KEY"),
        "iam_jwt_private_key": env("IAM_JWT_PRIVATE_KEY"),
        "iam_oauth_encryption_key": env("IAM_OAUTH_ENCRYPTION_KEY"),
        "iam_smtp_password": env("EMAIL_HOST_PASSWORD"),
        "iam_google_client_secret": env("IAM_GOOGLE_CLIENT_SECRET"),
        "iam_gateway_event_secret": env("IAM_GATEWAY_EVENT_SECRET"),
    }
    private_key = secrets["iam_jwt_private_key"]
    if private_key.startswith("LS0t"):
        secrets["iam_jwt_private_key"] = base64.b64decode(private_key, validate=True).decode()
    if len(secrets["iam_gateway_event_secret"]) < 32:
        raise ValueError("IAM_GATEWAY_EVENT_SECRET must contain at least 32 characters")

    public_keys = json.loads(env("IAM_JWT_PUBLIC_KEYS_JSON"))
    if not isinstance(public_keys, dict) or not public_keys:
        raise ValueError("IAM_JWT_PUBLIC_KEYS_JSON must be a non-empty JSON object")
    package_dir = Path(tempfile.mkdtemp(prefix="purpleblue-stack-"))
    (package_dir / "compose").mkdir()
    (package_dir / "compose/.runtime-secrets").mkdir()
    (package_dir / "compose/.runtime-public-keys").mkdir()
    (package_dir / "compose/.runtime-secrets").chmod(0o700)
    for source, target in ((compose_source, package_dir / "compose/docker-compose.production.yml"),
                           (limits_source, package_dir / "compose/gateway-limits.conf"),
                           (gateway_source, package_dir / "compose/gateway.yml")):
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(source.read_bytes())
    (package_dir / "compose/.runtime").mkdir()

    for filename, value in secrets.items():
        path = package_dir / "compose/.runtime-secrets" / filename
        path.write_text(value.rstrip() + "\n", encoding="utf-8")
        path.chmod(0o600)
    for kid, encoded in public_keys.items():
        if not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", kid) or not isinstance(encoded, str):
            raise ValueError("IAM_JWT_PUBLIC_KEYS_JSON has an invalid key entry")
        (package_dir / "compose/.runtime-public-keys" / (kid + ".pub")).write_bytes(base64.b64decode(encoded, validate=True))

    # The Redis password stays on the VM across releases so the existing AOF
    # volume remains readable. The remote deploy script builds runtime.json.
    values["REDIS_PASSWORD_FILE"] = "/etc/purpleblue/central/redis_password"
    values["POSTGRES_DB"] = "iam_service"
    values["POSTGRES_USER"] = "iam_service"
    values["POSTGRES_PASSWORD"] = secrets["postgres_password"]
    dotenv_text = "".join(f"{name}={dotenv(value)}\n" for name, value in values.items())
    (package_dir / "compose/.env").write_text(dotenv_text, encoding="utf-8")
    (package_dir / "compose/.env").chmod(0o600)

    remote_script = r'''#!/usr/bin/env bash
set -Eeuo pipefail
install_root=/srv/iam-service/current
secret_root=/etc/purpleblue/central
stage="$HOME/.purpleblue-deploy/compose"
sudo install -d -o "$(id -un)" -g docker -m 0750 "$install_root"
sudo install -d -o "$(id -un)" -g docker -m 0750 "$secret_root"
mkdir -p "$HOME/nginx-infra/nginx"/{certs,vhost.d,html,conf.d,acme}
mkdir -p "$stage/.runtime" "$stage/.runtime-secrets"
legacy_redis_password=/etc/purpleblue-infra/steven-mendoza-z-purpleblue-deploy/production/gateway/persistent/redis_password
if [[ ! -s "$secret_root/redis_password" ]] && sudo test -s "$legacy_redis_password"; then
  sudo install -o "$(id -un)" -g docker -m 0600 "$legacy_redis_password" "$secret_root/redis_password"
fi
if [[ ! -s "$secret_root/redis_password" ]]; then (umask 077; openssl rand -hex 32 > "$secret_root/redis_password"); fi
chmod 600 "$secret_root/redis_password"
install -m 0600 "$secret_root/redis_password" "$stage/.runtime-secrets/redis_password"
printf '\nNGINX_DATA_DIR=%s\nGATEWAY_RUNTIME_UID=%s\nGATEWAY_RUNTIME_GID=%s\n' "$HOME/nginx-infra/nginx" "$(id -u)" "$(id -g)" >> "$stage/.env"
python3 - "$secret_root/redis_password" "$stage/.runtime-secrets/iam_gateway_event_secret" "$stage/.runtime/gateway-runtime.json" <<'PY'
import json, pathlib, sys
password = pathlib.Path(sys.argv[1]).read_text().strip()
event_secret = pathlib.Path(sys.argv[2]).read_text().strip()
pathlib.Path(sys.argv[3]).write_text(json.dumps({
    "redis_url": f"redis://default:{password}@redis:6379/0",
    "iam_event_secret": event_secret,
    "redis_durable_replicas": 0,
    "redis_durability_timeout_ms": 5000,
}, separators=(",", ":")))
PY
chmod 600 "$stage/.env" "$stage/.runtime/gateway-runtime.json"
docker network inspect nginx-proxy-net >/dev/null 2>&1 || docker network create nginx-proxy-net >/dev/null
docker network inspect purpleblue-backend >/dev/null 2>&1 || docker network create --internal purpleblue-backend >/dev/null
docker network inspect gateway-control-net >/dev/null 2>&1 || docker network create --internal gateway-control-net >/dev/null
cd "$stage"
docker compose --project-name purpleblue-central --env-file .env -f docker-compose.production.yml config --quiet
docker compose --project-name purpleblue-central --env-file .env -f docker-compose.production.yml pull

# Retire the former independent stacks only after config validation and image pull.
if [[ -f "$install_root/docker-compose.production.yml" && -f "$install_root/.env" ]]; then
  docker compose --project-name iam-service --env-file "$install_root/.env" -f "$install_root/docker-compose.production.yml" down
fi
legacy_gateway=/srv/purpleblue-infra/steven-mendoza-z-purpleblue-deploy/production/gateway/current
if [[ -f "$legacy_gateway/docker-compose.gateway.yml" && -f "$legacy_gateway/.env" ]]; then
  docker compose --project-name gw-purpleblue-central-production --env-file "$legacy_gateway/.env" -f "$legacy_gateway/docker-compose.gateway.yml" down
fi
legacy_nginx="$HOME/nginx-infra"
if [[ -f "$legacy_nginx/docker-compose.infra.yml" && -f "$legacy_nginx/.env" ]]; then
  docker compose --project-name nginx-infra --env-file "$legacy_nginx/.env" -f "$legacy_nginx/docker-compose.infra.yml" down
fi

rm -rf "$install_root/.runtime-secrets" "$install_root/.runtime-public-keys" "$install_root/.runtime" "$install_root/environments" "$install_root/compose"
cp -a "$stage/." "$install_root/"
install -m 0644 "$install_root/gateway-limits.conf" "$HOME/nginx-infra/nginx/conf.d/gateway-limits.conf"
sudo install -d -o root -g docker -m 0750 /etc/iam-service
sudo install -o "$(id -un)" -g docker -m 0640 "$install_root/.env" /etc/iam-service/compose.env
cd "$install_root"
docker compose --project-name purpleblue-central --env-file .env -f docker-compose.production.yml config --quiet
docker compose --project-name purpleblue-central --env-file .env -f docker-compose.production.yml up -d db redis docker-socket-proxy nginx nginx-proxy-gen nginx-proxy-acme
docker compose --project-name purpleblue-central --env-file .env -f docker-compose.production.yml run --rm iam python manage.py migrate --noinput
docker compose --project-name purpleblue-central --env-file .env -f docker-compose.production.yml up -d iam authz-outbox-worker gateway
docker compose --project-name purpleblue-central --env-file .env -f docker-compose.production.yml ps
'''
    (package_dir / "deploy.sh").write_text(remote_script, encoding="utf-8")
    archive = package_dir / "stack.tar.gz"
    with tarfile.open(archive, "w:gz") as tar:
        for path in package_dir.rglob("*"):
            if path == archive or not path.is_file():
                continue
            tar.add(path, arcname=path.relative_to(package_dir).as_posix())
    archive.chmod(0o600)

    tmp = Path(tempfile.mkdtemp(prefix="purpleblue-ssh-"))
    key_path, known_path = tmp / "id", tmp / "known_hosts"
    key_path.write_text(key.rstrip() + "\n", encoding="utf-8")
    key_path.chmod(0o600)
    known_path.write_text(known_hosts.rstrip() + "\n", encoding="utf-8")
    actual = run(["ssh-keygen", "-lf", str(known_path), "-E", "sha256"], capture=True).decode()
    if fingerprint not in actual:
        raise ValueError("DEPLOY_SSH_FINGERPRINT does not match DEPLOY_SSH_KNOWN_HOSTS")
    ssh_base = ["ssh", "-i", str(key_path), "-p", port, "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes", "-o", "StrictHostKeyChecking=yes", "-o", f"UserKnownHostsFile={known_path}"]
    scp_base = ["scp", "-i", str(key_path), "-P", port, "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes", "-o", "StrictHostKeyChecking=yes", "-o", f"UserKnownHostsFile={known_path}"]
    destination = f"{user}@{host}"
    run([*ssh_base, destination, "mkdir -p ~/.purpleblue-deploy"])
    run([*scp_base, str(archive), f"{destination}:.purpleblue-deploy/stack.tar.gz"])
    ghcr_user, ghcr_token = env("GHCR_USER"), env("GHCR_TOKEN")
    remote_login = "docker login ghcr.io --username " + shlex.quote(ghcr_user) + " --password-stdin"
    run([*ssh_base, destination, remote_login], data=ghcr_token.encode("utf-8"))
    remote = "cd ~/.purpleblue-deploy && trap 'rm -rf compose environments deploy.sh stack.tar.gz' EXIT && tar -xzf stack.tar.gz && bash deploy.sh"
    try:
        run([*ssh_base, destination, remote])
    finally:
        subprocess.run([*ssh_base, destination, "docker logout ghcr.io"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


if __name__ == "__main__":
    main()
