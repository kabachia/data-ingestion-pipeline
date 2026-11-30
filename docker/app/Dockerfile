# The dashboard (Flask + Dash) served by gunicorn.
#
# Same locked dependencies as the pipeline (uv.lock), no Airflow. Runs as a non-root user.
# Config (conf/dashboard_users.yaml) is mounted at run time; passwords and the session key
# come from the environment, never from the image.
FROM python:3.12-slim

COPY --from=ghcr.io/astral-sh/uv:0.13.10 /uv /usr/local/bin/uv

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    PATH=/app/.venv/bin:$PATH \
    PYTHONUNBUFFERED=1

RUN useradd --create-home --uid 10001 app
WORKDIR /app

# Dependencies first, so a code change does not reinstall them.
COPY pyproject.toml uv.lock .python-version ./
RUN uv sync --locked --no-dev --no-install-project
COPY README.md ./
COPY src ./src
COPY conf ./conf
RUN uv sync --locked --no-dev --no-editable && chown -R app /app

USER app
EXPOSE 8050
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8050/healthz')"
# Two worker processes with four threads each. Each worker keeps its own query cache; the
# cache key includes the latest pipeline run, so workers never serve different data versions.
CMD ["gunicorn", "--bind", "0.0.0.0:8050", "--workers", "2", "--threads", "4", \
     "--access-logfile", "-", "moringa_bi.app:create_app()"]
