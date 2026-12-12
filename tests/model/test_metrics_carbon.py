import pandas as pd
import pytest

from model.carbon import hourly_intensity, intensity
from model.metrics import mae, mape, n_hours, nmae

IDX = pd.date_range("2026-07-01 05:00", periods=3, freq="h", tz="UTC")


def test_mape_and_mae_by_hand():
    actual = pd.Series([60000.0, 65000.0, 70000.0], index=IDX)
    forecast = pd.Series([61200.0, 64350.0, 70000.0], index=IDX)
    # errors: 1200 (2.0%), 650 (1.0%), 0 (0%)
    assert mape(actual, forecast) == pytest.approx(1.0)
    assert mae(actual, forecast) == pytest.approx(616.6667, rel=1e-4)


def test_metrics_use_only_hours_both_have():
    actual = pd.Series([100.0, 200.0, 300.0], index=IDX)
    forecast = pd.Series([110.0, None, 330.0], index=IDX)
    assert n_hours(actual, forecast) == 2
    assert mae(actual, forecast) == pytest.approx(20.0)


def test_mape_skips_zero_actuals_like_solar_at_night():
    actual = pd.Series([0.0, 100.0, 0.0], index=IDX)
    forecast = pd.Series([5.0, 110.0, 0.0], index=IDX)
    assert mape(actual, forecast) == pytest.approx(10.0)


def test_nmae_is_percent_of_capacity():
    actual = pd.Series([1000.0, 2000.0, 3000.0], index=IDX)
    forecast = pd.Series([1300.0, 1700.0, 3300.0], index=IDX)
    assert nmae(actual, forecast, capacity_mw=30000) == pytest.approx(1.0)
    assert nmae(actual, forecast, capacity_mw=None) is None


def mix(rows):
    return pd.DataFrame(rows, columns=["interval_start", "fuel", "mw"])


def test_intensity_weights_by_output_and_ignores_charging():
    t = IDX[0]
    df = mix(
        [
            (t, "coal_and_lignite", 10000.0),
            (t, "natural_gas", 20000.0),
            (t, "wind", 20000.0),
            (t, "power_storage", -3000.0),  # charging: ignored
        ]
    )
    # (10000*1000 + 20000*430) / 50000 = 372
    assert intensity(df).iloc[0] == pytest.approx(372.0)


def test_hourly_intensity_averages_5_minute_values_in_local_time():
    t0 = pd.Timestamp("2026-07-01 17:00", tz="UTC")  # 12:00 CDT
    df = mix(
        [
            (t0, "natural_gas", 100.0),
            (t0, "solar", 100.0),  # 215
            (t0 + pd.Timedelta(minutes=5), "natural_gas", 100.0),  # 430
        ]
    )
    out = hourly_intensity(df)
    assert out["hour"].iloc[0].hour == 12
    assert out["kg_per_mwh"].iloc[0] == pytest.approx((215 + 430) / 2)
