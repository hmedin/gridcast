"""ERCOT history via the ERCOT Public API (needs the key in .env).

ERCOT reposts its load, solar and wind forecasts every hour. The API returns every
posting published on a given day, so for any past operating day D we can rebuild:

- ERCOT's day-ahead forecast: the newest posting published before our issue time
  (10:00 CT on D-1), exactly what a live run would have snapshotted.
- ERCOT's last forecast before each hour (the secondary "intraday best" benchmark).
- Solar/wind actuals and HSL, which each posting carries for the past ~48 hours.
"""

from __future__ import annotations

import os
from datetime import date

import pandas as pd
from dotenv import load_dotenv

from pipeline.config import issue_time, operating_day_hours
from pipeline.ercot import Row, load_rows, renewables_rows

FORECAST_COL = {"solar": "STPPF SYSTEM WIDE", "wind": "STWPF SYSTEM WIDE"}


def api_client():
    from gridstatus.ercot_api.ercot_api import ErcotAPI

    load_dotenv()
    return ErcotAPI(
        username=os.environ["ERCOT_API_USERNAME"],
        password=os.environ["ERCOT_API_PASSWORD"],
        public_subscription_key=os.environ["ERCOT_API_KEY"],
        # ERCOT rate-limits bursts (about 30 requests a minute); pace requests and
        # allow more retries so history pulls don't fail.
        sleep_seconds=2.5,
        max_retries=6,
    )


# --- Transforms (pure) -----------------------------------------------------


def load_postings(df: pd.DataFrame) -> pd.DataFrame:
    """Load forecast postings, keeping the model ERCOT had in use for each posting."""
    used = df[df["In Use Flag"].astype(bool)]
    return _postings(used, "System Total")


def renewable_postings(df: pd.DataFrame, target: str) -> pd.DataFrame:
    return _postings(df, FORECAST_COL[target])


def _postings(df: pd.DataFrame, value_col: str) -> pd.DataFrame:
    out = pd.DataFrame(
        {
            "interval_start": pd.to_datetime(df["Interval Start"]).dt.tz_convert("UTC"),
            "published_at": pd.to_datetime(df["Publish Time"]).dt.tz_convert("UTC"),
            "value": df[value_col].astype(float),
        }
    )
    return out.dropna(subset=["value"])


def day_ahead_snapshot(postings: pd.DataFrame, target: str, day: date) -> list[Row]:
    """ERCOT's forecast for operating day ``day`` from its newest posting before issue time."""
    cutoff = pd.Timestamp(issue_time(day))
    eligible = postings[postings["published_at"] < cutoff]
    if eligible.empty:
        return []
    latest = eligible["published_at"].max()
    hours = operating_day_hours(day)
    chosen = eligible[(eligible["published_at"] == latest) & eligible["interval_start"].isin(hours)]
    return [
        {
            "operating_day": day,
            "target": target,
            "interval_start": r.interval_start.to_pydatetime(),
            "forecast_mw": float(r.value),
            "published_at": latest.to_pydatetime(),
            "source": "backfill",
        }
        for r in chosen.sort_values("interval_start").itertuples()
    ]


def last_before_each_hour(postings: pd.DataFrame, target: str, day: date) -> list[Row]:
    """For each hour of ``day``, ERCOT's newest forecast published before that hour began."""
    hours = operating_day_hours(day)
    df = postings[
        postings["interval_start"].isin(hours)
        & (postings["published_at"] < postings["interval_start"])
    ]
    last = df.sort_values("published_at").groupby("interval_start").tail(1)
    return [
        {
            "target": target,
            "interval_start": r.interval_start.to_pydatetime(),
            "forecast_mw": float(r.value),
            "published_at": r.published_at.to_pydatetime(),
        }
        for r in last.sort_values("interval_start").itertuples()
    ]


def renewable_actuals(df: pd.DataFrame, target: str) -> list[Row]:
    """Actuals + HSL from the day's newest posting (it covers the previous ~48 hours)."""
    newest = df[df["Publish Time"] == df["Publish Time"].max()]
    actuals, _ = renewables_rows(newest, target)
    return actuals


# --- Fetchers --------------------------------------------------------------


def fetch_postings(api, target: str, published_on: date) -> pd.DataFrame:
    """Raw API frame of every posting published on ``published_on`` (Central date)."""
    fn = {
        "load": api.get_load_forecast_by_model,
        "solar": api.get_solar_actual_and_forecast_hourly,
        "wind": api.get_wind_actual_and_forecast_hourly,
    }[target]
    return fn(pd.Timestamp(published_on))


def fetch_load_hourly_range(api, start: date, end: date) -> list[Row]:
    """Hourly actual system load for [start, end) in one call."""
    return fetch_load_hourly_range_both(api, start, end)[0]


def fetch_load_hourly_range_both(api, start: date, end: date) -> tuple[list[Row], list[Row]]:
    """(system total rows, per-zone rows) for [start, end) in one call."""
    from pipeline.ercot import load_zone_rows

    df = api.get_load_by_weather_zone(pd.Timestamp(start), end=pd.Timestamp(end))
    return load_rows(df, resolution_min=60, column="System Total"), load_zone_rows(df)
