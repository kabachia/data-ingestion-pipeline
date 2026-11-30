"""Flask application factory, with the Dash dashboard mounted at /dashboard/.

Run locally with ``uv run moringa-dashboard`` (http://localhost:8050), or in production
with gunicorn: ``gunicorn 'moringa_bi.app:create_app()'``.
"""

from __future__ import annotations

import os
from datetime import date
from pathlib import Path

import dash
from dash import Input, Output, State, html
from flask import Flask, jsonify, redirect, render_template_string, request, url_for
from flask_login import LoginManager, current_user, login_required, login_user, logout_user
from sqlalchemy import text
from sqlalchemy.engine import Engine

from moringa_bi import layout as ui
from moringa_bi import pages, service
from moringa_bi.auth import check_password, load_access, user_from_config, user_from_sso_headers
from moringa_bi.config import get_dashboard_settings
from moringa_bi.data import Filters
from moringa_pipeline.db import get_engine

ASSETS = Path(__file__).parent / "assets"

LOGIN_PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Sign in · Moringa admissions</title>
<link rel="stylesheet" href="/dashboard/assets/style.css"></head>
<body><form class="login" method="post">
<h1>Moringa admissions &amp; revenue</h1>
<label for="username">Username</label><input id="username" name="username" autocomplete="username" required autofocus>
<label for="password">Password</label><input id="password" name="password" type="password" autocomplete="current-password" required>
{% if error %}<p class="error" role="alert">{{ error }}</p>{% endif %}
<button type="submit">Sign in</button>
</form></body></html>"""  # noqa: E501


def _filters(start, end, intakes, programs) -> Filters:
    return Filters(
        intakes=tuple(sorted(intakes or [])),
        programs=tuple(sorted(programs or [])),
        start=date.fromisoformat(start[:10]) if start else None,
        end=date.fromisoformat(end[:10]) if end else None,
    )


def create_app(engine: Engine | None = None) -> Flask:
    settings = get_dashboard_settings()
    access = load_access(settings.users_file)

    server = Flask(__name__)
    server.config.update(
        SECRET_KEY=settings.secret_key.get_secret_value(),
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        CACHE_TYPE="SimpleCache",
        CACHE_DEFAULT_TIMEOUT=settings.cache_seconds,
    )
    server.extensions["moringa_engine"] = engine or get_engine()
    service.cache.init_app(server)

    login_manager = LoginManager(server)
    login_manager.login_view = "login"
    if settings.auth_mode == "header":
        login_manager.request_loader(lambda _request: user_from_sso_headers(access))
    else:
        login_manager.user_loader(lambda username: user_from_config(access, username))

    @server.before_request
    def require_login():
        """Every dashboard request needs a signed-in user, data callbacks included."""
        path = request.path
        public = path in ("/login", "/healthz") or path.startswith("/dashboard/assets/")
        if public or current_user.is_authenticated:
            return None
        if path.startswith("/dashboard/_dash"):
            return jsonify(error="sign in required"), 401
        return redirect(url_for("login", next=path))

    @server.route("/login", methods=["GET", "POST"])
    def login():
        if settings.auth_mode == "header":
            return "Sign in through the company single sign-on.", 403
        error = None
        if request.method == "POST":
            user = check_password(access, request.form.get("username", ""),
                                  request.form.get("password", ""))  # fmt: skip
            if user:
                login_user(user)
                target = request.args.get("next", "")
                return redirect(target if target.startswith("/dashboard") else "/dashboard/")
            error = "That username and password do not match."
        return render_template_string(LOGIN_PAGE, error=error)

    @server.route("/logout")
    def logout():
        logout_user()
        return redirect(url_for("login"))

    @server.route("/healthz")
    def healthz():
        with server.extensions["moringa_engine"].connect() as conn:
            conn.execute(text("select 1"))
        return jsonify(status="ok")

    @server.route("/")
    @login_required
    def home():
        return redirect("/dashboard/")

    app = dash.Dash(
        __name__,
        server=server,
        url_base_pathname="/dashboard/",
        assets_folder=str(ASSETS),
        title="Moringa admissions & revenue",
        suppress_callback_exceptions=True,
        update_title=None,
    )
    # A function, so the layout is built per request for the signed-in user (their views).
    app.layout = lambda: (
        ui.shell(current_user, service.options()) if current_user.is_authenticated else html.Div()
    )  # noqa: E501
    _register_callbacks(app)
    return server


def _register_callbacks(app: dash.Dash) -> None:
    filter_inputs = [
        Input("dates", "start_date"),
        Input("dates", "end_date"),
        Input("intakes", "value"),
        Input("programs", "value"),
    ]

    # Theme: the OS setting first, the header button flips it; remembered per browser.
    app.clientside_callback(
        """
        function(clicks, current) {
            const dark = window.matchMedia('(prefers-color-scheme: dark)').matches;
            const system = dark ? 'dark' : 'light';
            let mode = current || system;
            if (clicks && window.dash_clientside.callback_context.triggered.length) {
                mode = mode === 'dark' ? 'light' : 'dark';
            }
            document.documentElement.dataset.theme = mode;
            return mode;
        }
        """,
        Output("theme", "data"),
        Input("theme-toggle", "n_clicks"),
        State("theme", "data"),
    )

    @app.callback(
        Output("dates", "start_date"),
        Output("dates", "end_date"),
        Output("intakes", "value"),
        Output("programs", "value"),
        Input("reset", "n_clicks"),
        prevent_initial_call=True,
    )
    def reset_filters(_):
        options = service.options()
        return options["first_date"], options["last_date"], [], []

    @app.callback(Output("status", "children"), Input("url", "pathname"))
    def show_status(_):
        return ui.status_strip(service.status())

    @app.callback(Output("nav", "children"), Input("url", "pathname"))
    def show_nav(pathname):
        return ui.nav_links(current_user, pathname)

    @app.callback(Output("page", "children"), Input("url", "pathname"), *filter_inputs,
                  Input("theme", "data"))  # fmt: skip
    def render_page(pathname, start, end, intakes, programs, mode):
        page = ui.page_for(pathname)
        if not current_user.can_view(page):  # enforced here, not only by hiding the link
            return ui.denied(page)
        filters = _filters(start, end, intakes, programs)
        builder = {"funnel": pages.funnel_page, "marketing": pages.marketing_page,
                   "revenue": pages.revenue_page}[page]  # fmt: skip
        return builder(filters, mode)

    @app.callback(
        Output("cost-chart", "children"),
        Input("cost-metric", "value"),
        Input("cost-period", "value"),
        *filter_inputs,
        Input("theme", "data"),
    )
    def render_cost_chart(metric, period, start, end, intakes, programs, mode):
        if not current_user.can_view("marketing"):
            return ui.denied("marketing")
        return pages.cost_chart(_filters(start, end, intakes, programs), mode, metric, period)


def main() -> None:
    """Development server. Use gunicorn in production."""
    host = os.environ.get("HOST", "127.0.0.1")
    create_app().run(host=host, port=int(os.environ.get("PORT", "8050")), debug=False)


if __name__ == "__main__":
    main()
