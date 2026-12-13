"""gridcast dashboard.

uv run streamlit run app/main.py
"""

from __future__ import annotations

import sys
from datetime import date, datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # repo root on the path

import pandas as pd  # noqa: E402
import streamlit as st  # noqa: E402

from app import charts, locations, queries  # noqa: E402
from db.session import get_engine  # noqa: E402
from model.emission_factors import KG_CO2_PER_MWH  # noqa: E402
from pipeline.config import CT, UTC  # noqa: E402

st.set_page_config(page_title="gridcast: public data vs ERCOT", layout="wide")

TARGET_LABEL = {"load": "Load", "solar": "Solar", "wind": "Wind"}
TTL = 300  # seconds; data refreshes every 5 minutes at most


@st.cache_resource
def engine():
    return get_engine()


@st.cache_data(ttl=TTL, show_spinner=False)
def q(name: str, *args):
    return getattr(queries, name)(engine(), *args)


T = charts.theme_for(getattr(getattr(st.context, "theme", None), "type", None))
today = datetime.now(CT).date()


def ago(ts) -> str:
    if ts is None or pd.isna(ts):
        return "never"
    minutes = (datetime.now(UTC) - pd.Timestamp(ts).to_pydatetime()).total_seconds() / 60
    if minutes < 90:
        return f"{minutes:.0f} min ago"
    return f"{minutes / 60:.1f} h ago"


def status_line(label: str, ts, warn_min: float, bad_min: float) -> None:
    """Freshness with icon + words (never colour alone)."""
    if ts is None or pd.isna(ts):
        st.error(f"{label}: no successful run yet", icon=":material/error:")
        return
    minutes = (datetime.now(UTC) - pd.Timestamp(ts).to_pydatetime()).total_seconds() / 60
    if minutes > bad_min:
        st.error(f"{label}: stale, last update {ago(ts)}", icon=":material/error:")
    elif minutes > warn_min:
        st.warning(f"{label}: late, last update {ago(ts)}", icon=":material/warning:")
    else:
        st.success(f"{label}: current, updated {ago(ts)}", icon=":material/check_circle:")


# --- Header + freshness ------------------------------------------------------

st.title("gridcast")
st.caption(
    "Can a model built only on public data forecast the Texas grid as well as ERCOT? "
    "Every morning we lock a forecast for the next day by 10:00 CT and grade it against "
    "what happened and against ERCOT's day-ahead forecast."
)

fresh = q("freshness").set_index("job")
c1, c2, c3 = st.columns(3)
with c1:
    status_line("ERCOT data", fresh["last_ok"].get("ingest_5min"), 15, 60)
with c2:
    status_line("Weather", fresh["last_ok"].get("weather_hourly"), 90, 180)
with c3:
    gaps = q("open_gaps")
    if gaps:
        st.warning(f"{gaps} data gaps logged in the last 2 days", icon=":material/warning:")
    else:
        st.success("No data gaps in the last 2 days", icon=":material/check_circle:")

# --- Scorecard ----------------------------------------------------------------

st.header("Scorecard: rolling 30 days")
window_start, window_end = today - timedelta(days=30), today
graded = q("grades", window_start, window_end)
cols = st.columns(3)
for col, target in zip(cols, TARGET_LABEL, strict=True):
    ercot = q("ercot_daily_error", target, window_start, window_end)
    metric = "mape" if target == "load" else "mae_mw"
    fmt = (lambda v: f"{v:.2f}%") if target == "load" else (lambda v: f"{v:,.0f} MW")
    name = "MAPE" if target == "load" else "MAE"
    ours = (
        graded[(graded["target"] == target) & (graded["forecaster"] == "gridcast")]
        if len(graded)
        else graded
    )
    with col.container(border=True):
        st.subheader(TARGET_LABEL[target])
        e_val = ercot[metric].mean() if len(ercot) else None
        st.metric(
            f"ERCOT day-ahead {name}",
            fmt(e_val) if e_val is not None else "n/a",
            help=f"Average daily error over {len(ercot)} days with complete actuals",
        )
        if len(ours):
            o_val = ours[metric].mean()
            verdict = "WIN" if o_val <= e_val else "LOSE"
            st.metric(
                f"gridcast {name}",
                fmt(o_val),
                f"{verdict} vs ERCOT",
                delta_color="normal" if verdict == "WIN" else "inverse",
            )
        else:
            st.metric(
                f"gridcast {name}",
                "not live yet",
                help="Our model starts issuing forecasts after training and backtesting.",
            )

target = (
    st.segmented_control(
        "Daily error for",
        list(TARGET_LABEL),
        format_func=TARGET_LABEL.get,
        default="load",
        key="err_t",
    )
    or "load"
)
err = q("ercot_daily_error", target, today - timedelta(days=90), today)
if len(err):
    metric = "mape" if target == "load" else "mae_mw"
    unit, ytitle = ("%", "MAPE (%)") if target == "load" else ("MW", "MAE (MW)")
    err = err.rename(columns={metric: "ercot"})
    st.plotly_chart(
        charts.lines(err, "operating_day", [("ercot", "ERCOT day-ahead")], T, ytitle, unit),
        use_container_width=True,
    )
    st.caption("Our model's daily error will appear here as a second line once it is live.")
else:
    st.info("No ERCOT day-ahead history yet; the backfill fills this in.")

# --- Forecast vs actual ----------------------------------------------------------

