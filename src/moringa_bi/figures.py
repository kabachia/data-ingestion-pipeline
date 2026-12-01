"""Chart builders and the chart theme.

Visual rules (from the team's data-visualisation guide):
* Colour by job. Channels are identities, so each has a fixed categorical colour that does
  not change when filters remove other channels. One-series charts use one colour.
* Thin marks: bars at most 24px thick with 4px rounded ends, 2px lines, 8px markers with a
  ring in the surface colour; solid hairline grids; one y-axis per chart.
* Text uses text colours, never series colours; values are labelled selectively.
* Every chart has hover details and a table view on the page; light and dark themes each
  use their own validated steps (not an automatic inversion).
"""

from __future__ import annotations

import math

import pandas as pd
import plotly.graph_objects as go

FONT = 'system-ui, -apple-system, "Segoe UI", sans-serif'

THEMES = {
    "light": {
        "surface": "#ffffff",
        "text": "#191919",
        "text_secondary": "#666666",
        "grid": "#e7e7e7",
        "axis": "#c2c2c2",
        "series": ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17",
                   "#6a4ce2", "#ec4647"],
        "muted": "#c2c2c2",
    },
    "dark": {
        "surface": "#191919",
        "text": "#efefef",
        "text_secondary": "#9c9c9c",
        "grid": "#303030",
        "axis": "#474747",
        "series": ["#338ced", "#e76624", "#00a888", "#d28e05", "#e24d8b", "#0aac23",
                   "#9887ef", "#eb6263"],
        "muted": "#474747",
    },
}  # fmt: skip

# Fixed order: a channel keeps its colour whatever the filters show.
CHANNEL_ORDER = ["Facebook", "Google Ads", "Instagram", "LinkedIn", "TikTok"]

BAR_PITCH = 36  # px per bar; with bargap 0.35 each bar is about 23px thick


def theme(mode: str | None) -> dict:
    return THEMES.get(mode or "light", THEMES["light"])


def channel_color(channel: str, mode: str | None) -> str:
    series = theme(mode)["series"]
    index = CHANNEL_ORDER.index(channel) if channel in CHANNEL_ORDER else len(CHANNEL_ORDER)
    return series[min(index, len(series) - 1)]


# --- number formats ----------------------------------------------------------------------


def compact(value: float | None, prefix: str = "") -> str:
    """Stat-tile style: 1,284 / 12.9K / 4.2M / 1.1B (full figures below 10,000)."""
    if value is None or (isinstance(value, float) and math.isnan(value)):
        return "–"
    sign, size = ("-" if value < 0 else ""), abs(float(value))
    if size >= 1e9:
        text = f"{size / 1e9:.1f}B"
    elif size >= 1e6:
        text = f"{size / 1e6:.1f}M"
    elif size >= 1e4:
        text = f"{size / 1e3:.1f}K"
    else:
        text = f"{size:,.0f}"
    return f"{sign}{prefix}{text}"


def kes(value: float | None) -> str:
    return compact(value, "KES ")


def pct(value: float | None) -> str:
    if value is None or (isinstance(value, float) and math.isnan(value)):
        return "–"
    return f"{value:.1f}%"


# --- shared layout -----------------------------------------------------------------------


def _base(fig: go.Figure, mode: str | None, *, height: int, x_title=None, y_title=None):
    t = theme(mode)
    axis = {
        "gridcolor": t["grid"],
        "gridwidth": 1,
        "linecolor": t["axis"],
        "zerolinecolor": t["axis"],
        "tickfont": {"color": t["text_secondary"], "size": 12},
        "title": {"font": {"color": t["text_secondary"], "size": 12}},
        "automargin": True,
    }
    fig.update_layout(
        height=height,
        margin={"l": 8, "r": 24, "t": 8, "b": 8},
        paper_bgcolor=t["surface"],
        plot_bgcolor=t["surface"],
        font={"family": FONT, "color": t["text"], "size": 13},
        hoverlabel={"bgcolor": t["surface"], "font": {"color": t["text"], "family": FONT},
                    "bordercolor": t["axis"]},
        legend={"orientation": "h", "y": -0.18, "x": 0, "font": {"color": t["text_secondary"]},
                "title": None},
        barcornerradius=4,
        bargap=0.35,
        xaxis={**axis, "title": {**axis["title"], "text": x_title}},
        yaxis={**axis, "title": {**axis["title"], "text": y_title}},
        separators=".,",
    )  # fmt: skip
    return fig


