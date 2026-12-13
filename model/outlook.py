"""A plain-English outlook for the next operating day.

Built from ERCOT's latest load/solar/wind forecasts and the day-ahead market prices
(published around midday the day before). Each sentence states a number from that
data; nothing is invented. Once gridcast issues live forecasts they can replace
ERCOT's numbers here.
"""

from __future__ import annotations

import pandas as pd

CT_TZ = "America/Chicago"
HUB_NAMES = {
    "HB_HUBAVG": "Texas average",
    "HB_HOUSTON": "Houston",
    "HB_NORTH": "North Texas",
    "HB_SOUTH": "South Texas",
    "HB_WEST": "West Texas",
    "HB_PAN": "the Panhandle",
}


def _h(ts: pd.Timestamp) -> str:
    return ts.tz_convert(CT_TZ).strftime("%I %p").lstrip("0")


def _span(start: pd.Timestamp, n_hours: int) -> str:
    return f"{_h(start)} to {_h(start + pd.Timedelta(hours=n_hours))}"


def _gw(mw: float) -> str:
    return f"{mw / 1000:.1f} GW"


def cleanest_window(share: pd.Series, hours: int = 3) -> tuple[pd.Timestamp, float] | None:
    """Start of the ``hours``-long run with the highest mean wind+solar share."""
    if len(share) < hours:
        return None
    roll = share.rolling(hours).mean()
    end = roll.idxmax()
    start = share.index[share.index.get_loc(end) - hours + 1]
    return start, float(roll[end])


def negative_runs(prices: pd.Series) -> list[tuple[pd.Timestamp, int, float]]:
    """Consecutive hours below $0: (start, length, lowest price)."""
    runs: list[tuple[pd.Timestamp, int, float]] = []
    start, n, low = None, 0, 0.0
    for t, p in prices.items():
        if p < 0:
            if start is None:
                start, n, low = t, 0, p
            n += 1
            low = min(low, p)
        elif start is not None:
            runs.append((start, n, low))
            start = None
    if start is not None:
        runs.append((start, n, low))
    return runs


def build(fc: pd.DataFrame, da: pd.DataFrame) -> dict:
    """``fc``: index UTC hour, columns load/solar/wind (MW). ``da``: columns location,
    interval_start (UTC), price. Returns numbers plus the sentences."""
    out: dict = {"sentences": [], "peak": None, "net": None, "clean": None, "prices": None}
    if {"load", "solar", "wind"} <= set(fc.columns) and len(fc.dropna()):
        f = fc.dropna(subset=["load", "solar", "wind"]).sort_index()
        net = f["load"] - f["solar"] - f["wind"]
        share = (f["solar"] + f["wind"]) / f["load"]
        tp = f["load"].idxmax()
        out["peak"] = {"mw": float(f["load"].max()), "at": tp.tz_convert(CT_TZ).isoformat()}
        ramp = net.diff(3)
        tr = ramp.idxmax() if len(ramp.dropna()) else None
        out["net"] = {
            "min_mw": float(net.min()),
            "max_mw": float(net.max()),
            "ramp_3h_mw": float(ramp.max()) if tr is not None else None,
        }
        s = [f"Demand peaks around {_gw(out['peak']['mw'])} at {_h(tp)}."]
        if tr is not None and ramp.max() > 3000:
            rs = tr - pd.Timedelta(hours=3)
            s.append(
                f"As the sun sets, other plants must add {_gw(ramp.max())} in three hours "
                f"({_span(rs, 3)}) to cover the drop in solar."
            )
        cw = cleanest_window(share)
        if cw:
            out["clean"] = {"start": cw[0].tz_convert(CT_TZ).isoformat(), "share": cw[1]}
            s.append(
                f"Cleanest time to charge: {_span(cw[0], 3)}, when wind and solar are forecast to "
                f"cover about {round(cw[1] * 100)}% of demand."
            )
        out["sentences"].extend(s)
    if len(da):
        d = da.copy()
        d["interval_start"] = pd.to_datetime(d["interval_start"], utc=True)
        hubs = d[d["location"].isin(HUB_NAMES)]
        avg = (
            hubs[hubs["location"] == "HB_HUBAVG"].set_index("interval_start")["price"].sort_index()
        )
        neg = []
        for loc, g in hubs.groupby("location"):
            if loc == "HB_HUBAVG":
                continue
            runs = negative_runs(g.set_index("interval_start")["price"].sort_index())
            if runs:
                longest = max(runs, key=lambda r: r[1])
                neg.append((loc, sum(r[1] for r in runs), longest))
        prices = {"avg": float(avg.mean()) if len(avg) else None, "negative": []}
        if len(avg):
            tmax = avg.idxmax()
            out["sentences"].append(
                f"Day-ahead power averages ${avg.mean():.0f}/MWh statewide, highest at "
                f"{_h(tmax)} (${avg.max():.0f})."
            )
        if neg:
            neg.sort(key=lambda x: -x[1])
            loc, total, (start, n, low) = neg[0]
            prices["negative"] = [
                {"location": n_, "hours": t_}
                for n_, t_, _ in [(HUB_NAMES[x[0]], x[1], x[2]) for x in neg]
            ]
            others = [HUB_NAMES[x[0]] for x in neg[1:3]]
            plural = "s" if total != 1 else ""
            out["sentences"].append(
                f"Prices go negative in {HUB_NAMES[loc]} for {total} hour{plural} "
                f"(lowest −${abs(low):.2f}, {_span(start, n)})"
                + (f", and also in {' and '.join(others)}." if others else ".")
            )
        elif len(hubs):
            out["sentences"].append("No negative day-ahead prices at the trading hubs.")
        out["prices"] = prices
    return out
