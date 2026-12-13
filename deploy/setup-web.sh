#!/usr/bin/env bash
# Dashboard setup (run after setup.sh): Streamlit service + nginx + Let's Encrypt HTTPS.
# Safe to re-run.
#
#   sudo bash /opt/gridcast/app/deploy/setup-web.sh [email]
#
# Needs: DNS A record gridcast.hmedin.dev -> this server, and ports 80 + 443 open.
set -euo pipefail

DOMAIN=gridcast.hmedin.dev
EMAIL=${1:-}  # optional: Let's Encrypt emails only if renewal fails
APP=/opt/gridcast/app

echo "== packages"
DEBIAN_FRONTEND=noninteractive apt-get install -y -q nginx certbot python3-certbot-nginx

echo "== dashboard service"
install -m 644 "$APP/deploy/gridcast-app.service" /etc/systemd/system/gridcast-app.service
systemctl daemon-reload
systemctl enable gridcast-app
systemctl restart gridcast-app

echo "== nginx"
install -m 644 "$APP/deploy/nginx-gridcast.conf" /etc/nginx/sites-available/gridcast
ln -sf /etc/nginx/sites-available/gridcast /etc/nginx/sites-enabled/gridcast
rm -f /etc/nginx/sites-enabled/default
nginx -t
systemctl reload nginx

echo "== HTTPS certificate"
if [ ! -d "/etc/letsencrypt/live/$DOMAIN" ]; then
    if [ -n "$EMAIL" ]; then contact=(-m "$EMAIL"); else contact=(--register-unsafely-without-email); fi
    certbot --nginx -d "$DOMAIN" --non-interactive --agree-tos "${contact[@]}" --redirect
fi
systemctl list-timers certbot.timer --no-pager | head -3
echo "done: https://$DOMAIN"
