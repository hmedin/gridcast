"""Data audit: is every input the model uses actually there?

Silent fallbacks (a renamed column, an empty capacity series, a weather source
that never loaded) don't crash anything; the model just trains on NaN or skips a
part. This prints, per target and month, the days the feature builder dropped,
every model input column that is mostly empty, and the raw-table coverage behind
them, so a quiet gap shows up as a number.

    uv run python -m model.audit --start 2025-01-01 --end 2026-12-15
"""

from __future__ import annotations

import argparse
import logging
from datetime import date, timedelta

import numpy as np
import pandas as pd

from db.session import get_engine
from model import data, features, train, wind_regions
from pipeline.config import CT, operating_day_hours

FLAG = 0.02  # report a column when more than 2% of its rows are NaN


def month(idx_or_days) -> pd.Index:
    s = pd.Series(pd.to_datetime(pd.Index(idx_or_days)))
    if s.dt.tz is not None:
        s = s.dt.tz_convert(CT)
    return pd.Index(s.dt.strftime("%Y-%m"))


def nan_by_month(df: pd.DataFrame, cols: list[str], months: pd.Index) -> pd.DataFrame:
    """Share of NaN per column per month, only columns over FLAG somewhere."""
    isna = df[cols].isna().astype(float)
    isna.index = months
    t = isna.groupby(level=0).mean().T
    return t[(t > FLAG).any(axis=1)]


def dropped_days(h: data.History, target: str, days: list[date]) -> pd.DataFrame:
    """Days the feature builder skips, with the reason."""
    rows = []
    for d in days:
        if data.weather_for_day(h.weather, d) is None:
            rows.append((d, "no HRRR run before issue covering the day"))
        elif target != "load" and features.capacity(h.renew[target]["hsl_mw"], d) is None:
            rows.append((d, "no HSL in the 30 days before issue (capacity)"))
    return pd.DataFrame(rows, columns=["day", "reason"])


def audit_features(h: data.History, target: str, days: list[date]) -> None:
    print(f"\n===== {target}: model inputs =====")
    drop = dropped_days(h, target, days)
    if drop.empty:
        print(f"days dropped: none of {len(days)}")
    else:
        print(f"days dropped: {len(drop)} of {len(days)}")
        print(drop.groupby([month(drop["day"]), "reason"]).size().to_string())
    df = features.build(h, target, days, baselines_drivers(target))
    df = train.with_target(df, target)
    cols = train.feature_columns(target, list(df.columns))
    missing = [c for c in cols if c not in df]
    if missing:
        print("MISSING columns the model asks for:", missing)
    cols = [c for c in cols if c in df]
    print(f"{len(cols)} input columns, {len(df)} rows")
    months = month(df.index)
    t = nan_by_month(df, cols, months)
    if t.empty:
        print(f"no input column over {FLAG:.0%} NaN in any month")
    else:
        print(f"input columns over {FLAG:.0%} NaN (share by month):")
        print(t.round(2).to_string())
    for c in ("y", "cap"):
        if c in df:
            t = nan_by_month(df, [c], months)
            if not t.empty:
                print(f"{c} NaN by month:\n{t.round(2).to_string()}")
    runs = [c for c in df.columns if c.startswith("run_")] + ["weather_run"]
    for c in runs:
        per_day = df.groupby("day")[c].first()
        print(f"{c}: missing on {int(per_day.isna().sum())} of {len(per_day)} days")
        age = pd.Series(
            {
                d: (operating_day_hours(d)[0] - pd.Timestamp(r)) / pd.Timedelta(hours=1)
                for d, r in per_day.dropna().items()
            },
            dtype=float,
        )
        if len(age):
            print(f"  run age at start of day (h): median {age.median():.0f}, max {age.max():.0f}")
    if target == "wind" and features.USE_WIND_REGIONS:
        for r in wind_regions.REGIONS:
            f = wind_regions.region_frame(df, h.wind_region, r)
            rc = [c for c in wind_regions.region_columns(f, r) if c in f]
            t = nan_by_month(f, ["rcap", "y", *rc], month(f.index))
            if t.empty:
                print(f"region {r}: complete")
            else:
                print(f"region {r} gaps:\n{t.round(2).to_string()}")


def baselines_drivers(target: str) -> list[str]:
    from model import baselines

    return baselines.DRIVERS[target]


def audit_raw(h: data.History, days: list[date]) -> None:
    print("\n===== raw tables =====")
    hours = operating_day_hours(days[0])[0], operating_day_hours(days[-1])[-1]
    full = pd.date_range(hours[0], hours[1], freq="h")
    m = month(full)

    def coverage(name: str, s: pd.Series) -> None:
        present = s.reindex(full).notna().astype(float)
        present.index = m
        by = present.groupby(level=0).mean()
        bad = by[by < 1 - FLAG]
        tail = f"; under {1 - FLAG:.0%} in {', '.join(f'{k} {v:.0%}' for k, v in bad.items())}"
        print(f"{name}: {present.mean():.1%} of hours{tail if len(bad) else ''}")

    coverage("load (hourly)", h.load)
    for t, g in h.renew.items():
        coverage(f"{t} actual", g["actual_mw"])
        coverage(f"{t} HSL", g["hsl_mw"])
    wr = h.wind_region
    for r in wind_regions.REGIONS:
        g = wr[wr["region"] == r].set_index("interval_start").sort_index()
        coverage(f"wind region {r} actual", g["actual_mw"])
        coverage(f"wind region {r} HSL", g["hsl_mw"])
    for t, g in h.ercot.groupby("target"):
        n = g.groupby("operating_day").size()
        short = n[n < 23]
        print(
            f"ERCOT day-ahead {t}: {len(n)} days; under 23 hours: {len(short)}"
            + (f" (first {list(short.index[:5])})" if len(short) else "")
        )
    for name, wx in (
        ("HRRR", h.weather),
        ("NBM grid", h.nbm_grid),
        ("ECMWF", h.ecmwf),
        ("NBM stations", h.nbm),
    ):
        if wx.empty:
            print(f"{name}: not loaded")
            continue
        vars_ = [c for c in data.WEATHER_VARS if c in wx]
        nn = wx[vars_].notna().mean()
        print(
            f"{name}: {wx['point'].nunique()} points, {wx['run_time'].nunique()} runs; "
            "filled share per variable: " + ", ".join(f"{k} {v:.0%}" for k, v in nn.items())
        )
    p = h.plants
    no_loc = int(p[["lat", "lon"]].isna().any(axis=1).sum())
    no_cap = int(p["capacity_mw"].isna().sum())
    print(f"EIA plants: {len(p)} rows; missing lat/lon {no_loc}, missing capacity {no_cap}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", type=date.fromisoformat, default=date(2025, 1, 1))
    ap.add_argument("--end", type=date.fromisoformat, default=None)
    ap.add_argument("--target", choices=["load", "solar", "wind"], action="append")
    args = ap.parse_args()
    logging.basicConfig(level=logging.WARNING)
    end = args.end or (date.today() + timedelta(days=2))
    days = [args.start + timedelta(days=k) for k in range((end - args.start).days)]
    h = data.load_history(get_engine(), args.start, end)
    audit_raw(h, days)
    for t in args.target or ["load", "solar", "wind"]:
        audit_features(h, t, days)
    np.seterr(all="ignore")


if __name__ == "__main__":
    main()
