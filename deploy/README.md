# Deploying gridcast (AWS Lightsail, Ubuntu 24.04)

Server: `ubuntu@52.203.79.120` (static IP `gridcast-ip`, us-east-1, $7 plan).
SSH key on the dev PC: `~/.ssh/gridcast-lightsail.pem`.

## First-time setup
1. **Secrets.** Write `/etc/gridcast.env` from your local `.env` without printing it.
   The `env_to_systemd.py` helper drops inline comments, which systemd would keep as part of the value.
   ```
   uv run python deploy/env_to_systemd.py .env | ssh -i ~/.ssh/gridcast-lightsail.pem ubuntu@52.203.79.120 "sudo tee /etc/gridcast.env >/dev/null && sudo chmod 600 /etc/gridcast.env"
   ```
2. **Setup.**
   ```
   scp -i ~/.ssh/gridcast-lightsail.pem deploy/setup.sh ubuntu@52.203.79.120:
   ssh -i ~/.ssh/gridcast-lightsail.pem ubuntu@52.203.79.120 "sudo bash setup.sh"
   ```
   The first run prints a public key and stops. Add that key to GitHub as a **read-only** deploy key (repo Settings → Deploy keys), then run setup again.

## Dashboard (https://gridcast.hmedin.dev)
Needs a Cloudflare DNS `A` record `gridcast` -> 52.203.79.120 (DNS only, grey cloud) and
port 443 open in the Lightsail firewall. Then:
```
ssh -i ~/.ssh/gridcast-lightsail.pem ubuntu@52.203.79.120 "sudo bash /opt/gridcast/app/deploy/setup-web.sh"
```
nginx serves the React build (web/dist) and proxies /api to the FastAPI service on localhost:8001, over HTTPS (certbot renews automatically). update.sh rebuilds the React app on every deploy.

## Updating
```
ssh -i ~/.ssh/gridcast-lightsail.pem ubuntu@52.203.79.120 "sudo bash /opt/gridcast/app/deploy/update.sh"
```

## Checking on it
```
sudo systemctl status gridcast-worker
sudo journalctl -u gridcast-worker -f      # live logs
free -m                                    # memory and swap use
```
The `job_run` and `job_gap` tables in Supabase show every run and any data gaps.

## Maintenance
- **Monthly reboot:** `gridcast-reboot.timer` reboots the server at 3:15 AM Central on the first Sunday of each month, so kernel and library updates take effect. The worker and API start again on boot. Next run: `systemctl list-timers gridcast-reboot.timer`.
- **Weekly backup:** every Sunday at 4:30 AM Central the worker copies the locked forecasts, ERCOT's issue-time snapshots and the grades to `backups/<date>/` in the bucket, checks each file, and keeps the newest 8. Run one by hand with `uv run python -m pipeline.backup`.
