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
    # lags all missing here: the curves must still fit (inputs sit at their mean)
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
    assert train.LOAD_HYBRID and int(train.VERSION.removeprefix("lgbm-v")) >= 5


def test_bias_correction_applies_to_the_load_blend():
    df = _frame(120)
    for c in ("cdh_lag168", "hdh_lag168", "y_lag48", "y_lag168"):
        df[c] = 0.0
    saved = set(train.BIAS_CORRECT)
    try:
        train.BIAS_CORRECT.add("load")
        m = train.fit(df, "load")
        assert hasattr(m[0], "shift") and len(m) == 3  # blend, cols, (a, b)
        a, b = m[2]
        plain = train.predict(m[:2], df.head(24), "load")
        fixed = train.predict(m, df.head(24), "load")
        assert np.allclose(fixed, plain + a + b * plain)
    finally:
        train.BIAS_CORRECT.clear()
        train.BIAS_CORRECT.update(saved)


def test_load_experiment_switches():
    from model import load_hybrid

    df = _frame(120)
    for c in ("cdh_lag168", "hdh_lag168", "y_lag48", "y_lag168"):
        df[c] = 0.0
    base = load_hybrid.design(df, (0.0, 40.0)).shape[1]
    saved = (load_hybrid.TREND_BY_HOUR, set(train.BIAS_CORRECT), train.BIAS_BY_HOUR)
    try:
        load_hybrid.TREND_BY_HOUR = True
        assert load_hybrid.design(df, (0.0, 40.0)).shape[1] == base + 6
        train.BIAS_CORRECT.add("load")
        train.BIAS_BY_HOUR = True
        m = train.fit(df, "load")
        kind, per_block = m[2]
        assert kind == "hour" and per_block.shape == (6,)
        head = df.head(24)
        plain = train.predict(m[:2], head, "load")
        fixed = train.predict(m, head, "load")
        assert np.allclose(fixed - plain, per_block[head["hour"].to_numpy(int) // 4])
    finally:
        load_hybrid.TREND_BY_HOUR = saved[0]
        train.BIAS_CORRECT.clear()
        train.BIAS_CORRECT.update(saved[1])
        train.BIAS_BY_HOUR = saved[2]


def test_per_hour_curves_replace_the_plain_half_and_extrapolate():
    from model import load_hybrid

    df = _frame(200)
    for c in ("cdh_lag168", "hdh_lag168", "y_lag48", "y_lag168"):
        df[c] = 0.0
    saved = load_hybrid.CURVES
    try:
        load_hybrid.CURVES = True
        load_hybrid.CURVES_THIRD = False
        m = train.fit(df, "load")
        blend = m[0]
        assert blend.curves is not None and len(blend.curves.by_hour) == 24
        head = df.head(48).copy()
        plain, hybrid = blend.parts(head)
        assert np.allclose(blend.predict(head), 0.5 * (plain + hybrid))
        # the range still moves with the blend relative to the plain LightGBM model
        assert np.allclose(
            blend.shift(head), blend.predict(head) - blend.plain.predict(head[blend.cols])
        )
        # curves keep rising past the hottest training temperature (trees can't)
        t_lo, t_hi = blend.t_range
        hot = head.copy()
        hot["t_w"] = hot["t_w"] + 1.0
        assert np.isfinite(blend.curves.predict(hot)).all()
        load_hybrid.CURVES_THIRD = True
        three = (blend.plain.predict(head[blend.cols]) + plain + hybrid) / 3.0
        assert np.allclose(blend.predict(head), three)
        # members(): each model's own forecast; their mean is the live forecast
        m = blend.members(head)
        assert set(m) == {"plain", "curves", "hybrid"}
        assert np.allclose(np.mean(list(m.values()), axis=0), blend.predict(head))
    finally:
        load_hybrid.CURVES = saved
        load_hybrid.CURVES_THIRD = True


def test_v9_load_is_a_reweighted_three_way_blend():
    from model import load_hybrid

    assert int(train.VERSION.removeprefix("lgbm-v")) >= 11 and train.AGGREGATE
    assert load_hybrid.CURVES and load_hybrid.CURVES_THIRD


def test_enthalpy_terms_switch_adds_three_columns():
    import numpy as np
    import pandas as pd

    from model import load_hybrid

    t = np.array([20.0, 30.0, 36.0, 25.0])
    td = np.array([10.0, 20.0, 24.0, 15.0])
    day = np.array([1, 1, 2, 2])
    e = load_hybrid.enthalpy_terms(t, td, day)
    assert e.shape == (4, 3)
    assert e[0, 0] == 0.0 and e[2, 0] > e[1, 0] > 0  # comfortable -> 0; hotter + muggier -> more
    assert e[0, 2] == e[1, 2]  # same day, same daily mean
    assert isinstance(pd.Series(e[:, 1]), pd.Series)


def test_feels_terms_are_heat_index_hinges():
    import numpy as np
    import pandas as pd

    from model import load_hybrid

    f = load_hybrid.feels_terms(pd.DataFrame({"hi_w": [20.0, 31.0, 40.0]}))
    assert f.shape == (3, 3)
    assert np.allclose(f[0], 0) and np.allclose(f[1], [7.0, 1.0, 0.0]) and f[2, 2] == 4.0
    assert np.isnan(load_hybrid.feels_terms(pd.DataFrame({"x": [1.0]}))).all()


def test_cloud_terms_sunny_heat_and_stored_heat():
    import numpy as np
    import pandas as pd

    from model import load_hybrid

    df = pd.DataFrame(
        {
            "hour": [14, 15, 20, 14, 15, 20],
            "day": [1, 1, 1, 2, 2, 2],
            "cc_load": [0, 0, 0, 100, 100, 0],
        }
    )
    t = np.array([35.0, 35.0, 30.0, 35.0, 35.0, 30.0])
    c = load_hybrid.cloud_terms(df, t)
    assert c.shape == (6, 3)
    assert np.isclose(c[0, 1], 35 - 18.3) and c[3, 1] == 0.0  # clear vs overcast afternoon
    assert np.isclose(c[2, 2], 35 - 18.3) and c[5, 2] == 0.0  # evening carries the afternoon


def test_recency_terms_lag_within_the_day():
    import numpy as np
    import pandas as pd

    from model import load_hybrid

    df = pd.DataFrame({"day": ["a"] * 4 + ["b"] * 4, "rec_tprev24": 25.0, "rec_tmaxprev24": 30.0})
    t = np.array([20.0, 22.0, 24.0, 26.0, 30.0, 31.0, 32.0, 33.0])
    x = load_hybrid.recency_terms(df, t)
    assert x.shape == (8, 12)
    # lag-1 cooling part: hour 2 of day a sees hour 1 (20 C -> 1.7); day b's first hour
    # reuses its own temperature, never day a's last hour
    assert np.isclose(x[1, 0], 20.0 - 18.3) and np.isclose(x[4, 0], 30.0 - 18.3)
    assert np.isclose(x[0, 10], 30.0 - 18.3)  # previous-24h max, cooling part


def test_nbm_weight_mixes_temperature_and_falls_back_to_hrrr():
    import numpy as np
    import pandas as pd

    from model import load_hybrid

    df = pd.DataFrame(
        {
            "t_w": [30.0, 30.0],
            "nbm_t_w": [34.0, np.nan],
            "td_w": [20.0, 20.0],
            "nbm_td_w": [22.0, np.nan],
        }
    )
    saved = load_hybrid.NBM_WEIGHT, load_hybrid.NBM_SOURCE
    try:
        load_hybrid.NBM_SOURCE = "station"  # v8's NBM bulletins (v9 uses GFS MOS, "alt")
        assert np.allclose(load_hybrid.blended_temp(df), [32.0, 30.0])
        assert np.allclose(load_hybrid.blended_dew(df), [20.0, 20.0])  # v7: HRRR dewpoint
        load_hybrid.NBM_WEIGHT = 1.0
        assert np.allclose(load_hybrid.blended_temp(df), [34.0, 30.0])
        assert np.allclose(load_hybrid.blended_dew(df), [22.0, 20.0])
        load_hybrid.NBM_SOURCE = "grid"  # hourly grid columns instead of the bulletins
        g = df.assign(lin_g_t_w=[36.0, 36.0], lin_g_td_w=[24.0, 24.0])
        assert np.allclose(load_hybrid.blended_temp(g), [36.0, 36.0])
        assert np.allclose(load_hybrid.blended_dew(g), [24.0, 24.0])
    finally:
        load_hybrid.NBM_WEIGHT, load_hybrid.NBM_SOURCE = saved


def test_v9_linear_models_mix_hrrr_and_mos_50_50():
    import numpy as np
    import pandas as pd

    from model import features, load_hybrid

    assert features.ALT_LINEAR == "mos" and load_hybrid.NBM_SOURCE == "alt"
    assert load_hybrid.NBM_WEIGHT == 0.5
    df = pd.DataFrame({"t_w": [30.0, 30.0], "lin_alt_t_w": [34.0, np.nan], "td_w": [20.0, 20.0]})
    assert np.allclose(load_hybrid.blended_temp(df), [32.0, 30.0])  # no MOS: HRRR alone


def test_third_nbm_takes_its_share_from_hrrr(monkeypatch):
    import numpy as np
    import pandas as pd

    from model import load_hybrid

    df = pd.DataFrame({"t_w": [30.0, 30.0], "lin_alt_t_w": [33.0, 33.0], "nbm_t_w": [36.0, np.nan]})
    monkeypatch.setattr(load_hybrid, "NBM_SOURCE", "alt")
    monkeypatch.setattr(load_hybrid, "NBM_WEIGHT", 1 / 3)
    monkeypatch.setattr(load_hybrid, "THIRD_NBM", 1 / 3)
    t = load_hybrid.blended_temp(df)
    assert np.isclose(t[0], 33.0)  # (30 + 33 + 36) / 3
    assert np.isclose(t[1], 31.0)  # NBM missing: its share falls back to HRRR
    monkeypatch.setattr(load_hybrid, "THIRD_NBM", 0.0)
    assert np.isclose(load_hybrid.blended_temp(df)[0], 31.0)  # v9-style two-way at 1/3


def test_plain_level_scales_the_plain_member():
    import numpy as np
    import pandas as pd

    from model import load_hybrid

    class Const:
        def __init__(self, v):
            self.v = v

        def predict(self, x):
            return np.full(len(x), self.v)

    df = pd.DataFrame({"a": [1.0, 2.0], "lvl365": [50_000.0, 52_000.0]})
    b = load_hybrid.LoadBlend(Const(1.1), None, None, ["a"], (0.0, 1.0), None)
    assert np.allclose(b._plain(df), 1.1)
    b.plain_level = True
    assert np.allclose(b._plain(df), [55_000.0, 57_200.0])


def test_robust_ridge_resists_a_block_of_outliers(monkeypatch):
    import numpy as np

    from model import load_hybrid

    rng = np.random.default_rng(1)
    t = rng.uniform(-5, 25, 2000)
    y = 50_000 - 800 * t + rng.normal(0, 300, 2000)
    cold = t < 0
    y_bad = y.copy()
    y_bad[cold & (rng.uniform(size=2000) < 0.5)] -= 8_000  # demand far below what cold implies
    x = np.column_stack([np.ones(2000), t])
    monkeypatch.setattr(load_hybrid, "ROBUST_ITERS", 0)
    plain = load_hybrid.fit_ridge(x, y_bad).predict(np.array([[1.0, -3.0]]))[0]
    monkeypatch.setattr(load_hybrid, "ROBUST_ITERS", 3)
    robust = load_hybrid.fit_ridge(x, y_bad).predict(np.array([[1.0, -3.0]]))[0]
    truth = 50_000 + 2_400
    assert abs(robust - truth) < abs(plain - truth) / 2
    monkeypatch.setattr(load_hybrid, "ROBUST_ITERS", 0)
    clean = load_hybrid.fit_ridge(x, y).coef  # off: same as before
    monkeypatch.setattr(load_hybrid, "ROBUST_ITERS", 3)
    assert np.allclose(load_hybrid.fit_ridge(x, y).coef, clean, rtol=0.02)


def test_v12_linear_members_fit_robustly():
    from model import load_hybrid, train

    assert train.VERSION == "lgbm-v12"
    assert load_hybrid.ROBUST_ITERS == 3 and load_hybrid.HUBER_K == 1.0


def test_linear_recency_weights_follow_a_recent_shift(monkeypatch):
    import numpy as np
    import pandas as pd

    from model import load_hybrid

    days = pd.date_range("2026-01-01", periods=300).date
    rows = pd.DataFrame({"day": days})
    monkeypatch.setattr(load_hybrid, "LINEAR_HALF_LIFE", None)
    assert load_hybrid.recency(rows) is None
    monkeypatch.setattr(load_hybrid, "LINEAR_HALF_LIFE", 30.0)
    w = load_hybrid.recency(rows)
    assert np.isclose(w.mean(), 1.0) and np.isclose(w[-1] / w[-31], 2.0)
    monkeypatch.setattr(load_hybrid, "ROBUST_ITERS", 0)
    y = np.where(np.arange(300) >= 270, 60_000.0, 50_000.0)  # level shift in the last month
    x = np.ones((300, 1))
    equal = load_hybrid.fit_ridge(x, y).predict(np.ones((1, 1)))[0]
    recent = load_hybrid.fit_ridge(x, y, w0=w).predict(np.ones((1, 1)))[0]
    assert equal < 51_500 < recent
