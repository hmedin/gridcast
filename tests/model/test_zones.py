from datetime import date

import numpy as np
import pandas as pd

from model import zones
from pipeline.config import operating_day_hours


def test_zone_frame_retargets_lags_to_the_zone_and_never_past_issue():
    day = date(2026, 7, 15)
    hours = operating_day_hours(day)
    span = pd.date_range(hours[0] - pd.Timedelta(days=8), hours[-1], freq="h")
    zl = pd.DataFrame({z: float(i + 1) * 1000 for i, z in enumerate(zones.ZONES)}, index=span)
    zl.loc[zl.index >= hours[0] - pd.Timedelta(hours=24), "COAST"] = np.nan  # D-1 onward unknown
    pt = zones.ZONE_POINTS["COAST"][0]
    state = pd.DataFrame(
        {f"t_{pt}": 30.0, f"td_{pt}": 20.0, "t_w": 25.0, "y_lag48": 9e9, "y_lag168": 9e9},
        index=hours,
    )
    f = zones.zone_frame(state, zl, "COAST")
    assert (f["y_lag48"] == 1000.0).all() and (f["y_lag168"] == 1000.0).all()
    assert f["y"].isna().all()  # the day's own load is never a feature (it's the label)
    assert np.allclose(f["cdh_z"], 30.0 - 18.3)
    cols = zones.zone_columns(
        f.assign(hour=0, dow=0, weekend=0, holiday=0, doy_sin=0, doy_cos=0, cdh=0, hdh=0), "COAST"
    )
    assert "y" not in cols and f"t_{pt}" in cols


def test_every_zone_has_weather_points():
    assert all(zones.ZONE_POINTS[z] for z in zones.ZONES)
