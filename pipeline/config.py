"""Project-wide constants and time helpers.

All timestamps are stored in UTC. ERCOT's operating day runs from local
midnight to local midnight in Central Prevailing Time, so it has 23 hours on
the spring DST change and 25 on the fall one.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd

CT = ZoneInfo("America/Chicago")
UTC = ZoneInfo("UTC")

TARGETS: tuple[str, ...] = ("load", "solar", "wind")

# A forecast for operating day D is issued (and locked) at this local time on D-1.
ISSUE_TIME_LOCAL = time(10, 0)

ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = ROOT / "data"  # local caches only, gitignored
ARTIFACTS_DIR = ROOT / "artifacts"  # trained models, gitignored


def operating_day_hours(day: date) -> pd.DatetimeIndex:
    """UTC start times of every hour in operating day ``day`` (23, 24 or 25 of them)."""
    start = datetime.combine(day, time(0), tzinfo=CT).astimezone(UTC)
    end = datetime.combine(day + timedelta(days=1), time(0), tzinfo=CT).astimezone(UTC)
    return pd.date_range(start, end, freq="h", inclusive="left")


def fall_back_hours(t: pd.Series) -> pd.Series:
    """True for UTC hour starts at 01:00 and 02:00 Central (wall clock) on the
    November fall-back day: the repeated hour twice, then the hour after it.

    ERCOT's solar/wind reports mishandle these: the repeated hour's HSL and
    after-the-fact forecast come summed into one row with the other row blank,
    and a posting made during the change can double the next hour's forecast.
    """
    t = pd.to_datetime(pd.Series(t), utc=True)
    local = t.dt.tz_convert(CT)
    dst_end = local.dt.month.eq(11) & local.dt.day.le(7) & local.dt.dayofweek.eq(6)
    return (dst_end & local.dt.hour.isin([1, 2])).to_numpy()


def issue_time(day: date) -> datetime:
    """UTC moment at which the forecast for operating day ``day`` is issued and locked."""
    local = datetime.combine(day - timedelta(days=1), ISSUE_TIME_LOCAL, tzinfo=CT)
    return local.astimezone(UTC)


def next_operating_day(now_utc: datetime) -> date:
    """The operating day forecast at ``now_utc``: tomorrow in Central time."""
    return now_utc.astimezone(CT).date() + timedelta(days=1)


# NWS observation stations (labels and analysis only, never model inputs for day D).
STATIONS: tuple[str, ...] = (
    "KIAH", "KHOU", "KDFW", "KDAL", "KSAT", "KAUS", "KACT", "KTYR",
    "KMAF", "KABI", "KSJT", "KLBB", "KAMA", "KCRP", "KBRO", "KLRD",
)  # fmt: skip


@dataclass(frozen=True)
class Point:
    name: str
    lat: float
    lon: float
    zone: str  # ERCOT weather zone, or a generation cluster label
    role: str  # "load", "wind" or "solar"


# Representative points per ERCOT weather zone (load) and generation clusters.
POINTS: tuple[Point, ...] = (
    # COAST
    Point("houston", 29.76, -95.37, "COAST", "load"),
    Point("galveston", 29.30, -94.80, "COAST", "load"),
    Point("bay_city", 28.98, -95.97, "COAST", "load"),
    # EAST
    Point("tyler", 32.35, -95.30, "EAST", "load"),
    Point("lufkin", 31.34, -94.73, "EAST", "load"),
    # FAR_WEST
    Point("midland", 31.99, -102.08, "FAR_WEST", "load"),
    Point("odessa", 31.85, -102.37, "FAR_WEST", "load"),
    Point("pecos", 31.42, -103.49, "FAR_WEST", "load"),
    # NORTH
    Point("wichita_falls", 33.91, -98.49, "NORTH", "load"),
    Point("paris", 33.66, -95.56, "NORTH", "load"),
    # NORTH_C
    Point("dallas", 32.78, -96.80, "NORTH_C", "load"),
    Point("fort_worth", 32.76, -97.33, "NORTH_C", "load"),
    Point("waco", 31.55, -97.15, "NORTH_C", "load"),
    # SOUTH_C
    Point("austin", 30.27, -97.74, "SOUTH_C", "load"),
    Point("san_antonio", 29.42, -98.49, "SOUTH_C", "load"),
    # SOUTHERN
    Point("corpus_christi", 27.80, -97.40, "SOUTHERN", "load"),
    Point("brownsville", 25.90, -97.50, "SOUTHERN", "load"),
    Point("laredo", 27.53, -99.48, "SOUTHERN", "load"),
    Point("mcallen", 26.20, -98.23, "SOUTHERN", "load"),
    # WEST
    Point("abilene", 32.45, -99.73, "WEST", "load"),
    Point("san_angelo", 31.46, -100.44, "WEST", "load"),
    # Wind clusters
    Point("panhandle_n", 35.60, -101.40, "PANHANDLE", "wind"),
    Point("panhandle_s", 34.60, -101.60, "PANHANDLE", "wind"),
    Point("sweetwater", 32.47, -100.41, "WEST_WIND", "wind"),
    Point("big_spring", 32.25, -101.48, "WEST_WIND", "wind"),
    Point("snyder", 32.72, -100.92, "WEST_WIND", "wind"),
    Point("mccamey", 31.13, -102.22, "FAR_WEST_WIND", "wind"),
    Point("kenedy_coast", 27.00, -97.55, "COAST_WIND", "wind"),
    Point("willacy_coast", 26.45, -97.65, "COAST_WIND", "wind"),
    Point("north_tx_wind", 33.60, -98.90, "NORTH_WIND", "wind"),
    # Solar clusters
    Point("pecos_county", 30.90, -102.90, "FAR_WEST_SOLAR", "solar"),
    Point("upton", 31.30, -102.10, "FAR_WEST_SOLAR", "solar"),
    Point("andrews", 32.30, -102.50, "FAR_WEST_SOLAR", "solar"),
    Point("reeves", 31.30, -103.70, "FAR_WEST_SOLAR", "solar"),
    Point("milam", 30.80, -96.90, "CENTRAL_SOLAR", "solar"),
    Point("navarro", 32.00, -96.50, "CENTRAL_SOLAR", "solar"),
    Point("fannin", 33.60, -96.10, "NORTH_SOLAR", "solar"),
    Point("frio", 28.50, -99.10, "SOUTH_SOLAR", "solar"),
    Point("webb_solar", 27.80, -99.30, "SOUTH_SOLAR", "solar"),
    Point("brazoria_solar", 29.10, -95.60, "COAST_SOLAR", "solar"),
)
