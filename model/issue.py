"""Issue tomorrow's locked forecast for load, solar and wind.

    uv run python -m model.issue             # issue for tomorrow (Central)
    uv run python -m model.issue --dry-run   # build and print, write nothing

Rules (CLAUDE.md): only data available at issue time (10:00 CT on D-1) is used, and
forecasts are append-only. The job refuses if the day is already issued or the issue
time has passed, so the scheduler can safely retry it. Each target is trained on the
365 days ending at D-2, exactly as in the backtest, and stored with its 80% range,
the model version and the weather run. The permanent baseline is stored alongside.

    uv run python -m model.issue --snapshot  # ERCOT's day-ahead forecast, just after 10:00
"""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import subprocess
import threading
from datetime import date, datetime, timedelta
from pathlib import Path

import pandas as pd
from sqlalchemy import Engine, insert, select, text

from db.models import ErcotForecastSnapshot, Forecast, JobGap
from db.session import get_engine
from model import baselines, features, feedback, kalman, train
from model.data import load_history
from pipeline.config import CT, UTC, issue_time, operating_day_hours
from pipeline.jobs import job_run, setup_logging

log = logging.getLogger("gridcast")
TARGETS = ("load", "solar", "wind")


class Refused(Exception):
    """The forecast can't be issued (already issued, or past issue time)."""


class TooLate(Exception):
    """A try finished after issue time: nothing stored. Recorded as a problem (unlike
    Refused) so a day lost this way shows on the status page."""


def tomorrow(now: datetime) -> date:
    return now.astimezone(CT).date() + timedelta(days=1)


def _code_sha() -> str | None:
    try:
        out = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=Path(__file__).resolve().parent,
            capture_output=True,
            text=True,
            timeout=10,
            check=True,
        )
        return out.stdout.strip() or None
    except (OSError, subprocess.SubprocessError):
        return None


CODE_SHA = _code_sha()


def weather_runs(test: pd.DataFrame) -> str:
    """Every weather run behind the forecast, e.g. 'hrrr 2026-12-12T06Z; nbm 2026-12-12T12Z'."""
    parts = [f"hrrr {pd.Timestamp(test['weather_run'].iloc[0]):%Y-%m-%dT%HZ}"]
    for col in sorted(c for c in test.columns if c.startswith("run_")):
        run = test[col].dropna()
        if not run.empty:
            parts.append(f"{col.removeprefix('run_')} {pd.Timestamp(run.iloc[0]):%Y-%m-%dT%HZ}")
    return "; ".join(parts)


def fingerprint(rows: list[dict]) -> str:
    """SHA-256 of one model's forecast for one day and target, with its provenance:
    anyone holding the stored rows can recompute it and see nothing changed."""
    r0 = rows[0]
    payload = {
        k: str(r0.get(k))
        for k in (
            "operating_day",
            "target",
            "model",
            "model_version",
            "weather_run",
            "code_sha",
            "train_end",
        )
    }
    payload["hours"] = [
        [
            pd.Timestamp(r["interval_start"]).isoformat(),
            *(
                None if r[k] is None else round(float(r[k]), 3)
                for k in ("forecast_mw", "p10_mw", "p90_mw")
            ),
        ]
        for r in sorted(rows, key=lambda r: r["interval_start"])
    ]
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()


def with_fingerprints(rows: list[dict]) -> list[dict]:
    for model in {r["model"] for r in rows}:
        mine = [r for r in rows if r["model"] == model]
        digest = fingerprint(mine)
        for r in mine:
            r["payload_sha256"] = digest
    return rows


def check_can_issue(day: date, now: datetime, already: bool) -> None:
    if already:
        raise Refused(f"{day} already issued")
    if now >= issue_time(day):
        raise Refused(f"{day}: issue time {issue_time(day):%Y-%m-%d %H:%M %Z} has passed")


