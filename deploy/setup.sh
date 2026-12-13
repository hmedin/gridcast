#!/usr/bin/env bash
# One-time (and safe to re-run) server setup for gridcast on Ubuntu 24.04.
#
#   sudo bash setup.sh
#
# - 2 GB swap (the $7 plan has 1 GB RAM)
# - system user `gridcast`, home /opt/gridcast, with uv + Python 3.12
# - read-only GitHub deploy key; the repo is cloned to /opt/gridcast/app
# - systemd unit for the worker (secrets come from /etc/gridcast.env)
#
# nginx + HTTPS for the dashboard are added in a later step.
set -euo pipefail

# Run a command exactly as the worker would: same user, directory and secrets.
# (Sourcing the env file in bash would mangle values containing "$".)
run_as_service() {
    systemd-run --quiet --wait --pipe --collect \
        -p User=gridcast -p WorkingDirectory=/opt/gridcast/app \
        -p EnvironmentFile=/etc/gridcast.env \
        /opt/gridcast/.local/bin/"$@"
}

REPO="git@github.com:hmedin/gridcast.git"
HOME_DIR=/opt/gridcast
APP=$HOME_DIR/app
ENV_FILE=/etc/gridcast.env

# Run as the gridcast user, from its home folder, with its uv on PATH.
as_gridcast() { sudo -u gridcast -H bash -c "cd ~ && export PATH=\$HOME/.local/bin:\$PATH && $*"; }

echo "== swap"
if ! swapon --show | grep -q /swapfile; then
    fallocate -l 2G /swapfile
    chmod 600 /swapfile
    mkswap /swapfile
    swapon /swapfile
    grep -q '^/swapfile' /etc/fstab || echo '/swapfile none swap sw 0 0' >> /etc/fstab
fi
sysctl -q vm.swappiness=10
echo 'vm.swappiness=10' > /etc/sysctl.d/99-gridcast.conf

echo "== packages"
apt-get update -q
DEBIAN_FRONTEND=noninteractive apt-get install -y -q git curl libgomp1

echo "== user"
id gridcast >/dev/null 2>&1 || useradd --system --create-home --home-dir "$HOME_DIR" --shell /bin/bash gridcast

echo "== uv"
as_gridcast 'command -v uv >/dev/null || curl -LsSf https://astral.sh/uv/install.sh | sh'
as_gridcast 'uv python install 3.12'

echo "== deploy key"
if [ ! -f "$HOME_DIR/.ssh/id_ed25519" ]; then
    as_gridcast 'mkdir -p ~/.ssh && chmod 700 ~/.ssh && ssh-keygen -q -t ed25519 -N "" -C gridcast-server -f ~/.ssh/id_ed25519'
    as_gridcast 'ssh-keyscan -t ed25519 github.com >> ~/.ssh/known_hosts 2>/dev/null'
fi

echo "== repo"
if [ ! -d "$APP/.git" ]; then
    if ! as_gridcast "git ls-remote $REPO >/dev/null 2>&1"; then
        echo
        echo "Add this public key to GitHub as a READ-ONLY deploy key"
        echo "(repo Settings > Deploy keys > Add deploy key), then re-run this script:"
        echo
        cat "$HOME_DIR/.ssh/id_ed25519.pub"
        exit 2
    fi
    as_gridcast "git clone $REPO $APP"
fi

echo "== secrets"
if [ ! -f "$ENV_FILE" ]; then
    echo "Missing $ENV_FILE (copy it from your PC, see deploy/README.md)"; exit 3
fi
chown root:gridcast "$ENV_FILE"
chmod 640 "$ENV_FILE"

echo "== install + migrate"
as_gridcast "cd $APP && git pull --ff-only && uv sync --frozen --no-dev"
run_as_service uv run --frozen --no-dev alembic upgrade head

echo "== systemd"
install -m 644 "$APP/deploy/gridcast-worker.service" /etc/systemd/system/gridcast-worker.service
install -m 644 "$APP/deploy/gridcast-reboot.service" /etc/systemd/system/gridcast-reboot.service
install -m 644 "$APP/deploy/gridcast-reboot.timer" /etc/systemd/system/gridcast-reboot.timer
systemctl daemon-reload
systemctl enable --now gridcast-reboot.timer
systemctl enable gridcast-worker
systemctl restart gridcast-worker
sleep 3
systemctl --no-pager --lines=5 status gridcast-worker
echo "done"
