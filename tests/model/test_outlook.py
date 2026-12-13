import pandas as pd

from model import outlook as ol

HOURS = pd.date_range("2026-07-15 05:00", periods=24, freq="h", tz="UTC")  # Jul 15 CDT


def test_negative_runs_finds_consecutive_hours_and_lowest():
    p = pd.Series([5.0, -1.0, -3.0, 2.0, -0.5], index=HOURS[:5])
    assert ol.negative_runs(p) == [(HOURS[1], 2, -3.0), (HOURS[4], 1, -0.5)]


def test_cleanest_window_is_the_best_three_hour_run():
    share = pd.Series([0.1, 0.5, 0.6, 0.7, 0.2], index=HOURS[:5])
    start, avg = ol.cleanest_window(share)
    assert start == HOURS[1] and round(avg, 3) == 0.6


def test_build_states_peak_ramp_window_and_negative_prices():
    load = [50_000.0] * 24
    load[19] = 60_000.0  # 00Z = 7 PM CDT peak
    solar = [0.0] * 24
    for i in range(7, 14):  # midday sun
        solar[i] = 20_000.0
    fc = pd.DataFrame({"load": load, "solar": solar, "wind": 5_000.0}, index=HOURS)
    da = pd.DataFrame(
        {
            "location": ["HB_HUBAVG"] * 24 + ["HB_PAN"] * 24,
            "interval_start": list(HOURS) * 2,
            "price": [25.0] * 24 + [-4.0 if 8 <= i <= 10 else 20.0 for i in range(24)],
        }
    )
    out = ol.build(fc, da)
    text = " ".join(out["sentences"])
    assert "Demand peaks around 60.0 GW at 7 PM" in text
    assert "the Panhandle for 3 hours" in text and "−$4.00" in text
    assert out["clean"]["share"] > 0.4
    assert "must add" in text  # 20 GW of solar drops off within three hours


def test_build_without_prices_still_describes_demand():
    fc = pd.DataFrame({"load": 50_000.0, "solar": 0.0, "wind": 10_000.0}, index=HOURS)
    out = ol.build(fc, pd.DataFrame(columns=["location", "interval_start", "price"]))
    assert out["prices"] is None and out["sentences"][0].startswith("Demand peaks")