def input_gaps(test: pd.DataFrame, target: str) -> list[str]:
    """Model inputs with no value in any hour of the day being issued. LightGBM
    still predicts (it treats them as missing), so this is recorded, not fatal."""
    cols = train.feature_columns(target, list(test.columns))
    if target == "load" and features.ALT_LINEAR:  # linear models' second temperature
        cols = [*cols, "lin_alt_t_w"]  # missing: they fall back to HRRR alone
    return [c for c in cols if c not in test or test[c].isna().all()]


def member_history(
    df: pd.DataFrame, past: pd.DataFrame, extra_actual: pd.Series | None = None
) -> pd.DataFrame:
    """Past member forecasts (``past``: operating_day, interval_start, model, forecast_mw)
    joined to actual load in ``df`` (rows of the feature frame, with ``y`` and ``hour``):
    one row per hour with day, hour, actual and an m_* column per member."""
    if past is None or past.empty:
        return pd.DataFrame()
    wide = past.pivot_table(
        index="interval_start", columns="model", values="forecast_mw", aggfunc="last"
    )
    wide.index = pd.to_datetime(wide.index, utc=True)
    known = df[["day", "hour", "y"]].rename(columns={"y": "actual"})
    if extra_actual is not None and len(extra_actual):  # e.g. D-1 morning, real-time load
        known["actual"] = known["actual"].fillna(extra_actual.reindex(known.index))
    out = wide.join(known, how="inner")
    return out[out["actual"].notna()]


