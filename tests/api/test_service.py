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


def _graded(days, ours, theirs, metric="mape", target="load"):
    rows = [
        {"target": target, "forecaster": "gridcast", "operating_day": d, metric: v}
        for d, v in zip(days, ours, strict=True)
    ]
    rows += [
        {"target": target, "forecaster": "ercot_da", "operating_day": d, metric: v}
        for d, v in zip(days, theirs, strict=True)
    ]
    return pd.DataFrame(rows)


DAYS = [date(2026, 12, 14) + timedelta(days=k) for k in range(30)]


def test_scorecard_compares_the_same_days_and_wins_on_lower_or_equal():
    ercot = pd.DataFrame({"operating_day": DAYS, "mape": [9.0] * 30})  # context only
    graded = _graded(DAYS, [1.5] * 30, [1.5] * 30)
    e = service.scorecard_entry("load", ercot, graded, issued=set(DAYS))
    assert e["verdict"] == "win" and e["ercot"] == 1.5 and e["gridcast_days"] == 30
    graded = _graded(DAYS, [1.6] * 30, [1.5] * 30)
    assert service.scorecard_entry("load", ercot, graded, issued=set(DAYS))["verdict"] == "lose"


def test_scorecard_has_no_verdict_until_the_window_is_full():
    ercot = pd.DataFrame({"operating_day": DAYS[:5], "mape": [3.0] * 5})
    graded = _graded(DAYS[:5], [1.0] * 5, [2.0] * 5)
    e = service.scorecard_entry("load", ercot, graded, issued=set(DAYS[:5]))
    assert e["verdict"] == "incomplete" and e["gridcast_days"] == 5


def test_a_missed_day_counts_as_a_loss():
    # we skipped DAYS[3] (no forecast locked); the days we did issue look better
    ercot = pd.DataFrame({"operating_day": DAYS, "mape": [2.0] * 30})
    kept = [d for d in DAYS if d != DAYS[3]]
    graded = _graded(kept, [1.0] * 29, [2.0] * 29)
    e = service.scorecard_entry("load", ercot, graded, issued=set(kept))
    assert e["missed_days"] == 1 and e["verdict"] == "lose"


def test_missed_days_at_the_window_start_still_count():
    # live since before this window; we skipped its first two days, 28 shared days remain
    ercot = pd.DataFrame({"operating_day": DAYS, "mape": [2.0] * 30})
    graded = _graded(DAYS[2:], [1.0] * 28, [2.0] * 28)
    e = service.scorecard_entry(
        "load",
        ercot,
        graded,
        issued=set(DAYS[2:]),
        first_issued=DAYS[0] - timedelta(days=40),
        window_start=DAYS[0],
    )
    assert e["missed_days"] == 2 and e["verdict"] == "lose"


def test_a_day_with_no_ercot_snapshot_is_still_missed():
    # server down 9:40-10:02 on DAYS[5]: no forecast and no ERCOT snapshot either
    kept = [d for d in DAYS if d != DAYS[5]]
    ercot = pd.DataFrame({"operating_day": kept, "mape": [2.0] * 29})
    graded = _graded(kept, [1.0] * 29, [2.0] * 29)
    e = service.scorecard_entry(
        "load", ercot, graded, issued=set(kept), first_issued=DAYS[0], window_start=DAYS[0]
    )
    assert e["missed_days"] == 1 and e["verdict"] == "lose"


def test_days_before_going_live_are_not_missed_days():
    ercot = pd.DataFrame({"operating_day": DAYS, "mape": [2.0] * 30})
    graded = _graded(DAYS[10:], [1.0] * 20, [2.0] * 20)
    e = service.scorecard_entry("load", ercot, graded, issued=set(DAYS[10:]))
    assert e["missed_days"] == 0 and e["verdict"] == "incomplete"


def test_solar_and_wind_must_win_on_both_bases():
    ercot = pd.DataFrame({"operating_day": DAYS, "mae_mw": [1.0] * 30})
    out = _graded(DAYS, [900.0] * 30, [1000.0] * 30, "mae_mw", "wind")  # ahead on output
    pot = _graded(DAYS, [1500.0] * 30, [800.0] * 30, "mae_mw", "wind")  # behind on potential
    e = service.scorecard_entry("wind", ercot, out, ercot, pot, issued=set(DAYS))
    assert e["output_verdict"] == "win" and e["potential"]["verdict"] == "lose"
    assert e["verdict"] == "lose"
    pot = _graded(DAYS, [700.0] * 30, [800.0] * 30, "mae_mw", "wind")
    assert (
        service.scorecard_entry("wind", ercot, out, ercot, pot, issued=set(DAYS))["verdict"]
        == "win"
    )


