#!/usr/bin/env bash
set -Eeuo pipefail

remote_bootstrap() {
  set -Eeuo pipefail

  DEPLOY_USER="$(printf '%s' "$DEPLOY_USER_B64" | base64 --decode)"
  DEPLOY_PUBLIC_KEY="$(printf '%s' "$DEPLOY_PUBLIC_KEY_B64" | base64 --decode)"
  BACKUP_SERVICE_USER="$(printf '%s' "$BACKUP_SERVICE_USER_B64" | base64 --decode)"

  fail() {
    printf 'Host preparation failed: %s\n' "$1" >&2
    exit 1
  }

  [[ "$DEPLOY_USER" =~ ^[a-z_][a-z0-9_-]{0,31}$ ]] || fail 'invalid deployment username'
  [[ "$BACKUP_SERVICE_USER" =~ ^[a-z_][a-z0-9_-]{0,31}$ ]] || fail 'invalid backup service username'
  [[ "$DEPLOY_USER" != "$BACKUP_SERVICE_USER" ]] || fail 'deployment and backup accounts must differ'
  [[ "$DEPLOY_PUBLIC_KEY" =~ ^(ssh-ed25519|ssh-rsa|ecdsa-sha2-nistp(256|384|521))[[:space:]][A-Za-z0-9+/=]+ ]] || fail 'deployment key is not a supported SSH public key'

  [[ -r /etc/os-release ]] || fail 'cannot identify the operating system'
  # shellcheck disable=SC1091
  source /etc/os-release
  [[ "${ID:-}" == ubuntu ]] || fail "Ubuntu required; detected ${PRETTY_NAME:-unknown}"
  [[ "$(ps -p 1 -o comm= | tr -d '[:space:]')" == systemd ]] || fail 'systemd is required'

  ubuntu_codename="${UBUNTU_CODENAME:-${VERSION_CODENAME:-}}"
  case "$ubuntu_codename" in
    jammy)
      docker_ce_version='5:29.10.2-1~ubuntu.22.04~jammy'
      docker_ce_cli_version='5:29.10.2-1~ubuntu.22.04~jammy'
      containerd_io_version='2.4.3-1~ubuntu.22.04~jammy'
      docker_compose_plugin_version='5.8.1-1~ubuntu.22.04~jammy'
      ;;
    noble)
      docker_ce_version='5:29.10.2-1~ubuntu.24.04~noble'
      docker_ce_cli_version='5:29.10.2-1~ubuntu.24.04~noble'
      containerd_io_version='2.4.3-1~ubuntu.24.04~noble'
      docker_compose_plugin_version='5.8.1-1~ubuntu.24.04~noble'
      ;;
    stonking)
      docker_ce_version='5:29.10.1-1~ubuntu.26.10~stonking'
      docker_ce_cli_version='5:29.10.1-1~ubuntu.26.10~stonking'
      containerd_io_version='2.4.3-1~ubuntu.26.10~stonking'
      docker_compose_plugin_version='5.8.1-1~ubuntu.26.10~stonking'
      ;;
    *) fail "Ubuntu release '$ubuntu_codename' has no Docker package pins" ;;
  esac

  docker_arch="$(dpkg --print-architecture)"
  [[ "$docker_arch" == amd64 || "$docker_arch" == arm64 ]] || fail "unsupported Docker repository architecture '$docker_arch'"
  id "$DEPLOY_USER" >/dev/null 2>&1 || fail "SSH deployment account '$DEPLOY_USER' does not exist on the host"

  export DEBIAN_FRONTEND=noninteractive
  apt-get update
  apt-get install --yes ca-certificates curl

  install -d -o root -g root -m 0755 /etc/apt/keyrings
  curl --fail --silent --show-error --location \
    "https://download.docker.com/linux/ubuntu/gpg" \
    --output /etc/apt/keyrings/docker.asc
  chown root:root /etc/apt/keyrings/docker.asc
  chmod 0644 /etc/apt/keyrings/docker.asc

  cat > /etc/apt/sources.list.d/docker.sources <<EOF
