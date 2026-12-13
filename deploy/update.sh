#!/usr/bin/env bash
# Pull the latest code on the server, install, migrate, rebuild the web app and restart.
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
install -m 644 "$APP/deploy/gridcast-reboot.service" /etc/systemd/system/gridcast-reboot.service
install -m 644 "$APP/deploy/gridcast-reboot.timer" /etc/systemd/system/gridcast-reboot.timer

web=false
if systemctl is-enabled --quiet gridcast-api 2>/dev/null; then
    web=true
    install -m 644 "$APP/deploy/gridcast-api.service" /etc/systemd/system/gridcast-api.service
    bash "$APP/deploy/build-web.sh"
    install -m 644 "$APP/deploy/nginx-gridcast.conf" /etc/nginx/sites-available/gridcast
    nginx -t
fi

systemctl daemon-reload
systemctl enable --now gridcast-reboot.timer
systemctl restart gridcast-worker
if $web; then
    systemctl restart gridcast-api
    systemctl reload nginx
fi
systemctl --no-pager --lines=3 status gridcast-worker gridcast-api 2>/dev/null || true
