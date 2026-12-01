"""The dashboard against the small fixture: access control, pages, filters, and numbers
that agree with the analytical queries."""

import json
import shutil
from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import text
from tests.dashboard_client import graphs, login, page_children, render, texts, values
from tests.integration.test_pipeline import FIXTURE, run_pipeline

from moringa_bi import data, service
from moringa_bi.app import create_app
from moringa_bi.config import get_dashboard_settings
from moringa_bi.data import Filters
from moringa_pipeline.queries import run_query

pytestmark = pytest.mark.integration

PASSWORDS = {"admissions": "adm-pw", "finance": "fin-pw", "admin": "admin-pw"}


@pytest.fixture(scope="module")
def engine(test_engine, tmp_path_factory):
    from tests.conftest import reset_data

    reset_data(test_engine)
    data_dir = tmp_path_factory.mktemp("fixture")
    for csv in FIXTURE.glob("*.csv"):
        shutil.copy(csv, data_dir)
    run_pipeline(test_engine, data_dir)
    yield test_engine
    reset_data(test_engine)


@pytest.fixture
def app(engine, monkeypatch):
    for user, password in PASSWORDS.items():
        monkeypatch.setenv(f"DASHBOARD_{user.upper()}_PASSWORD", password)
    get_dashboard_settings.cache_clear()
    application = create_app(engine)
    application.testing = True
    yield application
    with application.app_context():
        service.cache.clear()
    get_dashboard_settings.cache_clear()


def client_for(app, user):
    client = app.test_client()
    assert login(client, user, PASSWORDS[user]).status_code == 302
    return client


def visible(response):
    return [t for t in texts(page_children(response)) if t]


def test_nothing_is_served_without_signing_in(app):
    client = app.test_client()

    assert client.get("/dashboard/").status_code == 302
    assert render(client, "/dashboard/").status_code == 401
    assert login(client, "finance", "wrong").status_code == 200  # the form again, no session
    assert render(client, "/dashboard/revenue").status_code == 401
    assert client.get("/healthz").get_json() == {"status": "ok"}


def test_finance_data_is_withheld_from_other_roles(app):
    admissions = client_for(app, "admissions")
    finance = client_for(app, "finance")

    denied = render(admissions, "/dashboard/revenue")
    assert visible(denied)[0] == "Not available for your role"
    assert graphs(page_children(denied)) == []
    assert "Expected fees" in visible(render(finance, "/dashboard/revenue"))
    # The revenue link is not even offered to admissions users.
    assert "/dashboard/revenue" not in layout_text(admissions)
    assert "/dashboard/revenue" in layout_text(finance)


def layout_text(client, headers=None) -> str:
    """The page layout as text. Dash escapes "/" in its JSON, so decode it first."""
    return json.dumps(client.get("/dashboard/_dash-layout", headers=headers).get_json())


def test_single_sign_on_header_mode(engine, monkeypatch):
    monkeypatch.setenv("DASHBOARD_AUTH_MODE", "header")
    get_dashboard_settings.cache_clear()
    try:
        client = create_app(engine).test_client()
        finance = {"X-Forwarded-User": "jane@moringa.example",
                   "X-Forwarded-Groups": "staff,moringa-finance"}  # fmt: skip
        admissions = {"X-Forwarded-User": "sam@moringa.example",
                      "X-Forwarded-Groups": "moringa-admissions"}  # fmt: skip

        assert client.get("/dashboard/", headers=finance).status_code == 200
        assert client.get("/dashboard/", headers={"X-Forwarded-User": "x@y"}).status_code == 302
        assert client.get("/login").status_code == 403  # no password form behind SSO
        assert "/dashboard/revenue" in layout_text(client, finance)
        assert "/dashboard/revenue" not in layout_text(client, admissions)
        page = client.post("/dashboard/_dash-update-component", headers=admissions,
                           json=_payload("/dashboard/revenue"))  # fmt: skip
        assert visible(page)[0] == "Not available for your role"
    finally:
        get_dashboard_settings.cache_clear()


def _payload(pathname):
    return {
        "output": "page.children",
        "outputs": {"id": "page", "property": "children"},
        "inputs": [
            {"id": "url", "property": "pathname", "value": pathname},
            {"id": "dates", "property": "start_date", "value": None},
            {"id": "dates", "property": "end_date", "value": None},
            {"id": "intakes", "property": "value", "value": []},
            {"id": "programs", "property": "value", "value": []},
            {"id": "theme", "property": "data", "value": "dark"},
        ],
        "changedPropIds": ["url.pathname"],
        "state": [],
    }


def test_funnel_page_matches_q1(app, engine):
    q1 = run_query(engine, "q1")
    totals = q1[q1["program"] == "(all programs)"][
        ["leads", "applications", "admitted", "paid"]
    ].sum()

    page = visible(render(client_for(app, "admissions"), "/dashboard/"))

    for label, column in [("Leads", "leads"), ("Applications", "applications"),
                          ("Admitted", "admitted"), ("Paying students", "paid")]:  # fmt: skip
        assert page[page.index(label) + 1] == f"{int(totals[column]):,}"


