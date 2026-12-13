"""Diagnostics on saved backtests (data/backtest_<target>[_<tag>].csv).

Extra numbers for understanding errors; the official metrics stay in model.metrics
(CLAUDE.md: don't change metrics without asking). For each forecaster:
- bias:  mean(forecast - actual); negative = forecasting too low
- RMSE:  punishes large misses more than MAE
- daylight MAE (solar): only hours where actual or ERCOT exceed 10 MW, so the zero
  night hours don't flatter the score
- best/worst rolling 30-day MAE
And a paired, day-block bootstrap of the MAE difference between two forecasters, so
a gain can be told apart from luck (days are resampled whole, keeping hours together).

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


def bootstrap_diff(
    a: pd.DataFrame, a_col: str, b: pd.DataFrame, b_col: str, n: int = 2000, seed: int = 0
) -> tuple[float, float, float]:
    """MAE(a) - MAE(b) on shared hours, with a 95% day-block bootstrap interval.
    Negative = a has the lower error."""
    j = pd.concat(
        [a["actual"], a["day"], a[a_col].rename("fa"), b[b_col].rename("fb")], axis=1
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
    other, col, name = (
        (load(a.target, a.vs), "gridcast", f"run '{a.vs}'")
        if a.vs is not None
        else (res, "ercot", "ERCOT")
    )
    d, lo, hi = bootstrap_diff(res, "gridcast", other, col)
    verdict = "better" if hi < 0 else "worse" if lo > 0 else "not clearly different"
    print(
        f"\ngridcast '{a.tag}' minus {name}: {d:+.1f} MW MAE "
        f"(95% interval {lo:+.1f} to {hi:+.1f}) -> {verdict}"
    )


if __name__ == "__main__":
    main()