Types: deb
URIs: https://download.docker.com/linux/ubuntu
Suites: $ubuntu_codename
Components: stable
Architectures: $docker_arch
Signed-By: /etc/apt/keyrings/docker.asc
EOF
  chown root:root /etc/apt/sources.list.d/docker.sources
  chmod 0644 /etc/apt/sources.list.d/docker.sources
  apt-get update

  conflicting_packages=()
  for package in docker.io docker-compose docker-compose-v2 docker-doc docker-buildx podman-docker containerd runc; do
    package_status="$(dpkg-query --show --showformat='${db:Status-Abbrev}' "$package" 2>/dev/null || true)"
    if [[ "$package_status" == ii* ]]; then
      conflicting_packages+=("$package")
    fi
  done
  if ((${#conflicting_packages[@]})); then
    apt-get remove --yes "${conflicting_packages[@]}"
  fi

  # A failed earlier install can leave packages unpacked; finish their setup
  # after removing Ubuntu's conflicting Compose package.
  dpkg --configure --pending
  apt-get install --yes \
    "docker-ce=$docker_ce_version" \
    "docker-ce-cli=$docker_ce_cli_version" \
    "containerd.io=$containerd_io_version" \
    "docker-compose-plugin=$docker_compose_plugin_version"

  systemctl daemon-reload
  systemctl enable --now docker

  usermod --append --groups docker "$DEPLOY_USER"
  deploy_home="$(getent passwd "$DEPLOY_USER" | cut -d: -f6)"
  deploy_group="$(id -gn "$DEPLOY_USER")"
  [[ -n "$deploy_home" ]] || fail "cannot find the home directory for '$DEPLOY_USER'"
  install -d -o "$DEPLOY_USER" -g "$deploy_group" -m 0700 "$deploy_home/.ssh"
  touch "$deploy_home/.ssh/authorized_keys"
  if ! grep --fixed-strings --line-regexp --quiet -- "$DEPLOY_PUBLIC_KEY" "$deploy_home/.ssh/authorized_keys"; then
    printf '%s\n' "$DEPLOY_PUBLIC_KEY" >> "$deploy_home/.ssh/authorized_keys"
  fi
  chown "$DEPLOY_USER:$deploy_group" "$deploy_home/.ssh/authorized_keys"
  chmod 0600 "$deploy_home/.ssh/authorized_keys"

  sudoers_file="/etc/sudoers.d/90-$DEPLOY_USER-deploy"
  printf '%s ALL=(root) NOPASSWD: ALL\n' "$DEPLOY_USER" > "$sudoers_file"
  chown root:root "$sudoers_file"
  chmod 0440 "$sudoers_file"
  visudo --check --file "$sudoers_file"

  if ! id "$BACKUP_SERVICE_USER" >/dev/null 2>&1; then
    useradd --create-home --shell /usr/sbin/nologin --groups docker "$BACKUP_SERVICE_USER"
  else
    usermod --shell /usr/sbin/nologin --append --groups docker "$BACKUP_SERVICE_USER"
  fi
  backup_home="$(getent passwd "$BACKUP_SERVICE_USER" | cut -d: -f6)"
  rm -f "/etc/sudoers.d/90-$BACKUP_SERVICE_USER-deploy"
  if [[ -n "$backup_home" && -f "$backup_home/.ssh/authorized_keys" ]]; then
    filtered_keys="$(mktemp)"
    grep --fixed-strings --line-regexp --invert-match -- "$DEPLOY_PUBLIC_KEY" \
      "$backup_home/.ssh/authorized_keys" > "$filtered_keys" || true
    install -o "$BACKUP_SERVICE_USER" -g "$(id -gn "$BACKUP_SERVICE_USER")" \
      -m 0600 "$filtered_keys" "$backup_home/.ssh/authorized_keys"
    rm -f "$filtered_keys"
  fi

  install -d -o "$DEPLOY_USER" -g docker -m 0750 \
    /srv/purpleblue /var/backups/purpleblue
  install -d -o root -g docker -m 0710 /etc/purpleblue
  chown root:docker /etc/purpleblue
  chmod 0710 /etc/purpleblue

  printf 'Prepared %s on Ubuntu %s (%s, %s).\n' \
    "$DEPLOY_USER" "${VERSION_ID:-unknown}" "$ubuntu_codename" "$docker_arch"
}

if [[ "${1:-}" == --remote ]]; then
  remote_bootstrap
  exit 0
fi

fail() {
  printf 'Host preparation failed: %s\n' "$1" >&2
  exit 1
}

for required_variable in DEPLOY_HOST DEPLOY_USER DEPLOY_SSH_PORT DEPLOY_SSH_KNOWN_HOSTS DEPLOY_SSH_FINGERPRINT DEPLOY_SSH_PRIVATE_KEY; do
  [[ -n "${!required_variable:-}" ]] || fail "missing required input $required_variable"
done
[[ "$DEPLOY_HOST" =~ ^[A-Za-z0-9][A-Za-z0-9.:-]*$ ]] || fail 'invalid DEPLOY_HOST'
[[ "$DEPLOY_USER" =~ ^[a-z_][a-z0-9_-]{0,31}$ ]] || fail 'invalid DEPLOY_USER'
[[ "$DEPLOY_SSH_PORT" =~ ^[0-9]{1,5}$ ]] || fail 'invalid DEPLOY_SSH_PORT'
port_number=$((10#$DEPLOY_SSH_PORT))
((port_number >= 1 && port_number <= 65535)) || fail 'invalid DEPLOY_SSH_PORT'
DEPLOY_SSH_PORT="$port_number"
[[ "$DEPLOY_SSH_FINGERPRINT" =~ ^SHA256:[A-Za-z0-9+/]+$ ]] || fail 'invalid DEPLOY_SSH_FINGERPRINT'

script_path="$(cd -- "$(dirname -- "$0")" && pwd)/$(basename -- "$0")"
temp_dir="$(mktemp -d)"
trap 'rm -rf "$temp_dir"' EXIT
umask 077
private_key_path="$temp_dir/id_deploy"
known_hosts_path="$temp_dir/known_hosts"
if [[ "$DEPLOY_SSH_PRIVATE_KEY" == LS0t* ]]; then
  printf '%s' "$DEPLOY_SSH_PRIVATE_KEY" | base64 --decode > "$private_key_path" || fail 'DEPLOY_SSH_PRIVATE_KEY is not valid Base64'
else
  printf '%s\n' "$DEPLOY_SSH_PRIVATE_KEY" > "$private_key_path"
fi
printf '%s\n' "$DEPLOY_SSH_KNOWN_HOSTS" > "$known_hosts_path"
chmod 0600 "$private_key_path" "$known_hosts_path"

if ! ssh-keygen -y -P '' -f "$private_key_path" > "$temp_dir/deploy.pub" 2>/dev/null; then
  fail 'DEPLOY_SSH_PRIVATE_KEY could not be read; provide an unencrypted private key or its Base64 text'
fi
public_key="$(cat "$temp_dir/deploy.pub")"
host_fingerprints="$(ssh-keygen -lf "$known_hosts_path" -E sha256 2>/dev/null | awk '{print $2}')" || fail 'DEPLOY_SSH_KNOWN_HOSTS could not be parsed'
grep --fixed-strings --line-regexp --quiet -- "$DEPLOY_SSH_FINGERPRINT" <<< "$host_fingerprints" || fail 'DEPLOY_SSH_FINGERPRINT does not match DEPLOY_SSH_KNOWN_HOSTS'

encode() {
  printf '%s' "$1" | base64 --wrap=0
}

remote_command="sudo -n env DEPLOY_USER_B64=$(encode "$DEPLOY_USER") DEPLOY_PUBLIC_KEY_B64=$(encode "$public_key") BACKUP_SERVICE_USER_B64=$(encode iam-deploy) bash -s -- --remote"
ssh \
  -i "$private_key_path" \
  -p "$DEPLOY_SSH_PORT" \
  -o BatchMode=yes \
  -o IdentitiesOnly=yes \
  -o StrictHostKeyChecking=yes \
  -o "UserKnownHostsFile=$known_hosts_path" \
  "$DEPLOY_USER@$DEPLOY_HOST" \
  "$remote_command" < "$script_path"
