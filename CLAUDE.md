# ERCOT Grid Forecaster

## Goal
Can a model built only on public data forecast the Texas grid as well
as ERCOT does? Every morning, forecast the next operating day hour by
hour for three targets:
- system load (demand)
- solar generation
- wind generation

Lock each forecast in, then grade it against what actually happened and
against ERCOT's own forecasts for the same targets. Success = matching
or beating ERCOT's error over a rolling 30-day window.

The dashboard also tracks curtailment, prices, and the cleanest hours
to charge an EV.

## Stack
- Python 3.12, managed with uv
- gridstatus for ERCOT data (load, fuel mix, prices, ERCOT forecasts)
- NOAA / NWS for weather (forecasts and observations)
- PostgreSQL (hosted) for all data
- pandas, LightGBM, SQLAlchemy
- Scheduler on an always-on host (cron or a small worker service)
- Dashboard: React + TypeScript (Vite, ECharts) in web/, served by nginx;
  JSON API with FastAPI in api/

## Commands
- Install: `uv sync`
- DB migrations: `uv run alembic upgrade head`
- Backfill history: `uv run python -m pipeline.backfill --start 2022-01-01`
- Ingest once (the 5-minute job): `uv run python -m pipeline.ingest`
- Issue tomorrow's forecast: `uv run python -m model.issue`
- Grade past forecasts: `uv run python -m model.grade`
- Train: `uv run python -m model.train --target load|solar|wind`
- Backtest: `uv run python -m model.backtest --target load --start 2024-01-01`
- API: `uv run uvicorn api.main:app --port 8000`
- Dashboard (dev): `cd web && npm run dev` (proxies /api to :8000);
  build: `npm run build`
- Test: `uv run pytest`
- Lint/format: `uv run ruff check . && uv run ruff format .`
- Before every commit/push: `uv run ruff format --check .` and `uv run ruff check .`
  on the WHOLE repo (migrations included), as CI does. The pre-commit hook in
  .githooks/ runs both; enable it per clone with `git config core.hooksPath .githooks`.

## Jobs
- Every 5 min: pull latest ERCOT load, fuel mix, prices, curtailment;
  upsert into Postgres.
- Every minute: check ERCOT's posting lists and fetch each report
  (forecasts, solar/wind, outages, hourly load, day-ahead prices) as soon
  as a new posting appears (pipeline.postings).
- Hourly: pull NWS weather forecasts and observations. Each morning: airport
  (ASOS) observations for the load cities (pipeline.asos).
- Daily at issue time: train/predict, store locked forecasts for all
  three targets, plus a snapshot of ERCOT's forecasts at that time.
- Daily after the operating day ends: grade yesterday's forecasts.

## Layout
- pipeline/   ingestion jobs, cleaning, scheduling
- model/      features, training, issuing, grading, backtesting
- db/         SQLAlchemy models + Alembic migrations
- app/        dashboard queries shared by the API (no UI code)
- api/        FastAPI JSON API for the dashboard
- web/        React dashboard
- tests/      pytest tests, mirrors the folders above

## Forecasting rules (most important)
- No leakage. A forecast for day D uses only data available at issue
  time (10:00 US/Central on day D-1).
- Use weather FORECASTS as model inputs, never observed weather for the
  target day. Observed weather is for labels and analysis, and for measuring
  how far past forecasts ran off (bias correction), using only days up to D-2.
- Forecasts are append-only. Never overwrite, edit, or regenerate a
  locked forecast; the scorecard must be honest.
- Compare against ERCOT's forecasts as published at the same issue
  time, on the same hours.
- Metrics: MAPE and MAE (MW) for load; MAE and error normalized by
  installed capacity for solar and wind (MAPE breaks near zero output).
  Don't change metrics without asking.

## Fair scoring (no false wins)
A "win" must mean gridcast forecast better, not that the comparison was
easier for us. Each rule closes a way to win without forecasting better:
- Same days, same hours. Both sides are scored from the grade table on the
  hours where gridcast, ERCOT and the actual all exist. ERCOT's history from
  before we went live is context, never the comparison.
- A missed day counts against us. Since the first live forecast, a day ERCOT
  forecast but we didn't lock by issue time makes the 30-day window a loss;
  skipping hard days must never help.
- No verdict until the window is full (28+ scored days of 30).
- Solar and wind win only if gridcast is ahead on BOTH delivered output and
  potential output (what the fleet could have produced, max(actual, HSL)).
  ERCOT forecasts potential; our model learns curtailed output, so scoring on
  delivered output alone can credit us for curtailment ERCOT didn't forecast.
  Potential is noisy at ramps (HSL is a snapshot, output an hourly average),
  which errs against us, never for us.
- Grade every day. A day missing a few actual hours at the source is graded on
  the hours that exist (all forecasters on the same hours), not dropped.
- ERCOT's benchmark is its newest posting before issue time, never an older
  one; inputs we use must have been published before issue time, checked
  against the source's posting time where it gives one.
- Backtests are not the record. Model choices are tuned on the backtest
  period, so its numbers are optimistic; say so when reporting them, and
  claim "beats ERCOT" only from the live locked record. Report both scores
  (output and potential) for solar/wind whenever reporting results.

## Dashboard panels
- Scorecard: our error vs ERCOT's, per target, daily and rolling 30-day
- Forecast vs actual vs ERCOT forecast, hourly chart
- Curtailment of solar and wind over time
- Prices: day-ahead vs real-time
- Cleanest hours to charge an EV: rank hours by carbon intensity
  estimated from the fuel mix (document the emission factors used)

## Data notes
- Store all timestamps in UTC; convert to US/Central only for display.
- DST days have 23 or 25 hours; handle and test them explicitly.
- Weather: weight stations by load zone for load; use West/Panhandle
  sites for wind and the solar-heavy regions for solar.
- ERCOT data can be revised; record pull time on every row and upsert.
- Secrets (ERCOT_API_KEY = subscription key, ERCOT_API_USERNAME,
  ERCOT_API_PASSWORD, DATABASE_URL) live in .env; on the server in
  /etc/gridcast.env.

## Conventions
- Type hints everywhere; small, pure functions where possible.
- Every job is idempotent and safe to re-run; handle API failures with
  retries and log gaps instead of crashing.
- Add a test for any new transform, feature, or grading rule.
- Keep a simple baseline per target (e.g. same hour last week, adjusted
  for weather) as a permanent benchmark.
- Small, focused commits with clear messages.

## Don'ts
- Don't commit .env, data dumps, or model artifacts.
- Don't add dependencies without saying why.
- Don't edit or delete locked forecast records.