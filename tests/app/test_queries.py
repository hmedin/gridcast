import pandas as pd

from app import queries


def test_preliminary_hourly_needs_a_nearly_complete_hour():
    t0 = pd.Timestamp("2026-12-14 06:00", tz="UTC")
    full = [t0 + pd.Timedelta(minutes=5 * k) for k in range(12)]  # 06:00-06:55
    part = [t0 + pd.Timedelta(hours=1, minutes=5 * k) for k in range(5)]  # 07:00-07:20
    df = pd.DataFrame({"interval_start": full + part, "mw": [100.0] * 6 + [200.0] * 6 + [9.0] * 5})
    out = queries.preliminary_hourly(df)
    assert list(out.index) == [t0]  # the partial 07:00 hour is left out
    assert out.iloc[0] == 150.0
    assert queries.preliminary_hourly(df.iloc[0:0]).empty
