#!/usr/bin/env bash
# Dashboard setup (run after setup.sh): Node for building the React app, the API
# service, nginx and Let's Encrypt HTTPS. Safe to re-run.
#
#   sudo bash /opt/gridcast/app/deploy/setup-web.sh [email]
#
# Needs: DNS A record gridcast.hmedin.dev -> this server, and ports 80 + 443 open.
set -euo pipefail

DOMAIN=gridcast.hmedin.dev
EMAIL=${1:-}  # optional: Let's Encrypt emails only if renewal fails
APP=/opt/gridcast/app
NODE_DIR=/opt/gridcast/node
NODE_LINE=latest-v22.x

echo "== packages"
DEBIAN_FRONTEND=noninteractive apt-get install -y -q nginx certbot python3-certbot-nginx xz-utils

echo "== node (official build, checksum verified)"
if [ ! -x "$NODE_DIR/bin/node" ]; then
    tmp=$(mktemp -d)
    base="https://nodejs.org/dist/$NODE_LINE"
    curl -fsSL "$base/SHASUMS256.txt" -o "$tmp/SHASUMS256.txt"
    file=$(grep -oE 'node-v[0-9.]+-linux-x64\.tar\.xz' "$tmp/SHASUMS256.txt" | head -1)
    curl -fsSL "$base/$file" -o "$tmp/$file"
    (cd "$tmp" && grep " $file\$" SHASUMS256.txt | sha256sum -c -)
    mkdir -p "$NODE_DIR"
    tar -xJf "$tmp/$file" -C "$NODE_DIR" --strip-components=1
    rm -r "$tmp"
fi
"$NODE_DIR/bin/node" --version

echo "== build web"
bash "$APP/deploy/build-web.sh"

echo "== api service"
install -m 644 "$APP/deploy/gridcast-api.service" /etc/systemd/system/gridcast-api.service
systemctl daemon-reload
systemctl enable gridcast-api
systemctl restart gridcast-api

echo "== nginx"
chmod o+x /opt/gridcast  # let nginx reach web/dist
ln -sf /etc/nginx/sites-available/gridcast /etc/nginx/sites-enabled/gridcast
rm -f /etc/nginx/sites-enabled/default
if [ ! -d "/etc/letsencrypt/live/$DOMAIN" ]; then
    install -m 644 "$APP/deploy/nginx-gridcast-http.conf" /etc/nginx/sites-available/gridcast
    nginx -t && systemctl reload nginx
    if [ -n "$EMAIL" ]; then contact=(-m "$EMAIL"); else contact=(--register-unsafely-without-email); fi
    certbot certonly --nginx -d "$DOMAIN" --non-interactive --agree-tos "${contact[@]}"
fi
install -m 644 "$APP/deploy/nginx-gridcast.conf" /etc/nginx/sites-available/gridcast
nginx -t
systemctl reload nginx

echo "== retire the Streamlit dashboard"
if systemctl list-unit-files gridcast-app.service >/dev/null 2>&1; then
    systemctl disable --now gridcast-app 2>/dev/null || true
fi

systemctl list-timers certbot.timer --no-pager | head -3
echo "done: https://$DOMAIN"
