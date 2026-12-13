import pandas as pd

from pipeline.ercot import supply_outlook_rows


def _cap():
    return pd.DataFrame(
        {
            "Interval Start": pd.to_datetime(["2026-12-13 00:00", "2026-12-13 01:00"]).tz_localize(
                "US/Central"
            ),
            "Publish Time": pd.Timestamp("2026-12-12 21:10", tz="US/Central"),
            "Available Capacity": [88384, 88952],
            "Load Forecast": [47020, 46082],
        }
    )


def test_joins_outages_by_hour_in_utc_and_ignores_past_outage_hours():
    out = pd.DataFrame(
        {
            "Interval Start": pd.to_datetime(
                ["2026-12-12 23:00", "2026-12-13 00:00", "2026-12-13 00:00"]
            ).tz_localize("US/Central"),
            "Total Resource MW": [20041, 13000, 13337],
            "Total IRR MW": [7956, 7400, 7489],
        }
    )
    rows = supply_outlook_rows(_cap(), out)
    assert len(rows) == 2
    first = rows[0]
    assert str(first["interval_start"]) == "2026-12-13 06:00:00+00:00"
    assert first["available_capacity_mw"] == 88384 and first["load_forecast_mw"] == 47020
    assert first["outage_mw"] == 13337 and first["outage_irr_mw"] == 7489  # latest repeat wins
    assert rows[1]["outage_mw"] is None
