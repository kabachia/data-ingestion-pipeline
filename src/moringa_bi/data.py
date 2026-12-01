"""Data-access layer: every query the dashboard runs.

Callbacks never write SQL; they call these functions with a ``Filters`` value and get a
DataFrame back. The queries read only the pre-aggregated marts (mart.*) and the run status
(ops.*), so each stays fast at 1M fact rows. Definitions match the analytical queries in
src/moringa_pipeline/sql/queries and docs/user_guide.md; tests compare them.

How the shared filters apply (also explained on the pages and in the user guide):
* Funnel: intake and program as chosen; the date range is the date of each stage (a lead's
  creation date, an application's date).
* Marketing: the date range only. Spend is reported per channel and month, so it cannot be
  split by intake or program, and filtering leads but not spend would distort cost per lead.
* Revenue: intake and program as chosen; the date range is the application date for fees
  and balances, and the payment date for collections over time.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

import pandas as pd
from sqlalchemy import Engine, text

PROGRAM_NAMES = "(select program_lineage, program_name from dw.dim_program where is_current)"


@dataclass(frozen=True)
class Filters:
    intakes: tuple[str, ...] = ()  # intake codes; empty = all
    programs: tuple[str, ...] = ()  # program lineages; empty = all
    start: date | None = None
    end: date | None = None

    @property
    def narrows_intake_or_program(self) -> bool:
        return bool(self.intakes or self.programs)


def _where(filters: Filters, date_column: str | None, *, intake=True, program=True):
    """WHERE clause and parameters for the filters that apply to a query."""
    conditions, params = ["true"], {}
    if intake and filters.intakes:
        conditions.append("i.intake_code = any(:intakes)")
        params["intakes"] = list(filters.intakes)
    if program and filters.programs:
        conditions.append("r_program.program_lineage = any(:programs)")
        params["programs"] = list(filters.programs)
    if date_column and filters.start:
        conditions.append(f"{date_column} >= :start")
        params["start"] = filters.start
    if date_column and filters.end:
        conditions.append(f"{date_column} <= :end")
        params["end"] = filters.end
    return " and ".join(conditions), params


def _frame(engine: Engine, sql: str, params: dict | None = None) -> pd.DataFrame:
    with engine.connect() as conn:
        result = conn.execute(text(sql), params or {})
        return pd.DataFrame(result.fetchall(), columns=list(result.keys()))


# --- options and status ------------------------------------------------------------------


def filter_options(engine: Engine) -> dict:
    intakes = _frame(
        engine, "select intake_code, intake_name from dw.dim_intake order by start_date"
    )
    programs = _frame(
        engine,
        "select program_lineage, program_name from dw.dim_program where is_current "
        "order by program_name",
    )
    span = _frame(
        engine, "select min(stage_date) as first, max(stage_date) as last from mart.funnel"
    )
    return {
        "intakes": list(intakes.itertuples(index=False, name=None)),
        "programs": list(programs.itertuples(index=False, name=None)),
        "first_date": span.at[0, "first"],
        "last_date": span.at[0, "last"],
    }


def data_status(engine: Engine) -> dict:
    """When the data was last refreshed, and how the latest run went."""
    last_success = _frame(
        engine,
        "select run_id, finished_at from ops.pipeline_runs where status = 'success' "
        "order by finished_at desc limit 1",
    )
    latest = _frame(
        engine,
        "select run_id, status, started_at, finished_at, error_message from ops.pipeline_runs "
        "order by started_at desc limit 1",
    )
    checks = _frame(
        engine,
        "select severity, count(*) as failed from ops.dq_results where run_id = "
        "(select run_id from ops.dq_results order by checked_at desc limit 1) "
        "and status <> 'pass' group by severity",
    )
    failed = dict(zip(checks["severity"], checks["failed"], strict=True)) if len(checks) else {}
    return {
        "refreshed_at": last_success.at[0, "finished_at"] if len(last_success) else None,
        "version": last_success.at[0, "run_id"] if len(last_success) else "none",
        "latest_status": latest.at[0, "status"] if len(latest) else None,
        "latest_at": (latest.at[0, "finished_at"] or latest.at[0, "started_at"])
        if len(latest)
        else None,
        "latest_error": latest.at[0, "error_message"] if len(latest) else None,
        "critical_failed": int(failed.get("critical", 0)),
        "warnings_failed": int(failed.get("warning", 0)),
    }


# --- views -------------------------------------------------------------------------------


def funnel(engine: Engine, filters: Filters) -> pd.DataFrame:
    """Stage counts by intake, program and channel (pages aggregate further)."""
    where, params = _where(filters, "f.stage_date")
    return _frame(
        engine,
        f"""
        select coalesce(i.intake_code, '(no intake)') as intake,
               i.start_date as intake_start,
               coalesce(r_program.program_name, '(not stated)') as program,
               f.channel,
               sum(f.leads)::int as leads,
               sum(f.applications)::int as applications,
               sum(f.admitted)::int as admitted,
               sum(f.paid)::int as paid
        from mart.funnel f
        left join dw.dim_intake i using (intake_key)
        left join {PROGRAM_NAMES} r_program using (program_lineage)
        where {where}
        group by 1, 2, 3, 4
        """,
        params,
    )


def marketing(engine: Engine, filters: Filters) -> pd.DataFrame:
    """Per paid channel and month: spend, completeness, leads and enrolled students."""
    params: dict = {}
    months = ["true"]
    if filters.start:
        months.append("month_start >= date_trunc('month', cast(:start as date))")
        params["start"] = filters.start
    if filters.end:
        months.append("month_start <= :end")
        params["end"] = filters.end
    month_filter = " and ".join(months)
    return _frame(
        engine,
        f"""
        with spend as (
            select channel, month_start, spend_kes, campaigns_reported, campaigns_expected
            from mart.spend_monthly where {month_filter}
        ),
        months as (select distinct month_start from mart.spend_monthly where {month_filter}),
        channels as (select distinct channel, campaigns_expected from mart.spend_monthly),
        cohorts as (
            select channel, month_start, sum(leads)::int as leads, sum(enrolled)::int as enrolled
            from mart.lead_cohorts where {month_filter}
            group by channel, month_start
        )
        select c.channel, m.month_start, s.spend_kes,
               coalesce(s.campaigns_reported, 0) = c.campaigns_expected as spend_complete,
               coalesce(l.leads, 0) as leads, coalesce(l.enrolled, 0) as enrolled
        from channels c
        cross join months m
        left join spend s on s.channel = c.channel and s.month_start = m.month_start
        left join cohorts l on l.channel = c.channel and l.month_start = m.month_start
        order by c.channel, m.month_start
        """,
        params,
    )


def add_rolling(df: pd.DataFrame) -> pd.DataFrame:
    """Cost per lead / per enrolled, monthly and over 3 calendar months, exactly as q2.

    The 3-month figure for a month is the spend of that month and the two calendar months
    before it, divided by the leads (or enrolled students) of the same months, leaving out
    months with no spend reported. Calendar months, not "the last three rows": a month
    missing from the data must not pull an older month into the window.
    """
    df = df.sort_values(["channel", "month_start"]).copy()
    month_number = df["month_start"].map(lambda d: d.year * 12 + d.month)
    known = df["spend_kes"].notna()
    spend = df["spend_kes"].astype(float).where(known, 0.0)
    leads = df["leads"].where(known, 0)
    enrolled = df["enrolled"].where(known, 0)

    def three_months(values: pd.Series) -> list[float]:
        totals = []
        for i in df.index:
            window = (df["channel"] == df.at[i, "channel"]) & month_number.between(
                month_number[i] - 2, month_number[i]
            )
            totals.append(values[window].sum())
        return totals

    spend_3m = pd.Series(three_months(spend), index=df.index, dtype=float)
    leads_3m = pd.Series(three_months(leads), index=df.index, dtype=float)
    enrolled_3m = pd.Series(three_months(enrolled), index=df.index, dtype=float)
    monthly_spend = df["spend_kes"].astype(float)
    df["cost_per_lead_kes"] = monthly_spend / df["leads"].where(df["leads"] > 0)
    df["cost_per_enrolled_kes"] = monthly_spend / df["enrolled"].where(df["enrolled"] > 0)
    has_spend_3m = spend_3m.where(known.groupby(df["channel"]).transform("any"))
    df["cost_per_lead_3m_kes"] = has_spend_3m / leads_3m.where(leads_3m > 0)
    df["cost_per_enrolled_3m_kes"] = has_spend_3m / enrolled_3m.where(enrolled_3m > 0)
    return df


def revenue_by_intake(engine: Engine, filters: Filters) -> pd.DataFrame:
    """Fees, collections and balances per intake, in KES (definitions as q3)."""
    where, params = _where(filters, "r.applied_date")
    return _frame(
        engine,
        f"""
        select i.intake_code as intake, i.start_date as intake_start,
               coalesce(sum(r.applications) filter (where r.status = 'enrolled'), 0)::int
                   as enrolled,
               coalesce(sum(r.fees_kes) filter (where r.status = 'enrolled'), 0) as expected_kes,
               coalesce(sum(r.net_kes) filter (where r.status = 'enrolled'), 0)
                   as collected_enrolled_kes,
               sum(r.outstanding_kes) as outstanding_kes,
               coalesce(sum(r.net_kes) filter (where r.status = 'withdrawn'), 0)
                   as retained_withdrawn_kes,
               sum(r.net_kes) as collected_total_kes,
               sum(r.refunds_kes) as refunds_kes,
               coalesce(sum(r.fees_kes) filter (where r.status = 'admitted'), 0)
                   as admitted_unpaid_kes
        from mart.revenue r
        join dw.dim_intake i using (intake_key)
        left join {PROGRAM_NAMES} r_program using (program_lineage)
        where {where}
        group by i.intake_code, i.start_date
        order by i.start_date
        """,
        params,
    )


def collections_by_month(engine: Engine, filters: Filters) -> pd.DataFrame:
    """Payments, refunds and net collections per payment month, in KES."""
    where, params = _where(filters, "c.payment_date")
    return _frame(
        engine,
        f"""
        select date_trunc('month', c.payment_date)::date as month_start,
               coalesce(sum(c.amount_kes) filter (where c.payment_type = 'payment'), 0)
                   as payments_kes,
               coalesce(-sum(c.amount_kes) filter (where c.payment_type = 'refund'), 0)
                   as refunds_kes,
               sum(c.amount_kes) as net_kes
        from mart.collections_daily c
        left join dw.dim_intake i using (intake_key)
        left join {PROGRAM_NAMES} r_program using (program_lineage)
        where {where}
        group by 1
        order by 1
        """,
        params,
    )


def unallocated(engine: Engine, filters: Filters) -> float:
    """Net payments with no known application, in the date range. Shown only when no
    intake or program is selected, since these payments have neither."""
    if filters.narrows_intake_or_program:
        return 0.0
    where, params = _where(filters, "payment_date", intake=False, program=False)
    df = _frame(
        engine,
        f"select coalesce(sum(amount_kes), 0) as kes from mart.collections_daily "
        f"where intake_key is null and {where}",
        params,
    )
    return float(df.at[0, "kes"])


JOURNEY_LEGS = {
    "lead_to_application": "Lead to application",
    "application_to_payment": "Application to first payment",
    "lead_to_payment": "Lead to first payment",
}


def journey_times(engine: Engine, filters: Filters) -> pd.DataFrame:
    """Median and 90th-percentile days per program, for each leg of the journey (as q4).

    One row per program plus an "(all programs)" row. ``*_people`` is how many people each
    figure is based on: people with no lead, or who have not paid, are left out of the legs
    that need those dates. Filters: intake and program of the first application, and the
    date range on its application date.
    """
    where, params = _where(filters, "j.applied_date")
    legs = []
    for leg in JOURNEY_LEGS:
        column = f"days_{leg}"
        legs.append(
            f"count({column}) as {leg}_people, "
            f"round(percentile_cont(0.5) within group (order by {column})::numeric, 1) "
            f"as {leg}_median_days, "
            f"round(percentile_cont(0.9) within group (order by {column})::numeric, 1) "
            f"as {leg}_p90_days"
        )
    df = _frame(
        engine,
        f"""
        select coalesce(r_program.program_name, '(all programs)') as program,
               count(*) as applicants,
               {", ".join(legs)}
        from mart.journey j
        left join dw.dim_intake i using (intake_key)
        left join {PROGRAM_NAMES} r_program using (program_lineage)
        where {where}
        group by grouping sets ((r_program.program_name), ())
        order by grouping(r_program.program_name), r_program.program_name
        """,
        params,
    )
    numeric = [c for c in df.columns if c.endswith("_days")]
    df[numeric] = df[numeric].astype(float)
    return df
