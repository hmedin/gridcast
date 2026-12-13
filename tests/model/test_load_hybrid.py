from datetime import date, timedelta

import numpy as np
import pandas as pd

from model import load_hybrid, train


def _frame(days: int, start: date = date(2025, 1, 1), seed: int = 0) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    rows = []
    for k in range(days):
        d = start + timedelta(days=k)
        doy = d.timetuple().tm_yday
        for h in range(24):
            t = (
                20
                + 10 * np.sin(2 * np.pi * (doy - 100) / 365)
                + 5 * np.sin(2 * np.pi * (h - 9) / 24)
            )
            t += rng.normal(0, 2)
            load = (
                40_000 + 30 * k + 900 * max(t - 22, 0) + 400 * max(12 - t, 0) + 300 * (8 <= h <= 20)
            )
            rows.append(
                {
                    "day": d,
                    "hour": h,
                    "dow": d.weekday(),
                    "weekend": int(d.weekday() >= 5),
                    "holiday": 0,
                    "doy_sin": np.sin(2 * np.pi * doy / 365),
                    "doy_cos": np.cos(2 * np.pi * doy / 365),
                    "t_w": t,
                    "td_w": t - 5,
                    "cdh": max(t - 18, 0),
                    "hdh": max(18 - t, 0),
                    "cap": np.nan,
                    "y": load,
                    "yn": load + rng.normal(0, 200),
                }
            )
    return pd.DataFrame(rows)


def test_hinges_extrapolate_linearly_and_temperature_is_clipped():
    b = load_hybrid.hinges(np.array([40.0, 50.0]))
    assert (np.diff(b, axis=0) > 0).all()  # every term keeps rising past the last knot
    df = _frame(2).assign(t_w=-40.0)
    x = load_hybrid.design(df, (-5.0, 35.0))
    assert x[:, 25].min() >= -5.0  # first temperature term, clipped to the training range


def test_blend_carries_growth_past_the_training_window():
    df = _frame(400)
    tr, te = df[df["day"] < date(2026, 1, 1)], df[df["day"] >= date(2026, 1, 20)]
    cols = ["hour", "dow", "weekend", "holiday", "doy_sin", "doy_cos", "t_w", "td_w", "cdh", "hdh"]
    plain = train._fit_model(tr, "load", cols)
    blend = load_hybrid.fit(
        tr, cols, plain, lambda r, c, init: train._fit_model(r, "load", c, init)
    )
    err_plain = np.abs(plain.predict(te[cols]) - te["y"]).mean()
    err_blend = np.abs(blend.predict(te) - te["y"]).mean()
    assert err_blend < err_plain
    assert np.allclose(blend.predict(te), plain.predict(te[cols]) + blend.shift(te))


def test_fit_returns_the_blend_only_when_switched_on():
    df = _frame(120)
    for c in ("cdh_lag168", "hdh_lag168", "y_lag48", "y_lag168"):
        df[c] = 0.0
    saved = train.LOAD_HYBRID
    try:
        train.LOAD_HYBRID = False
        assert not hasattr(train.fit(df, "load")[0], "shift")
        train.LOAD_HYBRID = True
        m = train.fit(df, "load")
        assert hasattr(m[0], "shift")
        assert len(train.predict(m, df.head(24), "load")) == 24
    finally:
        train.LOAD_HYBRID = saved


def test_v5_uses_the_load_blend():
    assert train.LOAD_HYBRID and train.VERSION >= "lgbm-v5"
