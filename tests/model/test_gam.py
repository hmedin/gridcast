from datetime import date, timedelta

import numpy as np
import pandas as pd

from model import gam


def _rows(n_days: int = 200, seed: int = 0) -> pd.DataFrame:
    """Synthetic load: U-shaped in temperature, stronger in the afternoon, lower on
    Sundays, plus noise."""
    rng = np.random.default_rng(seed)
    out = []
    for k in range(n_days):
        d = date(2026, 1, 1) + timedelta(days=k)
        base_t = 10 + 15 * np.sin(2 * np.pi * k / 365) + rng.normal(0, 3)
        for h in range(24):
            t = base_t + 6 * np.sin(2 * np.pi * (h - 9) / 24)
            shape = 1.0 + 0.5 * (12 <= h <= 19)
            y = 45_000 + shape * 120 * (t - 18) ** 2 + 2_000 * np.sin(2 * np.pi * (h - 6) / 24)
            y -= 3_000 * (d.weekday() == 6)
            doy = d.timetuple().tm_yday
            out.append({"day": d, "hour": h, "dow": d.weekday(), "holiday": 0,
                        "doy_sin": np.sin(2 * np.pi * doy / 365.25),
                        "doy_cos": np.cos(2 * np.pi * doy / 365.25),
                        "t_w": t, "td_w": 5.0, "yn": y + rng.normal(0, 400)})  # fmt: skip
    return pd.DataFrame(out)


def test_gam_learns_a_temperature_by_hour_surface(monkeypatch):
    from model import features, load_hybrid

    monkeypatch.setattr(features, "ALT_LINEAR", None)
    monkeypatch.setattr(load_hybrid, "LAG_COLS", [])
    rows = _rows()
    held = rows["day"].map(lambda d: d.toordinal() % 5 == 0)  # every 5th day
    train, test = rows[~held], rows[held]
    m = gam.fit(train)
    err = np.abs(m.predict(test) - test["yn"].to_numpy())
    assert err.mean() < 900  # noise is 400 MW; a flat model misses by thousands
    hot = test.assign(t_w=60.0)  # far past the training range: held at the edge
    assert np.isfinite(m.predict(hot)).all()
    assert np.abs(m.predict(hot) - m.predict(test.assign(t_w=m.t_range[1]))).max() < 1.0


def test_bspline_rows_sum_to_one_and_clip():
    b = gam.bspline(np.array([-50.0, 0.0, 12.3, 30.0, 99.0]), 0.0, 30.0, 10)
    assert b.shape == (5, 10) and np.allclose(b.sum(axis=1), 1.0)
    assert np.allclose(b[0], b[1]) and np.allclose(b[3], b[4])
