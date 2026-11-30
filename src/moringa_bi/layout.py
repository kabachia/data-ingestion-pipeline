"""Page structure and shared components (no data access here)."""

from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

import pandas as pd
from dash import dash_table, dcc, html

NAIROBI = ZoneInfo("Africa/Nairobi")

PAGES = {
    "funnel": ("Admissions funnel", "/dashboard/"),
    "marketing": ("Marketing efficiency", "/dashboard/marketing"),
    "revenue": ("Revenue", "/dashboard/revenue"),
}


def page_for(pathname: str | None) -> str:
    path = (pathname or "").rstrip("/")
    for page, (_, href) in PAGES.items():
        if path == href.rstrip("/"):
            return page
    return "funnel"


def shell(user, options: dict) -> html.Div:
    """Header, data status, the shared filter row, and the page slot."""
    intake_options = [
        {"label": f"{name} ({code})", "value": code} for code, name in options["intakes"]
    ]
    program_options = [{"label": name, "value": lineage} for lineage, name in options["programs"]]
    return html.Div(
        className="app",
        children=[
            dcc.Location(id="url"),
            dcc.Store(id="theme"),
            html.Header(
                className="topbar",
                children=[
                    html.Div(
                        [
                            html.H1("Admissions & revenue"),
                            html.Nav(nav_links(user, None), id="nav", className="nav"),
                        ],
                        className="brand",
                    ),
                    html.Div(
                        className="user",
                        children=[
                            html.Span(f"{user.name} · {user.role}", className="muted"),
                            html.Button(
                                "Dark / light",
                                id="theme-toggle",
                                className="ghost",
                                title="Switch between dark and light",
                            ),
                            html.A("Sign out", href="/logout", className="ghost"),
                        ],
                    ),
                ],
            ),  # fmt: skip
            html.Div(id="status", className="status", role="status"),
            html.Section(
                className="filters",
                **{"aria-label": "Filters"},
                children=[
                    html.Div(
                        [
                            html.Label("Date range", htmlFor="dates"),
                            dcc.DatePickerRange(
                                id="dates",
                                display_format="D MMM YYYY",
                                min_date_allowed=options["first_date"],
                                max_date_allowed=options["last_date"],
                                start_date=options["first_date"],
                                end_date=options["last_date"],
                                first_day_of_week=1,
                                clearable=False,
                            ),
                        ],
                        className="filter",
                    ),
                    html.Div(
                        [
                            html.Label("Intake", htmlFor="intakes"),
                            dcc.Dropdown(
                                id="intakes",
                                options=intake_options,
                                multi=True,
                                placeholder="All intakes",
                            ),
                        ],
                        className="filter wide",
                    ),
                    html.Div(
                        [
                            html.Label("Program", htmlFor="programs"),
                            dcc.Dropdown(
                                id="programs",
                                options=program_options,
                                multi=True,
                                placeholder="All programs",
                            ),
                        ],
                        className="filter wide",
                    ),
                    html.Button("Reset filters", id="reset", className="ghost"),
                ],
            ),  # fmt: skip
            dcc.Loading(
                html.Main(id="page", className="page"),
                # Keep the previous render, dimmed, while data reloads: no flash, no jump.
                overlay_style={"visibility": "visible", "opacity": 0.5},
                delay_show=250,
            ),
        ],
    )


def nav_links(user, pathname: str | None) -> list:
    """Links to the views this user may open; the current one marked."""
    current = page_for(pathname) if pathname else None
    return [
        dcc.Link(
            title,
            href=href,
            className="nav-link active" if page == current else "nav-link",
            **({"aria-current": "page"} if page == current else {}),
        )
        for page, (title, href) in PAGES.items()
        if user.can_view(page)
    ]


# --- building blocks ---------------------------------------------------------------------


def tile(label: str, value: str, note: str | None = None) -> html.Div:
    return html.Div(
        className="tile",
        children=[html.Div(label, className="tile-label"), html.Div(value, className="tile-value")]
        + ([html.Div(note, className="tile-note")] if note else []),
    )


def tiles(items: list[html.Div]) -> html.Div:
    return html.Div(items, className="tiles")


