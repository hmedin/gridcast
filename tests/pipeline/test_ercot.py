from datetime import UTC, datetime

import pandas as pd

from pipeline.ercot import (
    fuel_mix_rows,
    load_forecast_rows,
    load_rows,
    renewables_rows,
    snake,
    spp_rows,
)

CT = "US/Central"


def ts(s: str) -> pd.Timestamp:
    return pd.Timestamp(s, tz=CT)


def test_load_rows_convert_to_utc_and_skip_missing():
    df = pd.DataFrame(
        {
            "Interval Start": [ts("2026-07-01 00:00"), ts("2026-07-01 00:05")],
            "Load": [50000, None],
        }
    )
    rows = load_rows(df, resolution_min=5)
    assert rows == [
        {
            "interval_start": datetime(2026, 7, 1, 5, 0, tzinfo=UTC),
            "resolution_min": 5,
            "load_mw": 50000.0,
        }
    ]


def test_fuel_mix_is_long_with_snake_case_fuels():
    df = pd.DataFrame(
        {"Time": [ts("2026-07-01 12:00")], "Coal and Lignite": [5000.0], "Solar": [20000.0]}
    )
    rows = fuel_mix_rows(df)
    assert {r["fuel"] for r in rows} == {"coal_and_lignite", "solar"}
    assert all(r["interval_start"] == datetime(2026, 7, 1, 17, 0, tzinfo=UTC) for r in rows)


def test_snake():
    assert snake("Power Storage") == "power_storage"


def test_spp_keeps_hubs_and_zones_only_with_interval_length():
    df = pd.DataFrame(
        {
            "Interval Start": [ts("2026-07-01 12:00")] * 3,
            "Interval End": [ts("2026-07-01 12:15")] * 3,
            "Location": ["HB_WEST", "LZ_NORTH", "SOME_NODE"],
            "Location Type": ["Trading Hub", "Load Zone", "Resource Node"],
            "SPP": [-5.0, 20.0, 30.0],
        }
    )
    rows = spp_rows(df, "RT")
    assert [r["location"] for r in rows] == ["HB_WEST", "LZ_NORTH"]
    assert rows[0]["interval_min"] == 15
    assert rows[0]["price"] == -5.0


def renewables_frame() -> pd.DataFrame:
    pub = ts("2026-07-01 12:55")
    return pd.DataFrame(
        {
            "Interval Start": [ts("2026-07-01 11:00"), ts("2026-07-01 13:00")],
            "Publish Time": [pub, pub],
            "GEN SYSTEM WIDE": [15000.0, None],
            "HSL SYSTEM WIDE": [16000.0, None],
            "STPPF SYSTEM WIDE": [14800.0, 17000.0],
        }
    )


def test_renewables_split_actuals_from_forecasts_ahead():
    actuals, forecasts = renewables_rows(renewables_frame(), "solar")
    assert actuals == [
        {
            "target": "solar",
            "interval_start": datetime(2026, 7, 1, 16, 0, tzinfo=UTC),
            "actual_mw": 15000.0,
            "hsl_mw": 16000.0,
        }
    ]
    # Only the hour that starts after the posting time counts as a forecast.
    assert [f["interval_start"] for f in forecasts] == [datetime(2026, 7, 1, 18, 0, tzinfo=UTC)]
    assert forecasts[0]["published_at"] == datetime(2026, 7, 1, 17, 55, tzinfo=UTC)


def test_load_forecast_drops_hours_already_started():
    pub = ts("2026-07-01 12:30")
    df = pd.DataFrame(
        {
            "Interval Start": [ts("2026-07-01 12:00"), ts("2026-07-01 13:00")],
            "Publish Time": [pub, pub],
            "System Total": [60000.0, 61000.0],
        }
    )
    rows = load_forecast_rows(df)
    assert [r["forecast_mw"] for r in rows] == [61000.0]
    assert rows[0]["target"] == "load"


def test_grid_conditions_row_floors_to_5_minutes_in_utc():
    from pipeline.ercot import grid_conditions_row

    t = pd.Timestamp("2026-12-12 19:32:05", tz="America/Chicago")
    monitor = pd.DataFrame({"Time": [t], "PRC": [14469]})
    cond = pd.DataFrame(
        {
            "Time": [t],
            "Current Frequency": [59.995],
            "Current System Inertia": [243478],
            "Total System Capacity excluding Ancillary Services": [74909],
            "Actual System Demand": [51746],
        }
    )
    (row,) = grid_conditions_row(monitor, cond)
    assert row["interval_start"] == pd.Timestamp("2026-12-13 01:30", tz="UTC")
    assert row["prc_mw"] == 14469.0 and row["frequency_hz"] == 59.995
    assert grid_conditions_row(monitor.iloc[0:0], cond) == []


def test_load_zone_rows_one_row_per_zone_and_hour():
    import pandas as pd

    from pipeline.ercot import LOAD_ZONES, load_zone_rows

    df = pd.DataFrame(
        {
            "Interval Start": pd.to_datetime(["2026-12-10 00:00", "2026-12-10 01:00"]).tz_localize(
                "US/Central"
            )
        }
    )
    for col in LOAD_ZONES:
        df[col] = 100.0
    df.loc[1, "West"] = None
    rows = load_zone_rows(df)
    assert len(rows) == 15 and {r["zone"] for r in rows} == set(LOAD_ZONES.values())
    assert rows[0]["interval_start"].isoformat() == "2026-12-10T06:00:00+00:00"


def test_renewables_blank_hsl_and_forecast_around_the_fall_back_hour():
    # 2026-11-01: ERCOT's raw file sums the repeated 01:00 hour's HSL into the
    # second copy (11,386 MW vs ~5,000 actual) and leaves the first blank
    utc = pd.to_datetime(
        [
            "2026-11-01 05:00",
            "2026-11-01 06:00",
            "2026-11-01 07:00",
            "2026-11-01 08:00",
            "2026-11-01 09:00",
        ],
        utc=True,
    )
    df = pd.DataFrame(
        {
            "Interval Start": utc.tz_convert("US/Central"),
            "Publish Time": [ts("2026-11-01 00:00")] * 5,
            "GEN SYSTEM WIDE": [5079.0, 5556.0, 4993.0, 4487.0, 4379.0],
            "HSL SYSTEM WIDE": [5254.0, None, 11386.0, 4875.0, 4695.0],
            "STWPF SYSTEM WIDE": [5120.0, 5496.0, 5926.0, 11517.0, 5039.0],
        }
    )
    actuals, forecasts = renewables_rows(df, "wind")
    assert [a["actual_mw"] for a in actuals] == [5079.0, 5556.0, 4993.0, 4487.0, 4379.0]
    assert [a["hsl_mw"] for a in actuals] == [5254.0, None, None, None, 4695.0]
    assert [f["forecast_mw"] for f in forecasts] == [5120.0, 5039.0]


def test_fall_back_hours_only_on_the_november_change():
    from pipeline.config import fall_back_hours

    t = pd.to_datetime(
        [
            "2026-11-01 05:00",
            "2026-11-01 06:00",
            "2026-11-01 07:00",
            "2026-11-01 08:00",
            "2026-11-01 09:00",
            "2026-03-08 07:00",
            "2026-11-08 07:00",
        ],
        utc=True,
    )
    assert fall_back_hours(pd.Series(t)).tolist() == [False, True, True, True, False, False, False]
