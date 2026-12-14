# Backtest results

Walk-forward backtest over **Jan 1 – Dec 11, 2026 (345 operating days)**. Each test day
is forecast as if it were 10:00 CT on D-1: the model is retrained weekly on the 365
days whose actuals were complete at issue time (training ends at D-2), and every
weather input is the HRRR run a live forecast would have used. ERCOT's number is its
day-ahead forecast, meaning the newest posting before 10:00 on D-1. All three
forecasters are scored on the same hours.

Run it with `uv run python -m model.backtest --target <load|solar|wind> --start 2026-01-01 --end 2026-12-12`.
Add `--tag` to keep runs apart, and the switches below to repeat an experiment.

## Where we stand (current settings)

| Target | Metric | gridcast | ERCOT day-ahead | Baseline | Days ≤ ERCOT | 30-day windows won |
|---|---|---|---|---|---|---|
| Load | MAPE | 2.38% | **1.78%** | 4.35% | 100 / 345 | 7 / 316 |
| Solar | MAE | 1,184 MW (3.58% of capacity) | **1,032 MW** (3.12%) | 1,906 MW | 128 / 345 | 73 / 326 |
| Wind | MAE | **1,754 MW** (5.78%) | 1,776 MW (5.85%) | 4,676 MW | 153 / 345 | 143 / 326 |

