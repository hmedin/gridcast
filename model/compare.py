"""Diagnostics on saved backtests (data/backtest_<target>[_<tag>].csv).

Extra numbers for understanding errors; the official metrics stay in model.metrics
(CLAUDE.md: don't change metrics without asking). For each forecaster:
- bias:  mean(forecast - actual); negative = forecasting too low
- RMSE:  punishes large misses more than MAE
- daylight MAE (solar): only hours where actual or ERCOT exceed 10 MW, so the zero
  night hours don't flatter the score
- best/worst rolling 30-day MAE
- 80% range: coverage, width and the interval score (width plus a penalty for misses)
- by conditions: season, level of the actual, and the worst 5% of days
And a paired bootstrap of the MAE difference between two forecasters, resampling
7-day blocks of consecutive days so heat waves and windy spells aren't counted as
independent days. Both scores for solar/wind (delivered output and potential).

    uv run python -m model.compare --target wind --tag ecmwf-open        # vs ERCOT
    uv run python -m model.compare --target wind --tag ecmwf-open --vs ""  # vs the current model
"""

from __future__ import annotations

import argparse
from pathlib import Path

import numpy as np
import pandas as pd

DATA = Path("data")
WHO = ("gridcast", "ercot", "baseline")


def load(target: str, tag: str) -> pd.DataFrame:
    return pd.read_csv(DATA / f"backtest_{target}{'_' + tag if tag else ''}.csv", index_col=0)


def daylight(res: pd.DataFrame) -> pd.Series:
    return (res["actual"] > 10) | (res["ercot"] > 10)


def rolling30(res: pd.DataFrame, who: str) -> pd.Series:
    daily = (res[who] - res["actual"]).abs().groupby(res["day"]).mean()
    daily.index = pd.to_datetime(daily.index)
    daily = daily.reindex(pd.date_range(daily.index.min(), daily.index.max(), freq="D"))
    return daily.rolling(30, min_periods=20).mean().dropna()


def diagnostics(res: pd.DataFrame, target: str) -> pd.DataFrame:
    res = res.dropna(subset=["actual", *WHO])
    rows = []
    for w in WHO:
        e = res[w] - res["actual"]
        r = {
            "forecaster": w,
            "MAE": e.abs().mean(),
            "bias": e.mean(),
            "RMSE": float(np.sqrt((e**2).mean())),
        }
        if target == "solar":
            r["daylight_MAE"] = e[daylight(res)].abs().mean()
        roll = rolling30(res, w)
        r["best_30d"], r["worst_30d"] = roll.min(), roll.max()
        rows.append(r)
    return pd.DataFrame(rows).set_index("forecaster")


def interval_score(actual: pd.Series, lo: pd.Series, hi: pd.Series, alpha: float = 0.2) -> float:
    """Mean interval score of a (1 - alpha) range: its width, plus 2/alpha times how
    far the actual fell outside it. Lower is better; rewards ranges that are narrow
    AND still catch the actual (Gneiting & Raftery 2007)."""
    below = (lo - actual).clip(lower=0)
    above = (actual - hi).clip(lower=0)
    return float(((hi - lo) + (2 / alpha) * (below + above)).mean())


def by_conditions(res: pd.DataFrame) -> pd.DataFrame:
    """MAE per forecaster by season, by level of the actual (quintiles), and on the
    worst 5% of days (by our daily error)."""
    res = res.dropna(subset=["actual", *WHO]).copy()
    month = pd.to_datetime(res["day"]).dt.month
    res["season"] = month.map(
        {
            12: "winter",
            1: "winter",
            2: "winter",
            3: "spring",
            4: "spring",
            5: "spring",
            6: "summer",
            7: "summer",
            8: "summer",
            9: "fall",
            10: "fall",
            11: "fall",
        }
    )
    res["level"] = pd.qcut(
        res["actual"].rank(method="first"), 5, labels=["lowest", "low", "mid", "high", "highest"]
    )
    daily = (res["gridcast"] - res["actual"]).abs().groupby(res["day"]).mean()
    worst = set(daily[daily >= daily.quantile(0.95)].index)
    parts = []
    for col in ("season", "level"):
        g = res.groupby(col, observed=True)
        parts.append(
            pd.DataFrame(
                {
                    w: g.apply(
                        lambda x, w=w: (x[w] - x["actual"]).abs().mean(), include_groups=False
                    )
                    for w in WHO
                }
            ).set_axis([f"{col}: {i}" for i in g.groups], axis=0)
        )
    wd = res[res["day"].isin(worst)]
    parts.append(
        pd.DataFrame(
            {w: [(wd[w] - wd["actual"]).abs().mean()] for w in WHO},
            index=[f"worst 5% of days ({len(worst)})"],
        )
    )
    return pd.concat(parts)