def forecast_rows(
    h,
    target: str,
    day: date,
    issued_at: datetime,
    notes: list[str] | None = None,
    past_members: pd.DataFrame | None = None,
    past_raw: pd.DataFrame | None = None,
    rt_load: pd.Series | None = None,
) -> list[dict]:
    """Rows for ``day``: gridcast (with 80% range) and baseline. Empty if no weather.
    Problems with the inputs are appended to ``notes``."""
    notes = notes if notes is not None else []
    drivers = baselines.DRIVERS[target]
    days = [
        day - train.TRAIN_WINDOW + timedelta(days=k) for k in range(train.TRAIN_WINDOW.days + 1)
    ]
    df = train.with_target(features.build(h, target, days, drivers), target)
    test = df[df["day"] == day]
    tr = df[(df["day"] <= day - timedelta(days=2)) & (df["day"] >= day - train.TRAIN_WINDOW)]
    if test.empty or tr["day"].nunique() < 60:
        return []
    if gaps := input_gaps(test, target):
        notes.append(f"{target}: no data for {', '.join(gaps)}")
    model, b, rng = train.fit(tr, target), baselines.fit(tr, target), train.fit_range(tr, target)
    pred = train.predict(model, test, target)
    if target == "wind" and features.USE_WIND_REGIONS:  # sum of regional models
        from model import wind_regions

        rpred = wind_regions.predict(wind_regions.fit(tr, h.wind_region), test, h.wind_region)
        if rpred.notna().all():
            pred = rpred
        else:
            notes.append("wind: regional models incomplete, used the statewide model")
    lo, hi = train.predict_range(rng, test, target, model)
    members = {}
    blend = model[0] if isinstance(model, tuple) else None
    if target == "load" and train.AGGREGATE and hasattr(blend, "members"):
        from model import aggregate

        members = {f"m_{k}": v for k, v in blend.members(test).items()}
        hist = member_history(df, past_members)
        used, hist = aggregate.debias_live(members, test["hour"].to_numpy(int), hist, day)
        weights = aggregate.live_weights(hist, day) if len(hist) else {}
        if not weights:
            notes.append("load: no member history, members averaged equally")
        new = aggregate.combine(used, test["hour"].to_numpy(int), weights)
        new = pd.Series(new, index=test.index)
        shift = new - pred
        pred, lo, hi = new, lo + shift, hi + shift
        if kalman.SHADOW:  # unscored, unlocked side forecast for the live comparison
            today = pd.DataFrame(members, index=test.index).assign(day=day)
            shadow = kalman.live_forecast(member_history(df, past_members, rt_load), today)
            if shadow is None:
                log.info("load: Kalman shadow forecast incomplete, not stored")
    raw, version = None, train.VERSION
    if not (members and kalman.SHADOW):
        shadow = None
    if members and feedback.LIVE:
        # recent-misses correction: errors of past *uncorrected* forecasts through D-2
        # and D-1's morning against real-time load; stored raw so it never feeds on itself
        raw = pred.copy()
        y = df["y"] if "y" in df else pd.Series(dtype=float)
        errs = feedback.live_errors(past_raw, y)
        prev = (
            past_raw[past_raw["operating_day"] == day - timedelta(days=1)]
            if past_raw is not None and len(past_raw)
            else None
        )
        morning = None
        if prev is not None and len(prev) and rt_load is not None and len(rt_load):
            fc = prev.set_index(pd.to_datetime(prev["interval_start"], utc=True))["forecast_mw"]
            morning = feedback.morning_error(fc, rt_load)
        inp = feedback.inputs(errs, day, morning)
        if inp is None:
            log.info(
                "load: recent-misses correction waits for %d days of v8 errors", feedback.MIN_DAYS
            )
        else:
            adj = feedback.adjustment(feedback.local_hour(test.index), inp, feedback.COEF)
            pred, lo, hi = pred + adj, lo + adj, hi + adj
            version = f"{train.VERSION}+fb"
    base = train.to_mw(baselines.predict(test, target, b), test, target)
    wx = weather_runs(test)
    rows = []
    for ts in test.index:
        common = {
            "operating_day": day,
            "target": target,
            "interval_start": ts.to_pydatetime(),
            "issued_at": issued_at,
            "weather_run": wx,
            "code_sha": CODE_SHA,
            "train_end": tr["day"].max(),
        }
        rows.append(
            {
                **common,
                "model": "gridcast",
                "forecast_mw": float(pred[ts]),
                "p10_mw": float(lo[ts]),
                "p90_mw": float(hi[ts]),
                "model_version": version,
            }
        )
        if shadow is not None:
            rows.append(
                {
                    **common,
                    "model": "shadow_kalman",
                    "forecast_mw": float(shadow[ts]),
                    "p10_mw": None,
                    "p90_mw": None,
                    "model_version": f"{train.VERSION}+kal",
                }
            )
        if raw is not None:  # uncorrected forecast, for the correction's own errors
            rows.append(
                {
                    **common,
                    "model": "gridcast_raw",
                    "forecast_mw": float(raw[ts]),
                    "p10_mw": None,
                    "p90_mw": None,
                    "model_version": train.VERSION,
                }
            )
        for m, v in members.items():
            rows.append(
                {
                    **common,
                    "model": m,
                    "forecast_mw": float(v[test.index.get_loc(ts)]),
                    "p10_mw": None,
                    "p90_mw": None,
                    "model_version": train.VERSION,
                }
            )
        if pd.notna(base[ts]):
            rows.append(
                {
                    **common,
                    "model": "baseline",
                    "forecast_mw": float(base[ts]),
                    "p10_mw": None,
                    "p90_mw": None,
                    "model_version": "baseline-v1",
                }
            )
    return with_fingerprints(rows)


def past_members(engine: Engine, day: date, days: int = 40) -> pd.DataFrame:
    """Load-blend member forecasts for the days before ``day``: live rows from
    ``forecast`` where they exist, else the walk-forward warm-up in member_backfill."""
    since = day - timedelta(days=days)
    q_live = text(
        "SELECT operating_day, interval_start, model, forecast_mw FROM forecast "
        "WHERE target = 'load' AND model LIKE 'm\\_%' AND operating_day >= :s "
        "AND operating_day < :d"
    )
    q_warm = text(
        "SELECT operating_day, interval_start, member AS model, forecast_mw "
        "FROM member_backfill WHERE target = 'load' AND operating_day >= :s "
        "AND operating_day < :d"
    )
    with engine.connect() as conn:
        live = pd.read_sql(q_live, conn, params={"s": since, "d": day})
        try:
            warm = pd.read_sql(q_warm, conn, params={"s": since, "d": day})
        except Exception:  # table not migrated yet
            warm = pd.DataFrame(columns=live.columns)
    warm = warm[~warm["operating_day"].isin(set(live["operating_day"]))]
    return pd.concat([live, warm], ignore_index=True)