# --- funnel ------------------------------------------------------------------------------


def funnel_stages(totals: dict[str, int], mode: str | None) -> go.Figure:
    """Leads -> applications -> admitted -> paid, one horizontal bar each, in order.
    The tip shows the count and the conversion from the previous stage."""
    t = theme(mode)
    stages = ["Leads", "Applications", "Admitted", "Paid"]
    values = [totals["leads"], totals["applications"], totals["admitted"], totals["paid"]]
    labels, hovers = [], []
    for i, value in enumerate(values):
        step = None if i == 0 or not values[i - 1] else 100 * value / values[i - 1]
        labels.append(
            f"{value:,}"
            + (f"  ·  {step:.0f}% of {stages[i - 1].lower()}" if step is not None else "")
        )
        hovers.append(
            f"<b>{stages[i]}</b><br>{value:,}"
            + (f"<br>{step:.1f}% of {stages[i - 1].lower()}" if step is not None else "")
        )  # noqa: E501
    fig = go.Figure(
        go.Bar(
            y=stages, x=values, orientation="h", marker={"color": t["series"][0]},
            text=labels, textposition="outside", cliponaxis=False,
            textfont={"color": t["text"]}, hovertext=hovers, hoverinfo="text",
        )
    )  # fmt: skip
    _base(fig, mode, height=len(stages) * BAR_PITCH + 40, x_title="People / applications")
    fig.update_yaxes(autorange="reversed", showgrid=False)
    fig.update_xaxes(range=[0, max(values or [1]) * 1.45], tickformat="~s")
    return fig


def ranked_bars(
    df: pd.DataFrame,
    label: str,
    value: str,
    mode: str | None,
    *,
    x_title: str,
    value_format,
    hover_extra: str | None = None,
) -> go.Figure:
    """One series, largest first, value at the tip."""
    t = theme(mode)
    df = df.sort_values(value, ascending=False)
    fig = go.Figure(
        go.Bar(
            y=df[label], x=df[value], orientation="h", marker={"color": t["series"][0]},
            text=[value_format(v) for v in df[value]], textposition="outside",
            cliponaxis=False, textfont={"color": t["text"]},
            customdata=df[hover_extra] if hover_extra else None,
            hovertemplate="<b>%{y}</b><br>" + x_title + ": %{text}"
            + ("<br>%{customdata}" if hover_extra else "") + "<extra></extra>",
        )
    )  # fmt: skip
    _base(fig, mode, height=len(df) * BAR_PITCH + 48, x_title=x_title)
    fig.update_yaxes(autorange="reversed", showgrid=False)
    top = df[value].max() if len(df) else 1
    fig.update_xaxes(range=[0, (top or 1) * 1.3])
    return fig


def journey_bars(df: pd.DataFrame, mode: str | None) -> go.Figure:
    """Per program: median days for the two legs of the journey, side by side. Medians of the
    legs do not add up to the median of the whole journey, so they are not stacked."""
    t = theme(mode)
    fig = go.Figure()
    for leg, name, color in (
        ("lead_to_application", "Lead to application", t["series"][0]),
        ("application_to_payment", "Application to first payment", t["series"][1]),
    ):
        median = df[f"{leg}_median_days"]
        fig.add_trace(
            go.Bar(
                y=df["program"], x=median, name=name, orientation="h",
                marker={"color": color, "line": {"width": 2, "color": t["surface"]}},
                text=[_days(v) for v in median], textposition="outside", cliponaxis=False,
                textfont={"color": t["text"]},
                customdata=list(zip(df[f"{leg}_p90_days"], df[f"{leg}_people"], strict=True)),
                hovertemplate=f"<b>%{{y}}</b><br>{name}<br>Median: %{{x:.0f}} days"
                              "<br>90% within: %{customdata[0]:.0f} days"
                              "<br>Based on %{customdata[1]:,} people<extra></extra>",
            )
        )  # fmt: skip
    _base(fig, mode, height=len(df) * 2 * BAR_PITCH + 90, x_title="Median days")
    fig.update_layout(barmode="group", bargap=0.3, bargroupgap=0.08)
    fig.update_yaxes(autorange="reversed", showgrid=False)
    top = df[["lead_to_application_median_days", "application_to_payment_median_days"]].max()
    fig.update_xaxes(range=[0, (top.max() if len(df) and top.max() == top.max() else 1) * 1.25])
    return fig


