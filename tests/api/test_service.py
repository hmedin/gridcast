from datetime import UTC, date, datetime, timedelta

import numpy as np
import pandas as pd

from api import service


def test_clean_makes_values_json_safe():
    assert service.clean(float("nan")) is None
    assert service.clean(pd.NaT) is None
    assert service.clean(np.float64(1.5)) == 1.5
    assert service.clean(date(2026, 1, 2)) == "2026-01-02"


def test_status_grades_freshness_with_words():
    now = datetime(2026, 12, 12, 18, 0, tzinfo=UTC)
    fresh = pd.DataFrame(
        {
            "job": ["ingest_5min", "weather_hourly"],
            "last_ok": [now - timedelta(minutes=5), now - timedelta(hours=4)],
        }
    )
    s = service.status(fresh, 2, now)
    states = {j["job"]: j["state"] for j in s["jobs"]}
    assert states == {"ingest_5min": "current", "weather_hourly": "stale"}
    assert s["open_gaps"] == 2


def test_status_reports_missing_jobs():
    s = service.status(pd.DataFrame(columns=["job", "last_ok"]), 0, datetime.now(UTC))
    assert {j["state"] for j in s["jobs"]} == {"missing"}


def test_scorecard_verdict_is_win_when_ours_is_lower_or_equal():
    ercot = pd.DataFrame({"mape": [1.5, 1.5]})
    graded = pd.DataFrame({"target": ["load"], "forecaster": ["gridcast"], "mape": [1.5]})
    assert service.scorecard_entry("load", ercot, graded)["verdict"] == "win"
    graded["mape"] = 1.6
    assert service.scorecard_entry("load", ercot, graded)["verdict"] == "lose"


def test_scorecard_without_our_grades_has_no_verdict():
    e = service.scorecard_entry(
        "wind",
        pd.DataFrame({"mae_mw": [900.0]}),
        pd.DataFrame(columns=["target", "forecaster", "mae_mw"]),
    )
    assert e["ercot"] == 900.0 and e["gridcast"] is None and e["verdict"] is None


def test_hour_labels_mark_the_repeated_fall_back_hour():
    hours = pd.Series(
        pd.date_range("2026-11-01 05:00", periods=4, freq="h", tz="UTC").tz_convert(
            "America/Chicago"
        )
    )
    assert list(service.hour_labels(hours)) == ["12 AM", "1 AM", "1 AM (CST)", "2 AM"]


def test_carbon_marks_the_cleanest_three_hour_window():
    hours = pd.date_range("2026-07-15", periods=6, freq="h", tz="America/Chicago")
    ci = pd.DataFrame({"hour": hours, "kg_per_mwh": [300, 100, 400, 120, 110, 130]})
    out = service.carbon(ci)
    # 1-3 AM averages 207; 3-6 AM averages 120, the cleanest consecutive run
    assert out["window"]["start"] == "3 AM" and out["window"]["end"] == "6 AM"
    assert [h["cleanest"] for h in out["hours"]] == [False, False, False, True, True, True]
    assert out["window"]["kg_per_mwh"] == 120


def test_now_panel_shares_and_carbon():
    t = pd.Timestamp("2026-12-12 18:00", tz="UTC")
    mix = pd.DataFrame(
        {
            "t": [t] * 4,
            "fuel": ["wind", "solar", "natural_gas", "power_storage"],
            "mw": [20_000.0, 10_000.0, 30_000.0, -2_000.0],
        }
    )
    load = pd.DataFrame(
        {"interval_start": [t], "load_mw": [60_600.0], "ercot_latest_mw": [60_000.0]}
    )
    price = pd.DataFrame({"interval_start": [t], "price": [-4.5]})
    out = service.now_panel(load, mix, price)
    assert out["latest"]["wind_solar_share"] == 0.5
    assert out["latest"]["kg_per_mwh"] == 215.0  # 30 GW gas x 430 / 60 GW
    assert out["latest"]["storage_mw"] == -2000.0
    assert round(out["demand"]["vs_ercot_pct"], 6) == 1.0
    assert out["fuels"] == ["natural_gas", "wind", "solar", "power_storage"]
    assert out["price"]["usd_mwh"] == -4.5


def test_curtailment_share_over_last_30_days():
    today = date(2026, 12, 12)
    cur = pd.DataFrame(
        {
            "target": ["solar", "solar"],
            "day": [date(2026, 12, 1), date(2026, 10, 1)],
            "curtailed_mwh": [1000.0, 5000.0],
            "generated_mwh": [9000.0, 1.0],
        }
    )
    out = service.curtailment(cur, today)
    assert out["solar"]["share"] == 0.1 and out["solar"]["days"] == 1
    assert out["wind"] is None


def test_price_locations_are_ordered_and_labelled():
    out = service.price_locations(["LZ_WEST", "HB_HUBAVG"])
    assert out["default"] == "HB_HUBAVG"
    assert [x["code"] for x in out["locations"]] == ["HB_HUBAVG", "LZ_WEST"]


def test_price_trace_holds_day_ahead_through_the_hour():
    t = pd.Timestamp("2026-12-12 18:00", tz="UTC")
    df = pd.DataFrame(
        {
            "market": ["DA", "RT", "RT"],
            "interval_start": [t, t, t + pd.Timedelta(minutes=30)],
            "price": [20.0, -5.0, 3.0],
        }
    )
    rows = service.price_trace(df)
    assert [r["da"] for r in rows] == [20.0, 20.0, 20.0, 20.0]
    assert [r["rt"] for r in rows] == [-5.0, None, 3.0, None]


def test_hub_prices_in_fixed_order_with_change():
    t = pd.Timestamp("2026-12-12 18:00", tz="UTC")
    df = pd.DataFrame(
        {
            "location": ["HB_WEST", "HB_HUBAVG", "HB_HUBAVG"],
            "interval_start": [t, t - pd.Timedelta(minutes=15), t],
            "price": [-2.0, 20.0, 22.5],
        }
    )
    out = service.hub_prices(df)
    assert [h["code"] for h in out] == ["HB_HUBAVG", "HB_WEST"]
    assert out[0]["change"] == 2.5 and out[1]["change"] is None
    assert out[0]["name"] == "Texas average"
