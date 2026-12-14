from datetime import UTC, date, datetime, timedelta

import pandas as pd
import pytest

from model.grade import complete, score
from model.issue import Refused, check_can_issue, snapshot_rows, tomorrow
from pipeline.config import issue_time, operating_day_hours

DAY = date(2026, 7, 15)


def test_tomorrow_is_the_next_central_day():
    assert tomorrow(datetime(2026, 7, 15, 4, 30, tzinfo=UTC)) == date(
        2026, 7, 15
    )  # 11:30 PM CDT on the 14th
    assert tomorrow(datetime(2026, 7, 15, 14, 0, tzinfo=UTC)) == date(2026, 7, 16)


def test_issue_refused_if_already_issued_or_past_issue_time():
    before = issue_time(DAY) - timedelta(minutes=5)
    check_can_issue(DAY, before, already=False)
    with pytest.raises(Refused):
        check_can_issue(DAY, before, already=True)
    with pytest.raises(Refused):
        check_can_issue(DAY, issue_time(DAY), already=False)


def test_snapshot_takes_only_postings_published_before_issue_time():
    hours = operating_day_hours(DAY)
    cutoff = pd.Timestamp(issue_time(DAY))
    latest = pd.DataFrame(
        {
            "target": ["wind"] * 24 + ["solar"] * 24,
            "interval_start": list(hours) * 2,
            "forecast_mw": 1000.0,
            "published_at": [cutoff - pd.Timedelta(minutes=5)] * 24
            + [cutoff + pd.Timedelta(minutes=1)] * 24,
        }
    )
    rows = snapshot_rows(latest, DAY, datetime(2026, 7, 14, 15, 2, tzinfo=UTC))
    assert len(rows) == 24 and {r["target"] for r in rows} == {"wind"}
    assert all(r["source"] == "live" for r in rows)


def test_score_uses_common_hours_and_coverage():
    idx = pd.date_range("2026-07-15 05:00", periods=4, freq="h", tz="UTC")
    actual = pd.Series([100.0, 200.0, 300.0, 400.0], index=idx)
    ours = pd.Series([110.0, 190.0, 330.0, None], index=idx)
    ercot = pd.Series([100.0, 220.0, 300.0, 400.0], index=idx)
    lo, hi = ours - 15, ours + 15
    s = score(actual, {"gridcast": ours, "ercot_da": ercot}, "load", None, (lo, hi))
    assert s["gridcast"]["n_hours"] == 3 and s["ercot_da"]["n_hours"] == 3
    assert s["gridcast"]["mae_mw"] == pytest.approx(50 / 3)
    assert s["ercot_da"]["mae_mw"] == pytest.approx(20 / 3)
    assert s["gridcast"]["coverage"] == pytest.approx(2 / 3)
    w = score(actual, {"gridcast": ours}, "wind", 1000.0)
    assert w["gridcast"]["mape"] is None and w["gridcast"]["nmae"] == pytest.approx(50 / 3 / 10)


def test_day_is_complete_only_with_every_hour():
    hours = operating_day_hours(date(2026, 11, 1))  # fall back: 25 hours
    assert len(hours) == 25
    full = pd.Series(1.0, index=hours)
    assert complete(full, date(2026, 11, 1))
    assert not complete(full.iloc[:-1], date(2026, 11, 1))


def test_capacity_for_nmae_reads_hsl_not_potential():
    from app.queries import renewable_value_sql

    assert renewable_value_sql("hsl") == "hsl_mw AS mw"
    assert "GREATEST" in renewable_value_sql("potential")
    assert renewable_value_sql("output") == "actual_mw AS mw"


def test_fingerprint_is_stable_and_changes_with_the_numbers():
    from model.issue import fingerprint, weather_runs, with_fingerprints

    t = pd.Timestamp("2026-12-14 06:00", tz="UTC")
    base = {
        "operating_day": date(2026, 12, 14),
        "target": "load",
        "model": "gridcast",
        "model_version": "lgbm-v2",
        "weather_run": "hrrr x",
        "code_sha": "abc",
        "train_end": date(2026, 12, 12),
        "interval_start": t,
        "forecast_mw": 50000.0,
        "p10_mw": 48000.0,
        "p90_mw": 52000.0,
    }
    rows = [base, {**base, "interval_start": t + pd.Timedelta(hours=1)}]
    assert fingerprint(rows) == fingerprint(list(reversed(rows)))
    assert fingerprint(rows) != fingerprint([{**base, "forecast_mw": 50001.0}, rows[1]])
    out = with_fingerprints([dict(r) for r in rows])
    assert len({r["payload_sha256"] for r in out}) == 1 and len(out[0]["payload_sha256"]) == 64

    test = pd.DataFrame(
        {
            "weather_run": [pd.Timestamp("2026-12-13 06:00", tz="UTC")],
            "run_nbm": [pd.Timestamp("2026-12-13 12:00", tz="UTC")],
        }
    )
    assert weather_runs(test) == "hrrr 2026-12-13T06Z; nbm 2026-12-13T12Z"