st.header("Forecast vs actual")
f1, f2 = st.columns([2, 1])
with f1:
    fv_target = (
        st.segmented_control(
            "Target", list(TARGET_LABEL), format_func=TARGET_LABEL.get, default="load", key="fv_t"
        )
        or "load"
    )
with f2:
    fv_day = st.date_input(
        "Operating day", value=today - timedelta(days=1), max_value=today + timedelta(days=1)
    )
fv = q("forecast_vs_actual", fv_target, fv_day)
series = [("actual", "Actual"), ("ercot_day_ahead", "ERCOT day-ahead"), ("gridcast", "gridcast")]
if fv[["actual", "ercot_day_ahead", "gridcast"]].notna().any().any():
    st.plotly_chart(
        charts.lines(fv, "hour", series, T, "MW", "MW", height=360), use_container_width=True
    )
    with st.expander("Table"):
        st.dataframe(fv, hide_index=True, use_container_width=True)
else:
    st.info("No data for that day yet.")

# --- Curtailment -----------------------------------------------------------------------

st.header("Curtailment (estimate)")
st.caption(
    "Estimated as each hour's high sustained limit (what plants said they could produce) "
    "minus what they actually produced. Includes curtailment for price as well as for "
    "grid limits; it is an estimate, not an official ERCOT figure."
)
cur = q("curtailment_daily", 90)
c_cols = st.columns(2)
for col, tgt in zip(c_cols, ("solar", "wind"), strict=True):
    d = cur[cur["target"] == tgt]
    with col:
        st.subheader(TARGET_LABEL[tgt])
        if d.empty:
            st.info("No data yet.")
            continue
        last30 = d[pd.to_datetime(d["day"]) >= pd.Timestamp(today - timedelta(days=30))]
        share = last30["curtailed_mwh"].sum() / (
            last30["curtailed_mwh"].sum() + last30["generated_mwh"].sum()
        )
        st.metric("Curtailed, last 30 days", f"{last30['curtailed_mwh'].sum() / 1000:,.0f} GWh")
        st.caption(f"{share:.1%} of potential output over {len(last30)} days with data")
        st.plotly_chart(
            charts.bars(d, "day", "curtailed_mwh", T, "MWh per day", "MWh"),
            use_container_width=True,
        )

# --- Negative prices ----------------------------------------------------------------------

st.header("Negative-price hours")
locs = locations.ordered(q("price_locations"))
if locs:
    loc = st.selectbox(
        "Location",
        locs,
        index=locs.index(locations.DEFAULT) if locations.DEFAULT in locs else 0,
        format_func=locations.label,
        help="Hubs are wholesale trading points for a region; load zones are what "
        "utilities and customers in that area pay.",
    )
    neg = q("negative_price_hours", loc, 30)
    n_cols = st.columns(2)
    for col, market, label in zip(n_cols, ("RT", "DA"), ("Real-time", "Day-ahead"), strict=True):
        d = neg[neg["market"] == market]
        with col:
            st.subheader(label)
            if d.empty:
                st.info("No data yet.")
                continue
            st.metric("Negative hours, last 30 days", f"{d['negative_hours'].sum():,.1f} h")
            st.caption(f"Lowest price: ${d['min_price'].min():,.2f}/MWh")
            st.plotly_chart(
                charts.bars(d, "day", "negative_hours", T, "hours per day", "h", y_format=",.2f"),
                use_container_width=True,
            )
    st.caption(
        "Hours per day with a settlement price below $0/MWh, last 30 days. Negative "
        "prices cluster in the West and Panhandle, where wind and solar outrun the "
        "power lines."
    )
else:
    st.info("No price data yet.")

# --- Cleanest hours to charge an EV ---------------------------------------------------------

st.header("Cleanest hours to charge an EV")
days = q("fuel_mix_days")
if days:
    ev_day = st.selectbox("Day", days, format_func=lambda d: d.strftime("%a %b %d"))
    ci = q("carbon_by_hour", ev_day)
    if len(ci):
        best = ci.nsmallest(min(3, len(ci)), "kg_per_mwh")
        ci["label"] = ci["hour"].dt.strftime("%I %p").str.lstrip("0")
        hl = ci["hour"].isin(best["hour"])
        names = ", ".join(ci.loc[hl].sort_values("hour")["label"])
        st.metric("Cleanest hours", names)
        st.caption(
            f"About {best['kg_per_mwh'].mean():,.0f} kg CO₂/MWh in those hours, "
            f"vs {ci['kg_per_mwh'].mean():,.0f} on average that day"
        )
        st.plotly_chart(
            charts.bars(ci, "label", "kg_per_mwh", T, "kg CO₂ per MWh", "kg/MWh", highlight=hl),
            use_container_width=True,
        )
        st.caption(
            "Highlighted bars are the 3 cleanest hours. Based on the actual fuel mix; "
            "tomorrow's ranking will use our wind/solar/load forecasts once the model is live."
        )
    with st.expander("How this is estimated"):
        st.write(
            "Each 5-minute fuel mix is weighted by emission factors (operational CO₂ only, "
            "rounded ERCOT averages from EPA eGRID), then averaged per hour."
        )
        st.dataframe(
            pd.DataFrame(
                {"fuel": list(KG_CO2_PER_MWH), "kg CO₂ per MWh": list(KG_CO2_PER_MWH.values())}
            ),
            hide_index=True,
        )
else:
    st.info("No fuel mix data yet.")

st.caption(f"Data: ERCOT, NOAA HRRR, NWS. Times in US Central. Page built {date.today():%Y-%m-%d}.")
