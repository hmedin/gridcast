# gridcast plan and status

CLAUDE.md holds the rules; this file holds the plan and where we are. Keep it
updated at the end of each step so any session (local or cloud) can pick up.

## Status (2026-12-13)
| Step | State |
|---|---|
| 1. Scaffold (uv, Python 3.12, layout) | done |
| 2. Postgres schema on Supabase, append-only locks | done |
| 3. Ingest jobs + weather + worker | done, run live, 41 tests passing |
| 4. Deploy the worker to Lightsail (moved up so jobs run with the PC off) | done: live at 52.203.79.120 since 2026-12-12 23:17 UTC, peak 297 MB |
| 5. Backfill history | done on the PC 2026-12-12: hourly load since 2022; ERCOT day-ahead snapshots, HRRR, prices and fuel mix for 2026-06-12 onward (fuel mix through 2026-11-30, ERCOT's yearly file updates ~monthly). Known source gap: no ERCOT hourly load for 2025-12-04. Option: extend HRRR another 6 months. |
| 6. Model + backtest, one target at a time | **first round done**: full-year walk-forward backtest (Jan–Dec 2026, 365-day training) and 7 experiments; still behind ERCOT on all 3, well ahead of the baseline. Results and next ideas in `docs/BACKTEST.md`. |
| 7. Issue + grade | **live** since 2026-12-13: model.issue locks tomorrow at 9:40 CT (retries 9:46, 9:51), ERCOT snapshot 10:02, model.grade hourly. Model `lgbm-v3` from the first live day (NBM for load; ECMWF wind + regional wind models). |
| 8. Dashboard behind nginx | done: React (web/) + FastAPI (api/) at https://gridcast.hmedin.dev since 2026-12-12; Streamlit retired and removed. Fills in our model once steps 6-7 land. |

## Decisions already made
- **Benchmark = ERCOT's day-ahead forecast.** That's ERCOT's newest posting before our issue time (10:00 CT on D-1):
  - load: system total from the 7-day load forecast
  - solar: STPPF
  - wind: STWPF

  It's snapshotted into `ercot_forecast_snapshot` at issue time. Day-Ahead *Market* prices are not the benchmark. A secondary, context-only benchmark is ERCOT's last forecast before each hour (`ercot_forecast_latest`).
- **Weather inputs:**
  - NOAA HRRR is the model input. Its archive lets backtests use real past forecasts.
  - NWS forecasts are the fallback input for load only, since they have no turbine-height wind and no sunlight.
  - NWS observations are for labels and analysis only.
- **Locked rows are append-only, enforced by a database trigger** on `forecast` and `ercot_forecast_snapshot`. Row-level security is on for every table, so Supabase's public API can't touch them.
- **Hosting:**
  - Lightsail $7/mo (1 GB RAM + 2 GB swap) runs the worker and Streamlit as systemd services, behind nginx + Let's Encrypt.
  - Supabase free Postgres holds all the data.
  - Secrets live in `/etc/gridcast.env` on the server, never in the repo.
- **Dashboard:** Streamlit first. Its SQL lives in `app/queries.py` so FastAPI + React can reuse it later.
- **Storage budget (Supabase free tier = 500 MB):**
  - Prices at hubs and load zones only.
  - Only the 48 h horizon of NWS forecasts. Old NWS pulls are pruned, keeping the last pull before each issue time.
  - HRRR keeps only the hours of the operating day each run covers.

## Step 4: Lightsail deploy
- `deploy/setup.sh` does the server install:
  - uv, Python 3.12, nginx, certbot, and 2 GB of swap
  - a `gridcast` user, the repo at `/opt/gridcast`, and `uv sync`
  - the systemd units, then `alembic upgrade head`
- Units: `gridcast-worker.service` runs `python -m pipeline.scheduler`. `gridcast-app.service` (Streamlit) is added in step 8.
- Done: $7 plan, Ubuntu 24.04, static IP 52.203.79.120 (`gridcast-ip`), read-only deploy key `lightsail-server`. See `deploy/README.md` for commands.
- Checks:
  - The worker is active after a reboot.
  - `job_run` fills every 5 minutes and `job_gap` stays empty.

## Step 5: Backfill (on the server, resumable)
- **ERCOT from 2022-01-01**, using the ERCOT API with the key in `/etc/gridcast.env`:
  - hourly load
  - solar/wind actuals + HSL
  - ERCOT forecast *vintages* for the backtest period. Store only the day-ahead posting per day in `ercot_forecast_snapshot` (source = `backfill`), not every posting.
- **HRRR:** 6 months first, then extend to 2 years. One run per day: the latest extended run that would have been available before 10:00 CT, about 1 minute each.
- Installed solar/wind capacity history goes into `renewable_capacity`.

## Step 6: Model
- **Baseline per target:** same hour last week, adjusted for weather. It's a permanent benchmark.
- **LightGBM per target**, trained on HRRR forecasts:
  - load: degree-hours, dewpoint by zone, hour, weekday, holidays
  - solar: capacity factor from sunlight and cloud cover, plus sun position
  - wind: capacity factor from 80 m wind speed and direction
- `model.backtest --target X` walks forward through the history, comparing us vs ERCOT day-ahead vs the baseline on the same hours.

## Step 7: Issue and grade
- **`model.issue`:**
  - It refuses to run if the day is already issued or 10:00 CT has passed.
  - It uses only data pulled before the issue time.
  - It writes our forecast, the baseline and the ERCOT snapshot in one transaction.
- **`model.grade`** runs once every hour of the day has an actual.
  - Load: MAPE and MAE.
  - Solar and wind: MAE and MAE normalized by installed capacity.
  - Don't change metrics without asking.
- **Worker schedule:** issue at 09:15, retried at 09:30 and 09:45 (idempotent); grade hourly.

## Step 8: Dashboard panels
- Scorecard, daily and rolling 30-day, per target
- Hourly chart: our forecast vs actual vs ERCOT's forecast
- Curtailment estimate (HSL minus actual)
- Prices: day-ahead vs real-time (negative-hours panel removed by request)
- Cleanest hours to charge an EV, with the emission factors documented
- Warning when data is stale, from `job_run`

## Working locally (Windows)
- Set `PYTHONUTF8=1`, because the herbie library prints emoji the Windows console can't display.
- `uv` is in `~/.local/bin`.

## Queued: second weather sources (2026-12-13)
Backtests running on the PC: ECMWF screen (`--ecmwf`), wind by region (`--wind-regions`),
NBM grid (`--nbm-grid`). For any source that beats the current model:
1. Store its 14 hourly summary drivers (the `g_`/`e_` aggregates) at download time,
   with a version tag; the issue job refuses mixed versions.
2. Backtest from the stored summaries; results must match the full-data run exactly.
3. Add its daily fetch before 9:40 CT; dry-run the issue on the server and measure memory.
4. Ask the owner before switching the live model to a new version.

## Queued: cleaner "could have produced" estimate

HSL is a point reading while output is an hourly average, so potential = max(actual, HSL)
shows false curtailment at ramps (about 1-2 GW in solar evening hours). Averaging HSL
with the next hour made mornings worse (2026-12-13 test), so the timing isn't simple.
Find a rule validated on data (e.g. only gaps that persist and occur at low/negative
prices) before changing the potential basis; any change is a metric change (ask first).

## Queued: housekeeping (keep last)

- Node 22 -> 24 LTS for the server's web build (deploy/setup-web.sh NODE_LINE) and CI
  (setup-node `node-version`), so both match the dev PC. Node 22 is supported until
  April 2027. Rebuild the site and check it after the switch.
