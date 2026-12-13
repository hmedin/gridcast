"""Plain-English explanations of why a day-ahead forecast missed.

For each graded day we find the hour with the biggest miss and look for the reason
in data we already store:

- load: how far the observed temperature (NWS stations) landed from the HRRR
  forecast that was available at issue time, weighted by load zone. A warmer-than-
  forecast summer day or colder-than-forecast winter day pushes demand up.
- solar / wind: how much of the gap between ERCOT's forecast and delivered output
  was curtailment (output held back below what plants could produce), versus a
  genuine forecasting miss.

The text only states what the data shows; it does not claim a precise MW effect
for the weather surprise.
"""

from __future__ import annotations

import pandas as pd

from model.features import LOAD_ZONE_WEIGHTS

CT_TZ = "America/Chicago"

# NWS station -> (HRRR load point, ERCOT weather zone, display name). Stations without
# a matching load point are left out of the temperature comparison.
STATION_POINTS: dict[str, tuple[str, str, str]] = {
    "KIAH": ("houston", "COAST", "Houston"),
    "KHOU": ("houston", "COAST", "Houston"),
    "KTYR": ("tyler", "EAST", "Tyler"),
    "KMAF": ("midland", "FAR_WEST", "Midland"),
    "KDAL": ("dallas", "NORTH_C", "Dallas"),
    "KDFW": ("fort_worth", "NORTH_C", "Fort Worth"),
    "KACT": ("waco", "NORTH_C", "Waco"),
    "KAUS": ("austin", "SOUTH_C", "Austin"),
    "KSAT": ("san_antonio", "SOUTH_C", "San Antonio"),
    "KCRP": ("corpus_christi", "SOUTHERN", "Corpus Christi"),
    "KBRO": ("brownsville", "SOUTHERN", "Brownsville"),
    "KLRD": ("laredo", "SOUTHERN", "Laredo"),
    "KABI": ("abilene", "WEST", "Abilene"),
}
SMALL_SURPRISE_F = 1.0  # below this, temperature doesn't explain a load miss


def _gw(mw: float) -> str:
    return f"{abs(mw) / 1000:.1f} GW"


def _hour_label(ts: pd.Timestamp) -> str:
    return ts.tz_convert(CT_TZ).strftime("%I %p").lstrip("0")


def temperature_surprise(
    hrrr_temp_c: pd.DataFrame, obs_temp_c: pd.DataFrame, hours: pd.DatetimeIndex
) -> dict | None:
    """Observed minus forecast temperature (°F) over ``hours``.

    ``hrrr_temp_c``: index UTC hour, columns HRRR point names.
    ``obs_temp_c``: index UTC hour, columns station ids (hourly means).
    Returns the load-weighted surprise and the city with the largest one."""
    by_zone: dict[str, list[float]] = {}
    cities: list[tuple[str, float]] = []
    for station, (point, zone, name) in STATION_POINTS.items():
        if station not in obs_temp_c or point not in hrrr_temp_c:
            continue
        diff = (obs_temp_c[station].reindex(hours) - hrrr_temp_c[point].reindex(hours)).mean()
        if pd.isna(diff):
            continue
        f = float(diff) * 1.8
        by_zone.setdefault(zone, []).append(f)
        cities.append((name, f))
    if not by_zone:
        return None
    weights = {z: LOAD_ZONE_WEIGHTS[z] for z in by_zone}
    total = sum(weights.values())
    weighted = sum(weights[z] * (sum(v) / len(v)) for z, v in by_zone.items()) / total
    # name the city that moved furthest in the same direction as the weighted surprise
    same = [c for c in cities if c[1] * weighted > 0] or cities
    city, city_f = max(same, key=lambda c: abs(c[1]))
    return {"weighted_f": weighted, "city": city, "city_f": city_f, "zones": len(by_zone)}


def explain_load(day_df: pd.DataFrame, surprise: dict | None) -> dict | None:
    """``day_df``: index UTC hour, columns actual, ercot."""
    d = day_df.dropna(subset=["actual", "ercot"])
    if d.empty:
        return None
    err = d["ercot"] - d["actual"]
    t = err.abs().idxmax()
    e = float(err[t])
    pct = 100 * abs(e) / float(d.loc[t, "actual"])
    text = (
        f"ERCOT's day-ahead forecast ran {_gw(e)} {'high' if e > 0 else 'low'} at "
        f"{_hour_label(t)} ({pct:.1f}%)."
    )
    if surprise is None:
        text += " No weather observations are stored for this day."
    elif abs(surprise["weighted_f"]) < SMALL_SURPRISE_F:
        text += (
            f" Temperatures landed within {SMALL_SURPRISE_F:.0f}°F of the morning weather "
            "forecast, so weather doesn't explain the miss."
        )
    else:
        w = surprise["weighted_f"]
        text += (
            f" Around then Texas was {abs(w):.1f}°F {'warmer' if w > 0 else 'colder'} than the "
            f"weather forecast available at 10 AM the day before (load-weighted), most in "
            f"{surprise['city']} ({surprise['city_f']:+.1f}°F)."
        )
    return {
        "hour": t.tz_convert(CT_TZ).isoformat(),
        "miss_mw": e,
        "miss_pct": pct,
        "temp_surprise_f": surprise["weighted_f"] if surprise else None,
        "text": text,
    }


def explain_renewable(day_df: pd.DataFrame, target: str) -> dict | None:
    """``day_df``: index UTC hour, columns actual (delivered), potential, ercot."""
    d = day_df.dropna(subset=["actual", "ercot"])
    if d.empty:
        return None
    err = d["ercot"] - d["actual"]
    t = err.abs().idxmax()
    e = float(err[t])
    curtailed = float(max((d["potential"].get(t, d.loc[t, "actual"]) or 0) - d.loc[t, "actual"], 0))
    label = _hour_label(t)
    if e > 0:
        text = f"ERCOT expected {_gw(e)} more {target} than was delivered at {label}."
        if curtailed >= 0.5 * e:
            rest = e - curtailed
            text += f" {_gw(min(curtailed, e))} of that was curtailment (output held back), " + (
                f"leaving a {_gw(rest)} forecasting miss."
                if rest > 100
                else "so the forecast itself was close."
            )
        elif curtailed > 100:
            text += f" Curtailment accounts for {_gw(curtailed)}; the rest is a forecasting miss."
        else:
            text += " There was little curtailment, so this is a genuine forecasting miss."
    else:
        text = (
            f"ERCOT expected {_gw(e)} less {target} than was delivered at {label}: "
            f"{'the sun' if target == 'solar' else 'the wind'} outperformed the forecast."
        )
    return {
        "hour": t.tz_convert(CT_TZ).isoformat(),
        "miss_mw": e,
        "curtailed_mw": curtailed,
        "text": text,
    }
