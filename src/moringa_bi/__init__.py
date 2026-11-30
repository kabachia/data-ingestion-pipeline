"""Moringa BI web app: a Flask app serving the admissions, marketing and revenue dashboard.

* ``app``: Flask application factory; mounts the Dash dashboard at /dashboard/.
* ``auth``: login, roles and the single-sign-on hook.
* ``data``: the data-access layer. All SQL the dashboard runs lives here.
* ``figures``: chart builders and the light/dark chart theme.
* ``layout``: page layouts and shared components.
"""
