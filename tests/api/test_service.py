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


def test_carbon_picks_the_three_cleanest_hours():
    hours = pd.date_range("2026-07-15", periods=5, freq="h", tz="America/Chicago")
    ci = pd.DataFrame({"hour": hours, "kg_per_mwh": [300, 100, 200, 150, 400]})
    out = service.carbon(ci)
    assert out["cleanest"] == ["1 AM", "2 AM", "3 AM"]
    assert out["cleanest_avg"] == 150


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