def past_raw(engine: Engine, day: date) -> pd.DataFrame:
    """Uncorrected v8+ load forecasts for recent days: gridcast_raw where stored, else
    the gridcast rows of days issued by v8 before the correction switched on."""
    since = day - timedelta(days=feedback.DAYS + 4)
    q = text(
        "SELECT operating_day, interval_start, model, forecast_mw, model_version FROM forecast "
        "WHERE target = 'load' AND model IN ('gridcast', 'gridcast_raw') "
        "AND operating_day >= :s AND operating_day < :d"
    )
    with engine.connect() as conn:
        f = pd.read_sql(q, conn, params={"s": since, "d": day})
    return pick_raw(f)


def pick_raw(f: pd.DataFrame) -> pd.DataFrame:
    """One uncorrected row per hour: gridcast_raw if present, else a plain v8+ gridcast
    row (never a corrected '+fb' one, never an older model version)."""
    if f.empty:
        return f
    # plain v8+ versions only: any suffix (+fb, +kal, ...) marks an adjusted forecast
    v = f["model_version"]
    ok = v.str.match(r"lgbm-v([89]|\d\d)$")
    f = f[ok | (f["model"] == "gridcast_raw")]
    f = f.assign(_r=(f["model"] == "gridcast_raw").astype(int)).sort_values("_r")
    return f.drop_duplicates(["operating_day", "interval_start"], keep="last").drop(columns="_r")


RT_MIN_SAMPLES = 10  # of 12 five-minute values, for an hour of real-time load to count


def rt_morning(engine: Engine, day: date) -> pd.Series:
    """D-1's real-time (5-minute) load, averaged to hours, up to the query time."""
    prev = operating_day_hours(day - timedelta(days=1))
    q = text(
        "SELECT interval_start, load_mw FROM ercot_load WHERE resolution_min = 5 "
        "AND interval_start >= :a AND interval_start < :b"
    )
    with engine.connect() as conn:
        d = pd.read_sql(
            q,
            conn,
            params={
                "a": prev[0].to_pydatetime(),
                "b": (prev[-1] + pd.Timedelta(hours=1)).to_pydatetime(),
            },
        )
    if d.empty:
        return pd.Series(dtype=float)
    s = d.set_index(pd.to_datetime(d["interval_start"], utc=True))["load_mw"]
    hourly = s.resample("h").agg(["mean", "count"])
    return hourly.loc[hourly["count"] >= RT_MIN_SAMPLES, "mean"]  # skip gappy hours


