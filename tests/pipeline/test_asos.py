import pandas as pd

from pipeline import asos


def test_to_rows_converts_units_and_keeps_our_airports():
    df = pd.DataFrame(
        {
            "station": ["AUS", "AUS", "ZZZ"],
            "valid": ["2026-12-13 20:53", "2026-12-13 21:53", "2026-12-13 20:53"],
            "tmpf": [50.0, None, 60.0],
            "dwpf": [32.0, 30.0, 40.0],
            "sknt": [10.0, 5.0, 1.0],
        }
    )
    rows = asos.to_rows(df)
    assert len(rows) == 1  # no temperature, or not one of ours: dropped
    r = rows[0]
    assert r["station"] == "KAUS" and r["obs_time"].tzinfo is not None
    assert abs(r["temp_c"] - 10.0) < 1e-9 and abs(r["dewpoint_c"]) < 1e-9
    assert abs(r["wind_speed_ms"] - 5.14444) < 1e-4
