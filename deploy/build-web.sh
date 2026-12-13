#!/usr/bin/env bash
# Build the React app into web/dist. Run as root; builds as the gridcast user.
set -euo pipefail
APP=/opt/gridcast/app
NODE_DIR=/opt/gridcast/node
sudo -u gridcast -H bash -c "cd $APP/web && export PATH=$NODE_DIR/bin:\$PATH && npm ci --no-fund --no-audit --loglevel=error && npm run build >/dev/null"
echo "web built: $(du -sh $APP/web/dist | cut -f1)"
