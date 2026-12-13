import pandas as pd

from model import explain as ex

HOURS = pd.date_range("2026-07-15 05:00", periods=24, freq="h", tz="UTC")  # Jul 15 CDT


def _day(actual, ercot, potential=None):
    df = pd.DataFrame({"actual": actual, "ercot": ercot}, index=HOURS)
    if potential is not None:
        df["potential"] = potential
    return df


def test_temperature_surprise_weights_zones_and_names_the_biggest_city():
    t = HOURS[17:20]
    hrrr = pd.DataFrame({"houston": 30.0, "dallas": 30.0, "midland": 30.0}, index=t)
    obs = pd.DataFrame({"KIAH": 31.0, "KDAL": 33.0, "KMAF": 30.0}, index=t)  # +1.8, +5.4, 0 F
    s = ex.temperature_surprise(hrrr, obs, t)
    assert s["city"] == "Dallas" and round(s["city_f"], 1) == 5.4
    # COAST .27 and NORTH_C .27 dominate FAR_WEST .09 after renormalising
    expected = (0.27 * 1.8 + 0.27 * 5.4 + 0.09 * 0.0) / (0.27 + 0.27 + 0.09)
    assert abs(s["weighted_f"] - expected) < 0.05
    assert ex.temperature_surprise(hrrr, obs.iloc[0:0], t) is None
    # a city moving against the overall surprise is not the one named
    obs2 = pd.DataFrame({"KIAH": 32.0, "KDAL": 31.0, "KMAF": 25.0}, index=t)  # +3.6, +1.8, -9 F
    assert ex.temperature_surprise(hrrr, obs2, t)["city"] == "Houston"


def test_explain_load_states_direction_hour_and_weather():
    actual = [50_000.0] * 24
    ercot = actual.copy()
    ercot[17] = 47_900.0  # 22Z = 5 PM CDT, ERCOT 2.1 GW low
    out = ex.explain_load(_day(actual, ercot), {"weighted_f": 3.8, "city": "Dallas", "city_f": 5.2})
    assert out["miss_mw"] == -2100.0
    assert "2.1 GW low at 5 PM" in out["text"] and "3.8°F warmer" in out["text"]
    calm = ex.explain_load(_day(actual, ercot), {"weighted_f": 0.4, "city": "Waco", "city_f": 0.9})
    assert "doesn't explain" in calm["text"]


def test_explain_renewable_separates_curtailment_from_forecast_miss():
    actual = [0.0] * 24
    ercot = [0.0] * 24
    potential = [0.0] * 24
    actual[13], ercot[13], potential[13] = 20_000.0, 22_400.0, 21_900.0  # 18Z = 1 PM CDT
    out = ex.explain_renewable(_day(actual, ercot, potential), "solar")
    assert out["curtailed_mw"] == 1900.0
    assert (
        "2.4 GW more solar than was delivered at 1 PM" in out["text"]
        and "1.9 GW of that was curtailment" in out["text"]
    )
    assert "0.5 GW forecasting miss" in out["text"]