def test_filters_narrow_the_funnel(app):
    client = client_for(app, "admissions")

    may = visible(render(client, "/dashboard/", intakes=["2026-05"]))
    assert may[:2] == ["Leads", "1"]  # Rose's primary lead is the only May lead
    none = visible(render(client, "/dashboard/", start="2027-06-01", end="2027-07-01"))
    assert none[0] == "No data for these filters."


def test_revenue_page_matches_q3(app, engine):
    q3 = run_query(engine, "q3").set_index("intake_code")

    page = visible(render(client_for(app, "finance"), "/dashboard/revenue"))

    # Tiles show compact figures; the table view on the page has the exact ones.
    assert page[page.index("Expected fees") + 1] == "KES 210.0K"
    assert q3.loc["2026-05", "expected_fees_kes"] == Decimal("210000.00")
    assert q3.loc["2026-05", "outstanding_kes"] == Decimal("20000.45")
    assert page[page.index("Outstanding") + 1] == "KES 20.0K"
    assert page[page.index("Unallocated") + 1] == "KES 50.0K"


def test_marketing_rolling_cost_matches_q2(engine):
    q2 = run_query(engine, "q2").set_index(["channel", "month"])
    dashboard = data.add_rolling(data.marketing(engine, Filters()))
    dashboard["month"] = dashboard["month_start"].map(lambda d: d.strftime("%Y-%m"))

    for row in dashboard.itertuples():
        expected = q2.loc[(row.channel, row.month)]
        pairs = [
            (row.cost_per_lead_kes, expected["cost_per_lead_kes"]),
            (row.cost_per_lead_3m_kes, expected["cost_per_lead_3m_kes"]),
            (row.cost_per_enrolled_3m_kes, expected["cost_per_enrolled_3m_kes"]),
        ]
        for ours, theirs in pairs:
            if theirs is None:
                assert ours != ours  # NaN: no leads, so no cost per lead
            else:
                assert round(ours, 2) == float(theirs)


def test_every_page_renders_in_both_themes(app):
    client = client_for(app, "admin")
    for path in ["/dashboard/", "/dashboard/marketing", "/dashboard/revenue"]:
        for theme in ("light", "dark"):
            response = render(client, path, theme=theme)
            assert response.status_code == 200, (path, theme)
            for figure in graphs(page_children(response)):
                expected = "#191919" if theme == "dark" else "#ffffff"
                assert figure["layout"]["paper_bgcolor"] == expected


def test_cost_chart_toggles_between_metrics_and_periods(app):
    client = client_for(app, "admissions")

    def cost_chart(metric, period):
        response = client.post(
            "/dashboard/_dash-update-component",
            json={
                "output": "cost-chart.children",
                "outputs": {"id": "cost-chart", "property": "children"},
                "inputs": [
                    {"id": "cost-metric", "property": "value", "value": metric},
                    {"id": "cost-period", "property": "value", "value": period},
                    {"id": "dates", "property": "start_date", "value": None},
                    {"id": "dates", "property": "end_date", "value": None},
                    {"id": "intakes", "property": "value", "value": []},
                    {"id": "programs", "property": "value", "value": []},
                    {"id": "theme", "property": "data", "value": "light"},
                ],
                "changedPropIds": ["cost-metric.value"],
                "state": [],
            },
        )
        assert response.status_code == 200
        figure = graphs(response.get_json()["response"]["cost-chart"]["children"])[0]
        return {trace["name"]: values(trace["y"]) for trace in figure["data"]}, figure

    per_lead, figure = cost_chart("lead", "monthly")
    assert figure["layout"]["yaxis"]["title"]["text"] == "Cost per lead, KES"
    # Facebook's March spend ($300 = KES 38,700) over Rose, its one March lead.
    assert per_lead["Facebook"][1] == 38700
    per_enrolled, figure = cost_chart("enrolled", "rolling")
    assert figure["layout"]["yaxis"]["title"]["text"] == "Cost per enrolled student, KES"
    assert per_enrolled["Facebook"][1] == 38700


def test_time_to_convert_matches_q4(app, engine):
    q4 = run_query(engine, "q4").set_index("program")
    dashboard = data.journey_times(engine, Filters()).set_index("program")

    assert set(q4.index) == set(dashboard.index) - {"(all programs)"}
    for program, expected in q4.iterrows():
        for column, value in expected.items():
            ours = dashboard.loc[program, column]
            if value is None:
                assert ours != ours or ours is None, (program, column)
            else:
                assert float(ours) == float(value), (program, column)

    page = visible(render(client_for(app, "admissions"), "/dashboard/"))
    assert "Time to convert, by program" in page
    assert "Lead to first payment" in page


def test_time_to_convert_follows_the_filters(engine):
    may = data.journey_times(engine, Filters(intakes=("2026-05",)))
    with engine.connect() as conn:
        applicants = conn.execute(text(
            "select count(distinct a.person_key) from dw.fct_application a "
            "join dw.dim_intake i using (intake_key) where i.intake_code = '2026-05'"
        )).scalar_one()  # fmt: skip

    overall = may[may["program"] == "(all programs)"].iloc[0]
    assert (
        0
        < overall["applicants"]
        == applicants
        < data.journey_times(engine, Filters()).iloc[-1]["applicants"]
    )
    assert data.journey_times(engine, Filters(start=date(2030, 1, 1))).iloc[0]["applicants"] == 0
