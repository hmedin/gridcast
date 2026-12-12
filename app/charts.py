"""Plotly figure builders in one visual system (light and dark each selected, not flipped).

Palette: the validated reference palette (slots 1-3 pass colour-blind checks in both
modes). Light slots 2-3 sit under 3:1 contrast on white, so line charts carry direct
labels and the page offers a table view.
"""

from __future__ import annotations

import datetime
from dataclasses import dataclass

import pandas as pd
import plotly.graph_objects as go

FONT = 'system-ui, -apple-system, "Segoe UI", sans-serif'


@dataclass(frozen=True)
class Theme:
    surface: str
    ink: str
    ink2: str
    grid: str
    axis: str
    series: tuple[str, str, str]
    emphasis: str  # darker step of series 1, for highlighted bars
    muted: str  # lighter step of series 1, for the rest


LIGHT = Theme(
    surface="#ffffff",
    ink="#191919",
    ink2="#666666",
    grid="#e7e7e7",
    axis="#c2c2c2",
    series=("#257de0", "#f47230", "#00b894"),
    emphasis="#1757ac",
    muted="#9dc8f7",
)
DARK = Theme(
    surface="#191919",
    ink="#efefef",
    ink2="#9c9c9c",
    grid="#303030",
    axis="#474747",
    series=("#338ced", "#e76624", "#00a888"),
    emphasis="#84b9f3",
    muted="#1b64be",
)


def theme_for(mode: str | None) -> Theme:
    return DARK if mode == "dark" else LIGHT


def _layout(fig: go.Figure, t: Theme, y_title: str, height: int = 320) -> go.Figure:
    fig.update_layout(
        height=height,
        margin=dict(l=8, r=72, t=8, b=8),
        paper_bgcolor=t.surface,
        plot_bgcolor=t.surface,
        font=dict(family=FONT, color=t.ink2, size=12),
        hoverlabel=dict(bgcolor=t.surface, font=dict(family=FONT, color=t.ink), bordercolor=t.axis),
        legend=dict(orientation="h", yanchor="bottom", y=1.02, x=0, font=dict(color=t.ink2)),
        hovermode="x unified",
    )
    fig.update_xaxes(showgrid=False, linecolor=t.axis, tickcolor=t.axis, ticks="outside")
    fig.update_yaxes(
        title=dict(text=y_title, font=dict(color=t.ink2)),
        gridcolor=t.grid,
        gridwidth=1,
        zeroline=True,
        zerolinecolor=t.axis,
    )
    return fig


def lines(
    df: pd.DataFrame,
    x: str,
    series: list[tuple[str, str]],
    t: Theme,
    y_title: str,
    unit: str,
    height: int = 320,
) -> go.Figure:
    """Line chart; ``series`` is [(column, label)] in fixed slot order. Missing columns or
    all-empty series are skipped, but keep their slot so colours follow the entity."""
    fig = go.Figure()
    for slot, (col, label) in enumerate(series):
        if col not in df or df[col].notna().sum() == 0:
            continue
        color = t.series[slot]
        fig.add_trace(
            go.Scatter(
                x=df[x],
                y=df[col],
                name=label,
                mode="lines",
                line=dict(color=color, width=2),
                hovertemplate=f"{label}: %{{y:,.0f}} {unit}<extra></extra>",
            )
        )
        last = df[[x, col]].dropna().iloc[-1]
        fig.add_annotation(  # direct label at the line end, in text ink
            x=last[x],
            y=last[col],
            text=label,
            showarrow=False,
            xanchor="left",
            xshift=6,
            font=dict(color=t.ink2, size=11),
        )
    return _layout(fig, t, y_title, height)


def bars(
    df: pd.DataFrame,
    x: str,
    y: str,
    t: Theme,
    y_title: str,
    unit: str,
    highlight: pd.Series | None = None,
    height: int = 260,
    y_format: str = ",.0f",
) -> go.Figure:
    """Single-series bar chart (no legend). ``highlight`` marks bars to emphasise."""
    if highlight is None:
        colors = t.series[0]
    else:
        colors = [t.emphasis if h else t.muted for h in highlight]
    fig = go.Figure(
        go.Bar(
            x=df[x],
            y=df[y],
            marker=dict(color=colors, cornerradius=4, line=dict(width=0)),
            hovertemplate=f"%{{x}}<br>%{{y:{y_format}}} {unit}<extra></extra>",
        )
    )
    fig.update_layout(bargap=0.18, showlegend=False)
    _layout(fig, t, y_title, height)
    fig.update_layout(hovermode="closest", margin=dict(l=8, r=8, t=8, b=8))
    fig.update_yaxes(rangemode="tozero")
    if _is_dates(df[x]):  # daily bars: plain date ticks, one bar per day wide
        fig.data[0].x = pd.to_datetime(df[x])
        fig.data[0].width = 0.8 * 86_400_000  # ms
        fig.data[0].hovertemplate = f"%{{x|%b %d}}<br>%{{y:{y_format}}} {unit}<extra></extra>"
        xs = pd.to_datetime(df[x])
        pad = pd.Timedelta(hours=14)  # keeps a lone bar bar-shaped
        fig.update_xaxes(type="date", tickformat="%b %d", range=[xs.min() - pad, xs.max() + pad])
    return fig


def _is_dates(s: pd.Series) -> bool:
    if pd.api.types.is_datetime64_any_dtype(s):
        return True
    first = s.dropna().iloc[0] if s.notna().any() else None
    return isinstance(first, datetime.date)