def _days(value) -> str:
    return "–" if value is None or value != value else f"{value:.0f} d"


# --- marketing ---------------------------------------------------------------------------


def cost_lines(df: pd.DataFrame, column: str, mode: str | None, *, y_title: str) -> go.Figure:
    """Cost by channel over months, one 2px line per channel. A hollow point marks a month in
    which some of the channel's campaigns reported no spend (cost understated)."""
    t = theme(mode)
    fig = go.Figure()
    channels = [c for c in CHANNEL_ORDER if c in set(df["channel"])]
    channels += sorted(set(df["channel"]) - set(channels))
    for channel in channels:
        rows = df[df["channel"] == channel]
        color = channel_color(channel, mode)
        complete = rows["spend_complete"].tolist()
        fig.add_trace(
            go.Scatter(
                x=rows["month_start"], y=rows[column], name=channel, mode="lines+markers",
                line={"color": color, "width": 2, "shape": "linear"},
                marker={"size": 9, "color": [color if c else t["surface"] for c in complete],
                        "line": {"width": 2, "color": color}},
                connectgaps=False,
                customdata=[("all campaigns reported" if c else "some campaigns did not report "
                             "spend: cost understated") for c in complete],
                hovertemplate=f"<b>{channel}</b> %{{x|%b %Y}}<br>KES %{{y:,.0f}}"
                              "<br>%{customdata}<extra></extra>",
            )
        )  # fmt: skip
    _base(fig, mode, height=340, y_title=y_title)
    fig.update_layout(hovermode="closest")
    fig.update_xaxes(showgrid=False, tickformat="%b %Y")
    fig.update_yaxes(rangemode="tozero", tickformat=",.0f")
    return fig


# --- revenue -----------------------------------------------------------------------------


def collected_vs_outstanding(df: pd.DataFrame, mode: str | None) -> go.Figure:
    """Per intake: fees collected and fees outstanding, stacked to the expected total."""
    t = theme(mode)
    fig = go.Figure()
    for column, name, color in (
        ("collected_enrolled_kes", "Collected", t["series"][0]),
        ("outstanding_kes", "Outstanding", t["series"][1]),
    ):
        fig.add_trace(
            go.Bar(
                x=df["intake"], y=df[column].astype(float), name=name,
                marker={"color": color, "line": {"width": 2, "color": t["surface"]}},
                customdata=df["expected_kes"].astype(float),
                hovertemplate=f"<b>%{{x}}</b><br>{name}: KES %{{y:,.0f}}"
                              "<br>Expected: KES %{customdata:,.0f}<extra></extra>",
            )
        )  # fmt: skip
    _base(fig, mode, height=340, y_title="KES")
    fig.update_layout(barmode="stack", bargap=0.45)
    fig.update_xaxes(showgrid=False, type="category")
    fig.update_yaxes(tickformat="~s")
    return fig


def monthly_columns(df: pd.DataFrame, column: str, mode: str | None, *, y_title: str) -> go.Figure:
    """One series of monthly totals."""
    t = theme(mode)
    fig = go.Figure(
        go.Bar(
            x=df["month_start"], y=df[column].astype(float), marker={"color": t["series"][0]},
            hovertemplate="<b>%{x|%B %Y}</b><br>KES %{y:,.0f}<extra></extra>",
        )
    )  # fmt: skip
    _base(fig, mode, height=300, y_title=y_title)
    fig.update_xaxes(showgrid=False, tickformat="%b %Y")
    fig.update_yaxes(tickformat="~s")
    return fig
