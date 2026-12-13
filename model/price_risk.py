"""Tomorrow's hourly price-risk outlook: transparent rules, not a price forecast.

For each hour we look at two things ERCOT publishes before the day:
- the supply cushion: ERCOT's available-capacity forecast minus its load forecast;
- net load: forecast demand minus forecast wind and solar.

Net load is matched against the past year: how often did real-time prices at the
hub average top SPIKE_PRICE in hours with similar net load? The level is the worse
of what the cushion and that history say.
"""

from __future__ import annotations

from dataclasses import dataclass

import pandas as pd

SPIKE_PRICE = 100.0  # $/MWh at the hub average
BIN_MW = 5000.0  # net-load bins for the history table
MIN_HOURS = 20  # pool sparse bins until each answer rests on at least this many hours

# Levels, best to worst. Thresholds are deliberately round and documented on the page.
ELEVATED_SHARE, HIGH_SHARE = 0.05, 0.20  # share of similar hours above SPIKE_PRICE
ELEVATED_CUSHION_MW, HIGH_CUSHION_MW = 10_000.0, 5_000.0
LEVELS = ("normal", "elevated", "high")


def spike_table(net_mw: pd.Series, rt_price: pd.Series) -> pd.DataFrame:
    """Per net-load bin: hours, share of hours above SPIKE_PRICE, median price.

    Inputs are hourly series on the same UTC index; hours missing either are dropped."""
    df = pd.concat({"net": net_mw, "rt": rt_price}, axis=1).dropna()
    df["bin"] = (df["net"] // BIN_MW) * BIN_MW
    g = df.groupby("bin")["rt"]
    return pd.DataFrame(
        {
            "n": g.size(),
            "spikes": g.apply(lambda x: int((x > SPIKE_PRICE).sum())),
            "median": g.median(),
        }
    ).sort_index()


@dataclass(frozen=True)
class Similar:
    share: float | None  # share of similar hours above SPIKE_PRICE
    median: float | None  # their median real-time price
    n: int  # how many past hours that rests on
    low_mw: float | None  # net-load range those hours cover
    high_mw: float | None


def similar_hours(table: pd.DataFrame, net_mw: float | None) -> Similar:
    """History for hours like this one: its net-load bin, pooled with neighbours when sparse.

    Pooling widens toward higher bins first (the sparse ones are the tight, high-net-load
    hours), then lower ones, so an answer always rests on MIN_HOURS where history allows."""
    if net_mw is None or pd.isna(net_mw) or table.empty:
        return Similar(None, None, 0, None, None)
    bins = list(table.index)
    b = (net_mw // BIN_MW) * BIN_MW
    b = min(max(b, bins[0]), bins[-1])
    lo = hi = bins.index(b) if b in bins else min(range(len(bins)), key=lambda i: abs(bins[i] - b))
    while table["n"].iloc[lo : hi + 1].sum() < MIN_HOURS and (hi < len(bins) - 1 or lo > 0):
        if hi < len(bins) - 1:
            hi += 1
        else:
            lo -= 1
    part = table.iloc[lo : hi + 1]
    n = int(part["n"].sum())
    median = float((part["median"] * part["n"]).sum() / n) if n else None  # weighted bin medians
    return Similar(
        share=float(part["spikes"].sum() / n) if n else None,
        median=median,
        n=n,
        low_mw=float(bins[lo]),
        high_mw=float(bins[hi] + BIN_MW),
    )


def level(cushion_mw: float | None, share: float | None) -> tuple[str, list[str]]:
    """The worse of what the cushion and the spike history say, with the reasons."""
    reasons: list[str] = []
    worst = 0
    if cushion_mw is not None and not pd.isna(cushion_mw):
        if cushion_mw < HIGH_CUSHION_MW:
            worst = 2
            reasons.append("supply cushion under 5 GW")
        elif cushion_mw < ELEVATED_CUSHION_MW:
            worst = max(worst, 1)
            reasons.append("supply cushion under 10 GW")
    if share is not None and not pd.isna(share):
        pct = round(share * 100)
        if share >= HIGH_SHARE:
            worst = 2
            reasons.append(f"prices topped ${SPIKE_PRICE:.0f} in {pct}% of similar hours")
        elif share >= ELEVATED_SHARE:
            worst = max(worst, 1)
            reasons.append(f"prices topped ${SPIKE_PRICE:.0f} in {pct}% of similar hours")
    return LEVELS[worst], reasons
