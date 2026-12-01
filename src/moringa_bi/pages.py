"""The three dashboard views. Each takes the filters and the theme and returns components.

Metric definitions match docs/user_guide.md and the analytical queries (q1-q4).
"""

from __future__ import annotations

import pandas as pd
from dash import dcc, html

from moringa_bi import figures as fig
from moringa_bi import layout as ui
from moringa_bi import service
from moringa_bi.data import JOURNEY_LEGS, Filters


def _rate(numerator, denominator) -> float | None:
    return 100.0 * numerator / denominator if denominator else None


# --- admissions funnel -------------------------------------------------------------------


def _rates(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()
    df["lead_to_application_pct"] = 100 * df["applications"] / df["leads"].where(df["leads"] > 0)
    df["application_to_admitted_pct"] = (
        100 * df["admitted"] / df["applications"].where(df["applications"] > 0)
    )
    df["admitted_to_paid_pct"] = 100 * df["paid"] / df["admitted"].where(df["admitted"] > 0)
    df["lead_to_paid_pct"] = 100 * df["paid"] / df["leads"].where(df["leads"] > 0)
    return df


def funnel_page(filters: Filters, mode: str | None) -> list:
    df = service.funnel(filters)
    if df.empty or df[["leads", "applications"]].to_numpy().sum() == 0:
        return [ui.empty()]
    counts = ["leads", "applications", "admitted", "paid"]
    totals = {k: int(df[k].sum()) for k in counts}

    by_program = _rates(df.groupby("program", as_index=False)[counts].sum())
    by_channel = _rates(df.groupby("channel", as_index=False)[counts].sum())
    by_intake_program = _rates(
        df.groupby(["intake", "intake_start", "program"], as_index=False, dropna=False)[
            counts
        ].sum()
    ).sort_values(["intake_start", "program"], na_position="last")

    def conversion_chart(frame: pd.DataFrame, label: str):
        frame = frame[frame["leads"] > 0]
        if frame.empty:
            return ui.empty("No leads to convert in this selection.")
        frame = frame.assign(
            detail=[
                f"{p:,} paid of {lead:,} leads"
                for p, lead in zip(frame["paid"], frame["leads"], strict=True)
            ]
        )
        return ui.graph(fig.ranked_bars(frame, label, "lead_to_paid_pct", mode,
                                        x_title="Leads who paid (%)", value_format=fig.pct,
                                        hover_extra="detail"))  # fmt: skip

    rate_columns = {
        "lead_to_application_pct": "Lead → application %",
        "application_to_admitted_pct": "Application → admitted %",
        "admitted_to_paid_pct": "Admitted → paid %",
        "lead_to_paid_pct": "Lead → paid %",
    }
    count_columns = {"leads": "Leads", "applications": "Applications", "admitted": "Admitted",
                     "paid": "Paid"}  # fmt: skip
    return [
        ui.tiles(
            [
                ui.tile("Leads", f"{totals['leads']:,}", "people, counted once"),
                ui.tile(
                    "Applications",
                    f"{totals['applications']:,}",
                    f"{fig.pct(_rate(totals['applications'], totals['leads']))} of leads",
                ),
                ui.tile(
                    "Admitted",
                    f"{totals['admitted']:,}",
                    f"{fig.pct(_rate(totals['admitted'], totals['applications']))} of applications",
                ),
                ui.tile(
                    "Paying students",
                    f"{totals['paid']:,}",
                    f"{fig.pct(_rate(totals['paid'], totals['admitted']))} of admitted",
                ),
                ui.tile(
                    "Lead to paid",
                    fig.pct(_rate(totals["paid"], totals["leads"])),
                    "share of leads who paid",
                ),
                journey_tile(filters),
            ]
        ),  # fmt: skip
        ui.card(
            "Funnel stages",
            ui.graph(fig.funnel_stages(totals, mode)),
            subtitle="Each bar shows how many reached the stage, and the share of the stage "
            "before.",
            table=pd.DataFrame(
                {
                    "stage": ["Leads", "Applications", "Admitted", "Paid"],
                    "count": [totals[k] for k in counts],
                }
            ),
            columns={"stage": "Stage", "count": "Count"},
            wide=True,
        ),  # fmt: skip
        ui.card(
            "Lead to paid, by program",
            conversion_chart(by_program, "program"),
            subtitle="Share of each program's leads who went on to pay.",
            table=by_program,
            columns={"program": "Program", **count_columns, **rate_columns},
        ),
        ui.card(
            "Lead to paid, by channel",
            conversion_chart(by_channel, "channel"),
            subtitle="Channel of the person's lead. '(no lead)': applied without a lead record.",
            table=by_channel,
            columns={"channel": "Channel", **count_columns, **rate_columns},
        ),
        journey_card(filters, mode),
        ui.card(
            "Funnel by intake and program",
            ui.data_table(
                by_intake_program,
                {"intake": "Intake", "program": "Program", **count_columns, **rate_columns},
            ),
            subtitle="Leads count under the intake they are attributed to (first intake starting "
            "at least 14 days after the lead was created); applications under the intake "
            "applied for.",
            wide=True,
        ),  # fmt: skip
    ]


def journey_tile(filters: Filters):
    df = service.journey(filters)
    overall = df[df["program"] == "(all programs)"]
    if overall.empty or not overall["lead_to_payment_people"].iloc[0]:
        return ui.tile("Lead to first payment", "–", "no one has paid yet")
    row = overall.iloc[0]
    return ui.tile(
        "Lead to first payment",
        f"{row['lead_to_payment_median_days']:.0f} days",
        f"median; 90% within {row['lead_to_payment_p90_days']:.0f} days",
    )


def journey_card(filters: Filters, mode: str | None):
    df = service.journey(filters)
    programs = df[df["program"] != "(all programs)"]
    has_times = programs[["lead_to_application_people", "application_to_payment_people"]].sum()
    body = (
        ui.graph(fig.journey_bars(programs, mode))
        if len(programs) and has_times.sum()
        else ui.empty("No applicants with these dates in this selection.")
    )
    columns = {"program": "Program", "applicants": "Applicants"}
    for leg, name in JOURNEY_LEGS.items():
        columns |= {
            f"{leg}_median_days": f"{name}: median days",
            f"{leg}_p90_days": f"{name}: 90th percentile days",
            f"{leg}_people": f"{name}: people",
        }
    return ui.card(
        "Time to convert, by program",
        body,
        subtitle="Median days from a person's first lead to their application, and from the "
        "application to their first payment. Hover for the 90th percentile. People who "
        "applied without a lead, or have not paid, are left out of the leg they lack.",
        table=df,
        columns=columns,
        wide=True,
    )


# --- marketing efficiency ----------------------------------------------------------------

COST_METRICS = {
    "lead": ("Cost per lead", "cost_per_lead_kes", "cost_per_lead_3m_kes"),
    "enrolled": ("Cost per enrolled student", "cost_per_enrolled_kes", "cost_per_enrolled_3m_kes"),
}


def cost_chart(filters: Filters, mode: str | None, metric: str, period: str):
    df = service.marketing(filters)
    if df.empty or df["spend_kes"].notna().sum() == 0:
        return ui.empty("No spend reported in this date range.")
    title, monthly, rolling = COST_METRICS.get(metric, COST_METRICS["lead"])
    column = rolling if period == "rolling" else monthly
    return ui.graph(fig.cost_lines(df, column, mode, y_title=f"{title}, KES"))


def marketing_page(filters: Filters, mode: str | None) -> list:
    df = service.marketing(filters)
    if df.empty or df["spend_kes"].notna().sum() == 0:
        return [
            ui.note(_marketing_scope_note(filters)),
            ui.empty("No spend reported in this date range."),
        ]
    known = df[df["spend_kes"].notna()]
    spend = float(known["spend_kes"].sum())
    leads, enrolled = int(known["leads"].sum()), int(known["enrolled"].sum())
    incomplete = int((~df["spend_complete"]).sum())
    by_channel = (
        known.groupby("channel", as_index=False)[["spend_kes", "leads", "enrolled"]]
        .sum()
        .assign(spend_kes=lambda d: d["spend_kes"].astype(float))
    )
    by_channel["cost_per_lead_kes"] = by_channel["spend_kes"] / by_channel["leads"].where(
        by_channel["leads"] > 0
    )
    by_channel["cost_per_enrolled_kes"] = by_channel["spend_kes"] / by_channel["enrolled"].where(
        by_channel["enrolled"] > 0
    )

    per_enrolled = by_channel.dropna(subset=["cost_per_enrolled_kes"])
    table = df.assign(month=df["month_start"].map(lambda d: d.strftime("%Y-%m")),
                      spend_reported=df["spend_complete"].map({True: "all campaigns",
                                                               False: "incomplete"}))  # fmt: skip
    return [
        ui.note(_marketing_scope_note(filters)),
        ui.tiles(
            [
                ui.tile("Spend on paid channels", fig.kes(spend)),
                ui.tile("Leads from paid channels", f"{leads:,}", "people, counted once"),
                ui.tile("Cost per lead", fig.kes(spend / leads if leads else None)),
                ui.tile(
                    "Cost per enrolled student",
                    fig.kes(spend / enrolled if enrolled else None),
                    "students credited to the month their lead was created",
                ),
                ui.tile(
                    "Months with incomplete spend",
                    f"{incomplete}",
                    "channel-months where a campaign reported nothing",
                ),
            ]
        ),  # fmt: skip
        ui.card(
            "Cost by channel and month, KES",
            html.Div(
                [
                    html.Div(
                        [
                            dcc.RadioItems(
                                id="cost-metric",
                                value="lead",
                                inline=True,
                                options=[
                                    {"label": " Per lead", "value": "lead"},
                                    {"label": " Per enrolled student", "value": "enrolled"},
                                ],
                            ),
                            dcc.RadioItems(
                                id="cost-period",
                                value="rolling",
                                inline=True,
                                options=[
                                    {"label": " 3-month rolling", "value": "rolling"},
                                    {"label": " Monthly", "value": "monthly"},
                                ],
                            ),
                        ],
                        className="chart-controls",
                    ),
                    html.Div(id="cost-chart"),
                ]
            ),
            subtitle="3-month rolling: spend over the month and the two before it, divided by "
            "leads (or enrolled students) over the same months. Hollow points: a "
            "campaign did not report spend that month, so the cost is understated. "
            "Recent months show few enrolments because those leads are still converting.",
            table=table,
            columns={
                "channel": "Channel",
                "month": "Month",
                "spend_kes": "Spend (KES)",
                "spend_reported": "Spend reported",
                "leads": "Leads",
                "enrolled": "Enrolled",
                "cost_per_lead_kes": "Cost per lead (KES)",
                "cost_per_enrolled_kes": "Cost per enrolled (KES)",
                "cost_per_lead_3m_kes": "Cost per lead, 3-month (KES)",
                "cost_per_enrolled_3m_kes": "Cost per enrolled, 3-month (KES)",
            },
            wide=True,
        ),  # fmt: skip
        ui.card(
            "Cost per enrolled student, by channel",
            ui.graph(
                fig.ranked_bars(
                    per_enrolled,
                    "channel",
                    "cost_per_enrolled_kes",
                    mode,
                    x_title="KES per enrolled student",
                    value_format=fig.kes,
                )
            )
            if len(per_enrolled)
            else ui.empty("No enrolled students from paid channels here."),
            subtitle="Over the whole date range: spend divided by the enrolled students it "
            "brought in.",
            table=by_channel,
            columns={
                "channel": "Channel",
                "spend_kes": "Spend (KES)",
                "leads": "Leads",
                "enrolled": "Enrolled",
                "cost_per_lead_kes": "Cost per lead (KES)",
                "cost_per_enrolled_kes": "Cost per enrolled (KES)",
            },
        ),  # fmt: skip
        ui.card(
            "Cost per lead, by channel",
            ui.graph(
                fig.ranked_bars(
                    by_channel.dropna(subset=["cost_per_lead_kes"]),
                    "channel",
                    "cost_per_lead_kes",
                    mode,
                    x_title="KES per lead",
                    value_format=fig.kes,
                )
            ),
            subtitle="Over the whole date range.",
        ),  # fmt: skip
    ]


def _marketing_scope_note(filters: Filters) -> str:
    text = ("Spend is reported per channel and month, so this page follows the date range only. "
            "Months are counted when the lead was created.")  # fmt: skip
    if filters.narrows_intake_or_program:
        text += " The intake and program filters do not apply here."
    return text


# --- revenue -----------------------------------------------------------------------------


def revenue_page(filters: Filters, mode: str | None) -> list:
    by_intake, monthly, unallocated = service.revenue(filters)
    if by_intake.empty and monthly.empty:
        return [ui.empty()]
    money = ["expected_kes", "collected_enrolled_kes", "outstanding_kes", "retained_withdrawn_kes",
             "collected_total_kes", "refunds_kes", "admitted_unpaid_kes"]  # fmt: skip
    by_intake[money] = by_intake[money].astype(float)
    expected = by_intake["expected_kes"].sum()
    outstanding = by_intake["outstanding_kes"].sum()
    by_intake["collection_rate_pct"] = (
        100
        * (by_intake["expected_kes"] - by_intake["outstanding_kes"])
        / by_intake["expected_kes"].where(by_intake["expected_kes"] > 0)
    )
    unallocated_note = (
        "payments with no known application"
        if not filters.narrows_intake_or_program
        else "not shown when an intake or program is selected"
    )
    return [
        ui.tiles(
            [
                ui.tile("Expected fees", fig.kes(expected), "enrolled students' fees"),
                ui.tile(
                    "Collected",
                    fig.kes(by_intake["collected_enrolled_kes"].sum()),
                    "from enrolled students, net of refunds",
                ),
                ui.tile("Outstanding", fig.kes(outstanding), "still owed by enrolled students"),
                ui.tile("Collection rate", fig.pct(_rate(expected - outstanding, expected))),
                ui.tile("Refunds", fig.kes(by_intake["refunds_kes"].sum())),
                ui.tile(
                    "Unallocated",
                    fig.kes(unallocated) if not filters.narrows_intake_or_program else "–",
                    unallocated_note,
                ),
            ]
        ),  # fmt: skip
        ui.card(
            "Collected and outstanding fees, by intake",
            ui.graph(fig.collected_vs_outstanding(by_intake, mode))
            if len(by_intake)
            else ui.empty("No applications in this selection."),
            subtitle="Each column is the intake's expected fees: what enrolled students have paid, "
            "and what they still owe. Uses the application date for the date range.",
            table=by_intake,
            columns={
                "intake": "Intake",
                "enrolled": "Enrolled",
                "expected_kes": "Expected (KES)",
                "collected_enrolled_kes": "Collected (KES)",
                "outstanding_kes": "Outstanding (KES)",
                "collection_rate_pct": "Collection rate %",
                "retained_withdrawn_kes": "Kept from withdrawals (KES)",
                "collected_total_kes": "All collections (KES)",
                "refunds_kes": "Refunds (KES)",
                "admitted_unpaid_kes": "Admitted, not yet paid (KES)",
            },
            wide=True,
        ),  # fmt: skip
        ui.card(
            "Net collections by month, KES",
            ui.graph(fig.monthly_columns(monthly, "net_kes", mode, y_title="KES"))
            if len(monthly)
            else ui.empty("No payments in this date range."),
            subtitle="Payments minus refunds, by payment date. Includes withdrawn students and, "
            "with no intake or program selected, unallocated payments.",
            table=monthly.assign(month=monthly["month_start"].map(lambda d: d.strftime("%Y-%m")))
            if len(monthly)
            else None,
            columns={
                "month": "Month",
                "payments_kes": "Payments (KES)",
                "refunds_kes": "Refunds (KES)",
                "net_kes": "Net (KES)",
            },
            wide=True,
        ),  # fmt: skip
        ui.note(
            "Students who withdrew keep part of what they paid; that money is in 'Kept from "
            "withdrawals' and in monthly collections, not in 'Collected', which compares only "
            "enrolled students' payments with their fees. A balance within KES 5 counts as "
            "paid: rounding from converting USD at a fixed rate."
        ),  # fmt: skip
    ]
