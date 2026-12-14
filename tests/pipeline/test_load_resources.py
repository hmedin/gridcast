import pandas as pd

from pipeline import load_resources


def test_hourly_averages_each_hours_sced_runs():
    t0 = pd.Timestamp("2026-09-15 00:00:19", tz="America/Chicago")
    rows = []
    for k, run in enumerate([t0, t0 + pd.Timedelta(minutes=5), t0 + pd.Timedelta(hours=1)]):
        rows += [
            {"SCED Timestamp": run, "Resource Name": "A", "Telemetered Resource Status": "ONL",
             "Real Power Consumption": 10.0 + k, "Max Power Consumption": 20.0},
            {"SCED Timestamp": run, "Resource Name": "B", "Telemetered Resource Status": "OUTL",
             "Real Power Consumption": 0.0, "Max Power Consumption": 5.0},
        ]  # fmt: skip
    h = load_resources.hourly(pd.DataFrame(rows))
    assert list(h["interval_start"]) == [
        pd.Timestamp("2026-09-15 05:00", tz="UTC"),
        pd.Timestamp("2026-09-15 06:00", tz="UTC"),
    ]
    first = h.iloc[0]
    assert first["cons_mw"] == 10.5 and first["max_mw"] == 25.0  # mean of two runs
    assert first["online_mw"] == 10.5 and first["n_online"] == 1 and first["runs"] == 2