def test_scorecard_without_our_grades_has_no_verdict():
    e = service.scorecard_entry(
        "wind",
        pd.DataFrame({"operating_day": DAYS[:1], "mae_mw": [900.0]}),
        pd.DataFrame(columns=["target", "forecaster", "operating_day", "mae_mw"]),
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


def test_net_load_stitches_actual_to_forecast():
    t0 = pd.Timestamp("2026-12-12 12:00", tz="UTC")
    past = pd.date_range(t0, periods=2, freq="h")
    ahead = pd.date_range(t0 + pd.Timedelta(hours=2), periods=4, freq="h")
    load = pd.Series([50_000.0, 52_000.0], index=past)
    solar = pd.Series([10_000.0, 8_000.0], index=past)
    wind = pd.Series([5_000.0, 6_000.0], index=past)
    fc = pd.DataFrame(
        {
            "load": [53_000.0, 55_000.0, 58_000.0, 57_000.0],
            "solar": [5_000.0, 1_000.0, 0.0, 0.0],
            "wind": [6_000.0, 6_000.0, 5_000.0, 7_000.0],
        },
        index=ahead,
    )
    out = service.net_load(load, solar, wind, fc, t0 + pd.Timedelta(minutes=90))
    nets = [r["net"] for r in out["rows"]]
    fcs = [r["net_fc"] for r in out["rows"]]
    assert nets[:2] == [35_000.0, 38_000.0] and nets[2] is None
    assert fcs[1] == 38_000.0  # forecast line starts where the actual line ends
    assert fcs[2:] == [42_000.0, 48_000.0, 53_000.0, 50_000.0]
    assert out["ahead"]["max_mw"] == 53_000.0
    assert out["ahead"]["ramp_3h_mw"] == 8_000.0  # 42k -> 50k over 3 hours


def test_ercot_errors_sign_and_hour_profile():
    idx = pd.date_range("2026-07-15 05:00", periods=4, freq="h", tz="UTC")  # midnight-3 AM CDT
    df = pd.DataFrame(
        {"actual": [100.0, 200.0, None, 400.0], "ercot": [150.0, 150.0, 300.0, 400.0]},
        index=idx,
    )
    out = service.ercot_errors(df)
    assert [r["err"] for r in out["rows"]] == [50.0, -50.0, 0.0]
    assert out["bias_mw"] == 0.0 and round(out["mae_mw"], 6) == round(100 / 3, 6)
    assert [b["hod"] for b in out["by_hour"]] == [0, 1, 3]
    assert out["by_hour"][0]["label"] == "12 AM"


def test_reserve_state_thresholds():
    assert service.reserve_state(2499) == "emergency"
    assert service.reserve_state(2500) == "tight"
    assert service.reserve_state(5999) == "tight"
    assert service.reserve_state(6000) == "normal"
    assert service.reserve_state(None) is None


def test_grid_conditions_latest_and_spare():
    t = pd.Timestamp("2026-12-13 01:30", tz="UTC")
    df = pd.DataFrame(
        {
            "interval_start": [t - pd.Timedelta(minutes=5), t],
            "prc_mw": [9000.0, 14469.0],
            "frequency_hz": [60.0, 59.995],
            "capacity_mw": [74000.0, 74909.0],
            "demand_mw": [51000.0, 51746.0],
        }
    )
    out = service.grid_conditions(df)
    assert out["latest"]["state"] == "normal"
    assert out["latest"]["spare_mw"] == 23163.0
    assert out["latest"]["min_48h_mw"] == 9000.0
    assert len(out["rows"]) == 2


def test_scorecard_carries_potential_basis_for_solar_only():
    err = pd.DataFrame({"operating_day": [1, 2], "mae_mw": [900.0, 1100.0], "mape": [None, None]})
    err_p = pd.DataFrame({"operating_day": [1, 2], "mae_mw": [500.0, 700.0], "mape": [None, None]})
    empty = pd.DataFrame(columns=["target", "forecaster", "mae_mw", "mape"])
    solar = service.scorecard_entry("solar", err, empty, err_p, empty)
    assert solar["ercot"] == 1000.0 and solar["potential"]["ercot"] == 600.0
    load = service.scorecard_entry("load", err.assign(mape=[1.0, 2.0]), empty)
    assert load["potential"] is None and load["ercot"] == 1.5


def test_price_risk_rows_join_forecasts_supply_and_history():
    import pandas as pd

    from api import service
    from model import price_risk as pr
    from pipeline.config import operating_day_hours

    day = pd.Timestamp("2026-07-15").date()
    hours = operating_day_hours(day)
    idx = pd.DatetimeIndex(hours).tz_convert("UTC")
    fc = pd.DataFrame({"load": 70_000.0, "solar": 5_000.0, "wind": 3_000.0}, index=idx)
    supply = pd.DataFrame(
        {
            "available_capacity_mw": 78_000.0,
            "load_forecast_mw": 70_000.0,
            "outage_mw": 9_000.0,
            "published_at": pd.Timestamp("2026-07-14 15:00", tz="UTC"),
        },
        index=idx,
    )
    hist_idx = pd.date_range("2026-01-01", periods=40, freq="h", tz="UTC")
    table = pr.spike_table(
        pd.Series([62_000.0] * 40, index=hist_idx),
        pd.Series([300.0] * 10 + [40.0] * 30, index=hist_idx),
    )
    out = service.price_risk(day, hours, fc, supply, pd.DataFrame(), table, pr)
    r = out["rows"][0]
    assert len(out["rows"]) == 24 and r["net"] == 62_000.0 and r["cushion"] == 8_000.0
    assert r["level"] == "high" and r["similar_share"] == 0.25 and r["similar_n"] == 40
    assert out["worst"] == "high" and out["counts"]["high"] == 24 and not out["prices_published"]


def test_texas_map_assigns_plants_to_points_and_converts_units():
    import pandas as pd

    from api import service
    from model.features import nearest_point
    from pipeline.config import POINTS

    plants = pd.DataFrame(
        {
            "plant_id": [1],
            "name": ["Near Houston"],
            "target": ["solar"],
            "mw": [100.0],
            "lat": [29.8],
            "lon": [-95.4],
        }
    )
    t = pd.Timestamp("2026-12-13 06:00", tz="UTC")
    wx = pd.DataFrame(
        {
            "point": ["houston"],
            "valid_time": [t],
            "run_time": [t - pd.Timedelta(hours=18)],
            "temp_c": [20.0],
            "wind_speed_80m": [7.25],
            "ghi_wm2": [0.0],
        }
    )
    hubs = [{"code": "HB_HOUSTON", "name": "Houston", "price": 25.0, "change": 1.0, "at": None}]
    out = service.texas_map(plants, wx, hubs, POINTS, nearest_point)
    assert out["farms"][0]["point"] == "houston"
    assert out["weather"]["houston"]["temp_f"] == [68.0] and out["weather"]["houston"]["wind"] == [
        7.2
    ]
    assert out["labels"] == ["12 AM"] and out["hubs"][0]["lat"] == 29.76


def test_live_record_marks_graded_pending_and_missed_days():
    from datetime import date

    import pandas as pd

    from api import service

    locked = pd.DataFrame(
        {
            "operating_day": [date(2026, 12, 14), date(2026, 12, 15), date(2026, 12, 17)],
            "model_version": ["lgbm-v3", "lgbm-v12", "lgbm-v12"],
            "issued_at": pd.Timestamp("2026-12-13 15:40", tz="UTC"),
        }
    )
    graded = pd.DataFrame(
        {
            "operating_day": [date(2026, 12, 14)] * 3 + [date(2026, 12, 15)] * 2,
            "target": "load",
            "forecaster": ["gridcast", "ercot_da", "baseline", "gridcast", "ercot_da"],
            "mape": [1.5, 1.2, 3.0, 0.9, 1.1],
        }
    )
    out = service.live_record("load", date(2026, 12, 14), date(2026, 12, 17), locked, graded)
    by = {r["day"]: r for r in out["rows"]}
    assert by["2026-12-14"]["status"] == "graded" and by["2026-12-14"]["version"] == "lgbm-v3"
    assert round(by["2026-12-14"]["diff"], 6) == 0.3 and by["2026-12-14"]["baseline"] == 3.0
    assert by["2026-12-16"]["status"] == "missed"  # no lock that day
    assert by["2026-12-17"]["status"] == "pending"
    assert (out["ahead"], out["graded"]) == (1, 2)  # Dec 15 ahead, Dec 14 behind


def test_misses_by_hour_uses_only_hours_both_forecast():
    import pandas as pd

    from api import service

    idx = pd.date_range("2026-12-14 06:00", periods=3, freq="h", tz="UTC")  # 0-2 AM CT
    fr = pd.DataFrame(
        {
            "actual": [100.0, 100.0, 100.0],
            "ercot": [110.0, 90.0, 120.0],
            "gridcast": [95.0, None, 100.0],
        },
        index=idx,
    )
    out = service.misses_by_hour(fr)
    assert out["hours"] == 2 and out["days"] == 1  # the 1 AM hour has no gridcast
    s = out["summary"]
    assert s["gridcast_mae"] == 2.5 and s["ercot_mae"] == 15.0
    assert s["gridcast_bias"] == -2.5 and s["ercot_bias"] == 15.0
    assert [r["hour"] for r in out["rows"]] == [0, 2]