def blocks(days: pd.Index, size: int = 7) -> np.ndarray:
    """Block number of each day: consecutive calendar days in groups of ``size``."""
    d = pd.to_datetime(pd.Series(days))
    return ((d - d.min()).dt.days // size).to_numpy()


def bootstrap_diff(
    a: pd.DataFrame,
    a_col: str,
    b: pd.DataFrame,
    b_col: str,
    n: int = 2000,
    seed: int = 0,
    truth: str = "actual",
    block_days: int = 7,
) -> tuple[float, float, float]:
    """MAE(a) - MAE(b) on shared hours against ``truth`` ("actual" or "potential"),
    with a 95% interval from resampling blocks of ``block_days`` consecutive days.
    Negative = a has the lower error."""
    j = pd.concat(
        [a[truth].rename("actual"), a["day"], a[a_col].rename("fa"), b[b_col].rename("fb")],
        axis=1,
    ).dropna()
    err = (
        pd.DataFrame(
            {
                "a": (j["fa"] - j["actual"]).abs(),
                "b": (j["fb"] - j["actual"]).abs(),
                "day": j["day"],
            }
        )
        .groupby("day")
        .agg(a=("a", "sum"), b=("b", "sum"), n=("a", "size"))
    )
    diff = (err["a"].sum() - err["b"].sum()) / err["n"].sum()
    err = err.groupby(blocks(err.index, block_days)).sum()
    rng = np.random.default_rng(seed)
    idx = rng.integers(0, len(err), size=(n, len(err)))
    sa, sb, sn = (err[c].to_numpy()[idx].sum(axis=1) for c in ("a", "b", "n"))
    lo, hi = np.percentile((sa - sb) / sn, [2.5, 97.5])
    return float(diff), float(lo), float(hi)


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--target", required=True, choices=["load", "solar", "wind"])
    p.add_argument("--tag", default="", help="backtest tag to examine")
    p.add_argument("--vs", default=None, help="tag of another run to compare against")
    a = p.parse_args()
    res = load(a.target, a.tag)
    print(diagnostics(res, a.target).round(1).to_string())
    if {"p10", "p90"} <= set(res.columns):
        r = res.dropna(subset=["actual", "p10", "p90"])
        inside = ((r["actual"] >= r["p10"]) & (r["actual"] <= r["p90"])).mean()
        print(
            f"\n80% range: coverage {100 * inside:.1f}%, width {(r['p90'] - r['p10']).mean():,.0f}"
            f" MW, interval score {interval_score(r['actual'], r['p10'], r['p90']):,.0f}"
        )
    print("\nMAE by conditions:")
    print(by_conditions(res).round(0).to_string())
    other, col, name = (
        (load(a.target, a.vs), "gridcast", f"run '{a.vs}'")
        if a.vs is not None
        else (res, "ercot", "ERCOT")
    )
    truths = ["actual"] + (["potential"] if "potential" in res and "potential" in other else [])
    for truth in truths:
        d, lo, hi = bootstrap_diff(res, "gridcast", other, col, truth=truth)
        verdict = "better" if hi < 0 else "worse" if lo > 0 else "not clearly different"
        basis = "delivered output" if truth == "actual" else "could have produced"
        print(
            f"\ngridcast '{a.tag}' minus {name}, {basis}: {d:+.1f} MW MAE "
            f"(95% interval {lo:+.1f} to {hi:+.1f}, 7-day blocks) -> {verdict}"
        )


if __name__ == "__main__":
    main()
