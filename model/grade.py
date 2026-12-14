"""Grade issued forecasts once their operating day's actuals are in.

    uv run python -m model.grade             # grade every issued, ungraded day
    uv run python -m model.grade --day 2026-12-14 --regrade

Scores gridcast, the baseline and ERCOT's day-ahead snapshot on the same hours
(CLAUDE.md metrics: load MAPE + MAE; solar/wind MAE + nMAE by capacity), against
delivered output and, for solar/wind, against potential output. Grades are
recomputable (ERCOT revises actuals); forecasts themselves are never touched.
"""

from __future__ import annotations

import argparse
import logging
from datetime import date, datetime, timedelta

import pandas as pd
from sqlalchemy import Engine, text

from app.queries import actuals
from db.models import Grade
from db.session import get_engine
from db.upsert import upsert
from model.features import capacity
from model.metrics import mae, mape, nmae
from pipeline.config import CT, UTC, operating_day_hours
from pipeline.jobs import job_run, setup_logging

log = logging.getLogger("gridcast")


def score(
    actual: pd.Series,
    forecasts: dict[str, pd.Series],
    target: str,
    cap: float | None,
    ranges: tuple[pd.Series, pd.Series] | None = None,
) -> dict[str, dict]:
    """Metrics per forecaster on the hours where the actual, gridcast and ERCOT all exist
    (CLAUDE.md fair scoring). Side models (baseline, members, shadows) are scored on
    those hours too, minus any they lack, so a gap in one never shrinks the main score."""
    main = [k for k in ("gridcast", "ercot_da") if k in forecasts] or list(forecasts)
    frame = pd.DataFrame({"actual": actual, **forecasts}).dropna(subset=["actual", *main])
    out = {}
    if frame.empty:
        return out
    for who in forecasts:
        f = frame.dropna(subset=[who])
        if f.empty:
            continue
        r = {
            "mae_mw": mae(f["actual"], f[who]),
            "n_hours": len(f),
            "coverage": None,
            "mape": mape(f["actual"], f[who]) if target == "load" else None,
            "nmae": None if target == "load" else nmae(f["actual"], f[who], cap),
        }
        if who == "gridcast" and ranges is not None:
            lo, hi = ranges[0].reindex(f.index), ranges[1].reindex(f.index)
            r["coverage"] = float(((f["actual"] >= lo) & (f["actual"] <= hi)).mean())
        out[who] = r
    return out


# ERCOT sometimes never publishes an hour (e.g. wind at 01:00 on the spring-forward
# day). After PARTIAL_AFTER_DAYS a day is graded on the hours that exist, as long as
# there are at least MIN_HOURS; every forecaster is still scored on the same hours.
# Without this such days would never be graded and would silently drop out.
PARTIAL_AFTER_DAYS = 3
MIN_HOURS = 20


def complete(actual: pd.Series, day: date, allow_partial: bool = False) -> bool:
    hours = operating_day_hours(day)
    present = actual.reindex(hours).notna()
    return bool(present.all() or (allow_partial and present.sum() >= MIN_HOURS))


def grade_day(engine: Engine, day: date, allow_partial: bool = False) -> int:
    hours = operating_day_hours(day)
    a, b = hours[0], hours[-1] + timedelta(hours=1)
    with engine.connect() as conn:
        fc = pd.read_sql(
            text(
                "SELECT target, model, interval_start, forecast_mw, p10_mw, p90_mw "
                "FROM forecast WHERE operating_day = :d"
            ),
            conn,
            params={"d": day},
        )
        er = pd.read_sql(
            text(
                "SELECT target, interval_start, forecast_mw "
                "FROM ercot_forecast_snapshot WHERE operating_day = :d"
            ),
            conn,
            params={"d": day},
        )
    for f in (fc, er):
        f["interval_start"] = pd.to_datetime(f["interval_start"], utc=True)
    rows = []
    for target in sorted(set(fc["target"])):
        g = fc[fc["target"] == target]
        series = {m: s.set_index("interval_start")["forecast_mw"] for m, s in g.groupby("model")}
        e = er[er["target"] == target].set_index("interval_start")["forecast_mw"]
        if not e.empty:
            series["ercot_da"] = e
        gc = g[g["model"] == "gridcast"].set_index("interval_start")
        ranges = (gc["p10_mw"], gc["p90_mw"]) if not gc.empty else None
        cap = None
        if target != "load":
            # nMAE denominator: ERCOT's HSL, the same capacity the backtest uses
            hsl = actuals(engine, target, a - timedelta(days=31), a, basis="hsl")
            cap = capacity(hsl, day)
        for basis in ("output",) if target == "load" else ("output", "potential"):
            act = actuals(engine, target, a, b, basis=basis)
            if not complete(act, day, allow_partial):
                return 0
            for who, m in score(act, series, target, cap, ranges).items():
                rows.append(
                    {
                        "operating_day": day,
                        "target": target,
                        "forecaster": who,
                        "basis": basis,
                        **m,
                        "graded_at": datetime.now(UTC),
                    }
                )
    if rows:
        with engine.begin() as conn:
            upsert(conn, Grade, rows)
    return len(rows)


def ungraded_days(engine: Engine, today: date) -> list[date]:
    with engine.connect() as conn:
        return [
            r[0]
            for r in conn.execute(
                text(
                    "SELECT DISTINCT f.operating_day FROM forecast f WHERE f.operating_day < :t "
                    "AND NOT EXISTS (SELECT 1 FROM grade g WHERE g.operating_day = f.operating_day "
                    "AND g.forecaster = 'gridcast') ORDER BY 1"
                ),
                {"t": today},
            )
        ]


def run_job(engine: Engine) -> None:
    today = datetime.now(UTC).astimezone(CT).date()
    with job_run(engine, "grade") as problems:
        for d in ungraded_days(engine, today):
            try:
                n = grade_day(engine, d, allow_partial=(today - d).days >= PARTIAL_AFTER_DAYS)
                log.info("grade %s: %s", d, f"{n} rows" if n else "actuals not complete yet")
            except Exception as exc:  # noqa: BLE001
                problems.append(f"{d}: {type(exc).__name__}: {exc}"[:300])


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--day", type=date.fromisoformat)
    p.add_argument("--regrade", action="store_true")
    a = p.parse_args()
    setup_logging()
    engine = get_engine()
    if a.day:
        print(grade_day(engine, a.day), "rows")
    else:
        run_job(engine)


if __name__ == "__main__":
    main()
