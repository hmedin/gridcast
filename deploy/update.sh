#!/usr/bin/env bash
# Pull the latest code on the server, install, migrate and restart.
#
#   sudo bash /opt/gridcast/app/deploy/update.sh
set -euo pipefail

# Run a command exactly as the worker would: same user, directory and secrets.
# (Sourcing the env file in bash would mangle values containing "$".)
run_as_service() {
    systemd-run --quiet --wait --pipe --collect \
        -p User=gridcast -p WorkingDirectory=/opt/gridcast/app \
        -p EnvironmentFile=/etc/gridcast.env \
        /opt/gridcast/.local/bin/"$@"
}
APP=/opt/gridcast/app
sudo -u gridcast -H bash -c "export PATH=\$HOME/.local/bin:\$PATH && cd $APP && git pull --ff-only && uv sync --frozen --no-dev"
run_as_service uv run --frozen --no-dev alembic upgrade head
install -m 644 "$APP/deploy/gridcast-worker.service" /etc/systemd/system/gridcast-worker.service
if [ -f /etc/systemd/system/gridcast-app.service ]; then
    install -m 644 "$APP/deploy/gridcast-app.service" /etc/systemd/system/gridcast-app.service
fi
systemctl daemon-reload
systemctl restart gridcast-worker
systemctl is-enabled --quiet gridcast-app 2>/dev/null && systemctl restart gridcast-app
systemctl --no-pager --lines=3 status gridcast-worker gridcast-app 2>/dev/null || true