def test_input_gaps_lists_inputs_empty_for_the_whole_day():
    import numpy as np
    import pandas as pd

    from model.issue import input_gaps
    from model.train import feature_columns

    cols = ["hour", "doy_sin", "doy_cos", "ws_mean", "ws3_mean", "e_ws_cap", "y_lag48", "y_lag168"]
    test = pd.DataFrame(1.0, index=range(24), columns=cols)
    assert set(feature_columns("wind", cols)) <= set(cols)
    assert input_gaps(test, "wind") == []
    test["e_ws_cap"] = np.nan
    test.loc[3, "y_lag48"] = np.nan  # one missing hour is not a gap
    assert input_gaps(test, "wind") == ["e_ws_cap"]


def test_complete_allows_a_missing_hour_only_once_partial_grading_is_allowed():
    from datetime import date

    import numpy as np
    import pandas as pd

    from model.grade import complete
    from pipeline.config import operating_day_hours

    day = date(2026, 3, 8)  # spring forward: ERCOT never publishes wind at 07Z
    hours = operating_day_hours(day)
    act = pd.Series(1000.0, index=hours)
    assert complete(act, day)
    act.iloc[1] = np.nan
    assert not complete(act, day)
    assert complete(act, day, allow_partial=True)
    act.iloc[2:8] = np.nan  # too few hours left to grade fairly
    assert not complete(act, day, allow_partial=True)


def test_issue_try_skips_while_another_runs(monkeypatch):
    from model import issue as issue_mod

    calls = []
    monkeypatch.setattr(issue_mod, "_run_job", lambda engine: calls.append(engine))
    assert issue_mod._ISSUE_LOCK.acquire(blocking=False)
    try:
        issue_mod.run_job("e1")  # an earlier try holds the lock: skipped
    finally:
        issue_mod._ISSUE_LOCK.release()
    issue_mod.run_job("e2")
    assert calls == ["e2"]


def test_stale_snapshot_targets_are_flagged():
    from model.issue import stale_targets

    t = pd.Timestamp("2026-12-14 15:55", tz="UTC")
    rows = [
        {"target": "solar", "published_at": t},
        {"target": "wind", "published_at": t - pd.Timedelta(hours=1)},  # missed 9:55
        {"target": "load", "published_at": t - pd.Timedelta(minutes=25)},
    ]
    newest = {"solar": t, "wind": t, "load_forecast": t - pd.Timedelta(minutes=25)}
    assert stale_targets(rows, newest) == ["wind"]
    assert stale_targets(rows, {}) == []


def test_a_try_past_the_deadline_is_recorded_as_a_problem(monkeypatch):
    from model import issue as issue_mod

    seen = {}

    class Ctx:
        def __enter__(self):
            seen["problems"] = []
            return seen["problems"]

        def __exit__(self, *a):
            return False

    def late(engine):
        raise issue_mod.TooLate("2026-12-15: finished after issue time, nothing stored")

    monkeypatch.setattr(issue_mod, "job_run", lambda engine, name: Ctx())
    monkeypatch.setattr(issue_mod, "issue", late)
    issue_mod.run_job(None)
    assert seen["problems"] and "TooLate" in seen["problems"][0]


