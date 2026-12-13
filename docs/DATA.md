# Data review (2026-12-13)

Two checks over Jan 2025 – Dec 2026: a completeness audit (`uv run python -m model.audit`)
and an independent review of the values themselves.

## What the model sees

`model.audit` builds every target's features day by day and reports days the builder
dropped, any model input column over 2% empty in a month, and the raw coverage behind
them.

- No day dropped for any target; no model input over 2% empty in any month.
- HRRR, ECMWF (wind only, by design) and NBM all chosen from runs available before
  issue time; their age at the start of the operating day: HRRR 17–24 h, ECMWF 29–30 h,
  NBM median 17 h.
- The issue job records any input that is empty for the whole day being forecast, and
  the regional wind fallback, as gaps on the status page.

## Fixed

| Problem | Cause | Fix |
|---|---|---|
| Regional wind HSL empty for all history | Parser looked for `HSL <region>`; ERCOT's report (NP4-742-CD) only has `COP HSL <region>`, in 2024–2026 files alike | Parser reads `COP HSL`; history refetched (`wind_region --need-hsl`) |
| Missing columns stored as NULL silently | Parsers skipped columns they couldn't find | `pipeline.schema.require`: zone load, grid conditions, weather assumptions, regional wind, EIA plants and HRRR fields now raise, logged as a gap the same day |
| NBM missing on 3 days | NOAA posted the 12Z and 06Z bulletins after 10:00 CT (correctly not used) | Fall back to D-1 00Z or D-2 18Z when posted in time; 2 of the 3 days filled (2025-05-28: nothing was posted in time) |
| Solar/wind HSL and ERCOT forecast doubled around the fall-back hour | ERCOT's own file sums the repeated 01:00 hour into one row and leaves the other blank; a posting during the change doubles the next hour's forecast | HSL and forecasts for 01:00–02:59 CT on the November change day are stored as unknown (`pipeline.config.fall_back_hours`); actual generation is correct and kept. Never affected the capacity estimate the model uses |

## Known source gaps (left as missing)

- System load 2025-12-04: not in ERCOT's archive (NP6-345-CD).
- Spring-forward day: ERCOT reports no wind/solar generation for 01:00 CST (07Z).
- 2026-04-03 13Z solar and wind.
- `ercot_forecast_latest` wind 2025-11-02 and 2026-11-01 08Z keeps ERCOT's doubled value
  (the column is NOT NULL; it only feeds the secondary "ERCOT latest" comparison).

## Caveats

- **HSL is a snapshot, generation an hourly average.** During ramps HSL sits below actual
  in the morning (about 15% of solar hours, median 560 MW) and above it in the evening,
  which shows up as small "curtailment" that isn't real. The curtailment panel and the
  "vs what plants could produce" scoring inherit this.
- **EIA-860M undercounts solar** by about 5–10% against ERCOT's HSL. The model uses EIA
  only for where plants are (relative weights), and ERCOT's HSL for how much capacity
  there is, so this doesn't bias forecasts.
- HRRR sunlight is an instantaneous value, about half an hour ahead of the hourly average
  generation; a possible feature tweak, not a bug.

## Checked and fine

Timestamps (UTC hour starts, 23/25-hour DST days) across load, actuals, ERCOT snapshots
and weather; MW and weather ranges; no flat-lined stretches; zone loads sum to system
load and regional wind to system wind to within 0.1 MW; ERCOT day-ahead snapshots all
published before issue time, one posting per day and target, no duplicates; ERCOT's own
errors are plausible (load MAPE 1.2–2.9% by month).