def card(
    title: str,
    body,
    *,
    subtitle: str | None = None,
    table: pd.DataFrame | None = None,
    columns: dict[str, str] | None = None,
    wide: bool = False,
) -> html.Section:
    """A chart with its title, a note, and its data as a table (the accessible twin)."""
    children = [html.H2(title)]
    if subtitle:
        children.append(html.P(subtitle, className="subtitle"))
    children.append(body)
    if table is not None:
        children.append(
            html.Details(
                [html.Summary("Show the numbers as a table"), data_table(table, columns)],
                className="table-view",
            )
        )
    return html.Section(children, className="card wide" if wide else "card")  # fmt: skip


def graph(figure) -> dcc.Graph:
    config = {"displaylogo": False, "responsive": True,
              "modeBarButtonsToRemove": ["select2d", "lasso2d"]}  # fmt: skip
    return dcc.Graph(figure=figure, config=config)


def data_table(df: pd.DataFrame, columns: dict[str, str] | None = None) -> dash_table.DataTable:
    """Plain, sortable table. ``columns`` maps column -> header (and picks the order)."""
    columns = columns or {c: c for c in df.columns}
    numeric = {c for c in columns if pd.api.types.is_numeric_dtype(df[c])}
    return dash_table.DataTable(
        data=df[list(columns)].to_dict("records"),
        columns=[{"name": header, "id": col, "type": "numeric" if col in numeric else "text",
                  "format": {"specifier": ",.1f" if col.endswith("_pct") else ",.0f"}}
                 for col, header in columns.items()],
        sort_action="native",
        page_size=15,
        style_as_list_view=True,
        style_table={"overflowX": "auto"},
        style_header={"backgroundColor": "transparent", "color": "inherit", "fontWeight": 600,
                      "borderBottom": "1px solid var(--axis)"},
        style_cell={"backgroundColor": "transparent", "color": "inherit", "fontFamily": "inherit",
                    "fontSize": 13, "padding": "6px 10px", "border": "none",
                    "borderBottom": "1px solid var(--grid)", "fontVariantNumeric": "tabular-nums"},
        style_cell_conditional=[{"if": {"column_id": c}, "textAlign": "right"} for c in numeric],
    )  # fmt: skip


def empty(
    message: str = "No data for these filters.",
    hint: str = "Try a wider date range, or clear the intake or program filter.",
) -> html.Div:
    return html.Div([html.P(message, className="empty-title"), html.P(hint, className="muted")],
                    className="empty")  # fmt: skip


def denied(view: str) -> html.Div:
    return html.Div(
        [html.H2("Not available for your role"),
         html.P(f"The {view} view is limited to finance users. If you need it, ask the BI team "
                "to add you to the finance role.", className="muted")],
        className="empty",
    )  # fmt: skip


def note(text: str) -> html.P:
    return html.P(text, className="note")


def status_strip(status: dict) -> list:
    """Shown on every page: when the data was refreshed, and how the latest run went."""

    def when(ts) -> str:
        if ts is None or pd.isna(ts):
            return "never"
        ts = ts if isinstance(ts, datetime) else pd.Timestamp(ts).to_pydatetime()
        return ts.astimezone(NAIROBI).strftime("%-d %b %Y, %H:%M EAT")

    state = status["latest_status"]
    icon, label, css = {
        "success": ("✓", "Succeeded", "good"),
        "failed": ("✕", "Failed", "critical"),
        "running": ("…", "Running", "warning"),
    }.get(state, ("?", "No runs yet", "warning"))
    parts = [
        html.Span(["Data last refreshed ", html.Strong(when(status["refreshed_at"]))]),
        html.Span([html.Span(icon, className=f"badge {css}", **{"aria-hidden": "true"}),
                   f" Latest pipeline run: {label}, {when(status['latest_at'])}"]),
    ]  # fmt: skip
    if status["critical_failed"]:
        parts.append(
            html.Span(
                [
                    html.Span("!", className="badge critical"),
                    f" {status['critical_failed']} critical data check(s) failed",
                ]
            )
        )
    if status["warnings_failed"]:
        parts.append(
            html.Span(
                [
                    html.Span("!", className="badge warning"),
                    f" {status['warnings_failed']} data warning(s)",
                ],
                title="See the data-quality results in the user guide",
            )
        )
    if state == "failed":
        parts.append(html.Span("Figures are from the last successful run.", className="muted"))
    return parts