def issue(
    engine: Engine, day: date | None = None, now: datetime | None = None, dry_run: bool = False
) -> int:
    now = now or datetime.now(UTC)
    day = day or tomorrow(now)
    with engine.connect() as conn:
        done = {
            t
            for (t,) in conn.execute(
                select(Forecast.target)
                .where(Forecast.operating_day == day, Forecast.model == "gridcast")
                .distinct()
            )
        }
    todo = [t for t in TARGETS if t not in done]  # a later try fills only missing targets
    if not dry_run:
        check_can_issue(day, now, not todo)
    h = load_history(engine, day - train.TRAIN_WINDOW - timedelta(days=8), day + timedelta(days=1))
    rows, missing, notes = [], [], []
    past = past_members(engine, day, days=kalman.SHADOW_DAYS)
    raw, rt = past_raw(engine, day), rt_morning(engine, day)
    for target in todo if not dry_run else TARGETS:
        load = target == "load"
        r = forecast_rows(
            h,
            target,
            day,
            now,
            notes,
            past if load else None,
            raw if load else None,
            rt if load else None,
        )
        (rows.extend(r) if r else missing.append(target))
    hours = len(operating_day_hours(day))
    log.info("issue %s: %d rows (%d hours), missing: %s", day, len(rows), hours, missing or "none")
    for n in notes:
        log.warning("issue %s inputs: %s", day, n)
    if dry_run:
        print(
            pd.DataFrame(rows)
            .pivot_table(index="interval_start", columns=["target", "model"], values="forecast_mw")
            .round(0)
            .to_string()
        )
        return 0
    if datetime.now(UTC) >= issue_time(day):  # training took us past the deadline
        raise TooLate(f"{day}: finished after issue time, nothing stored")
    if rows:
        with engine.begin() as conn:  # one transaction; the unique key rejects a second issue
            conn.execute(insert(Forecast), rows)
    if notes:  # shown with the other data gaps on the status page
        span = operating_day_hours(day)
        with engine.begin() as conn:
            conn.execute(
                insert(JobGap),
                [
                    {
                        "job": "issue",
                        "dataset": "model inputs",
                        "range_start": span[0].to_pydatetime(),
                        "range_end": span[-1].to_pydatetime(),
                        "error": f"{day} {n}"[:2000],
                    }
                    for n in notes
                ],
            )
    if missing:
        raise RuntimeError(
            f"{day}: no forecast for {', '.join(missing)} (weather or history missing)"
        )
    return len(rows)


def snapshot_rows(latest: pd.DataFrame, day: date, now: datetime) -> list[dict]:
    """ERCOT's day-ahead forecast for ``day``: its newest posting per target published
    before issue time, from the live latest-forecast table."""
    cutoff = pd.Timestamp(issue_time(day))
    hours = set(operating_day_hours(day))
    out = []
    for target, g in latest.groupby("target"):
        g = g[(g["published_at"] < cutoff) & g["interval_start"].isin(hours)]
        out += [
            {
                "operating_day": day,
                "target": target,
                "interval_start": r.interval_start.to_pydatetime(),
                "forecast_mw": float(r.forecast_mw),
                "published_at": r.published_at.to_pydatetime(),
                "snapshot_at": now,
                "source": "live",
            }
            for r in g.itertuples()
        ]
    return out


REPORT_OF = {"load": "load_forecast", "solar": "solar", "wind": "wind"}
STALE_SLACK = pd.Timedelta(minutes=15)


def stale_targets(rows: list[dict], newest: dict[str, pd.Timestamp]) -> list[str]:
    """Targets whose live snapshot is older than ERCOT's newest posting before issue
    time (seen by the postings watcher): the latest table missed that posting, so the
    snapshot would hold an older, likely worse, ERCOT forecast."""
    got: dict[str, pd.Timestamp] = {}
    for r in rows:
        got[r["target"]] = pd.Timestamp(r["published_at"])
    return sorted(
        t
        for t, p in got.items()
        if (n := newest.get(REPORT_OF.get(t, t))) is not None and p < pd.Timestamp(n) - STALE_SLACK
    )


def newest_postings(engine: Engine, cutoff: datetime) -> dict[str, pd.Timestamp]:
    with engine.connect() as conn:
        df = pd.read_sql(
            text(
                "SELECT report, MAX(published_at) AS p FROM ercot_posting "
                "WHERE published_at < :c AND report IN ('load_forecast', 'solar', 'wind') "
                "GROUP BY report"
            ),
            conn,
            params={"c": cutoff},
        )
    return {r.report: pd.Timestamp(r.p) for r in df.itertuples() if pd.notna(r.p)}


def archive_snapshot_rows(day: date, targets: list[str], now: datetime) -> list[dict]:
    """Fallback: rebuild the newest-before-issue posting from ERCOT's API archive
    (the same rule the backfill uses), for targets the live table no longer holds."""
    from pipeline import ercot_history as eh

    api = eh.api_client()
    out: list[dict] = []
    for target in targets:
        try:
            raw = eh.fetch_postings(api, target, day - timedelta(days=1))
            posts = (
                eh.load_postings(raw) if target == "load" else eh.renewable_postings(raw, target)
            )
            rows = eh.day_ahead_snapshot(posts, target, day)
        except Exception as exc:  # noqa: BLE001 - reported as missing by the caller
            log.warning("snapshot %s %s: archive fallback failed: %s", day, target, exc)
            continue
        log.warning("snapshot %s %s: taken from ERCOT's archive (%d rows)", day, target, len(rows))
        out += [{**r, "snapshot_at": now, "source": "archive"} for r in rows]
    return out


