"""ERCOT fuel-mix history from its yearly "IntGenbyFuel" spreadsheet.

The live feed only covers today and yesterday. ERCOT also publishes a spreadsheet per
year (one sheet per month) of generation by fuel in 15-minute energy (MWh). It is
updated about monthly, so the current month is not in it yet.

Layout, checked against ERCOT's hourly load in UTC on 2026-11-01:
- columns are interval-ending times '0:15' ... '0:00' (the last one is midnight);
- on the fall-back day the repeated hour adds '01:15 (DST)' ... '02:00 (DST)', which
  is the *second* 1 AM hour (CST); the plain columns are the first (CDT);
- on the spring-forward day the skipped hour's columns are empty.

Fuel names are mapped to the live feed's names. In this file 'Other' is mostly
battery discharge (up to ~12 GW) and 'WSL' is battery charging (negative), so both
go to power_storage, as one net figure, like the live feed.
"""

from __future__ import annotations

import re
from datetime import date, datetime, timedelta
from pathlib import Path

import pandas as pd

from pipeline.config import DATA_DIR, UTC, operating_day_hours
from pipeline.ercot import Row

FUEL_MAP = {
    "Coal": "coal_and_lignite",
    "Gas": "natural_gas",
    "Gas-CC": "natural_gas",
    "Nuclear": "nuclear",
    "Wind": "wind",
    "Solar": "solar",
    "Hydro": "hydro",
    "Biomass": "other",
    "Other": "power_storage",
    "WSL": "power_storage",
}
DST_SUFFIX = " (DST)"
PAGE = "https://www.ercot.com/gridinfo/generation"
CACHE = DATA_DIR / "cache" / "fuelmix"
USER_AGENT = "gridcast/0.1 (ERCOT forecasting research)"


def interval_starts(day: date) -> list[pd.Timestamp]:
    """UTC starts of the day's 15-minute intervals: 92, 96 or 100 on DST days."""
    return [h + pd.Timedelta(minutes=15 * q) for h in operating_day_hours(day) for q in range(4)]


def chronological_columns(columns: list[str]) -> list[str]:
    """Interval columns in time order, with the repeated-hour columns after '2:00'."""
    regular = [c for c in columns if re.fullmatch(r"\d{1,2}:\d{2}", str(c))]
    repeated = [c for c in columns if str(c).endswith(DST_SUFFIX)]
    if not repeated or "2:00" not in regular:
        return regular
    i = regular.index("2:00") + 1
    return regular[:i] + repeated + regular[i:]


def sheet_rows(df: pd.DataFrame) -> list[Row]:
    """One month sheet -> long rows (interval_start UTC, fuel, average MW)."""
    cols = chronological_columns(list(df.columns))
    rows: list[Row] = []
    for day, g in df.groupby(pd.to_datetime(df["Date"]).dt.date):
        values = g[cols].apply(pd.to_numeric, errors="coerce")
        present = [c for c in cols if values[c].notna().any()]
        starts = interval_starts(day)
        if len(present) != len(starts):
            raise ValueError(f"{day}: {len(present)} intervals in file, expected {len(starts)}")
        mw = values[present].mul(4)  # MWh in 15 minutes -> average MW
        mw.index = g["Fuel"].map(lambda f: FUEL_MAP.get(str(f).strip(), "other"))
        by_fuel = mw.groupby(level=0).sum(min_count=1)
        for fuel, series in by_fuel.iterrows():
            for t, v in zip(starts, series, strict=True):
                if pd.notna(v):
                    rows.append({"interval_start": t, "fuel": fuel, "mw": float(v)})
    return rows


def year_url(year: int, page_html: str) -> str | None:
    m = re.search(rf'href="([^"]*IntGenbyFuel{year}\.xlsx)"', page_html)
    return m.group(1) if m else None


def fetch_year(year: int, max_age: timedelta = timedelta(days=1)) -> Path:
    """Download (or reuse a fresh cached copy of) the year's spreadsheet."""
    import requests

    CACHE.mkdir(parents=True, exist_ok=True)
    path = CACHE / f"IntGenbyFuel{year}.xlsx"
    if path.exists():
        age = datetime.now(UTC) - datetime.fromtimestamp(path.stat().st_mtime, UTC)
        if age < max_age:
            return path
    headers = {"User-Agent": USER_AGENT}
    page = requests.get(PAGE, headers=headers, timeout=60)
    page.raise_for_status()
    url = year_url(year, page.text)
    if not url:
        raise LookupError(f"no IntGenbyFuel{year}.xlsx link on {PAGE}")
    r = requests.get(url, headers=headers, timeout=300)
    r.raise_for_status()
    path.write_bytes(r.content)
    return path


def month_sheets(path: Path, start: date, end: date) -> list[pd.DataFrame]:
    """Month sheets overlapping [start, end) that have data."""
    xl = pd.ExcelFile(path)
    out = []
    for m in range(1, 13):
        name = date(2000, m, 1).strftime("%b")
        if name not in xl.sheet_names:
            continue
        df = pd.read_excel(xl, name)
        if df.empty:
            continue
        d = pd.to_datetime(df["Date"]).dt.date
        df = df[(d >= start) & (d < end)]
        if not df.empty:
            out.append(df)
    return out
