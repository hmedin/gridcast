# gridcast

**Can a model built only on public data forecast the Texas grid as well as ERCOT does?**

Every morning, gridcast forecasts the next operating day hour by hour for three targets:
Texas **electricity demand (load)**, **solar** generation and **wind** generation. Each
forecast is locked before 10:00 AM Central the day before, then graded against what
actually happened and against **ERCOT's own day-ahead forecast**. Success means matching
or beating ERCOT's error over a rolling 30 days.

Live dashboard: **https://gridcast.hmedin.dev**

The dashboard also tracks curtailment, prices, battery behaviour, grid tightness, a
next-day price-risk outlook, a map of Texas wind and solar, and the cleanest hours to
charge an EV.

## How it works

```
ERCOT (gridstatus) ──┐                         ┌──► 9:40 CT  issue: train + lock tomorrow's forecast
NOAA HRRR, NBM, NWS ─┼──► worker on Lightsail ─┼──► 10:02 CT snapshot ERCOT's day-ahead forecast
EIA-860M plants ─────┘    (APScheduler)        └──► hourly   grade finished days
                                │
                                ▼
          Postgres (Supabase) + Parquet archive (S3 bucket)
                                │
                                ▼
            FastAPI (api/) ──► React dashboard (web/), behind nginx
```

- **Data:**
  - ERCOT load, fuel mix, prices, solar/wind actuals and forecasts, outages and reserves.
  - Weather forecasts from NOAA (HRRR model at 40 Texas points, National Blend of Models
    at 29 airports) and NWS.
  - The location of every wind and solar plant from EIA.
  - A watcher checks ERCOT's posting lists every minute, so reports are fetched as soon as
    they appear.
- **Model:** one LightGBM model per target. It's trained on the 365 days ending two days
  before the target day, with weather forecasts as inputs (never observed weather). Solar
  and wind are modelled as a share of fleet capacity, so fleet growth carries through.
  Each forecast includes an 80% range.
- **Honest scoring:**
  - Forecasts are append-only; the database rejects edits and deletes.
  - ERCOT is compared using its newest forecast published before our 10:00 lock, on the
    same hours.
  - A simple baseline (same hour last week, adjusted for weather) is kept as a permanent
    benchmark.

## Where it stands

Walk-forward backtest over 2026 to date (Jan 1 – Dec 11, 345 days, about 8,280 hours per
target). Each day is forecast as if it were 10:00 CT the day before: the model trains on the
365 days ending two days before the target day (the latest day whose actuals are complete
at issue time), and uses only weather runs and ERCOT postings published before 10:00. Details and every experiment are
in [docs/BACKTEST.md](docs/BACKTEST.md).

These are backtest numbers. The model's settings were chosen on this same period, so they
are optimistic; only the live record counts as beating ERCOT.

| Target | gridcast | ERCOT day-ahead | Baseline |
|---|---|---|---|
| Load (MAPE) | 2.38% | **1.78%** | 4.35% |
| Solar (MAE, delivered output) | 1,184 MW | **1,032 MW** | 1,906 MW |
| Solar (MAE, could have produced) | 1,380 MW | **761 MW** | 2,022 MW |
| Wind (MAE, delivered output) | **1,754 MW** | 1,776 MW | 4,676 MW |
| Wind (MAE, could have produced) | 2,270 MW | **1,541 MW** | 5,088 MW |

Solar and wind are scored two ways. ERCOT forecasts what the plants could produce; when
output is curtailed, ERCOT looks like it missed and gridcast, which learns from curtailed
output, gets credit it didn't earn. Scored on what plants could have produced, ERCOT is
clearly ahead on both, so the wind result on delivered output is not a win.

How the live scorecard works (rules in CLAUDE.md, "Fair scoring"):
- Both forecasters are scored on the same days and the same hours (where gridcast, ERCOT
  and the actual all exist): MAPE for load, MAE in MW for solar and wind.
- A target is won when gridcast's average daily error over the last 30 days is at or
  below ERCOT's. Solar and wind must be ahead on both delivered and could-have-produced
  output.
- A day ERCOT forecast but gridcast didn't lock in time makes the window a loss, and
  there is no verdict until 28 of the 30 days are scored.
- ERCOT's forecast is its newest posting before our lock: the Seven-Day Load Forecast
  (NP3-565-CD, the in-use model's system total), STPPF solar (NP4-737-CD) and STWPF wind
  (NP4-732-CD).

The 80% range is calibrated on the 30 most recent days the model didn't train on; in the
backtest the actual falls inside it 77–80% of the time.
`uv run python -m model.compare --target wind --tag <tag>` adds bias, RMSE, best and worst
30-day stretches, and a bootstrap interval on the difference between two runs. Live
forecasting started on 2026-12-14 (first lock 2026-12-13) with `lgbm-v3`.

## Running it

Requires Python 3.12 with [uv](https://docs.astral.sh/uv/), Node 20+ for the dashboard,
and a Postgres database. Copy `.env.example` to `.env` and fill in `DATABASE_URL`, the
ERCOT API credentials and the archive bucket settings.

```bash
uv sync                                              # install
uv run alembic upgrade head                          # create the tables
uv run python -m pipeline.backfill --start 2022-01-01  # history (resumable)
uv run python -m pipeline.scheduler                  # the always-on worker
uv run python -m model.backtest --target load --start 2026-01-01
uv run python -m model.issue --dry-run --day 2026-12-13
uv run uvicorn api.main:app --port 8000              # API
cd web && npm install && npm run dev                 # dashboard (proxies /api to :8000)
uv run pytest && uv run ruff check .                 # tests and lint
```

Deployment to the server is described in [deploy/README.md](deploy/README.md).

## Layout

| Folder | What's in it |
|---|---|
| `pipeline/` | ingest jobs, posting watcher, weather (HRRR, NBM, NWS), backfill, archive, backups, scheduler |
| `model/` | features, baselines, training, issue, grade, backtest, metrics, carbon and price-risk rules |
| `db/` | SQLAlchemy models and Alembic migrations |
| `app/` | dashboard queries shared by the API |
| `api/` | FastAPI JSON API |
| `web/` | React + TypeScript dashboard (Vite, ECharts) |
| `deploy/` | systemd units, nginx config, setup and update scripts |
| `docs/` | plan and status (`PLAN.md`), backtest results (`BACKTEST.md`) |
| `tests/` | pytest, mirroring the folders above |

Project rules (no leakage, append-only forecasts, metrics) are in [CLAUDE.md](CLAUDE.md).

## Data sources

- **ERCOT**, via [gridstatus](https://github.com/gridstatus/gridstatus) and ERCOT's public
  API: system and zonal load, the 7-day load forecast, solar and wind actuals and
  forecasts (system and by region), fuel mix, settlement point prices, reserves and
  outages.
- **NOAA:** HRRR forecasts and the National Blend of Models from the AWS Open Data
  archive; NWS gridpoint forecasts and observations.
- **EIA-860M:** monthly generator inventory.
- **US Census** boundaries for the map; the `holidays` library; emission factors
  documented in `model/emission_factors.py`.