def snapshot(engine: Engine, day: date | None = None, now: datetime | None = None) -> int:
    """Store ERCOT's day-ahead forecast for tomorrow. Run between 10:00 and the next
    ERCOT posting so the newest posting before issue time is still in the table."""
    now = now or datetime.now(UTC)
    day = day or (now.astimezone(CT).date() + timedelta(days=1))
    with engine.connect() as conn:
        latest = pd.read_sql(
            text(
                "SELECT target, interval_start, forecast_mw, published_at "
                "FROM ercot_forecast_latest"
            ),
            conn,
        )
    for c in ("interval_start", "published_at"):
        latest[c] = pd.to_datetime(latest[c], utc=True)
    rows = snapshot_rows(latest, day, now)
    try:
        stale = stale_targets(rows, newest_postings(engine, issue_time(day)))
    except Exception as exc:  # noqa: BLE001 - the check is a safeguard, not a requirement
        log.warning("snapshot %s: posting check failed: %s", day, exc)
        stale = []
    if stale:
        log.warning("snapshot %s: live table missed the newest posting for %s", day, stale)
        rows = [r for r in rows if r["target"] not in stale]
    missing = sorted(set(TARGETS) - {r["target"] for r in rows})
    if missing:  # the job ran after ERCOT's next posting replaced the latest table
        rows += archive_snapshot_rows(day, missing, now)
        missing = sorted(set(TARGETS) - {r["target"] for r in rows})
    if not rows:
        raise RuntimeError(f"{day}: no ERCOT forecast published before issue time")
    from sqlalchemy.dialects.postgresql import insert as pg_insert

    with engine.begin() as conn:  # append-only: an existing snapshot is left as is
        conn.execute(pg_insert(ErcotForecastSnapshot).values(rows).on_conflict_do_nothing())
    log.info("snapshot %s: %d rows", day, len(rows))
    if missing:
        raise RuntimeError(f"{day}: no ERCOT forecast before issue time for {', '.join(missing)}")
    return len(rows)


_ISSUE_LOCK = threading.Lock()


def run_job(engine: Engine) -> None:
    """Scheduler entry: issue tomorrow, quietly skipping if already issued. A try that
    starts while an earlier one is still running (~5 min each) skips, so two never
    train at once on the 1 GB server."""
    if not _ISSUE_LOCK.acquire(blocking=False):
        log.info("issue: an earlier try is still running; skipping")
        return
    try:
        _run_job(engine)
    finally:
        _ISSUE_LOCK.release()


def _run_job(engine: Engine) -> None:
    with job_run(engine, "issue") as problems:
        try:
            issue(engine)
        except Refused as exc:
            log.info("issue: %s", exc)
        except Exception as exc:  # noqa: BLE001 - recorded on the run, retried at the next slot
            problems.append(f"{type(exc).__name__}: {exc}"[:500])


def run_snapshot_job(engine: Engine) -> None:
    with job_run(engine, "snapshot") as problems:
        try:
            snapshot(engine)
        except Exception as exc:  # noqa: BLE001
            problems.append(f"{type(exc).__name__}: {exc}"[:500])


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--snapshot", action="store_true")
    p.add_argument("--day", type=date.fromisoformat, help="operating day (dry runs only)")
    a = p.parse_args()
    setup_logging()
    engine = get_engine()
    if a.snapshot:
        snapshot(engine)
    else:
        if a.day and not a.dry_run:
            p.error("--day is for dry runs; live issues are always for tomorrow")
        issue(engine, day=a.day, dry_run=a.dry_run)


if __name__ == "__main__":
    main()