- **Wind (`lgbm-v3`) is now slightly ahead of ERCOT** over the year (1,754 vs 1,776 MW) and wins 44% of 30-day windows. ERCOT is still ahead on load and solar.
- Diagnostics (`model.compare`): load is still biased low (−699 MW on average, −1,307 MW in the top-20% demand hours); ERCOT is biased high on solar (+645 MW) and wind (+858 MW), largely because it forecasts potential output and curtailment removes some of it.
- The table rows for load and solar are from today's code; the wind row is `lgbm-v3`. **We beat the baseline on all three by a wide margin**, so the model is learning real structure.
- **Solar and wind win some stretches.** For example, solar beats ERCOT in March and December, and wind in March and April: about 22% of rolling 30-day windows for each. Load almost never wins.
- **Against potential output** (the larger of output and HSL, so curtailment doesn't count as a miss), ERCOT's lead grows: solar 760 vs our 1,377 MW, wind 1,541 vs our 2,556 MW. Part of our apparent closeness on delivered output is ERCOT being "wrong" only because plants were curtailed.
- **80% ranges are well calibrated:** the actual fell inside the range in 77% (load), 80% (solar) and 79% (wind) of hours.

## Experiments

Each change was kept only if it lowered the full-year error. Lower is better.

| # | Change | Target | Before | After | Kept? |
|---|---|---|---|---|---|
| 1 | Weather weighted by where wind and solar farms are (EIA-860M) | Solar | 1,247 MW | 1,187 MW | ✅ |
| 1 | same | Wind | 2,323 MW | 2,116 MW | ✅ |
| 2 | D-1 morning actuals (to 08:00 CT) as features | Solar | 1,187 | 1,194 | ❌ off (`--morning`) |
| 2 | same | Wind | 2,116 | 2,148 | ❌ |
| 3 | Learn load relative to its 28-day level | Load | 2.57% | 3.18% | ❌ off |
| 4 | Recency weighting, 120-day half-life | Wind | 2,116 | 2,058 | ✅ |
| 4 | same | Solar | 1,187 | 1,218 | ❌ |
| 4 | same, 120 / 60-day half-life | Load | 2.57% | 2.56% / 2.59% | ❌ (no real change) |
| 5 | Learn load as the change from D-7 | Load | 2.57% | 3.14% | ❌ |
| 6 | Linear models in tree leaves (Huber loss) | Load | 2.57% | 15.1% | ❌ |
| 7 | Bigger wind trees (63 leaves, 60 per leaf) | Wind | 2,058 | 2,060 | ❌ |
| 8 | Load as the sum of 8 weather-zone models (`--zones`) | Load | 2.57% | 2.63% | ❌ |
| 9 | NBM station forecasts (29 Texas airports, NOAA's blended model) added to load | Load | 2.57% | **2.38%** | ✅ live as `lgbm-v2` |
| 10 | ECMWF screen (Open-Meteo, deliberately 2-day-old runs) | Wind | 2,064 | 1,904 | ✅ led to 12 |
| 10 | same | Load / Solar | 2.38% / 1,184 | 2.38% / 1,205 | ❌ |
| 11 | Wind as the sum of ERCOT's 5 regional models (`--wind-regions`)* | Wind | 2,064 | 1,926 | ✅ led to 13 |
| 12 | ECMWF open data, 00Z run on D-1, 100 m wind (`pipeline.ecmwf`) | Wind | 2,064 | 1,885 | ✅ led to 13 |
| 13 | **12 + 11 together** | Wind | 2,064 | **1,754** | ✅ live as `lgbm-v3` |
| 14 | Heat build-up: previous-24h temperature + heat index (`--heat`) | Load | 2.38% | 2.40% | ❌ (no real change) |
| 15 | Held-out bias correction (`--bias-correct`) | Load | 2.38% | 2.33% | ⏸ off: fixes the bias (−699 → −69 MW) but the MAE gain (−42 MW, 95% interval −98 to +15) could be luck |

\* The first regional run silently fell back to the statewide model: ERCOT's regional report
calls its capacity column `COP HSL <region>`, not `HSL <region>`, so none was stored. Regions
now scale by their highest actual output in the 30 days before issue time.

**`lgbm-v3` checks before going live (2026-12-13):** gains are real by a day-block bootstrap
(−310 MW vs v2, 95% interval −370 to −249; also beats 11 and 12 alone); with v3 as the
default, short backtests reproduce the tested runs to 0.0 MW for wind and leave load and solar
identical to v2; a server dry run used 518 MB peak and 4 min 27 s, so the issue retries moved to
9:40, 9:46 and 9:51 CT; ECMWF and regional wind are fetched live on the server.

Not tested: averaging several HRRR runs per day. The archive holds one run per day (the
run a live forecast would use), so this needs a much larger weather download.

## What the errors say

**Load runs low, every month, worst at peaks.** Average bias is −790 MW (ERCOT's: +130 MW).
Broken down by load level, the bias grows from −55 MW in the lowest fifth of hours to
**−1,740 MW in the highest fifth**. By hour, it's worst from 3 to 10 PM (−1.1 to −1.65 GW).
ERCOT shows no such pattern. Three fixes for "the model can't reach new highs" (a level
ratio, a weekly delta, linear leaves) all made things worse, so growth alone doesn't
explain it. More likely the inputs are too coarse for peak demand: 40 points, and one
temperature blend for the whole state.

**Solar loses midday on cloudy days.** Ratios to ERCOT are worst July–November (1.4–1.8×),
when afternoon convection breaks up the sun. That's hard for a single deterministic run.

**Wind loses most July–November** (1.3–1.7×), and is about even or better in spring, the
windy season.

## Suggestions, most promising first

1. ~~**Load by weather zone.**~~ Tried (experiment 8): slightly worse, so blending zones
   isn't the cause of the peak under-forecast. The zone history is stored and the
   models are kept behind `--zones` for when better weather inputs arrive.
   **Original idea: load by weather zone.** ERCOT publishes hourly actual load for each of its 8 weather
   zones, and we already store it. Train one model per zone on that zone's own
   temperatures and add them up. ERCOT forecasts this way, and peak errors usually come
   from one or two zones (Houston, North Central) running hotter than a statewide blend
   suggests.
2. **More, population-weighted temperature points for load.** Add points per major metro
   and weight them by population or zone load. Add humidity-driven heat index and
   yesterday's heat (buildings store heat), from the same HRRR run.
3. **A second weather source.** The National Blend of Models (NOAA, public, archived) is
   bias-corrected and tends to beat a single HRRR run a day ahead, especially for
   temperature and cloud. Use it as extra features, or average it with HRRR.
4. **Several HRRR runs (time-lagged ensemble).** Average the 00Z, 06Z and 12Z runs, and use
   their spread as an uncertainty feature. This needs about 3× the weather download for
   history.
5. **Wind by region.** ERCOT also posts wind actuals by region (Panhandle, West, South,
   Coastal). Separate models per region, using each region's own 80 m winds, should help
   the summer and fall weakness.
6. **Tuning last.** The tests above show settings changes move error by about 0.1%.
   Better inputs matter more.

**Going live (step 7).** The model isn't ahead of ERCOT yet, but it is honest and clearly
better than the baseline. Starting live forecasts now would begin the public 30-day
record. Each improvement above can then be shown against that record. That decision is
yours.


## Leakage review (2026-12-13)

An independent read-only review of the model, issue, grade and weather code found no
leakage in the live forecasts and a few small backtest-only leaks, all fixed:

- Load 48 h lags reached one unpublished hour of D-1 next to fall-back DST days: now blank.
- Plant weights used EIA's current list for past days; plants now count only once EIA
  would have listed them (~2 months after coming online).
- Capacity windows included the last 1-2 hours before issue (not posted yet): now end 2 h before.
- Per-region wind columns could enter the system wind model: excluded.
- 30-day windows now span 30 calendar days (hence 326 windows, not 316).
- The 10:02 ERCOT snapshot falls back to ERCOT's API archive if it runs late.

Effect after the fixes (full year): solar 1,187 -> 1,184 MW, wind 2,058 -> 2,064 MW.
The headline table above uses the fixed numbers.

## Regional wind capacity from ERCOT's COP HSL (2026-12-13)

Each regional wind model is scaled by capacity. v3 uses the region's highest actual
output over the previous 30 days; this run used ERCOT's regional COP HSL instead
(history refetched back to 2024-11, complete for all 5 regions).

| Wind, 2026-01-01..12-11 | MAE (delivered) | MAE (could have produced) |
|---|---|---|
| v3 (recent peak output) | 1,754 MW | 2,270 MW |
| COP HSL capacity | 1,778 MW | 2,295 MW |
| ERCOT day-ahead | 1,776 MW | 1,540 MW |

Worse on both scores: +24 MW delivered (95% interval +4 to +42). Not adopted;
`--region-hsl` stays available. Backtest numbers are optimistic (choices tuned on
this period).

## How results are judged (from 2026-12-13)

- **Luck test in 7-day blocks.** `model.compare` resamples blocks of 7 consecutive
  days, not single days, so heat waves and windy spells aren't counted as
  independent evidence. For solar/wind it reports both scores (delivered output and
  could have produced).
- **Frozen holdout: 2025-11-01..2025-12-31.** No experiment was scored on it before
  this date. `model.backtest` refuses any run overlapping it unless `--holdout` is
  given. A finalist runs on it once, next to the live model, before switching; it is
  never used to tune.
- **Reports** add the 80% range's interval score (width plus a penalty for misses)
  and MAE by season, by output level and on the worst 5% of days.
- **Records.** Each backtest writes `data/backtest_<target>_<tag>.json` next to its
  CSV: code version, model version, switches, settings and summary.
- Note: the backtest retrains every 7 days (`--retrain-days`); live retrains daily.

## Grid-balance features (2026-12-13)

Solar also sees wind and demand drivers; wind (each regional model) also sees the
sun and demand drivers. Our own weather forecasts only.

| 2026-01-01..12-11 | Delivered output | Could have produced |
|---|---|---|
| Solar v3 | 1,187 MW | 1,377 MW |
| Solar + balance | **995 MW** (-192; 7-day-block interval -258 to -131) | 1,385 MW (not clearly different) |
| Wind v3 | 1,754 MW | 2,270 MW |
| Wind + balance | **1,709 MW** (-45; -64 to -25) | **2,243 MW** (-27; -48 to -6) |
| ERCOT | solar 1,032 / wind 1,776 | solar 761 / wind 1,540 |

Frozen holdout (2025-11-01..12-31, 61 days, first use), balance minus v3:

| Holdout | Delivered output | Could have produced |
|---|---|---|
| Solar | **-116 MW** (-227 to -34) better | +51 MW (-29 to +153) not clearly different |
| Wind | -18 MW (-70 to +32) not clearly different | +20 MW (-2 to +40) not clearly different |

Decision: **lgbm-v4 = balance features for solar only.** Wind's full-year gain did not
hold on the holdout (Nov-Dec has little curtailment, where balance helps most), so
wind stays as v3. Holdout scores for context: solar 738 vs ERCOT 661 delivered,
884 vs 578 potential; wind 1,953 vs 1,677 delivered, 2,452 vs 1,688 potential.
Backtest numbers are optimistic (choices tuned on 2026).


## Load blend with a ridge + trend hybrid: lgbm-v5 (2026-12-13)

From the model-research agent: trees can't predict above their training range, so
a growing grid's peaks came out low. Load is now the average of the plain LightGBM
model and a hybrid (numpy ridge on temperature splines by time of day, day type,
daily mean temperature, humid heat, season and a linear time trend, with LightGBM
on its residuals). Temperatures are clipped to the training range.

| Load | v4 (plain) | v5 (blend) | ERCOT |
|---|---|---|---|
| Full year 2026, MAPE | 2.38% | **1.99%** (-234 MW; -300 to -169) | 1.78% |
| Full year, 30-day windows won | 7/326 | 46/326 | |
| Frozen holdout 2025-11/12, MAPE | 2.87% | **2.29%** (-311 MW; -431 to -182) | 2.36% |
| Holdout, 30-day windows won | 4/42 | 37/42 | |

Bias -359 MW (was about -800); still lowest on the highest-load hours (1,523 vs
ERCOT 1,272 MW MAE). 80% range coverage 81.8% (holdout 83.3%). Backtest numbers are
optimistic; the holdout is the first clean check, and the live record is the test.

## NBM grid (2.5 km National Blend at our 40 points) — lgbm-v6, solar only (2026-12-13)

Full year 2026 (7-day-block bootstrap, vs the live v5 runs):

| Target | Delivered output | Could have produced | Verdict |
|---|---|---|---|
| Load | MAPE 1.98% vs 1.99% (−4 MW, −14 to +6) | — | no change |
| Solar | 851 vs 995 MW (−144, −179 to −110) | 1,237 vs 1,385 MW (−148, −184 to −110) | better on both |
| Wind | 1,726 vs 1,754 MW (−28, −45 to −10) | 2,236 vs 2,270 MW (−33, −57 to −10) | better on both |

Frozen holdout (Nov–Dec 2025, 61 days):

| Target | Delivered output | Could have produced |
|---|---|---|
| Solar | −52 MW (−107 to +6) | −41 MW (−94 to +21) |
| Wind | +49 MW (−8 to +122) | +57 MW (+1 to +144), worse |

Decision: **solar adopts NBM grid (lgbm-v6)**: a large, clear full-year gain on both
scores, and the holdout points the same way on both (61 days is too few to be
significant). **Wind does not**: its holdout is worse on the potential score. This
is the same holdout rule used for the wind balance features (rejected: holdout
mixed). Solar vs ERCOT, full year: 851 vs 1,032 MW delivered, 1,237 vs 761 MW could
have produced, so ERCOT still leads on the fair score.

Live: the server fetches the D-1 12Z NBM grid run at 8:40 and 9:28 CT (posted ~7:10
CST). Server practice forecast: 4 min 55 s, peak 579 MB. Issue tries that start
while an earlier one is still running now skip, so two never train at once.

## Load round 2 (2026-12-13): diagnosis and lgbm-v7

Diagnosis of v5 (full year): overnight error matches ERCOT; from 14-22 CT we were
470-860 MW too low every month (ERCOT slightly high). The plain LightGBM half caused it:
-860 to -1,427 MW in the evening (trees stop rising at peak heat); the ridge hybrid was
almost unbiased. Daily-mean errors carry over (lag-1 autocorrelation 0.51).

Full year 2026, each vs v5 (1.99% MAPE) unless noted; 7-day-block bootstrap:

| Experiment | MAPE | vs base (MW) | Verdict |
|---|---|---|---|
| Held-out bias correction (one line) | 2.14% | +78 (+11 to +151) | worse |
| Bias correction per 4-hour block | 2.04% | +24 (-26 to +76) | no |
| Growth trend by time of day | 1.97% | -14 (-25 to -4) | small, superseded |
| Hybrid weight 0.75 | 1.97% | -15 (-51 to +26) | no |
| Sun elevation | 1.99% | +2 | no |
| Squared error (L2) objective | 2.03% | +24 (+7 to +45) | worse |
| L2 + monotone degree-hours | 2.04% | +6 vs L2 | no |
| Per-hour curves replace plain half | 1.95% | -39 (-104 to +22) | better Jun-Nov, worse Jan-Feb |
| **Plain + curves + hybrid, equal thirds (v7)** | **1.90%** | **-58 (-82 to -36)** | **adopted** |
| Curves + trend by hour | 1.95% | -41 (-110 to +21) | no |
| 270 training days | 2.13% | +72 (-7 to +165) | no |
| 540 vs 365 training days (Jun-Dec only) | 1.87 vs 1.83% | +32 (-1 to +67) | no: older data doesn't help |
| Drop single-city temperatures/dewpoints | 2.03% | +26 (+3 to +50) | worse |
| Drop load lags | 2.10% | +65 (+26 to +113) | worse |
| Drop day of year (on v7) | 1.91% | -1 vs v7 (-24 to +19) | no |

Notes: Huber with a 1 MW threshold underfit (7.8%, gradients capped), so the monotone
test used L2. An earlier "drop day of year -59 MW" read was contaminated (the run
started after v7 became the default); the clean v7 comparison is in the table. Since
then each run's JSON record is checked for its switches.

v7 holdout (Nov-Dec 2025): 2.22% vs v5 2.29% (-44 MW, -110 to +34) and ERCOT 2.36%;
42/42 windows. Same pass rule as v6 (full year clearly better, holdout same
direction). 80% range coverage 82.4%. Server practice forecast: 4 min 54 s, 589 MB.

The frozen holdout has now been used for several go/no-go decisions (v4-v7 and the
wind rejections), so it is no longer an independent check; from here the live record
is the real test.

Offline (not yet a model switch): correcting each day with our last 14 days' errors by
4-hour block plus D-1 00-08 CT's error (real-time load proxy), walk-forward with
coefficients fitted on past days only: Mar-Dec MAPE 1.88% -> 1.79% (-65 MW, -120 to
-17). Live it needs 14 days of locked forecasts and the 5-minute load the worker
already stores.

Engineered load inputs vs v7 (full year, 7-day blocks), all switches off:

| Inputs (--load-feats) | MAPE | vs v7 (MW) | Verdict |
|---|---|---|---|
| holidays: Dec 20-Jan 2, days next to holidays, spring break | 1.90% | -0.3 (-6 to +6) | no; test year holds only Jan 1-2 of the Christmas period, retest in January |
| cold: wind over load centres, wind x heating degree-hours | 1.89% | -8 (-17 to +1) | no; retest after this winter |
| sun: sunlight and cloud over load centres (rooftop solar) | 1.89% | -2 (-10 to +6) | no |

### Peaks (2026-12-13)

"Peak hour" chosen by the *actual* daily maximum overstates the miss: that hour is
picked partly because load spiked above any forecast (v7 -959 MW, ERCOT +146).
Grouped by each forecaster's *own* forecast level, v7's top-decile bias is -586 MW
(MAE 1,343) vs ERCOT +598 (MAE 1,333): at forecast peaks our accuracy matches ERCOT's;
ERCOT forecasts peaks high, we run low. The level runs ~265 MW low at every load
level, and our peak hour matches the actual one on 45% of days vs ERCOT's 61%.

| Experiment vs v7 (full year) | MAPE | vs v7 (MW) | Verdict |
|---|---|---|---|
| Recent-misses correction (--feedback), walk-forward | 1.87% | -23 (-59 to +10) | not clear; on its active days (Mar 18-Dec 11) 1.78% -> 1.74%, -29 (-75 to +11); off |
| Peak weighting (load/mean)^2 | 1.91% | +7 (-2 to +16) | no |
| Peak weighting (load/mean)^4 | 1.96% | +25 (+4 to +47) | worse |

### Load ideas vs v7, and lgbm-v8 (2026-12-13)
Full-year 2026 backtest (optimistic: tuned on this period), MAE change vs v7 with 95%
interval from 7-day block bootstrap.

| Idea | Change | Verdict |
|---|---|---|
| Thermal smoothing (tsm3/12/24, enthalpy) in trees | -0.2 | no |
| Cloud cover by weather zone | -4.3 | no |
| Keep hour/weekday/holiday, drop weekend + day of year | +1.9 | no loss (cleanup candidate) |
| Drop hour and weekday too | +45 | worse |
| Enthalpy terms in ridge/curves | -3.3 | no |
| Per-city feels-like (heat index, wet-bulb, RH, THI) in trees | -7.7 (-18.1 to +1.3) | not clear; Jun-Sep MAPE 1.677 vs 1.680 |
| Heat-index curves in ridge/curves | +6.9 | no |
| Sun x heat terms in ridge/curves | -4.0 (-17.9 to +8.8) | not clear; summer 6-9 PM bias -591 -> -563 |
| Recency (lagged temps, prev-24h mean/max) in ridge/curves | -3.2 (-24.6 to +16.8) | no |
| Train without likely 4CP hours (Jun-Sep top-5 weekday peaks, 14-19 CT) | +75.3 (+3.7 to +194) | worse; evening bias -581 -> -904 |
| HRRR 10 m wind (load-weighted speed, u/v, chill) | -6.2 (-15.0 to +2.1) | not clear |
| **Re-weight members per hour, inverse MSE, 28 days to D-2** | **-17.4 (-29.5 to -6.8)** | **better -> lgbm-v8** |
| same, 60 days | -16.2 (-26.4 to -6.7) | better |
| Least-squares weights (28/60 days) | -4.2 / -4.4 | not clear |
| ML-Poly online aggregation | +9.5 | no |

v8 vs v7 by quarter (MAE MW): Q1 1209 -> 1203, Q2 1184 -> 1160, Q3 1097 -> 1066,
Q4 946 -> 941; 6-9 PM 1342 -> 1300. MAPE 1.90% -> 1.87%. Weights favour the curves and
hybrid members (about 0.38/0.37/0.25 curves/hybrid/plain on average).
Server dry run: all three targets, 5 min 43 s, 602 MB peak.

**Weather check (Jun-Sep 2026, 10 airports, ~29,000 hours):** HRRR vs ERCOT's own zone
temperature forecast (Grid Status, posting before issue), both minus observed:
2-5 PM MAE 1.79 vs 1.22 C; 6-9 PM bias -0.77 vs +0.33; hours that reached >= 33 C
bias -0.78 vs -0.17; daily high MAE 1.48 vs 1.00 C. Worst HRRR points: Corpus
Christi -3.05 C, Houston (IAH) -1.28 C. HRRR is *not* too cool on hot afternoons it
forecast clear (+0.29 C when it forecast >= 33 C), so the cool bias shows when the
heat comes in above forecast. Next: bias-correct HRRR per point and hour from recent
airport observations (public data). ERCOT's temperatures stay diagnostics only.

### Better temperatures for load? (2026-12-13, vs v7 unless noted)
NBM scores far better than HRRR against airports (2-5 PM MAE 1.21 vs 1.81 C, on par
with ERCOT's 1.25), so the linear models were given more NBM:

| Linear models' temperature | Change |
|---|---|
| 100% NBM station bulletins (3-hourly, interpolated) | +33.6 (+3.8 to +64.5) worse |
| 75% NBM bulletins | +2.5 |
| 50/50 HRRR + hourly NBM grid | -3.0 |
| 75% hourly NBM grid | -0.1 |
| 100% hourly NBM grid | +25.0 (-5.2 to +55.9) |
| v8 + recent-misses correction (vs v8) | -15.7 (-49.9 to +13.4) not clear |

Why: temperature error explains little of the load error. Regressing v8's hourly error
on its load-weighted temperature error (forecast minus 21 airports, analysis only):
summer 653 MW per C, R^2 0.10; summer 2-9 PM MAE 1407 -> ~1272 MW and bias -475 -> -187
with a perfect temperature (linear estimate); all year 1100 -> 1050. So ~90% of the
remaining error is not temperature (behaviour, large flexible loads, demand response,
noise), and better weather inputs can only close a small part of the gap. Temperature
does explain over half of the summer-evening low bias.

## Other weather for load, and lgbm-v9 (2026-12-13)

Full-year 2026 backtests (2026-01-01..2026-12-12, optimistic: choices were tuned on this
period), each re-weighted like v8 and compared with v8 (agginvmse28, MAE 1100.3, MAPE 1.874%):

| Run | What changed | MAE | MAPE | vs v8 (7-day blocks) |
|---|---|---|---|---|
| mos50 | linear models: 50/50 HRRR + GFS MOS (06Z run of D-1) | 1073.0 | 1.829% | -27.4 (-50.1 to -4.2), better |
| mos100 | linear models: MOS only | 1121.9 | 1.910% | +21.6, not clear |
| ercot100 | linear models: ERCOT's own zone temperatures | 1112.2 | 1.884% | +11.9, not clear |
| ercotall | ERCOT's temperatures in all three models | 1111.4 | 1.885% | +11.1, not clear |

- ERCOT's temperatures are ERCOT's benchmark input, so they were a backtest-only test
  (never live). They didn't help: the gap to ERCOT is not its weather forecast.
- Averaging whole v8 and mos100 forecasts gave about the same as mos50 (1075.0), so the
  gain is from combining independent weather errors (ERCOT's "M" forecast design).
- **lgbm-v9 = mos50.** Live from the 2026-12-15 forecast. The run from the database copy
  of MOS (pipeline.mos) reproduces the cache run exactly. Server dry run: 6 min 06 s,
  604 MB.

Nov-Dec 2026 gap (v8 vs ERCOT): 10 days carry 75% of it; on 9 of them HRRR load-weighted
temperature ran 0.6-1.7 C cool vs airport observations, plus Thanksgiving (+1.7 GW).
Recent-misses correction refitted on v8: (a, b) = (0.17, 0.30); live, switching on after 14
days of v8+ uncorrected forecasts (stored as model gridcast_raw).

## After v9: Kalman, model pools, 4CP, more weather (2026-12-14)

Full-year 2026 load backtests vs v9 (mos50dbv8, MAE 1073.0, MAPE 1.829%); optimistic.

| Test | Result vs v9 | Verdict |
|---|---|---|
| Kalman per-hour filters on [1, m_plain, m_curves, m_hybrid], q=1e-4, D-2 + D-1 morning | -18.4 MW (-39.9 to +2.4); bias -175 -> -3; flat over q 1e-5..1e-4 and both halves | not clear -> **live shadow** (model shadow_kalman, graded, unlocked) |
| Recent-misses correction (live, on from ~Dec 29) | -15.1 MW (-45.0 to +11.0) | not clear (Kalman vs it: -3.2) |
| Pool with 90/180-day window copies (invmse or Kalman) | +54 to +96 MW | worse |
| 4CP-expectation inputs (--load-feats 4cp) | +0.9 MW; Jun-Sep weekday 2-8 PM MAE 1390 -> 1341 | not clear over the year; retest summer 2027 |
| 4CP + Kalman | -16.6 MW | no extra gain |
| Multi-weather (MOS + Open-Meteo GFS/ICON/GEM/ECMWF/JMA, 2-day-old runs) 50/50 with HRRR | +37.0 MW; summer 6-9 PM bias -991 | worse; dropped (Open-Meteo previous-runs semantics not independently verified) |
| Pool of the three weather setups' members (HRRR/NBM, MOS-only, v9), invmse28 | -4.2 MW (-15.8 to +7.5); Kalman on it -10.6 | too small for the extra server time |
| Holiday-safe load lags (--clean-holiday-lags) | +7.1 MW; days whose lag is a holiday 1192 -> 1239 | worse |
| Kalman on solar / wind forecasts (per hour, [1, gridcast]) | solar output -9, potential -30 MW; wind no change | not worth adding |

Current solar and wind (2026, `--tag v9`): solar output 830 vs ERCOT 1,032, potential 1,206 vs 761;
wind output 1,739 vs 1,776, potential 2,256 vs 1,540.

## lgbm-v10: the tree model's growth bias (2026-12-14)

`model.backtest` now applies the live post-model steps itself (`backtest.live_steps`:
re-weighting, optional `--feedback`, Kalman shadow as its own row); a plain run
reproduces v9 exactly (1,072.95 MW). All numbers: full-year 2026, optimistic.

Where v9's -175 MW bias came from (member bias / MAE): plain LightGBM -689 / 1,391,
per-hour curves -17 / 1,166, ridge hybrid +52 / 1,215. The trees can't forecast above
their training year while load grows, so the plain member ran 700-1,100 MW low most
months and -1,276 MW in the highest fifth of loads; the blend gave it ~31% weight.

| Run | MAE | MAPE | vs v9 (7-day blocks) | Notes |
|---|---|---|---|---|
| v9 | 1,073.0 | 1.83% | | bias -175; 3-9 PM bias -389 |
| **v10: plain member debiased** (mean error per Central hour, 28 days through D-2) | **1,052.2** | **1.80%** | **-20.7 (-39.4 to -3.1), better** | bias -10; 3-9 PM 1,266 (-115); top-fifth loads 1,262 (-238); H1 -20, H2 -22 |
| Kalman shadow (v10 run) | 1,054.1 | 1.80% | | now no better than v10 |
| HRRR/MOS/NBM thirds in linear models | 1,100.3 | 1.86% | +27.4 (-7.4 to +77.7) | dropped |
| v10 + plain member on load / trailing-365-day level | 1,068.3 | 1.83% | +16.1 vs v10 (-8.9 to +45.1) | plain flips to +687 bias; dropped |
| ERCOT | 1,041.9 | 1.78% | | bias +128 |

NAM MOS is no longer served (IEM), and LAMP reaches only ~25 h, so no second
MOS-style source is available for a 10:00 D-1 forecast.

## lgbm-v11: graded holidays (2026-12-14)

The `holidays` library's Texas calendar flags state days most of Texas works through
(Confederate Heroes, Texas Independence, San Jacinto, LBJ, Emancipation, Cesar Chavez)
and treats MLK, Presidents' Day, Good Friday, Juneteenth and Veterans Day like
Christmas. v11 (`features.HOLIDAY_SET = "graded"`): `holiday` = the major days
(New Year's, Memorial, Independence, Labor, Thanksgiving and the Friday after,
Christmas Eve, Christmas, Dec 26), `holiday_minor` = the partial days above plus any
"(observed)" day; state-only days are ordinary days.

| Run | MAE | vs v10 | Holiday days | Other days |
|---|---|---|---|---|
| v10 | 1,052.2 | | 1,355 | 1,034 |
| **v11: graded** | **1,042.6** | -9.6 (-24.4 to +4.4) | **1,089** | 1,038 |
| graded + holiday-period flags | 1,044.9 | | | |
| major days only | 1,046.7 | | | |

Below the switch bar over the year (holidays are few), switched on by the owner's OK
for the holiday season since it fixes a calendar error and doesn't hurt other days.

## Robust linear fits (2026-12-14)

Late January 2026: after the Jan 24-28 cold snap demand ran far below what the cold
implied (everyone over-forecast by 3-8 GW, ERCOT too). Refitting on those days pulled
the two linear members' cold response down, and they then ran 1.1-1.6 GW low on the
next 9 cool days while the tree member was about right. Cool days (daily mean 5-15 C)
were the band where we trailed ERCOT most, almost all of it in January-February.

`load_hybrid.ROBUST_ITERS` / `HUBER_K` (backtest `--robust-linear K`): 3 rounds of
Huber reweighting in the ridge fits; hours whose residual exceeds K robust standard
deviations get weight K*s/|r|. Full-year 2026 vs v11 (v10hol, 1,042.6), optimistic:

| K | MAE | MAPE | vs v11 | <5 C days | 5-15 C days | Jan 29-Feb 8 | winter 5-8 CT | >25 C days |
|---|---|---|---|---|---|---|---|---|
| v11 | 1,042.6 | 1.78% | | 3,122 | 1,060 | 1,369 | 1,338 | 1,063 |
| 3.0 | 1,038.9 | 1.78% | -3.8 (-10.5 to +1.0) | 2,979 | 1,055 | 1,370 | 1,320 | 1,061 |
| 1.5 | 1,031.0 | 1.76% | -11.6 (-26.4 to -1.3) | 2,814 | 1,041 | 1,362 | 1,274 | 1,058 |
| **1.0** | **1,025.8** | **1.76%** | **-16.8 (-35.0 to -3.8), better** | 2,746 | 1,029 | 1,344 | 1,244 | 1,053 |
| 0.7 | 1,027.3 | 1.76% | +1.4 vs K=1.0 (-2.2 to +5.0) | 2,718 | 1,031 | 1,348 | 1,242 | 1,053 |
| ERCOT | 1,041.9 | 1.78% | | | | | | |

K=1.0 is the setting: better than 1.5 (-5.2, -10.1 to -0.6), no worse than 0.7, and
it helps on hot days as well as cold.

**lgbm-v12 (2026-12-14):** v11 + robust (Huber, K=1.0) ridge fits for the two linear load
members.

## Airport-observed temperature bias correction (2026-12-14)

`features.OBS_CORRECT` (backtest `--obs-correct`): subtract each load city's mean HRRR
error per Central hour over days D-29..D-2, measured against its airport (pipeline.asos),
from training and live inputs alike; "both" also corrects the MOS half of the linear
models. It does fix the temperatures: 2026 load-weighted HRRR error vs the airports
0.84 -> 0.66 C, bias -0.53 -> +0.02 C (per city 1.51 -> 1.28 C). But the load forecast
got worse, in every temperature band:

| Run (with robust K=1.0) | MAE | vs v12 |
|---|---|---|
| v12 | 1,025.8 | |
| + obs correction (HRRR and MOS, temperature) | 1,067.2 | +41.4 (+13.4 to +67.3), worse |

The models already learn HRRR's steady bias from training on HRRR; a 28-day lagging
estimate of it moves the inputs around without adding information about the next day.
Dropped. The observations stay stored (labels, diagnostics).

## After v12: what didn't help (2026-12-14)

Full-year 2026 load, vs v12 (1,025.8 MW; a plain rerun reproduces it exactly); optimistic.

| Test | vs v12 | Verdict |
|---|---|---|
| Median of the three members | +20.4 | worse |
| Drop a member > 1.0 / 1.5 / 2.5 GW from the other two | +43.9 / +34.1 / +24.1 | worse |
| Recent-misses correction (live from ~Dec 29) on v12 | -12.8 (-32.8 to +5.5) | not clear; Nov-Dec 842 -> 839 |
| Weekday/weekend recent-bias correction (28-84 days, shrink 0.5-1) | +3 to +48 on top of the above | worse |
| Curves without lags / last week only / two days ago only (`--curve-lags`) | +6.6 / +6.0 / +1.6 | no gain |
| Recency weights for the linear members, half-life 180 / 365 days (`--linear-half-life`) | +5.7 / +0.2 | no gain |

No squeeze toward the mean (slope of actual on forecast 1.00). Where v12 still trails
ERCOT: November-December (839 vs 632 MW), with whole-day level misses that don't track
temperature-forecast misses (daily correlation 0.01 vs the airports), and weekends
(1,070 vs 1,029). Weekdays we lead (1,008 vs 1,047).

## GAM as a 4th load member (2026-12-14)

`model.gam` (backtest `--gam`, `--gam-lam LAM_T,LAM_H`): a penalized-spline GAM, with a
temperature x hour tensor surface, a daily-mean temperature spline, day-type and season
shapes over the day, humid heat, dewpoint, trend and lags. It has the same Huber
reweighting as the linear members and holds its edge values outside the training
temperature range. Written on our own ridge solver: pygam needs scipy < 1.17.

| Run | MAE | vs v12 | GAM member alone | corr with curves' errors |
|---|---|---|---|---|
| v12 + GAM (1.0, 0.3) | 1,039.8 | +14.0 (+0.2 to +30.1), worse | 1,213 | 0.78 |
| v12 + GAM (5, 1) | 1,040.7 | +14.8 (+2.7 to +26.2), worse | 1,247 | 0.81 |

The members alone: curves 1,131, hybrid 1,192, plain 1,393. The GAM is a weaker
copy of the per-hour curves. Dropped.

## ERCOT got better in 2026 (diagnostic, 2026-12-14)

ERCOT's day-ahead load MAE, from the actual record: November 1,154 MW (2.3%) in 2025 vs
631 MW (1.2%) in 2026; Dec 1-11 1,239 vs 611 MW. It is lower in nearly every month of
2026 than 2025. The weather wasn't easier: HRRR temperature error vs the airports and
day-to-day swings were similar (Nov 0.99 vs 0.91 C, Dec 0.90 vs 1.09 C).

v12 in Nov-Dec 2026: MAE 839 vs ERCOT 632. Level MSE 0.49 vs 0.36 GW^2, shape 0.68 vs
0.33. Overnight (0-5 CT) 774 vs 489. Jan-Oct v12 leads on both level (1.00 vs 1.24) and
shape (1.02 vs 1.10). Our daily misses are more persistent (autocorrelation lag 1:
0.43 vs 0.37; lag 2: 0.17 vs 0.04).

Next: large flexible loads (ERCOT Load Resources, 60-day SCED disclosure,
`pipeline.load_resources`; hourly totals in the archive bucket). On 2026-09-15 488
resources used ~4.8 GW and cut to ~3.0 GW from 3 to 6 PM.

## Removed experiments (2026-12-14)

Deleted after losing their backtests; the code is in git history at commit `dde4af7`
(restore with `git show dde4af7:<path>`): the GAM member (`model/gam.py`, `--gam`), the
airport-observation bias correction (`--obs-correct`, `--obs-dew`), linear recency
weights (`--linear-half-life`) and the curves' lag variants (`--curve-lags`). The plain
v12 backtest reproduces to 1e-7 MW afterwards. Airport observations are still fetched
and stored (diagnostics); the model no longer loads them.

## Large flexible loads (diagnostic, 2026-12-14)

ERCOT Load Resources, 2025-10 to 2026-10-14 (`pipeline.load_resources`, 2026-08-21 missing):
mean use 4.9 GW (5.7 GW Oct-Nov 2025), hour-to-hour surprise vs the last week ~0.4 GW.
Surprises line up with our errors and ERCOT's equally (corr 0.15 vs 0.15); knowing
them exactly would cut v12's MAE only 1,067 -> 1,054 MW. Not the missing information.
Nov-Dec 2026 is published mid-January (60-day lag): recheck then.