def _members_past(day0: date, days: int) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Past member rows (curves right, plain 1 GW high, hybrid 2 GW low) and a matching
    feature frame with the actual load."""
    import numpy as np

    past, frames = [], []
    for k in range(days):
        d = day0 + timedelta(days=k)
        idx = operating_day_hours(d)
        y = np.full(len(idx), 50_000.0)
        hour = idx.tz_convert("America/Chicago").hour
        frames.append(pd.DataFrame({"day": d, "hour": hour, "y": y}, index=idx))
        for m, off in (("m_curves", 0.0), ("m_plain", 1_000.0), ("m_hybrid", -2_000.0)):
            past += [
                {"operating_day": d, "interval_start": t, "model": m, "forecast_mw": v + off}
                for t, v in zip(idx, y, strict=True)
            ]
    return pd.DataFrame(past), pd.concat(frames)


def test_member_history_and_live_weights_favour_the_accurate_member():
    from model import aggregate
    from model.issue import member_history

    past, df = _members_past(date(2026, 11, 1), 40)
    hist = member_history(df, past)
    assert set(aggregate.MEMBERS) <= set(hist.columns) and hist["actual"].notna().all()
    w = aggregate.live_weights(hist, date(2026, 12, 12))
    for h in range(24):
        assert abs(sum(w[h].values()) - 1.0) < 1e-9
        assert w[h]["m_curves"] > w[h]["m_plain"] > w[h]["m_hybrid"]


def test_live_weights_use_only_days_through_d_minus_2():
    from model import aggregate
    from model.issue import member_history

    past, df = _members_past(date(2026, 11, 1), 40)
    day = date(2026, 12, 5)
    poisoned = df.copy()
    poisoned.loc[poisoned["day"] >= day - timedelta(days=1), "y"] = 1e9
    a = aggregate.live_weights(member_history(df, past), day)
    b = aggregate.live_weights(member_history(poisoned, past), day)
    assert a == b


def test_live_weights_are_equal_without_history_and_combine_matches():
    import numpy as np

    from model import aggregate

    assert aggregate.live_weights(pd.DataFrame(), date(2026, 12, 15)) == {}
    m = {
        "m_curves": np.array([3.0, 3.0]),
        "m_hybrid": np.array([0.0, 0.0]),
        "m_plain": np.array([6.0, 6.0]),
    }
    assert np.allclose(aggregate.combine(m, np.array([0, 1]), {}), [3.0, 3.0])
    w = {0: {"m_curves": 1.0, "m_hybrid": 0.0, "m_plain": 0.0}}
    assert np.allclose(aggregate.combine(m, np.array([0, 1]), w), [3.0, 3.0])
    w = {0: {"m_curves": 0.0, "m_hybrid": 0.5, "m_plain": 0.5}}
    assert np.allclose(aggregate.combine(m, np.array([0, 1]), w), [3.0, 3.0])
    w = {1: {"m_curves": 0.0, "m_hybrid": 0.0, "m_plain": 1.0}}
    assert np.allclose(aggregate.combine(m, np.array([0, 1]), w), [3.0, 6.0])


def test_pick_raw_prefers_uncorrected_v8_rows():
    from model.issue import pick_raw

    t = pd.Timestamp("2026-12-20T06:00Z")
    f = pd.DataFrame(
        [
            # an older model's forecast never counts
            {
                "operating_day": date(2026, 12, 15),
                "interval_start": t,
                "model": "gridcast",
                "forecast_mw": 1.0,
                "model_version": "lgbm-v7",
            },
            # v8 before the correction: gridcast is the uncorrected forecast
            {
                "operating_day": date(2026, 12, 16),
                "interval_start": t + pd.Timedelta(days=1),
                "model": "gridcast",
                "forecast_mw": 2.0,
                "model_version": "lgbm-v8",
            },
            # once corrected, the raw row wins over the corrected one
            {
                "operating_day": date(2026, 12, 29),
                "interval_start": t + pd.Timedelta(days=2),
                "model": "gridcast",
                "forecast_mw": 9.0,
                "model_version": "lgbm-v8+fb",
            },
            {
                "operating_day": date(2026, 12, 29),
                "interval_start": t + pd.Timedelta(days=2),
                "model": "gridcast_raw",
                "forecast_mw": 3.0,
                "model_version": "lgbm-v8",
            },
        ]
    )
    out = pick_raw(f).sort_values("operating_day")
    assert list(out["forecast_mw"]) == [2.0, 3.0]


def test_live_errors_and_the_correction_waits_for_14_days():
    import numpy as np

    from model import feedback

    rows, actual = [], {}
    day0 = date(2026, 12, 14)
    for k in range(20):
        d = day0 + timedelta(days=k)
        for t in operating_day_hours(d):
            rows.append({"operating_day": d, "interval_start": t, "forecast_mw": 49_000.0})
            actual[t] = 50_000.0
    raw, y = pd.DataFrame(rows), pd.Series(actual)
    errs = feedback.live_errors(raw, y)
    assert np.allclose(errs["err"], -1_000.0)
    assert feedback.inputs(errs, day0 + timedelta(days=14), None) is None  # 13 days
    inp = feedback.inputs(errs, day0 + timedelta(days=16), None)  # 14 days through D-2
    assert inp is not None
    adj = feedback.adjustment(np.array([0, 17]), inp, feedback.COEF)
    assert np.allclose(adj, feedback.COEF[0] * 1_000.0)  # raises a forecast that ran low


def test_a_side_model_gap_never_shrinks_the_main_score():
    from model.grade import score

    idx = pd.date_range("2026-07-01T05:00Z", periods=4, freq="h")
    actual = pd.Series([100.0, 100.0, 100.0, 100.0], index=idx)
    fc = {
        "gridcast": pd.Series([110.0, 110.0, 110.0, 130.0], index=idx),
        "ercot_da": pd.Series([90.0, 90.0, 90.0, 90.0], index=idx),
        "baseline": pd.Series([100.0, 100.0, 100.0, float("nan")], index=idx),  # one gap
    }
    out = score(actual, fc, "load", None)
    assert out["gridcast"]["n_hours"] == 4 and out["ercot_da"]["n_hours"] == 4
    assert out["gridcast"]["mae_mw"] == 15.0  # the 4th hour still counts against us
    assert out["baseline"]["n_hours"] == 3


def test_pick_raw_rejects_any_adjusted_version():
    from model.issue import pick_raw

    t = pd.Timestamp("2026-12-20T06:00Z")
    f = pd.DataFrame(
        [
            {
                "operating_day": date(2026, 12, 20),
                "interval_start": t,
                "model": "gridcast",
                "forecast_mw": 1.0,
                "model_version": "lgbm-v9+kal",
            },
            {
                "operating_day": date(2026, 12, 21),
                "interval_start": t + pd.Timedelta(days=1),
                "model": "gridcast",
                "forecast_mw": 2.0,
                "model_version": "lgbm-v9",
            },
        ]
    )
    assert list(pick_raw(f)["forecast_mw"]) == [2.0]
