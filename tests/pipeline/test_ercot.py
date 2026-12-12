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
